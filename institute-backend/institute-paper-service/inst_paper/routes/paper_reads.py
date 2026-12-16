"""Question paper upload: staff upload a PDF or Word paper, a worker reads it into a draft, staff review the draft.

    POST /paper-reads                    upload a paper, with its answer key / solutions files if any (streamed to disk; reading
                                         starts in the background). `layout` says which files come: PAPER (no answers), ONE (answers
                                         and solutions are inside the paper), TWO (paper + answers-and-solutions file), THREE
                                         (paper + answer key and/or solutions file)
    GET  /paper-reads                    the papers uploaded for one provider / the platform, newest first
    GET  /paper-reads/{id}               one upload: its status and progress (the screen polls this)
    GET  /paper-reads/{id}/questions     the questions read so far, in paper order
    GET  /paper-reads/{id}/pictures/{p}  a picture cut from the paper (a diagram or an option picture)
    GET  /paper-reads/{id}/pages/{n}     page n of the paper as a small JPEG (PDF papers only)
    POST /paper-reads/{id}/cancel        stop reading and discard the upload

Review (only while the job is in REVIEW; nothing here changes the Question Bank):
    PUT    /paper-reads/{id}/questions/{n}           correct a question (it must be confirmed again)
    POST   /paper-reads/{id}/questions/{n}/confirm   "I checked this question" (flagged ones need acknowledge_flags)
    POST   /paper-reads/{id}/questions               add an empty question
    DELETE /paper-reads/{id}/questions/{n}           delete a question
    POST   /paper-reads/{id}/questions/{n}/move      change its position
    POST   /paper-reads/{id}/pictures                staff add or replace a picture (an image file in, a picture id out)
    POST   /paper-reads/{id}/questions/{n}/read-solution   ask the reader for the text of a solution picture
    POST   /paper-reads/{id}/confirm-all             confirm every question that has no flag and no problem
    POST   /paper-reads/{id}/create-paper            once every question is confirmed: make the paper

Who may upload, see or cancel follows the bulk import rules exactly (services/bulk_import.manage_problem), and the worker checks them
again before reading. This file only handles requests: reading happens in the worker (services/paper_read.py).
"""
import hashlib
import io
import os
import tempfile
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, Path, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from institute_common.config import settings
from institute_common.core import audit
from institute_common.core.security import Principal, api_error, get_principal
from institute_common.database import get_db, utcnow
from institute_common.models.paper_read import PaperReadJob, PaperReadQuestion
from institute_common.objectstore import ObjectMissing, ObjectStoreError, get_object_store
from institute_common.util import paginate

from institute_common.models.papers import Question, QuestionImageAsset, QuestionVersion, QuestionVersionAsset

from inst_paper.routes.bulk_imports import _stored_ip, _target
from inst_paper.routes.papers import AnswerPolicy, PaperBuildIn, _branch, _check_subject, _scope_global, build_paper
from inst_paper.services import bulk_import, paper_read
from inst_paper.services import paper_read_questions as drafts
from inst_paper.services import bank_access, bulk_reader
from inst_paper.services.image_assets import image_bytes, store_images
from inst_paper.services.question_images import MAX_IMAGE_BYTES, ImageProblem, check_image

router = APIRouter(prefix="/api/v1", tags=["Question paper upload"])

# The file type is decided by the first bytes, never by the name: a real PDF starts with "%PDF-", a real Word file is a zip package.
FORMATS = {".pdf": ("PDF", b"%PDF-"), ".docx": ("DOCX", b"PK\x03\x04")}
# the answer key and the solutions file may also be a spreadsheet (a CSV file has no signature: it must simply be readable text)
ANSWER_FORMATS = {**FORMATS, ".xlsx": ("XLSX", b"PK\x03\x04"), ".csv": ("CSV", b"")}
MAX_CSV_BYTES = 5 * 1024 * 1024


class JobOut(BaseModel):
    job_id: UUID
    scope: str
    provider_id: UUID | None
    branch_id: UUID | None
    subject_id: UUID
    status: str
    file_format: str
    file_name: str
    page_count: int
    pages_done: int
    question_count: int
    flagged_count: int
    paper_flags: list | None
    paper_id: UUID | None
    confirmed_count: int = 0              # filled in by GET /paper-reads/{id} only
    last_error: str | None
    created_by: UUID
    created_at: datetime
    finished_at: datetime | None


def _out(job: PaperReadJob) -> JobOut:
    return JobOut(**{name: getattr(job, name, 0) for name in JobOut.model_fields})


def _may_manage(p: Principal, job: PaperReadJob) -> bool:
    return bulk_import.manage_problem(p, job) is None


