"""Answers and solutions uploaded with a question paper: the three layouts, the files reaching the reader, the solution picture going
into the bank (and being withheld like any answer), and the "read as text" queue. The OCR reader is faked; see the reader's own tests."""
import hashlib
import io
from uuid import UUID

from PIL import Image
from sqlalchemy import select

from institute_common.core.roles import Role
from institute_common.models.paper_read import PaperReadJob
from institute_common.models.papers import PaperVersion, PaperVersionQuestion, QuestionImageAsset, QuestionVersion
from inst_exam.services import outbox
from inst_paper import paper_read_worker
from inst_paper.services import paper_read
from inst_paper.services.image_assets import referenced_by_question, store_images
from inst_paper.services.paper_read import ReadResult
from inst_paper.services.question_images import check_image
from tests.conftest import allow_history_edit
from tests.test_bulk_import import bi, store, xlsx, q  # noqa: F401  (fixtures and helpers)
from tests.test_paper_reads import API, job_of, pdf, work
from tests.test_marking_rules_api import rules_plan
from tests.test_paper_review import MCQ, edit, make, url
from tests.test_test_creation import generate
from tests.test_test_creation import gtest, tc  # noqa: F401  (a publishable platform test)


def _png(colour: str) -> tuple[str, bytes]:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), colour).save(out, format="PNG")
    return hashlib.sha256(out.getvalue()).hexdigest(), out.getvalue()


SOLUTION_ID, SOLUTION = _png("green")
SOLVED = {**MCQ, "solution": None, "solution_image": SOLUTION_ID, "use_solution_picture": True, "solution_pages": [2], "printed_number": 1}


class Reader:
    """One question whose solution came as a picture. Remembers what it was asked to read."""
    seen: dict = {}

    def page_count(self, path, file_format):
        return 1

    def read(self, path, file_format, on_page, answer_files=None, with_solutions=False):
        self.seen = {"with_solutions": with_solutions,
                     "files": {role: (fmt, open(p, "rb").read(5)) for role, (p, fmt) in (answer_files or {}).items()}}
        return ReadResult(images={SOLUTION_ID: SOLUTION}, pages={1: b"\xff\xd8 page", 2: b"\xff\xd8 solutions"},
                          questions=[{"data": SOLVED, "flags": []}])

    def read_picture(self, png):
        assert png == SOLUTION
        return "Force is measured in newtons."


def send(client, world, bi, layout, who="pa", **files):
    parts = {"file": ("paper.pdf", io.BytesIO(pdf(1)), "application/pdf")}
    parts.update({field: (name, io.BytesIO(data), "application/octet-stream") for field, (name, data) in files.items()})
    return client.post(f"{API}/paper-reads", headers=bi["h"](who), files=parts,
                       data={"target": "PROVIDER", "provider_id": str(world["p1"]), "subject_id": str(bi["phy"]), "layout": layout})


def read(client, world, bi, db_factory, store):
    job_id = send(client, world, bi, "TWO", solutions=("sol.pdf", pdf(1))).json()["job_id"]
    reader = Reader()
    work(db_factory, store, reader)
    return job_id, reader


def questions(client, bi, job_id):
    return client.get(url(job_id, "/questions"), headers=bi["h"]()).json()["items"]


def test_each_layout_takes_exactly_its_own_files(client, world, bi, store):
    key = ("key.csv", b"question,answer\n1,B\n")
    for layout, files in (("PAPER", {"answer_key": key}), ("ONE", {"solutions": key}), ("TWO", {}), ("TWO", {"answer_key": key}), ("THREE", {})):
        r = send(client, world, bi, layout, **files)
        assert r.status_code == 422 and "WRONG_FILES" in r.text, (layout, files, r.text)


def test_extra_files_are_checked_like_the_paper(client, world, bi, store):
    for name, data in (("key.txt", b"1. B"), ("key.pdf", b"not a pdf"), ("key.csv", b"\x00\x01\x02"), ("key.xlsx", b"PK\x03\x04 broken")):
        r = send(client, world, bi, "THREE", answer_key=(name, data))
        assert r.status_code == 422, (name, r.text)


def test_the_files_reach_the_reader_and_are_deleted_with_the_paper(client, world, bi, db_factory, store):
    job_id = send(client, world, bi, "THREE", answer_key=("key.xlsx", xlsx([q()])), solutions=("sol.pdf", pdf(1))).json()["job_id"]
    with db_factory() as db:
        keys = [f["key"] for f in paper_read.extra_files(db.get(PaperReadJob, UUID(job_id))).values()]
    assert len(keys) == 2 and all(store.exists(k) for k in keys)
    reader = Reader()
    work(db_factory, store, reader)
    assert reader.seen == {"with_solutions": False, "files": {"key": ("XLSX", b"PK\x03\x04\x14"), "solutions": ("PDF", b"%PDF-")}}
    assert job_of(client, bi, job_id).json()["page_count"] == 2          # the solutions page is kept after the paper's page
    client.post(url(job_id, "/cancel"), headers=bi["h"]())
    assert not any(store.exists(k) for k in keys)


