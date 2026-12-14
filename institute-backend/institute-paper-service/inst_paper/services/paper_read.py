"""Reading an uploaded question paper (PDF or Word) into a draft: the job's life in the worker.

The reading itself (rasterising pages, OCR, assembling questions) is done by a *reader* chosen in settings (PAPER_READER="module:Class").
This file only does the job handling around it, so it stays small:

    claim_next    take the oldest job that needs reading (FOR UPDATE SKIP LOCKED: two workers never take the same one)
    run_job       check the uploader may still do this, call the reader, store the questions, mark the job REVIEW
    finish        mark the job done (or failed) and delete the uploaded file

A crashed worker simply stops renewing its lease; the next claim resumes the job from the start of reading. The questions are saved
only when the reader has finished, in one transaction, so a half-read paper never shows up.
"""
import importlib
import logging
import os
import tempfile
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable, Protocol
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from institute_common.core import audit
from institute_common.config import settings
from institute_common.database import utcnow
from institute_common.models.paper_read import PaperReadJob, PaperReadQuestion
from institute_common.objectstore import ObjectStore, ObjectStoreError

from inst_paper.services.bulk_import import LeaseLost, permission_problem

log = logging.getLogger("inst_paper.paper_read")

MIME_OF = {"PDF": "application/pdf", "DOCX": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
           "XLSX": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "CSV": "text/csv"}
UNFINISHED = ("UPLOADED", "READING", "REVIEW")      # a paper is kept (with its files) until it is used, cancelled or expires
IN_THE_READER = ("UPLOADED", "READING")             # waiting for the reader, or being read: this is the queue


def source_key(job_id: UUID, file_format: str) -> str:
    return f"staging/paper-reads/{job_id}/source.{file_format.lower()}"


def answer_key_of(job_id: UUID, role: str, file_format: str) -> str:
    """Where the answer key ("key") or solutions file ("solutions") of a paper is kept."""
    return f"staging/paper-reads/{job_id}/{role}.{file_format.lower()}"


def extra_files(job: PaperReadJob) -> dict[str, dict]:
    """{"key" / "solutions": {"key", "format", "name"}} - the files that came with the paper."""
    return {role: f for role, f in (job.answer_files or {}).items() if role != "layout"}


def picture_key(job_id: UUID, picture_id: str) -> str:
    """Where a picture cut from the paper is kept: named by its sha256, so the same picture is stored once."""
    return f"staging/paper-reads/{job_id}/pictures/{picture_id}.png"


def page_key(job_id: UUID, number: int) -> str:
    return f"staging/paper-reads/{job_id}/pages/{number}.jpg"


def picture_ids(db: Session, job_id: UUID) -> set[str]:
    """Every picture the job's questions use (in the question text or in an option)."""
    ids = set()
    for (data,) in db.execute(select(PaperReadQuestion.data).where(PaperReadQuestion.job_id == job_id)):
        ids |= {p["value"] for p in data.get("stem", []) if p.get("type") == "image"}
        ids |= {o["image"] for o in data.get("options", []) if o.get("image")}
        version = data.get("picture_version") or {}
        ids |= {p["value"] for p in version.get("stem", []) if p.get("type") == "image"}
        ids |= {o["image"] for o in version.get("options", []) if o.get("image")}
        if data.get("solution_image"):
            ids.add(data["solution_image"])
    return ids


# ------------------------------------------------------------------ the reader (swappable)

@dataclass
class ReadResult:
    questions: list[dict] = field(default_factory=list)   # each: {"data": {...}, "flags": ["...", ...]}
    paper_flags: list[str] = field(default_factory=list)  # doubts about the whole paper
    images: dict[str, bytes] = field(default_factory=dict)  # pictures the questions refer to: picture id (sha256 of the PNG) -> PNG bytes
    pages: dict[int, bytes] = field(default_factory=dict)   # the pages as small JPEGs (page number from 1), for the review screen; for Word only when a PDF copy could be made


