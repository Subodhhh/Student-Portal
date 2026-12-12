"""Question paper upload (Phase 3, backend): staff correct and confirm the draft, then make the paper from it.

A small fake reader gives a draft with a real picture; the rest (edit, confirm, create the paper and its paper-owned questions) is the real code."""
import io
from uuid import UUID

import pytest
from PIL import Image
from sqlalchemy import func, select

from institute_common.models.papers import Paper, PaperVersion, PaperVersionQuestion, Question, QuestionImageAsset, QuestionVersion
from institute_common.models.paper_read import PaperReadJob
from inst_paper.services import paper_read
from inst_paper.services.paper_read import ReadResult
from tests.test_bulk_import import bi, store  # noqa: F401  (fixtures)
from tests.test_paper_reads import API, job_of, pdf, upload, work

import hashlib


def png() -> tuple[str, bytes]:
    out = io.BytesIO()
    Image.new("RGB", (30, 20), "blue").save(out, format="PNG")
    return hashlib.sha256(out.getvalue()).hexdigest(), out.getvalue()


PICTURE_ID, PICTURE = png()
MCQ = {"type": "MCQ", "stem": [{"type": "text", "value": "What is the SI unit of force?"}],
       "options": [{"label": x, "text": t, "image": None} for x, t in zip("ABCD", ("Joule", "Newton", "Watt", "Pascal"))], "answer": "B",
       "solution": "Force is measured in newtons."}
MSQ = {"type": "MSQ", "stem": [{"type": "text", "value": "Which are vectors?"}, {"type": "image", "value": PICTURE_ID}],
       "options": [{"label": "A", "text": "Force", "image": None}, {"label": "B", "text": "Mass", "image": None},
                   {"label": "C", "text": "", "image": PICTURE_ID}], "answer": ["A", "C"]}
NAT = {"type": "NAT", "stem": [{"type": "text", "value": "Find g at the surface in m/s²."}], "options": [], "answer": {"value": "9.8"},
       "nat": {"format": "DECIMAL", "decimals": 1, "unit": "m/s²"}}


class Reader:
    def __init__(self, *questions, paper_flags=()):
        self.questions, self.paper_flags = questions, list(paper_flags)

    def page_count(self, path, file_format):
        return 1

    def read(self, path, file_format, on_page):
        on_page(1)
        return ReadResult(images={PICTURE_ID: PICTURE}, pages={1: b"\xff\xd8 fake page"}, paper_flags=self.paper_flags,
                          questions=[{"data": q, "flags": f} for q, f in self.questions])


def start(client, world, bi, db_factory, store, *questions, paper_flags=()):
    job_id = upload(client, world, bi, pdf(1)).json()["job_id"]
    work(db_factory, store, Reader(*questions, paper_flags=paper_flags))
    return job_id


def url(job_id, tail=""):
    return f"{API}/paper-reads/{job_id}{tail}"


def edit(client, bi, job_id, n, data, who="pa"):
    keep = {k: data.get(k) for k in ("type", "stem", "options", "answer", "nat", "solution", "use_picture", "picture_version")}
    return client.put(url(job_id, f"/questions/{n}"), json=keep, headers=bi["h"](who))


def make(client, world, bi, job_id, **over):
    body = {"title": "Unit test paper", "branch_id": str(world["p1b1"]), **over}
    return client.post(url(job_id, "/create-paper"), json=body, headers=bi["h"]())