def _job(db: Session, p: Principal, job_id: UUID) -> PaperReadJob:
    """The job, or 404 - also when the caller may not see it, so other people's uploads do not reveal themselves."""
    job = db.get(PaperReadJob, job_id)
    if job is None or not _may_manage(p, job):
        raise api_error(404, "NOT_FOUND", "Paper upload not found.")
    return job


def _save_upload(file: UploadFile, workdir: str, magic: bytes, save_as: str = "upload") -> tuple[str, int]:
    """Copy the upload to a temporary file in 1 MiB pieces, stopping at the size limit. Returns (path, size)."""
    path = os.path.join(workdir, save_as)
    size = 0
    with open(path, "wb") as out:
        while piece := file.file.read(1024 * 1024):
            size += len(piece)
            if size > settings.paper_read_max_bytes:
                raise api_error(413, "FILE_TOO_LARGE", f"The paper is larger than {settings.paper_read_max_bytes // 1024 ** 3} GB.")
            out.write(piece)
    with open(path, "rb") as saved:
        if not saved.read(len(magic)) == magic:
            raise api_error(422, "INVALID_FILE", "The file is not a real PDF or Word (.docx) file.")
    return path, size


def _check_pdf_pages(path: str) -> None:
    """Refuse a PDF with too many pages now, so staff do not wait for the worker to say so."""
    from pypdf import PdfReader
    try:
        pages = len(PdfReader(path).pages)
    except Exception:                                         # noqa: BLE001  (any parse failure means the file is not a usable PDF)
        raise api_error(422, "INVALID_FILE", "The PDF could not be opened. Is it damaged or password protected?")
    if pages > settings.paper_read_max_pages:
        raise api_error(422, "TOO_MANY_PAGES", f"The paper has {pages} pages; the limit is {settings.paper_read_max_pages}.")


def _extra_files(layout: str, answer_key: UploadFile | None, solutions: UploadFile | None) -> dict[str, UploadFile]:
    """The files that come with the paper, checked against the chosen layout."""
    given = {role: f for role, f in (("key", answer_key), ("solutions", solutions)) if f is not None and f.filename}
    if layout in ("PAPER", "ONE") and given:
        raise api_error(422, "WRONG_FILES", "This layout takes the question paper only.")
    if layout == "TWO" and set(given) != {"solutions"}:
        raise api_error(422, "WRONG_FILES", "Upload the question paper and the answers-and-solutions file.")
    if layout == "THREE" and not given:
        raise api_error(422, "WRONG_FILES", "Upload the answer key, the solutions file, or both.")
    return given


def _check_extra(file: UploadFile, workdir: str, role: str) -> tuple[str, str, str]:
    """One answer key / solutions file: the same kind of checks as the paper. Returns (saved path, format, file name)."""
    name = os.path.basename(file.filename or "")[:255]
    file_format, magic = ANSWER_FORMATS.get(os.path.splitext(name.lower())[1], (None, None))
    if file_format is None:
        raise api_error(422, "UNSUPPORTED_FORMAT", "Answers and solutions can be a PDF, Word (.docx), Excel (.xlsx) or CSV file.")
    path, size = _save_upload(file, workdir, magic, save_as=role)
    if file_format == "PDF":
        _check_pdf_pages(path)
    elif file_format == "XLSX":
        try:
            bulk_reader.OfficeFile(path, "XLSX").close()          # no macros, embedded objects, zip bombs
        except bulk_reader.FileRejected as exc:
            raise api_error(422, "INVALID_FILE", str(exc))
    elif file_format == "CSV":
        try:
            if size > MAX_CSV_BYTES:
                raise api_error(413, "FILE_TOO_LARGE", "The CSV file is larger than 5 MB.")
            with open(path, encoding="utf-8-sig") as saved:
                if "\x00" in saved.read():
                    raise ValueError
        except ValueError:                                        # also UnicodeDecodeError
            raise api_error(422, "INVALID_FILE", "The CSV file is not readable text. Save it as “CSV UTF-8”.")
    return path, file_format, name