class PaperReader(Protocol):
    def page_count(self, path: str, file_format: str) -> int:
        """Pages of the file (a Word file may be counted by its own page breaks). Called once, before reading."""

    def read(self, path: str, file_format: str, on_page: Callable[[int], None]) -> ReadResult:
        """Read the whole paper. Call on_page(pages_finished) often (a page can take minutes), so the job's lease and progress move forward."""


def load_reader() -> PaperReader:
    """The reader named in PAPER_READER ("module:Class"). Empty means reading is switched off."""
    if not settings.paper_reader:
        raise RuntimeError("PAPER_READER is not set: paper reading is not switched on.")
    module, _, name = settings.paper_reader.partition(":")
    return getattr(importlib.import_module(module), name)()


# ------------------------------------------------------------------ worker lease

def claim_next(db: Session, worker: str, now=None) -> PaperReadJob | None:
    """Take the oldest job that needs reading: a new one, or one whose worker stopped renewing its lease."""
    now = now or utcnow()
    job = db.scalar(select(PaperReadJob).where(or_(
        PaperReadJob.status == "UPLOADED",
        (PaperReadJob.status == "READING") & (PaperReadJob.locked_until < now)))
        .order_by(PaperReadJob.created_at).limit(1).with_for_update(skip_locked=True))
    if job is None:
        return None
    job.status = "READING"
    job.attempts += 1
    job.worker = worker
    job.locked_until = now + timedelta(seconds=settings.paper_read_lease_seconds)
    db.commit()
    return job


def renew_lease(db: Session, job: PaperReadJob, worker: str, **progress) -> None:
    """Extend the lease and save progress. LeaseLost when another worker took the job over in the meantime."""
    still_mine = db.execute(update(PaperReadJob).where(PaperReadJob.job_id == job.job_id, PaperReadJob.worker == worker)
                            .values(locked_until=utcnow() + timedelta(seconds=settings.paper_read_lease_seconds), **progress)
                            .execution_options(synchronize_session=False)).rowcount
    if not still_mine:
        db.rollback()
        raise LeaseLost(str(job.job_id))
    db.commit()


# ------------------------------------------------------------------ solution text, on demand

def waiting_solutions(db: Session) -> PaperReadJob | None:
    """A paper under review whose staff asked for the text of a solution picture."""
    return db.scalar(select(PaperReadJob).where(PaperReadJob.status == "REVIEW", PaperReadJob.solutions_waiting.is_(True))
                     .order_by(PaperReadJob.updated_at).limit(1))


def read_solutions(db: Session, job: PaperReadJob, store: ObjectStore, reader: PaperReader) -> int:
    """Read every solution picture of this paper that staff asked for. Returns how many were handled."""
    def rows():
        return db.scalars(select(PaperReadQuestion).where(PaperReadQuestion.job_id == job.job_id).with_for_update()).all()

    handled = 0
    while True:
        waiting = [r.data["solution_image"] for r in rows() if r.data.get("solution_read") == "waiting"]
        if not waiting:
            job.solutions_waiting = False                   # cleared while the rows are locked, so a new request is not lost
        db.commit()                                         # the model is slow: no row stays locked while it works
        if not waiting:
            break
        picture_id = waiting[0]
        try:
            text, state = reader.read_picture(store.get(picture_key(job.job_id, picture_id)))[:5000], "done"
        except Exception:                                   # noqa: BLE001  (logged; staff see "failed" and may ask again)
            log.exception("paper read %s: a solution could not be read", job.job_id)
            text, state = "", "failed"
        # staff may have moved or deleted questions meanwhile: the picture, not the question number, says where the text goes
        for r in rows():
            if r.data.get("solution_image") == picture_id and r.data.get("solution_read") == "waiting":
                r.data = {**r.data, "solution_read": state if text else "failed", "solution_reading": text}
        db.commit()
        handled += 1
    return handled