def test_a_confirmed_draft_becomes_a_paper_with_paper_only_questions(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []), (MSQ, []), (NAT, []))
    assert client.post(url(job_id, "/confirm-all"), headers=bi["h"]()).json() == {"confirmed": 3, "left": 0}
    assert job_of(client, bi, job_id).json()["confirmed_count"] == 3
    r = make(client, world, bi, job_id)
    assert r.status_code == 201, r.text
    with db_factory() as db:
        versions = db.scalars(select(PaperVersionQuestion).where(PaperVersionQuestion.paper_version_id == UUID(r.json()["paper_version_id"]))
                              .order_by(PaperVersionQuestion.position)).all()
        qv = [db.get(QuestionVersion, v.question_version_id) for v in versions]
        assert [x.question_type for x in qv] == ["MCQ_SINGLE", "MCQ_MULTI", "NUMERICAL"]
        assert all(db.get(Question, x.question_id).paper_only for x in qv)
        assert (qv[0].correct_option, qv[0].option_b, qv[0].explanation) == ("B", "Newton", "Force is measured in newtons.")
        assert qv[1].stem_image_id is not None and qv[1].answer_key == {"correct": ["A", "C"]} and qv[1].content["options"][2]["image"]
        assert qv[2].answer_key["value"] == "9.8" and qv[2].content["unit"] == "m/s²"
        assert db.get(PaperReadJob, UUID(job_id)).status == "DONE" and db.scalar(select(func.count()).select_from(QuestionImageAsset)) == 1
    assert not store.exists(paper_read.picture_key(UUID(job_id), PICTURE_ID))           # the staging picture is deleted


def test_a_flagged_question_needs_its_flags_acknowledged_and_is_never_confirmed_in_bulk(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []), (NAT, ["Question type not stated; guessed NAT"]))
    assert client.post(url(job_id, "/confirm-all"), headers=bi["h"]()).json() == {"confirmed": 1, "left": 1}
    r = client.post(url(job_id, "/questions/2/confirm"), json={}, headers=bi["h"]())
    assert r.status_code == 409 and r.json()["detail"]["code"] == "FLAGS_OPEN"
    assert client.post(url(job_id, "/questions/2/confirm"), json={"acknowledge_flags": True}, headers=bi["h"]()).status_code == 200


def test_a_question_with_a_problem_cannot_be_confirmed_until_corrected(client, world, bi, db_factory, store):
    broken = {**MCQ, "options": MCQ["options"][:3]}
    job_id = start(client, world, bi, db_factory, store, (broken, []))
    listed = client.get(url(job_id, "/questions"), headers=bi["h"]()).json()["items"][0]
    assert "four options" in listed["problem"]
    r = client.post(url(job_id, "/questions/1/confirm"), json={}, headers=bi["h"]())
    assert r.status_code == 422 and r.json()["detail"]["code"] == "QUESTION_HAS_PROBLEM"
    assert edit(client, bi, job_id, 1, MCQ).json()["problem"] is None
    assert client.post(url(job_id, "/questions/1/confirm"), json={}, headers=bi["h"]()).status_code == 200


def test_editing_a_confirmed_question_unconfirms_it(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []))
    client.post(url(job_id, "/confirm-all"), headers=bi["h"]())
    assert edit(client, bi, job_id, 1, {**MCQ, "answer": "C"}).json()["confirmed"] is False


def test_the_paper_waits_for_every_question_and_for_the_paper_level_doubts(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []), (NAT, []), paper_flags=["Question numbers missing: 3"])
    r = make(client, world, bi, job_id)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "QUESTIONS_NOT_CONFIRMED"
    client.post(url(job_id, "/confirm-all"), headers=bi["h"]())
    r = make(client, world, bi, job_id)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "PAPER_FLAGS_OPEN"
    assert make(client, world, bi, job_id, acknowledge_paper_flags=True).status_code == 201


def test_add_delete_and_move_renumber_the_questions(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []), (NAT, []))
    assert client.post(url(job_id, "/questions"), json={"after": 1}, headers=bi["h"]()).json() == {"number": 2}
    numbers = lambda: [(q["number"], q["data"]["type"]) for q in client.get(url(job_id, "/questions"), headers=bi["h"]()).json()["items"]]   # noqa: E731
    assert numbers() == [(1, "MCQ"), (2, None), (3, "NAT")]
    assert client.post(url(job_id, "/questions/3/move"), json={"to": 1}, headers=bi["h"]()).status_code == 200
    assert numbers() == [(1, "NAT"), (2, "MCQ"), (3, None)]
    assert client.delete(url(job_id, "/questions/3"), headers=bi["h"]()).status_code == 204
    assert numbers() == [(1, "NAT"), (2, "MCQ")] and job_of(client, bi, job_id).json()["question_count"] == 2
    assert client.delete(url(job_id, "/questions/9"), headers=bi["h"]()).status_code == 404