def test_one_file_layout_tells_the_reader_the_paper_holds_the_solutions(client, world, bi, db_factory, store):
    send(client, world, bi, "ONE")
    reader = Reader()
    work(db_factory, store, reader)
    assert reader.seen == {"with_solutions": True, "files": {}}


def test_the_chosen_solution_picture_is_saved_with_the_question(client, world, bi, db_factory, store):
    job_id, _ = read(client, world, bi, db_factory, store)
    assert client.post(url(job_id, "/questions/1/confirm"), json={}, headers=bi["h"]()).status_code == 200
    assert make(client, world, bi, job_id).status_code == 201
    with db_factory() as db:
        version = db.scalars(select(QuestionVersion)).one()
        assert version.explanation is None                                  # one version of the solution: the picture
        assert db.get(QuestionImageAsset, version.explanation_image_id).checksum == SOLUTION_ID
    picture = client.get(f"{API}/question-images/{version.explanation_image_id}", headers=bi["h"]())
    assert picture.status_code == 200 and picture.content == SOLUTION


def test_staff_may_choose_the_text_instead(client, world, bi, db_factory, store):
    job_id, _ = read(client, world, bi, db_factory, store)
    data = {**questions(client, bi, job_id)[0]["data"], "solution": "Typed by staff.", "use_solution_picture": False}
    body = {k: data.get(k) for k in ("type", "stem", "options", "answer", "nat", "solution", "use_solution_picture")}
    assert client.put(url(job_id, "/questions/1"), json=body, headers=bi["h"]()).status_code == 200
    client.post(url(job_id, "/questions/1/confirm"), json={}, headers=bi["h"]())
    assert make(client, world, bi, job_id).status_code == 201
    with db_factory() as db:
        version = db.scalars(select(QuestionVersion)).one()
        assert (version.explanation, version.explanation_image_id) == ("Typed by staff.", None)


def test_reading_a_solution_never_replaces_typed_text(client, world, bi, db_factory, store, monkeypatch):
    job_id, _ = read(client, world, bi, db_factory, store)
    edit(client, bi, job_id, 1, {**MCQ, "solution": "My own words."})
    assert client.post(url(job_id, "/questions/1/read-solution"), headers=bi["h"]()).status_code == 202
    assert client.post(url(job_id, "/questions/1/read-solution"), headers=bi["h"]("pa2")).status_code == 404
    monkeypatch.setattr(paper_read_worker, "get_object_store", lambda: store)
    monkeypatch.setattr(paper_read_worker, "new_session", db_factory)
    assert paper_read_worker.run_once(Reader())["job"] == job_id
    data = questions(client, bi, job_id)[0]["data"]
    assert (data["solution"], data["solution_reading"], data["solution_read"]) == ("My own words.", "Force is measured in newtons.", "done")
    assert "job" not in paper_read_worker.run_once(Reader())                # nothing left to do


def test_a_solution_picture_is_withheld_like_the_answer(client, world, tc, gtest, login, make_staff, db_factory):  # noqa: F811
    """A platform question in a published global test: provider staff see neither its answer nor its solution picture."""
    client.post(f"{API}/global-tests/{gtest['test_id']}/publish", headers=login(tc["sa"]))
    _, teacher = make_staff([(Role.TEACHER, world["p2"], None)])
    with db_factory() as db:
        version = db.get(PaperVersion, UUID(str(gtest["version"])))
        question = db.scalars(select(QuestionVersion).join(PaperVersionQuestion, PaperVersionQuestion.question_version_id
                                                           == QuestionVersion.question_version_id)
                              .where(PaperVersionQuestion.paper_version_id == version.paper_version_id)).first()
        asset = store_images(db, None, [check_image(SOLUTION, "solution.png")], question.created_by, None)[SOLUTION_ID]
        allow_history_edit(db)
        question.explanation_image_id = asset
        db.commit()
    assert client.get(f"{API}/question-images/{asset}", headers=login(teacher)).status_code == 404
    assert client.get(f"{API}/question-images/{asset}", headers=login(tc["sa"])).status_code == 200
    with db_factory() as db:
        assert db.scalar(select(referenced_by_question(asset)))   # the picture cleanup must not delete it


def test_the_solution_picture_travels_with_the_exam(client, world, tc, login, db_factory):
    h = login(tc["pa"])
    plan = rules_plan(client, world, tc, h)
    exam = client.get(f"{API}/exams/{generate(client, h, plan['plan_id'])['exam_id']}", headers=h).json()
    with db_factory() as db:
        version = db.scalars(select(QuestionVersion).join(PaperVersionQuestion, PaperVersionQuestion.question_version_id
                                                           == QuestionVersion.question_version_id)).first()
        asset = store_images(db, None, [check_image(SOLUTION, "solution.png")], version.created_by, None)[SOLUTION_ID]
        allow_history_edit(db)
        for row in db.scalars(select(QuestionVersion)):
            row.explanation_image_id = asset
        db.commit()
        payload = outbox.build_payload(db, UUID(exam["exam_version_id"]))
    assert {q["images"]["explanation"] for q in payload["questions"]} == {SOLUTION_ID}