# ------------------------------------------------------------------ the job

def run_job(db: Session, job: PaperReadJob, store: ObjectStore, worker: str, reader: PaperReader) -> None:
    """Read one claimed job. Unexpected errors are retried by a later claim until the attempts run out."""
    if job.attempts > settings.paper_read_max_attempts:
        finish(db, job, store, "FAILED", "Reading stopped after repeated failures. Upload the paper again.")
        return
    reason = permission_problem(db, job, job.created_by)         # permissions may have changed while the job waited
    if reason:
        audit.record(db, "paper_read.stopped", "DENIED", service="paper-read", target_type="paper_read", target_id=job.job_id,
                     provider_id=job.provider_id, branch_id=job.branch_id, details={"reason": reason})
        finish(db, job, store, "FAILED", f"Reading was stopped: {reason}.")
        return
    try:
        with tempfile.TemporaryDirectory(prefix="paper-read-") as workdir:
            path = os.path.join(workdir, "paper." + job.file_format.lower())
            store.download(job.source_key, path)
            answer_files = {}
            for role, f in extra_files(job).items():
                answer_files[role] = (os.path.join(workdir, f"{role}.{f['format'].lower()}"), f["format"])
                store.download(f["key"], answer_files[role][0])
            read_and_save(db, job, store, worker, reader, path, answer_files)
    except LeaseLost:
        log.warning("paper read %s: lease lost, another worker continues it", job.job_id)
    except Exception:                                       # noqa: BLE001  (logged; the next claim retries)
        db.rollback()
        log.exception("paper read %s failed (attempt %s)", job.job_id, job.attempts)
        db.execute(update(PaperReadJob).where(PaperReadJob.job_id == job.job_id, PaperReadJob.worker == worker)
                   .values(locked_until=utcnow(), last_error="An unexpected error interrupted reading; it will be retried.")
                   .execution_options(synchronize_session=False))
        db.commit()


def read_and_save(db: Session, job: PaperReadJob, store: ObjectStore, worker: str, reader: PaperReader, path: str,
                  answer_files: dict | None = None) -> None:
    pages = reader.page_count(path, job.file_format)
    if pages > settings.paper_read_max_pages:
        raise_unreadable(db, job, f"The paper has {pages} pages; the limit is {settings.paper_read_max_pages}.")
        return
    renew_lease(db, job, worker, page_count=pages, pages_done=0)
    extra = {}
    if job.answer_files:                        # answers / solutions came with the paper (or are printed inside it)
        extra = {"answer_files": answer_files, "with_solutions": job.answer_files["layout"] == "ONE"}
    result = reader.read(path, job.file_format, lambda n: renew_lease(db, job, worker, pages_done=n), **extra)
    if result.pages and len(result.pages) != pages:           # a Word paper's pages are only known once it is laid out as a PDF
        pages = len(result.pages)
        renew_lease(db, job, worker, page_count=pages)
    for number, jpeg in result.pages.items():
        store.put(page_key(job.job_id, number), jpeg, "image/jpeg")
    for picture_id, png in result.images.items():           # before the questions that point at them; the same picture twice is harmless
        store.put(picture_key(job.job_id, picture_id), png, "image/png")
    # The questions of an earlier, interrupted attempt are replaced as a whole, in the same transaction as the new ones.
    db.execute(delete(PaperReadQuestion).where(PaperReadQuestion.job_id == job.job_id))
    for number, q in enumerate(result.questions, start=1):
        db.add(PaperReadQuestion(job_id=job.job_id, number=number, data=q["data"], flags=q["flags"]))
    flagged = sum(1 for q in result.questions if q["flags"])
    # Only a job that is still READING and still ours may become REVIEW: a cancelled paper must stay cancelled.
    done = db.execute(update(PaperReadJob).where(PaperReadJob.job_id == job.job_id, PaperReadJob.worker == worker,
                                                 PaperReadJob.status == "READING")
                      .values(status="REVIEW", locked_until=None, last_error=None, question_count=len(result.questions),
                              flagged_count=flagged, paper_flags=result.paper_flags, pages_done=pages)
                      .execution_options(synchronize_session=False)).rowcount
    if not done:
        db.rollback()                                   # the questions go with it
        raise LeaseLost(str(job.job_id))
    db.commit()
    audit.record(db, "paper_read.read", "SUCCESS", service="paper-read", target_type="paper_read", target_id=job.job_id,
                 provider_id=job.provider_id, branch_id=job.branch_id,
                 details={"pages": pages, "questions": len(result.questions), "flagged": flagged})