def test_only_the_paper_s_own_pictures_can_be_used_in_an_edit(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []))
    stranger = {**MCQ, "stem": [{"type": "text", "value": "Look"}, {"type": "image", "value": "b" * 64}]}
    r = edit(client, bi, job_id, 1, stranger)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "UNKNOWN_PICTURE"
    assert edit(client, bi, job_id, 1, {**MCQ, "stem": [{"type": "text", "value": "Look"}, {"type": "image", "value": PICTURE_ID}]}).status_code == 200


def test_a_question_can_be_built_from_its_picture_version(client, world, bi, db_factory, store):
    """Two pictures cannot be stored in the Question Bank, but a picture of the question with a picture per option can."""
    version = {"stem": [{"type": "image", "value": PICTURE_ID}],
               "options": [{"label": "A", "text": "Joule", "image": None}, {"label": "B", "text": "", "image": PICTURE_ID},
                           {"label": "C", "text": "Watt", "image": None}, {"label": "D", "text": "Pascal", "image": None}]}
    two_pictures = {**MCQ, "stem": [{"type": "text", "value": "Look"}, {"type": "image", "value": PICTURE_ID}, {"type": "image", "value": PICTURE_ID}],
                    "picture_version": version, "use_picture": False, "picture_reason": "it has more than one picture"}
    job_id = start(client, world, bi, db_factory, store, (two_pictures, []))
    assert client.post(url(job_id, "/questions/1/confirm"), json={"acknowledge_flags": False}, headers=bi["h"]()).status_code == 422
    assert edit(client, bi, job_id, 1, {**two_pictures, "use_picture": True}).status_code == 200
    assert client.post(url(job_id, "/questions/1/confirm"), json={"acknowledge_flags": False}, headers=bi["h"]()).status_code == 200
    assert client.get(url(job_id, "/pictures/" + PICTURE_ID), headers=bi["h"]()).status_code == 200
    r = make(client, world, bi, job_id)
    assert r.status_code == 201, r.text
    with db_factory() as db:
        version = db.scalars(select(QuestionVersion)).all()[-1]
        assert version.stem == "" and version.stem_image_id is not None and version.option_b_image_id is not None
        assert (version.option_a, version.option_b, version.correct_option) == ("Joule", "", "B")


def test_the_picture_version_cannot_be_chosen_when_there_is_none(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []))
    r = edit(client, bi, job_id, 1, {**MCQ, "use_picture": True})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "NO_PICTURE"


def test_a_picture_version_may_only_use_this_papers_own_pictures(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []))
    stranger = {"stem": [{"type": "image", "value": "b" * 64}], "options": []}
    r = edit(client, bi, job_id, 1, {**MCQ, "use_picture": True, "picture_version": stranger})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "UNKNOWN_PICTURE"


def real_page() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (400, 200), "white").save(out, format="JPEG")
    return out.getvalue()


class PageReader(Reader):
    def read(self, path, file_format, on_page):
        result = super().read(path, file_format, on_page)
        result.pages = {1: real_page()}
        return result


def crop(client, bi, job_id, who="pa", **box):
    return client.post(url(job_id, "/crops"), json={"page": 1, "left": 0.5, "top": 0, "right": 1, "bottom": 0.5, **box}, headers=bi["h"](who))


def test_staff_cut_a_picture_out_of_a_page_and_use_it_in_a_question(client, world, bi, db_factory, store):
    job_id = upload(client, world, bi, pdf(1)).json()["job_id"]
    work(db_factory, store, PageReader((MCQ, [])))
    r = crop(client, bi, job_id)
    assert r.status_code == 201, r.text
    picture_id = r.json()["picture_id"]
    stored = store.get(paper_read.picture_key(UUID(job_id), picture_id))
    assert Image.open(io.BytesIO(stored)).size == (200, 100)                                  # the right half of the top half of the 400x200 page
    used = {**MCQ, "stem": [{"type": "text", "value": "Look"}, {"type": "image", "value": picture_id}]}
    assert edit(client, bi, job_id, 1, used).status_code == 200                               # the cut-out is a picture of this paper like any other


