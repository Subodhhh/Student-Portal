"""Question paper upload (Phase 2): upload a PDF/Word paper -> the worker reads it into a draft -> staff see the questions.

The real reader (OCR) is swapped for a small fake one: these tests are about the job (upload checks, queue, lease, crashes, cancel,
permissions), not about reading accuracy. The worker's functions are called directly, as the real worker container does."""
import io
from datetime import timedelta
from uuid import UUID

import pytest
from pypdf import PdfWriter

from institute_common.config import settings
from institute_common.database import utcnow
from institute_common.models.paper_read import PaperReadJob, PaperReadQuestion
from inst_paper.services import paper_read
from inst_paper.services.paper_read import ReadResult
from tests.test_bulk_import import bi, store  # noqa: F401  (fixtures: staff of two providers, a Physics subject, an object store)

API = "/api/v1"
PICTURE_ID = "a" * 64


def pdf(pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class FakeReader:
    """Reads any paper as two questions (the second one flagged), reporting each page as it goes."""

    def __init__(self, pages: int = 2, on_each_page=None):
        self.pages, self.on_each_page = pages, on_each_page

    def page_count(self, path, file_format):
        return self.pages

    def read(self, path, file_format, on_page):
        for n in range(1, self.pages + 1):
            if self.on_each_page:
                self.on_each_page(n)
            on_page(n)
        return ReadResult(
            images={PICTURE_ID: b"\x89PNG fake picture"},
            questions=[{"data": {"type": "MCQ", "stem": [{"type": "text", "value": "What is 2+2?"}, {"type": "image", "value": PICTURE_ID}],
                                 "options": []}, "flags": []},
                       {"data": {"type": "NAT", "stem": [], "options": []}, "flags": ["Question type not stated; guessed NAT"]}],
            paper_flags=["Question numbers missing: 3"])


def upload(client, world, bi, data: bytes, name="paper.pdf", who="pa", subject=None):
    return client.post(f"{API}/paper-reads", headers=bi["h"](who),
                       data={"target": "PROVIDER", "provider_id": str(world["p1"]), "subject_id": str(subject or bi["phy"])},
                       files={"file": (name, io.BytesIO(data), "application/octet-stream")})


def work(db_factory, store, reader, rounds: int = 5) -> None:
    """Run the worker until no paper is waiting."""
    for _ in range(rounds):
        with db_factory() as db:
            job = paper_read.claim_next(db, "test-worker")
            if job is None:
                return
            paper_read.run_job(db, job, store, "test-worker", reader)


def job_of(client, bi, job_id, who="pa"):
    return client.get(f"{API}/paper-reads/{job_id}", headers=bi["h"](who))


def test_a_paper_is_uploaded_read_and_its_questions_listed(client, world, bi, db_factory, store):
    r = upload(client, world, bi, pdf(2))
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    assert r.json()["status"] == "UPLOADED" and r.json()["file_format"] == "PDF"
    work(db_factory, store, FakeReader(pages=2))
    job = job_of(client, bi, job_id).json()
    assert (job["status"], job["page_count"], job["pages_done"], job["question_count"], job["flagged_count"]) == ("REVIEW", 2, 2, 2, 1)
    assert job["paper_flags"] == ["Question numbers missing: 3"]
    items = client.get(f"{API}/paper-reads/{job_id}/questions", headers=bi["h"]()).json()["items"]
    assert [(q["number"], q["data"]["type"], q["flags"] != [], q["confirmed"]) for q in items] == [(1, "MCQ", False, False), (2, "NAT", True, False)]


@pytest.mark.parametrize("name,data,status,code", [
    ("paper.pdf", b"not a pdf at all", 422, "INVALID_FILE"),          # the name says PDF, the bytes do not
    ("paper.docx", b"%PDF-1.7 pretending", 422, "INVALID_FILE"),      # and the other way round
    ("paper.txt", b"hello", 422, "UNSUPPORTED_FORMAT"),
    ("paper.pdf", b"%PDF-1.4 but broken inside", 422, "INVALID_FILE"),
])
def test_only_real_pdf_and_word_files_are_accepted(client, world, bi, store, name, data, status, code):
    r = upload(client, world, bi, data, name=name)
    assert r.status_code == status and r.json()["detail"]["code"] == code


def test_a_pdf_with_too_many_pages_is_refused_at_once(client, world, bi, store, monkeypatch):
    monkeypatch.setattr(settings, "paper_read_max_pages", 3)
    assert upload(client, world, bi, pdf(3)).status_code == 202
    r = upload(client, world, bi, pdf(4))
    assert r.status_code == 422 and r.json()["detail"]["code"] == "TOO_MANY_PAGES"


def test_a_file_over_the_size_limit_is_refused(client, world, bi, store, monkeypatch):
    monkeypatch.setattr(settings, "paper_read_max_bytes", 100)
    r = upload(client, world, bi, pdf(1))
    assert r.status_code == 413 and r.json()["detail"]["code"] == "FILE_TOO_LARGE"


def test_a_provider_may_have_only_a_few_papers_waiting_for_the_reader(client, world, bi, store, monkeypatch):
    monkeypatch.setattr(settings, "paper_read_max_active_jobs", 1)
    assert upload(client, world, bi, pdf(1)).status_code == 202
    r = upload(client, world, bi, pdf(1))
    assert r.status_code == 429 and r.json()["detail"]["code"] == "TOO_MANY_PAPERS"


def test_papers_waiting_for_review_do_not_block_new_uploads_until_the_review_limit(client, world, bi, db_factory, store, monkeypatch):
    monkeypatch.setattr(settings, "paper_read_max_active_jobs", 1)
    monkeypatch.setattr(settings, "paper_read_max_review_jobs", 2)
    for _ in range(2):                                               # each paper is read and so waits for review, leaving the reader free
        assert upload(client, world, bi, pdf(1)).status_code == 202
        work(db_factory, store, FakeReader())
    r = upload(client, world, bi, pdf(1))                            # two are waiting for review: the limit
    assert r.status_code == 429 and r.json()["detail"]["code"] == "TOO_MANY_DRAFTS"


def test_the_real_page_count_is_kept_when_the_reader_only_learns_it_while_reading(client, world, bi, db_factory, store):
    """A Word paper is counted by an estimate first; its page pictures (from a PDF copy) then give the true number of pages."""
    class WordLikeReader(FakeReader):
        def read(self, path, file_format, on_page):
            result = super().read(path, file_format, on_page)
            result.pages = {1: b"\xff\xd8 page", 2: b"\xff\xd8 page", 3: b"\xff\xd8 page"}
            return result
    job_id = upload(client, world, bi, pdf(1)).json()["job_id"]
    work(db_factory, store, WordLikeReader(pages=1))
    assert job_of(client, bi, job_id).json()["page_count"] == 3
    assert client.get(f"{API}/paper-reads/{job_id}/pages/3", headers=bi["h"]("pa")).status_code == 200


def test_other_providers_and_other_teachers_cannot_see_the_paper(client, world, bi, store):
    job_id = upload(client, world, bi, pdf(1)).json()["job_id"]
    assert job_of(client, bi, job_id, who="pa2").status_code == 404                       # another institute
    assert client.get(f"{API}/paper-reads/{job_id}/questions", headers=bi["h"]("pa2")).status_code == 404
    assert client.post(f"{API}/paper-reads/{job_id}/cancel", headers=bi["h"]("pa2")).status_code == 404
    assert job_of(client, bi, job_id, who="teacher").status_code == 404                   # a teacher sees only their own uploads


def test_a_killed_worker_is_resumed_without_duplicate_questions(client, world, bi, db_factory, store):
    class WorkerDied(BaseException):
        """Stands for a killed process (not an Exception, so nothing inside the worker catches it)."""

    job_id = upload(client, world, bi, pdf(2)).json()["job_id"]

    def dies(n):
        if n == 2:
            raise WorkerDied()
    with pytest.raises(WorkerDied):
        work(db_factory, store, FakeReader(pages=2, on_each_page=dies))
    assert job_of(client, bi, job_id).json()["status"] == "READING"
    work(db_factory, store, FakeReader(pages=2))                                          # its lease is still running: nobody takes over
    assert job_of(client, bi, job_id).json()["status"] == "READING"
    with db_factory() as db:
        db.get(PaperReadJob, UUID(job_id)).locked_until = utcnow() - timedelta(seconds=1)  # the lease ran out
        db.commit()
    work(db_factory, store, FakeReader(pages=2))
    assert job_of(client, bi, job_id).json()["status"] == "REVIEW"
    with db_factory() as db:
        assert db.query(PaperReadQuestion).filter_by(job_id=UUID(job_id)).count() == 2


def test_a_paper_that_keeps_failing_stops_with_a_clear_message(client, world, bi, db_factory, store):
    class BrokenReader(FakeReader):
        def read(self, *args):
            raise RuntimeError("the model crashed")
    job_id = upload(client, world, bi, pdf(1)).json()["job_id"]
    for _ in range(settings.paper_read_max_attempts + 1):
        with db_factory() as db:
            db.query(PaperReadJob).update({"locked_until": utcnow() - timedelta(seconds=1)})   # let the next claim take it again
            db.commit()
        work(db_factory, store, BrokenReader(pages=1))
    job = job_of(client, bi, job_id).json()
    assert job["status"] == "FAILED" and "repeated failures" in job["last_error"]
    assert not store.exists(f"staging/paper-reads/{job_id}/source.pdf")                    # the uploaded file is deleted


def test_cancelling_a_paper_while_it_is_being_read_keeps_it_cancelled(client, world, bi, db_factory, store):
    job_id = upload(client, world, bi, pdf(2)).json()["job_id"]

    def cancel_during_page_one(n):
        if n == 1:
            assert client.post(f"{API}/paper-reads/{job_id}/cancel", headers=bi["h"]()).status_code == 200
    work(db_factory, store, FakeReader(pages=2, on_each_page=cancel_during_page_one))
    assert job_of(client, bi, job_id).json()["status"] == "CANCELLED"
    with db_factory() as db:
        assert db.query(PaperReadQuestion).filter_by(job_id=UUID(job_id)).count() == 0
    assert client.post(f"{API}/paper-reads/{job_id}/cancel", headers=bi["h"]()).status_code == 409   # already cancelled
    assert not store.exists(f"staging/paper-reads/{job_id}/source.pdf")


def test_a_paper_is_stopped_when_the_uploader_loses_the_right_to_it(client, world, bi, db_factory, store):
    from institute_common.models.staff import Staff
    job_id = upload(client, world, bi, pdf(1)).json()["job_id"]
    with db_factory() as db:
        db.get(Staff, bi["pa_id"]).status = "INACTIVE"
        db.commit()
    work(db_factory, store, FakeReader(pages=1))
    with db_factory() as db:
        job = db.get(PaperReadJob, UUID(job_id))
        assert job.status == "FAILED" and "no longer active" in job.last_error
        assert db.query(PaperReadQuestion).count() == 0


def test_a_paper_with_too_many_pages_found_by_the_reader_fails_with_a_message(client, world, bi, db_factory, store, monkeypatch):
    job_id = upload(client, world, bi, pdf(1)).json()["job_id"]                  # a Word file's pages are only known to the reader
    monkeypatch.setattr(settings, "paper_read_max_pages", 5)
    work(db_factory, store, FakeReader(pages=6))
    job = job_of(client, bi, job_id).json()
    assert job["status"] == "FAILED" and "limit is 5" in job["last_error"]


def test_the_history_lists_only_papers_the_caller_may_see(client, world, bi, store):
    mine = upload(client, world, bi, pdf(1)).json()["job_id"]
    items = client.get(f"{API}/paper-reads?provider_id={world['p1']}", headers=bi["h"]("pa")).json()["items"]
    assert [i["job_id"] for i in items] == [mine]
    assert client.get(f"{API}/paper-reads?provider_id={world['p1']}", headers=bi["h"]("teacher")).json()["items"] == []
    assert client.get(f"{API}/paper-reads", headers=bi["h"]("pa")).status_code == 422


def test_pictures_of_the_draft_are_served_to_its_owners_only_and_deleted_with_it(client, world, bi, db_factory, store):
    job_id = upload(client, world, bi, pdf(2)).json()["job_id"]
    work(db_factory, store, FakeReader(pages=2))
    url = f"{API}/paper-reads/{job_id}/pictures/{PICTURE_ID}"
    r = client.get(url, headers=bi["h"]())
    assert r.status_code == 200 and r.content == b"\x89PNG fake picture" and r.headers["content-type"] == "image/png"
    assert client.get(url, headers=bi["h"]("pa2")).status_code == 404                        # another institute
    assert client.get(f"{API}/paper-reads/{job_id}/pictures/{'b' * 64}", headers=bi["h"]()).status_code == 404   # not used by this draft
    assert client.get(f"{API}/paper-reads/{job_id}/pictures/not-a-checksum", headers=bi["h"]()).status_code == 422
    client.post(f"{API}/paper-reads/{job_id}/cancel", headers=bi["h"]())
    assert not store.exists(f"staging/paper-reads/{job_id}/pictures/{PICTURE_ID}.png")


def test_housekeeping_discards_old_unused_drafts_and_their_files(client, world, bi, db_factory, store, monkeypatch):
    job_id = upload(client, world, bi, pdf(2)).json()["job_id"]
    work(db_factory, store, FakeReader(pages=2))
    with db_factory() as db:
        assert paper_read.housekeeping(db, store) == {"expired": 0, "deletes_retried": 0}            # still fresh
        db.get(PaperReadJob, UUID(job_id)).updated_at = utcnow() - timedelta(days=settings.paper_read_keep_days + 1)
        db.commit()
        assert paper_read.housekeeping(db, store)["expired"] == 1
    job = job_of(client, bi, job_id).json()
    assert job["status"] == "CANCELLED" and "not used in time" in job["last_error"]
    assert not store.exists(f"staging/paper-reads/{job_id}/pictures/{PICTURE_ID}.png")


def test_a_postponed_file_deletion_is_retried(client, world, bi, db_factory, store, monkeypatch):
    from institute_common.objectstore import ObjectStoreError
    job_id = upload(client, world, bi, pdf(1)).json()["job_id"]
    real = store.delete
    monkeypatch.setattr(store, "delete", lambda key: (_ for _ in ()).throw(ObjectStoreError("down")))
    assert client.post(f"{API}/paper-reads/{job_id}/cancel", headers=bi["h"]()).status_code == 200
    with db_factory() as db:
        assert db.get(PaperReadJob, UUID(job_id)).source_key                          # still recorded: the store was down
    monkeypatch.setattr(store, "delete", real)
    with db_factory() as db:
        assert paper_read.housekeeping(db, store)["deletes_retried"] == 1
        assert db.get(PaperReadJob, UUID(job_id)).source_key is None