def raise_unreadable(db: Session, job: PaperReadJob, message: str) -> None:
    job.status, job.locked_until, job.last_error, job.finished_at = "FAILED", None, message[:500], utcnow()
    db.commit()


def finish(db: Session, job: PaperReadJob, store: ObjectStore, status: str, message: str | None = None) -> None:
    """End the job (FAILED or CANCELLED) and delete the uploaded file."""
    job.status, job.locked_until, job.finished_at = status, None, utcnow()
    job.last_error = message[:500] if message else None
    db.commit()
    delete_source(db, job, store)
    try:
        for picture_id in picture_ids(db, job.job_id):
            store.delete(picture_key(job.job_id, picture_id))
        for number in range(1, job.page_count + 1):
            store.delete(page_key(job.job_id, number))
    except ObjectStoreError:      # shortcut: a store outage here leaves some pictures behind (they are not tracked for a retry)
        log.warning("paper read %s: pictures could not be deleted now", job.job_id)


def delete_source(db: Session, job: PaperReadJob, store: ObjectStore) -> None:
    """Delete the uploaded file. If the store is down the key stays on the job and a later pass retries."""
    if not job.source_key:
        return
    try:
        for f in extra_files(job).values():
            store.delete(f["key"])
        store.delete(job.source_key)
    except ObjectStoreError:
        log.warning("paper read %s: the uploaded file could not be deleted now; retried later", job.job_id)
        return
    job.source_key = None
    db.commit()


def _count(db: Session, provider_id: UUID | None, statuses: tuple[str, ...]) -> int:
    owner = PaperReadJob.provider_id == provider_id if provider_id else PaperReadJob.provider_id.is_(None)
    return db.scalar(select(func.count()).select_from(PaperReadJob).where(owner, PaperReadJob.status.in_(statuses))) or 0


def active_jobs(db: Session, provider_id: UUID | None) -> int:
    """Papers of one provider (or of the platform, None) that are waiting for the reader or being read."""
    return _count(db, provider_id, IN_THE_READER)


def jobs_waiting_for_review(db: Session, provider_id: UUID | None) -> int:
    """Papers already read that staff have not yet turned into a paper or discarded. They hold files, so their number is limited too."""
    return _count(db, provider_id, ("REVIEW",))


def housekeeping(db: Session, store: ObjectStore, now=None) -> dict:
    """Discard drafts nobody finished within the retention period, and retry file deletions a store outage postponed."""
    now = now or utcnow()
    cutoff = now - timedelta(days=settings.paper_read_keep_days)
    expired = 0
    for job in db.scalars(select(PaperReadJob).where(PaperReadJob.status.in_(("UPLOADED", "REVIEW")), PaperReadJob.updated_at < cutoff).limit(100)):
        finish(db, job, store, "CANCELLED", "The paper was not used in time; its files were deleted.")
        expired += 1
    retried = 0
    for job in db.scalars(select(PaperReadJob).where(PaperReadJob.status.in_(("FAILED", "CANCELLED")), PaperReadJob.source_key.is_not(None)).limit(100)):
        delete_source(db, job, store)
        retried += 1
    return {"expired": expired, "deletes_retried": retried}