def test_a_bad_crop_is_refused(client, world, bi, db_factory, store):
    job_id = upload(client, world, bi, pdf(1)).json()["job_id"]
    work(db_factory, store, PageReader((MCQ, [])))
    assert client.post(url(job_id, "/crops"), json={"page": 2, "left": 0, "top": 0, "right": 1, "bottom": 1}, headers=bi["h"]()).status_code == 404   # one page only
    assert crop(client, bi, job_id, left=0.5, right=0.505).json()["detail"]["code"] == "BAD_CROP"                                                      # too thin
    assert crop(client, bi, job_id, left=0.9, right=0.2).status_code == 422                                                                           # backwards
    assert crop(client, bi, job_id, right=1.5).status_code == 422                                                                                     # off the page
    assert crop(client, bi, job_id, who="pa2").status_code == 404                                                                                     # another institute


def question_versions(db_factory):
    """The question version ids of every stored question, oldest first: MCQ with a picture, MSQ, NAT (the order the drafts were made in)."""
    with db_factory() as db:
        return [str(v) for v in db.scalars(select(QuestionVersion.question_version_id).join(Question, Question.question_id == QuestionVersion.question_id)
                                           .where(Question.paper_only.is_(True)).order_by(QuestionVersion.created_at, QuestionVersion.question_type))]


def test_finished_questions_of_another_paper_are_copied_to_the_end_of_a_draft_confirmed(client, world, bi, db_factory, store):
    first = start(client, world, bi, db_factory, store, ({**MCQ, "stem": MCQ["stem"] + [{"type": "image", "value": PICTURE_ID}]}, []), (MSQ, []), (NAT, []))
    assert client.post(url(first, "/confirm-all"), headers=bi["h"]()).status_code == 200
    made = make(client, world, bi, first)
    assert made.status_code == 201, made.text
    ids = question_versions(db_factory)
    assert len(ids) == 3
    second = start(client, world, bi, db_factory, store, (MCQ, []))
    r = client.post(url(second, "/add-existing"), json={"question_version_ids": ids + [ids[0]]}, headers=bi["h"]())     # a repeated id is added once
    assert r.status_code == 201, r.text
    assert r.json() == {"added": 3, "first_number": 2, "skipped": []}
    drafted = client.get(url(second, "/questions"), headers=bi["h"]()).json()["items"]
    assert [q["number"] for q in drafted] == [1, 2, 3, 4]                                                              # at the end
    assert [q["confirmed"] for q in drafted] == [False, True, True, True]                                               # the copies need no confirming
    assert {q["data"]["type"] for q in drafted[1:]} == {"MCQ", "MSQ", "NAT"}
    mcq = next(q["data"] for q in drafted[1:] if q["data"]["type"] == "MCQ")
    assert mcq["answer"] in "ABCD" and mcq["stem"][0]["value"] == MCQ["stem"][0]["value"]
    assert any(part["type"] == "image" for part in mcq["stem"]) or any(o["image"] for o in mcq["options"])             # its picture came along
    for q in drafted[1:]:                                                                                              # and the pictures are this draft's own
        for pid in drafts_pictures(q["data"]):
            assert client.get(url(second, f"/pictures/{pid}"), headers=bi["h"]()).status_code == 200
    assert client.post(url(second, "/questions/1/confirm"), json={"acknowledge_flags": False}, headers=bi["h"]()).status_code == 200      # only the reader's own
    assert make(client, world, bi, second, title="Second paper").status_code == 201                                     # the copies make a paper


def drafts_pictures(data):
    from inst_paper.services.paper_read_questions import pictures_used
    return pictures_used(data)


def test_a_question_that_does_not_exist_is_skipped_and_named(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []))
    r = client.post(url(job_id, "/add-existing"), json={"question_version_ids": ["00000000-0000-0000-0000-000000000000"]}, headers=bi["h"]())
    assert r.status_code == 201 and r.json()["added"] == 0 and r.json()["first_number"] is None
    assert r.json()["skipped"][0]["reason"] == "This question is not available to you."
    assert client.post(url(job_id, "/add-existing"), json={"question_version_ids": ["00000000-0000-0000-0000-000000000000"]}, headers=bi["h"]("pa2")).status_code == 404   # another institute's draft