@router.post("/paper-reads", response_model=JobOut, status_code=202)
def upload(file: UploadFile = File(...), subject_id: UUID = Form(...), target: Literal["GLOBAL", "PROVIDER", "BRANCH"] = Form(...),
           provider_id: UUID | None = Form(default=None), branch_id: UUID | None = Form(default=None),
           layout: Literal["PAPER", "ONE", "TWO", "THREE"] = Form(default="PAPER"),
           answer_key: UploadFile | None = File(default=None), solutions: UploadFile | None = File(default=None),
           p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Store the paper and queue it for reading. Nothing is read in this request."""
    scope, provider_id, branch_id = _target(db, p, target, provider_id, branch_id, subject_id)
    name = os.path.basename(file.filename or "")[:255] or "paper"
    file_format, magic = FORMATS.get(os.path.splitext(name.lower())[1], (None, None))
    if file_format is None:
        raise api_error(422, "UNSUPPORTED_FORMAT", "Upload the paper as a PDF or a Word (.docx) file.")
    extra = _extra_files(layout, answer_key, solutions)
    if paper_read.active_jobs(db, provider_id) >= settings.paper_read_max_active_jobs:
        raise api_error(429, "TOO_MANY_PAPERS", "Wait until a paper being read has finished before uploading another.")
    if paper_read.jobs_waiting_for_review(db, provider_id) >= settings.paper_read_max_review_jobs:
        raise api_error(429, "TOO_MANY_DRAFTS", "Too many papers are waiting for review. Create a paper from some, or discard them, before uploading more.")
    with tempfile.TemporaryDirectory(prefix="paper-upload-") as workdir:
        path, size = _save_upload(file, workdir, magic)
        if file_format == "PDF":
            _check_pdf_pages(path)
        checked = {role: _check_extra(f, workdir, role) for role, f in extra.items()}       # all files are checked before any is kept
        job_id = uuid4()
        key = paper_read.source_key(job_id, file_format)
        answer_files = None if layout == "PAPER" else {"layout": layout}
        store = get_object_store()
        try:
            store.put_file(key, path, paper_read.MIME_OF[file_format])
            for role, (extra_path, extra_format, extra_name) in checked.items():
                extra_key = paper_read.answer_key_of(job_id, role, extra_format)
                store.put_file(extra_key, extra_path, paper_read.MIME_OF[extra_format])
                answer_files[role] = {"key": extra_key, "format": extra_format, "name": extra_name}
        except ObjectStoreError:
            raise api_error(503, "STORE_UNAVAILABLE", "The paper could not be stored right now. Try again shortly.")
        job = PaperReadJob(job_id=job_id, scope=scope, provider_id=provider_id, branch_id=branch_id, subject_id=subject_id,
                           file_format=file_format, file_name=name, source_key=key, source_size=size,
                           source_sha256=bulk_import.sha256_of_file(path), answer_files=answer_files, created_by=p.staff_id,
                           created_ip=_stored_ip(p))
    db.add(job)
    db.commit()
    audit.record(db, "paper_read.upload", "SUCCESS", actor=p.staff_id, target_type="paper_read", target_id=job.job_id,
                 provider_id=job.provider_id, branch_id=job.branch_id, ip=p.ip, details={"file_name": name, "size": size, "format": file_format, "layout": layout})
    return _out(job)


@router.get("/paper-reads")
def history(provider_id: UUID | None = None, target: Literal["GLOBAL"] | None = None,
            page: int = Query(default=1, ge=1), page_size: int = Query(default=25, ge=1, le=100),
            p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Uploads of one provider (?provider_id=) or of the platform (?target=GLOBAL), newest first. Each person sees only the uploads
    the manage rule lets them see."""
    if target == "GLOBAL":
        stmt = select(PaperReadJob).where(PaperReadJob.scope == "GLOBAL")
    elif provider_id:
        stmt = select(PaperReadJob).where(PaperReadJob.provider_id == provider_id)
    else:
        raise api_error(422, "PROVIDER_REQUIRED", "Choose the provider or the platform.")
    result = paginate(db, stmt.order_by(PaperReadJob.created_at.desc()), page, page_size)
    result["items"] = [_out(job) for job in result["items"] if _may_manage(p, job)]
    return result


@router.get("/paper-reads/{job_id}", response_model=JobOut)
def get_job(job_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    out = _out(_job(db, p, job_id))
    out.confirmed_count = db.scalar(select(func.count()).select_from(PaperReadQuestion).where(
        PaperReadQuestion.job_id == job_id, PaperReadQuestion.confirmed.is_(True)))
    return out


@router.get("/paper-reads/{job_id}/questions")
def questions(job_id: UUID, page: int = Query(default=1, ge=1), page_size: int = Query(default=50, ge=1, le=500),   # 500 = the most questions a paper may have
              p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """The questions read from the paper, in paper order."""
    job = _job(db, p, job_id)
    stmt = select(PaperReadQuestion).where(PaperReadQuestion.job_id == job.job_id).order_by(PaperReadQuestion.number)
    result = paginate(db, stmt, page, page_size)
    result["items"] = [_question_out(q) for q in result["items"]]
    return result


@router.get("/paper-reads/{job_id}/pictures/{picture_id}")
def picture(job_id: UUID, picture_id: str = Path(pattern="^[0-9a-f]{64}$"), p: Principal = Depends(get_principal),
            db: Session = Depends(get_db)):
    """One picture of the draft. Only pictures the job's own questions use are served, and only to people who may see the job."""
    job = _job(db, p, job_id)
    if picture_id not in paper_read.picture_ids(db, job.job_id):
        raise api_error(404, "NOT_FOUND", "Picture not found.")
    try:
        png = get_object_store().get(paper_read.picture_key(job.job_id, picture_id))
    except ObjectMissing:
        raise api_error(404, "NOT_FOUND", "Picture not found.")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


@router.get("/paper-reads/{job_id}/pages/{number}")
def page_image(job_id: UUID, number: int = Path(ge=1, le=1000), p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    job = _job(db, p, job_id)
    if number > job.page_count:
        raise api_error(404, "NOT_FOUND", "Page not found.")
    try:
        jpeg = get_object_store().get(paper_read.page_key(job.job_id, number))
    except ObjectMissing:
        raise api_error(404, "NOT_FOUND", "Page not found.")
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


@router.post("/paper-reads/{job_id}/cancel", response_model=JobOut)
def cancel(job_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    job = _job(db, p, job_id)
    if job.status not in paper_read.UNFINISHED:
        raise api_error(409, "NOT_CANCELLABLE", "This paper is already finished or cancelled.")
    # Clearing `worker` makes a worker that is reading right now lose its lease and stop (services/paper_read.renew_lease).
    db.execute(update(PaperReadJob).where(PaperReadJob.job_id == job.job_id).values(worker=None))
    paper_read.finish(db, job, get_object_store(), "CANCELLED")
    audit.record(db, "paper_read.cancel", "SUCCESS", actor=p.staff_id, target_type="paper_read", target_id=job.job_id,
                 provider_id=job.provider_id, branch_id=job.branch_id, ip=p.ip)
    return _out(job)


# ------------------------------------------------------------------ review: staff correct and confirm the draft

class StemPart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["text", "image"]
    value: str = Field(max_length=5000)


class OptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(max_length=2)
    text: str = Field(default="", max_length=5000)
    image: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


class PictureVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stem: list[StemPart] = Field(max_length=40)
    options: list[OptionIn] = Field(max_length=8)


class QuestionEdit(BaseModel):
    """What staff may change. Everything else the reader found (pages, section, ...) stays as it was."""
    model_config = ConfigDict(extra="forbid")
    type: Literal["MCQ", "MSQ", "NAT"] | None
    stem: list[StemPart] = Field(max_length=40)
    options: list[OptionIn] = Field(max_length=8)
    answer: str | list[str] | dict | None = None
    nat: dict | None = None
    solution: str | None = Field(default=None, max_length=5000)
    solution_image: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")     # None keeps the solution picture
    use_solution_picture: bool | None = None   # students see the solution picture (True) or the solution text; None keeps it
    use_picture: bool | None = None            # build the question from its picture version; None keeps what it was
    picture_version: PictureVersion | None = None      # the question as pictures (a picture of the question, a picture or text per option); None keeps it


class ConfirmIn(BaseModel):
    acknowledge_flags: bool = False


class AddIn(BaseModel):
    after: int = Field(default=0, ge=0)       # the new question goes after this number (0: first)


class MoveIn(BaseModel):
    to: int = Field(ge=1)


class CreatePaperIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=3, max_length=255)
    branch_id: UUID | None = None             # a provider paper belongs to one branch
    exam_type: str | None = Field(default=None, max_length=80)
    target_class: str | None = Field(default=None, max_length=80)
    acknowledge_paper_flags: bool = False     # the doubts about the whole paper (numbers missing ...) were looked at


def _question_out(q: PaperReadQuestion) -> dict:
    return {"number": q.number, "data": q.data, "flags": q.flags, "confirmed": q.confirmed, "problem": drafts.problem_of(q.data)}


def _review_job(db: Session, p: Principal, job_id: UUID) -> PaperReadJob:
    """The job for a change to its draft: visible to the caller, in REVIEW, and locked so two people's changes never interleave."""
    _job(db, p, job_id)
    job = db.scalar(select(PaperReadJob).where(PaperReadJob.job_id == job_id).with_for_update())
    if job.status != "REVIEW":
        raise api_error(409, "NOT_IN_REVIEW", "This paper is not open for review.")
    return job


def _row(db: Session, job: PaperReadJob, number: int) -> PaperReadQuestion:
    row = db.get(PaperReadQuestion, (job.job_id, number))
    if row is None:
        raise api_error(404, "NOT_FOUND", "Question not found.")
    return row


def _record(db: Session, p: Principal, job: PaperReadJob, action: str, **details) -> None:
    audit.record(db, f"paper_read.{action}", "SUCCESS", actor=p.staff_id, target_type="paper_read", target_id=job.job_id,
                 provider_id=job.provider_id, branch_id=job.branch_id, ip=p.ip, details=details)


@router.put("/paper-reads/{job_id}/questions/{number}")
def edit_question(job_id: UUID, number: int, body: QuestionEdit, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    job = _review_job(db, p, job_id)
    row = _row(db, job, number)
    changes = body.model_dump()
    for key in ("use_picture", "picture_version", "solution_image", "use_solution_picture"):   # not sent: keep what the question has
        if changes[key] is None:
            del changes[key]
    if changes.get("use_picture") and not (changes.get("picture_version") or row.data.get("picture_version")):
        raise api_error(422, "NO_PICTURE", "This question has no picture version.")
    new = {**row.data, **changes}
    if new.get("use_solution_picture") and not new.get("solution_image"):
        raise api_error(422, "NO_PICTURE", "This question has no solution picture.")
    added = drafts.pictures_used(new) - drafts.pictures_used(row.data)
    if new.get("solution_image") != row.data.get("solution_image"):
        added.add(new["solution_image"])
        new.pop("solution_read", None)                    # text read from the previous picture no longer belongs here
        new.pop("solution_reading", None)
    store = get_object_store()
    for picture_id in added:                              # only this paper's own pictures may be used
        if not store.exists(paper_read.picture_key(job.job_id, picture_id)):
            raise api_error(422, "UNKNOWN_PICTURE", "That picture does not belong to this paper.")
    row.data, row.confirmed = new, False
    db.commit()
    _record(db, p, job, "edit", number=number)
    return _question_out(row)


@router.post("/paper-reads/{job_id}/questions/{number}/confirm")
def confirm_question(job_id: UUID, number: int, body: ConfirmIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    job = _review_job(db, p, job_id)
    row = _row(db, job, number)
    problem = drafts.problem_of(row.data)
    if problem:
        raise api_error(422, "QUESTION_HAS_PROBLEM", problem)
    if row.flags and not body.acknowledge_flags:
        raise api_error(409, "FLAGS_OPEN", "This question has doubts. Check them, then confirm with acknowledge_flags.")
    row.confirmed = True
    db.commit()
    _record(db, p, job, "confirm", number=number, flags_acknowledged=len(row.flags))
    return _question_out(row)


@router.post("/paper-reads/{job_id}/pictures", status_code=201)
def upload_picture(job_id: UUID, file: UploadFile = File(...), p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Staff add or replace a picture of the draft, for example a diagram the reader missed or cut badly: an image file in, a picture id out.
    The id is used by naming it in a question (PUT .../questions/{n}); nothing uses the picture until then.
    The image is checked completely (type, size, pixels, decode) and kept as a NEW PNG that we encode ourselves, so what is stored is never
    the uploaded bytes. Pictures nobody used are removed with the rest of the upload when the paper is created or discarded."""
    job = _review_job(db, p, job_id)
    try:
        image = check_image(file.file.read(MAX_IMAGE_BYTES + 1), "the picture")      # reads one byte more than the limit, to notice a bigger file
    except ImageProblem as exc:
        raise api_error(422, "BAD_IMAGE", str(exc))
    png = _as_png(image.data)
    picture_id = hashlib.sha256(png).hexdigest()
    get_object_store().put(paper_read.picture_key(job.job_id, picture_id), png, "image/png")
    _record(db, p, job, "upload_picture", picture=picture_id)
    return {"picture_id": picture_id}


MIN_CROP = 0.01                    # a cut-out must be at least 1% of the page wide and high


class CropIn(BaseModel):
    """A rectangle on a page of the paper, as fractions of the page (0 = left/top edge, 1 = right/bottom edge)."""
    model_config = ConfigDict(extra="forbid")
    page: int = Field(ge=1, le=1000)
    left: float = Field(ge=0, le=1)
    top: float = Field(ge=0, le=1)
    right: float = Field(ge=0, le=1)
    bottom: float = Field(ge=0, le=1)


@router.post("/paper-reads/{job_id}/crops", status_code=201)
def crop_picture(job_id: UUID, body: CropIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Staff cut a picture out of a page of the paper (the crop tool of the review page): a rectangle in, a picture id out.
    Like an uploaded picture, it is used only once a question names it (PUT .../questions/{n}). The page is the one stored for this paper."""
    job = _review_job(db, p, job_id)
    if body.page > job.page_count:
        raise api_error(404, "NOT_FOUND", "Page not found.")
    if body.right - body.left < MIN_CROP or body.bottom - body.top < MIN_CROP:
        raise api_error(422, "BAD_CROP", "Draw a larger rectangle on the page.")
    try:
        page_jpeg = get_object_store().get(paper_read.page_key(job.job_id, body.page))
    except ObjectMissing:
        raise api_error(404, "NOT_FOUND", "Page not found.")
    from PIL import Image
    with Image.open(io.BytesIO(page_jpeg)) as page:
        width, height = page.size
        piece = page.convert("RGB").crop((round(body.left * width), round(body.top * height), round(body.right * width), round(body.bottom * height)))
        out = io.BytesIO()
        piece.save(out, format="PNG")
    try:
        image = check_image(out.getvalue(), "the cut-out")
    except ImageProblem as exc:
        raise api_error(422, "BAD_IMAGE", str(exc))
    png = _as_png(image.data)
    picture_id = hashlib.sha256(png).hexdigest()
    get_object_store().put(paper_read.picture_key(job.job_id, picture_id), png, "image/png")
    _record(db, p, job, "crop_picture", picture=picture_id, page=body.page)
    return {"picture_id": picture_id}


def _as_png(data: bytes) -> bytes:
    """The first frame of an already checked image (PNG, JPEG, GIF or WebP), encoded again as a PNG."""
    from PIL import Image
    with Image.open(io.BytesIO(data)) as img:
        img.seek(0)                                       # an animated GIF or WebP: only its first frame
        out = io.BytesIO()
        img.convert("RGBA").save(out, format="PNG")
        return out.getvalue()


@router.post("/paper-reads/{job_id}/questions", status_code=201)
def add_question(job_id: UUID, body: AddIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    job = _review_job(db, p, job_id)
    items = drafts.as_items(drafts.read_all(db, job.job_id))
    if len(items) >= drafts.MAX_QUESTIONS:
        raise api_error(422, "TOO_MANY_QUESTIONS", f"A paper may have at most {drafts.MAX_QUESTIONS} questions.")
    at = min(body.after, len(items))
    items.insert(at, {"data": dict(drafts.BLANK), "flags": [], "confirmed": False})
    drafts.rewrite(db, job.job_id, items)
    job.question_count = len(items)
    db.commit()
    _record(db, p, job, "add_question", number=at + 1)
    return {"number": at + 1}


class AddExistingIn(BaseModel):
    """Finished questions to copy into the draft: versions from the Question Bank or from a stored paper (their ids come from those lists)."""
    question_version_ids: list[UUID] = Field(min_length=1, max_length=100)


@router.post("/paper-reads/{job_id}/add-existing", status_code=201)
def add_existing(job_id: UUID, body: AddExistingIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Copies finished questions (Question Bank, platform bank or another paper) to the END of the draft, already confirmed. The copy is
    independent of the original; the original's marks and tags are not copied. A question the caller may not read, whose answer is withheld
    from them, or that cannot be copied (a missing picture) is skipped and named in `skipped`, never silently."""
    job = _review_job(db, p, job_id)
    items = drafts.as_items(drafts.read_all(db, job.job_id))
    store = get_object_store()

    def picture(asset_id) -> str:
        """One of the question's pictures stored for this draft (same checks and encoding as an uploaded picture)."""
        asset = db.get(QuestionImageAsset, UUID(str(asset_id)))       # an MSQ option keeps its picture reference as text
        try:
            if asset is None:
                raise LookupError("no such picture")
            image = check_image(image_bytes(asset), "the picture")
        except (LookupError, ObjectStoreError, ImageProblem):
            raise drafts.CannotCopy("A picture of this question could not be read.")
        png = _as_png(image.data)
        picture_id = hashlib.sha256(png).hexdigest()
        store.put(paper_read.picture_key(job.job_id, picture_id), png, "image/png")
        return picture_id

    skipped, added = [], 0
    for version_id in dict.fromkeys(body.question_version_ids):
        v = db.get(QuestionVersion, version_id)
        q = db.get(Question, v.question_id) if v else None
        if q is None or not bank_access.can_read_question(p, q):
            skipped.append({"question_version_id": str(version_id), "reason": "This question is not available to you."})
            continue
        if q.question_id in AnswerPolicy(db, p, [q]).hidden:
            skipped.append({"question_version_id": str(version_id), "reason": "Its answer is withheld from you."})
            continue
        if len(items) >= drafts.MAX_QUESTIONS:
            skipped.append({"question_version_id": str(version_id), "reason": f"A paper may have at most {drafts.MAX_QUESTIONS} questions."})
            continue
        try:
            data = drafts.draft_from_version(v, picture)
            problem = drafts.problem_of(data)
            if problem:
                raise drafts.CannotCopy(problem)
        except drafts.CannotCopy as e:
            skipped.append({"question_version_id": str(version_id), "reason": str(e)})
            continue
        items.append({"data": data, "flags": [], "confirmed": True})
        added += 1
    if added:
        drafts.rewrite(db, job.job_id, items)
        job.question_count = len(items)
        db.commit()
        _record(db, p, job, "add_existing", added=added, skipped=len(skipped))
    return {"added": added, "first_number": len(items) - added + 1 if added else None, "skipped": skipped}


@router.post("/paper-reads/{job_id}/questions/{number}/read-solution", status_code=202)
def read_solution(job_id: UUID, number: int, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Queue one solution picture for the reader. The text arrives later as `solution_reading`; it never replaces what staff typed."""
    job = _review_job(db, p, job_id)
    row = _row(db, job, number)
    if not row.data.get("solution_image"):
        raise api_error(422, "NO_PICTURE", "This question has no solution picture.")
    row.data = {**row.data, "solution_read": "waiting"}
    db.flush()                                            # the question first, then the job: the same order the reader locks them in
    # written even when the job already says True, because the reader may be clearing the flag right now
    db.execute(update(PaperReadJob).where(PaperReadJob.job_id == job.job_id).values(solutions_waiting=True))
    db.commit()
    _record(db, p, job, "read_solution", number=number)
    return {"number": number, "solution_read": "waiting"}


@router.delete("/paper-reads/{job_id}/questions/{number}", status_code=204)
def delete_question(job_id: UUID, number: int, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    job = _review_job(db, p, job_id)
    items = drafts.as_items(drafts.read_all(db, job.job_id))
    if not 1 <= number <= len(items):
        raise api_error(404, "NOT_FOUND", "Question not found.")
    del items[number - 1]
    drafts.rewrite(db, job.job_id, items)
    job.question_count = len(items)
    db.commit()
    _record(db, p, job, "delete_question", number=number)
    return Response(status_code=204)


@router.post("/paper-reads/{job_id}/questions/{number}/move")
def move_question(job_id: UUID, number: int, body: MoveIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    job = _review_job(db, p, job_id)
    items = drafts.as_items(drafts.read_all(db, job.job_id))
    if not (1 <= number <= len(items) and 1 <= body.to <= len(items)):
        raise api_error(404, "NOT_FOUND", "Question not found.")
    items.insert(body.to - 1, items.pop(number - 1))
    drafts.rewrite(db, job.job_id, items)
    db.commit()
    _record(db, p, job, "move_question", number=number, to=body.to)
    return {"number": body.to}


@router.post("/paper-reads/{job_id}/confirm-all")
def confirm_all(job_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Confirms the questions nobody doubts. A flagged question or one with a problem is never confirmed in bulk."""
    job = _review_job(db, p, job_id)
    done = left = 0
    for row in drafts.read_all(db, job.job_id):
        if row.confirmed:
            continue
        if row.flags or drafts.problem_of(row.data):
            left += 1
        else:
            row.confirmed, done = True, done + 1
    db.commit()
    _record(db, p, job, "confirm_all", confirmed=done, left=left)
    return {"confirmed": done, "left": left}


@router.post("/paper-reads/{job_id}/create-paper", status_code=201)
def create_paper(job_id: UUID, body: CreatePaperIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Makes the paper from the confirmed draft. Its questions belong to the paper (paper_only): they are not in the Question Bank.
    All or nothing: if anything is refused (permission, duplicate paper, a bad question), no question or paper is left behind."""
    job = _review_job(db, p, job_id)
    rows = drafts.read_all(db, job.job_id)
    if not rows:
        raise api_error(422, "NO_QUESTIONS", "The paper has no questions.")
    open_ = [r.number for r in rows if not r.confirmed]
    if open_:
        raise api_error(409, "QUESTIONS_NOT_CONFIRMED", f"Confirm every question first. Not confirmed: {', '.join(map(str, open_[:20]))}.")
    if job.paper_flags and not body.acknowledge_paper_flags:
        raise api_error(409, "PAPER_FLAGS_OPEN", "The paper as a whole has doubts: " + "; ".join(job.paper_flags[:5]))
    if job.scope == "PROVIDER":
        if body.branch_id is None or (job.branch_id and body.branch_id != job.branch_id):
            raise api_error(422, "BRANCH_REQUIRED", "Choose the branch the paper belongs to (the one the paper was uploaded for).")
    # Check who may do this BEFORE anything is written: a refusal is audited, and the audit would save half-made questions.
    if job.scope == "GLOBAL":
        _scope_global(p, "paper.create", db)
    else:
        branch = _branch(db, body.branch_id)
        if branch.provider_id != job.provider_id:
            raise api_error(404, "NOT_FOUND", "Branch not found.")
        p.require(db, "paper.create", provider_id=branch.provider_id, branch_id=branch.branch_id, subject_id=job.subject_id)
        _check_subject(db, branch.provider_id, job.subject_id)
    converted = []
    for r in rows:
        try:
            converted.append(drafts.convert(r.data))
        except drafts.Problem as e:
            raise api_error(422, "QUESTION_HAS_PROBLEM", f"Question {r.number}: {e}")
    store = get_object_store()
    try:
        assets = _store_pictures(db, job, rows, store, p)
        ids = [_create_question(db, job, c, assets, p, body.branch_id) for c in converted]
        built = build_paper(PaperBuildIn(scope=job.scope, branch_id=body.branch_id if job.scope == "PROVIDER" else None,
                                         subject_id=job.subject_id, title=body.title, exam_type=body.exam_type,
                                         target_class=body.target_class, question_ids=ids), p, db)
    except Exception:
        db.rollback()                                   # no question, picture row or paper stays behind
        raise
    job.paper_id, job.paper_version_id = UUID(built["paper_id"]), UUID(built["paper_version_id"])
    paper_read.finish(db, job, store, "DONE")
    _record(db, p, job, "create_paper", paper_id=built["paper_id"], questions=len(ids))
    return built


def _store_pictures(db: Session, job: PaperReadJob, rows: list[PaperReadQuestion], store, p: Principal) -> dict[str, UUID]:
    """{picture id: asset id} for every picture the questions use, stored in the provider's (or the platform's) picture store."""
    wanted = set().union(*(drafts.pictures_used(r.data) for r in rows))
    images = []
    for picture_id in sorted(wanted):
        try:
            image = check_image(store.get(paper_read.picture_key(job.job_id, picture_id)), "picture.png")
        except (ObjectMissing, ImageProblem):
            raise api_error(422, "UNKNOWN_PICTURE", "A picture of this paper is missing. Replace or remove it.")
        if image.sha256 != picture_id:
            raise api_error(422, "UNKNOWN_PICTURE", "A picture of this paper is damaged. Replace or remove it.")
        images.append(image)
    return store_images(db, job.provider_id, images, p.staff_id, p.ip if p.ip != "unknown" else None, object_store=store)


def _create_question(db: Session, job: PaperReadJob, c: dict, assets: dict[str, UUID], p: Principal, branch_id: UUID | None) -> UUID:
    """One paper-owned question (version 1) from a converted draft question; returns its id. Does not commit."""
    from institute_common.core import question_types as qtypes
    question = Question(scope=job.scope, provider_id=job.provider_id, branch_id=branch_id if job.scope == "PROVIDER" else None,
                        subject_id=job.subject_id, owner_staff_id=p.staff_id, paper_only=True, question_type=c["question_type"])
    db.add(question)
    db.flush()
    stem_picture = assets[c["stem_picture"]] if c["stem_picture"] else None
    solution_picture = assets[c["solution_picture"]] if c["solution_picture"] else None
    if c["question_type"] == qtypes.MCQ:
        by_letter = {o["id"]: o for o in c["options"]}
        picture = lambda letter: assets[by_letter[letter]["image"]] if by_letter[letter]["image"] else None      # noqa: E731
        version = QuestionVersion(question_id=question.question_id, version_no=1, stem=c["stem"], correct_option=c["answer"],
                                  explanation=c["explanation"], explanation_image_id=solution_picture, created_by=p.staff_id,
                                  stem_image_id=stem_picture, **{f"option_{x.lower()}": by_letter[x]["text"] for x in "ABCD"},
                                  **{f"option_{x.lower()}_image_id": picture(x) for x in "ABCD"})
        links = {}
    else:
        content = c["content"]
        for option in (content or {}).get("options", []):
            if option["image"]:
                option["image"] = str(assets[option["image"]])
        version = QuestionVersion(question_id=question.question_id, version_no=1, stem=c["stem"], option_a="", option_b="", option_c="",
                                  option_d="", correct_option=None, explanation=c["explanation"], explanation_image_id=solution_picture,
                                  created_by=p.staff_id,
                                  stem_image_id=stem_picture, question_type=c["question_type"], content=content, answer_key=c["answer"],
                                  schema_version=qtypes.SCHEMA_VERSION)
        links = {f"option_{o['id'].lower()}": UUID(o["image"]) for o in (content or {}).get("options", []) if o["image"]}
    db.add(version)
    db.flush()
    db.add_all([QuestionVersionAsset(question_version_id=version.question_version_id, role=role, asset_id=asset) for role, asset in links.items()])
    return question.question_id