def test_a_failed_creation_leaves_nothing_behind(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []), (NAT, []))
    client.post(url(job_id, "/confirm-all"), headers=bi["h"]())
    r = make(client, world, bi, job_id, branch_id=str(world["p2b1"]))                  # a branch of another provider
    assert r.status_code in (403, 404, 422)
    with db_factory() as db:
        assert db.scalar(select(func.count()).select_from(Question).where(Question.paper_only.is_(True))) == 0
        assert db.scalar(select(func.count()).select_from(Paper)) == 0
        assert db.get(PaperReadJob, UUID(job_id)).status == "REVIEW"


def test_review_is_closed_to_other_providers_and_to_finished_jobs(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []))
    assert edit(client, bi, job_id, 1, MCQ, who="pa2").status_code == 404
    assert client.post(url(job_id, "/confirm-all"), headers=bi["h"]("pa2")).status_code == 404
    client.post(url(job_id, "/cancel"), headers=bi["h"]())
    r = edit(client, bi, job_id, 1, MCQ)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "NOT_IN_REVIEW"


def test_the_page_image_is_served_to_the_people_who_may_see_the_paper(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []))
    r = client.get(url(job_id, "/pages/1"), headers=bi["h"]())
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content.startswith(b"\xff\xd8")
    assert client.get(url(job_id, "/pages/2"), headers=bi["h"]()).status_code == 404            # the paper has one page
    assert client.get(url(job_id, "/pages/1"), headers=bi["h"]("pa2")).status_code == 404       # another provider's staff
    client.post(url(job_id, "/cancel"), headers=bi["h"]())
    assert client.get(url(job_id, "/pages/1"), headers=bi["h"]()).status_code == 404            # deleted with the paper


# ---------- staff add or replace a picture ----------

def image_bytes(fmt: str, size=(40, 30), colour="green") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, format=fmt)
    return out.getvalue()


def send_picture(client, bi, job_id, data: bytes, name="diagram.png", who="pa"):
    return client.post(url(job_id, "/pictures"), files={"file": (name, data)}, headers=bi["h"](who))


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "GIF", "WEBP"])
def test_a_picture_uploaded_by_staff_is_stored_as_a_png_and_can_replace_a_question_picture(client, world, bi, db_factory, store, fmt):
    job_id = start(client, world, bi, db_factory, store, (MSQ, []))
    r = send_picture(client, bi, job_id, image_bytes(fmt))
    assert r.status_code == 201, r.text
    new_id = r.json()["picture_id"]
    stored = store.get(paper_read.picture_key(UUID(job_id), new_id))
    assert stored[:8] == b"\x89PNG\r\n\x1a\n" and hashlib.sha256(stored).hexdigest() == new_id      # our own PNG, named by its checksum
    changed = {**MSQ, "stem": [{"type": "text", "value": "Which are vectors?"}, {"type": "image", "value": new_id}]}
    assert edit(client, bi, job_id, 1, changed).status_code == 200                 # the question may now use it
    assert client.get(url(job_id, f"/pictures/{new_id}"), headers=bi["h"]()).headers["content-type"] == "image/png"


def test_a_file_that_is_not_a_real_image_is_refused(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []))
    for data, name in ((b"just some text", "notes.png"), (b"%PDF-1.4 not an image", "paper.png"), (b"", "empty.png"), (image_bytes("PNG")[:40], "cut.png")):
        r = send_picture(client, bi, job_id, data, name)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "BAD_IMAGE", (name, r.text)


def test_a_picture_larger_than_the_limit_is_refused(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []))
    too_big = image_bytes("PNG") + b"\0" * (5 * 1024 * 1024)
    assert send_picture(client, bi, job_id, too_big).status_code == 422


def test_pictures_cannot_be_added_to_other_providers_papers_or_to_a_finished_paper(client, world, bi, db_factory, store):
    job_id = start(client, world, bi, db_factory, store, (MCQ, []))
    assert send_picture(client, bi, job_id, image_bytes("PNG"), who="pa2").status_code == 404        # another provider's staff: not even visible
    client.post(f"{API}/paper-reads/{job_id}/cancel", headers=bi["h"]())
    assert send_picture(client, bi, job_id, image_bytes("PNG")).status_code == 409                  # no longer in review
