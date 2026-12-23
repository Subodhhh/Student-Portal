"""Reliable publication of generated exams to the Student test service (transactional
outbox). Bounded retries with exponential backoff + jitter; permanent failures are
surfaced to staff instead of silently dropped."""
import random
from datetime import timedelta
from decimal import Decimal
from typing import Protocol
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from institute_common.config import settings
from institute_common.database import utcnow
from institute_common.models.academics import Subject
from institute_common.models.exams import Exam, ExamOutbox, ExamPlan, ExamVersion, ExamVersionPaper, StudentExamAssignment
from institute_common.core import question_types as qtypes
from institute_common.core.marking import MarkingRuleMissing, question_marks_for, wire_mark
from institute_common.objectstore import ObjectMissing, ObjectStoreError, stored_asset_bytes
from institute_common.models.papers import IMAGE_FIELD_COLUMNS, PaperVersionQuestion, Question, QuestionImageAsset, QuestionVersion
from inst_exam.services.notify import notify, responsible_staff
from inst_exam.services.student_notifications import enqueue as enqueue_student_notification
from inst_exam.services.student_notifications import fmt_ist

MAX_ATTEMPTS = 8


class PermanentPublishError(Exception):
    """Receiver rejected the payload; retrying cannot help."""


class TransientPublishError(Exception):
    pass


class ExamPublisher(Protocol):
    def send(self, payload: dict) -> None: ...


class HttpExamPublisher:
    def __init__(self) -> None:
        if not settings.student_test_service_url or not settings.student_test_service_api_key:
            raise TransientPublishError("Student test service is not configured.")
        self._http = httpx.Client(
            base_url=settings.student_test_service_url.rstrip("/") + "/internal/v1",
            headers={"X-Service-Key": settings.student_test_service_api_key, "X-Service-Name": "institute-backend"},
            timeout=httpx.Timeout(10.0, connect=3.0),
        )

    def send(self, payload: dict) -> None:
        try:
            r = self._http.post("/exams", json=payload, headers={"Idempotency-Key": payload["exam_version_id"] + ":" + payload["operation"]})
        except httpx.TransportError as exc:
            raise TransientPublishError(str(exc)[:200]) from exc
        if r.status_code in (200, 201, 204):
            return
        if r.status_code in (408, 429) or r.status_code >= 500:
            raise TransientPublishError(f"receiver returned {r.status_code}")
        if r.status_code == 409:
            # REFERENCE_MISSING: the provider/branch is not yet in the Student database's reference projection; retry.
            # IMAGES_MISSING: a picture the exam needs did not arrive (ensure_images runs first); retry sends it again.
            raise TransientPublishError("Student database does not have this provider/branch or picture yet (sync pending)")
        raise PermanentPublishError(f"receiver rejected the exam ({r.status_code})")

    def add_student(self, test_id: str, student_id: str) -> None:
        """Adds one student to a test the Student portal already holds. Safe to repeat."""
        try:
            r = self._http.post(f"/tests/{test_id}/students", json={"student_id": student_id})
        except httpx.TransportError as exc:
            raise TransientPublishError("the Student portal cannot be reached") from exc
        if r.status_code == 409:
            raise PermanentPublishError("the Student portal does not accept a new student for this test (closed or cancelled)")
        if r.status_code != 200:
            raise TransientPublishError(f"the Student portal returned {r.status_code}")

    def ensure_images(self, wanted: dict[str, tuple[str, "callable"]]) -> None:
        """Make the Student test service hold every picture the exam uses: {checksum: (mime type, loader of the bytes)}. It is asked
        which checksums it lacks, and only those are uploaded (a picture is sent once, however many exams use it)."""
        try:
            r = self._http.post("/question-images/missing", json={"checksums": sorted(wanted)})
            if r.status_code != 200:
                raise TransientPublishError(f"picture check returned {r.status_code}")
            for checksum in r.json().get("missing", []):
                mime, load = wanted[checksum]
                put = self._http.put(f"/question-images/{checksum}", content=load(), headers={"Content-Type": mime})
                if put.status_code not in (200, 201, 204):
                    if 400 <= put.status_code < 500 and put.status_code not in (408, 429):
                        raise PermanentPublishError(f"receiver rejected a picture ({put.status_code})")
                    raise TransientPublishError(f"picture upload returned {put.status_code}")
        except httpx.TransportError as exc:
            raise TransientPublishError(str(exc)[:200]) from exc


_publisher: ExamPublisher | None = None


def get_publisher() -> ExamPublisher:
    global _publisher
    return _publisher or HttpExamPublisher()


def set_publisher(p: ExamPublisher | None) -> None:
    global _publisher
    _publisher = p


def question_marks(marking: dict, subject_id: UUID, question_type: str, version: QuestionVersion) -> tuple[Decimal, Decimal]:
    """(marks for a correct answer, marks deducted for a wrong one) of one delivered question under the exam's FROZEN marking
    (exam_versions.settings["marking"]), so later edits of the plan never change an exam already generated."""
    if marking.get("mode", "PER_QUESTION") == "PER_QUESTION" and None not in (version.marks_positive, version.marks_negative):
        for label, val in (("marks", version.marks_positive), ("negative_marks", version.marks_negative)):
            if Decimal(val) != Decimal(val).to_integral_value():   # whole numbers only (unchanged behaviour of this mode)
                raise PermanentPublishError(f"Question marks must be whole numbers for student delivery ({label}={val}).")
    try:            # one rule for every mode; an MSQ never loses marks (R5)
        return question_marks_for(marking, subject_id, question_type, version.marks_positive, version.marks_negative)
    except (MarkingRuleMissing, ValueError) as exc:   # generation checked the marks, so this means the snapshot is damaged
        raise PermanentPublishError(str(exc)) from exc


def build_payload(db: Session, exam_version_id: UUID, operation: str = "PUBLISH") -> dict:
    ev = db.get(ExamVersion, exam_version_id)
    exam = db.get(Exam, ev.exam_id)
    plan = db.get(ExamPlan, exam.plan_id)
    papers = db.scalars(select(ExamVersionPaper).where(ExamVersionPaper.exam_version_id == exam_version_id)
                        .order_by(ExamVersionPaper.position)).all()
    payload = {
        "operation": operation, "exam_version_id": str(ev.exam_version_id), "exam_id": str(exam.exam_id),
        "provider_id": str(exam.provider_id), "branch_id": str(exam.branch_id), "name": exam.name,
        "description": plan.description, "duration_minutes": ev.duration_minutes,
        "start_at": ev.start_at.isoformat(), "end_at": ev.end_at.isoformat(), "questions": [],
        "student_ids": [sid for (sid,) in db.execute(
            select(StudentExamAssignment.student_id).where(StudentExamAssignment.exam_version_id == exam_version_id)
            .order_by(StudentExamAssignment.student_id))],
    }
    sections = (ev.settings or {}).get("sections") or []
    if sections or any(p.source_submission_id for p in papers):   # unified Global Test exam: the student sees it as the date, not a provider's
        payload["global_occurrence_id"] = str(plan.global_occurrence_id)
    if operation == "CANCEL":
        return payload
    if (ev.settings or {}).get("shuffle_questions"):        # absent (paper order) for every other exam, so their payloads are unchanged
        payload["shuffle_questions"] = True
    # Exam-level marking frozen at generation (exam_versions.settings). PER_QUESTION (the default, and every exam generated before
    # settings existed) keeps each question's own marks; UNIFORM gives every question +correct / -wrong; RULES takes the marks of the
    # question's type and subject from the frozen rules. The Student result service evaluates exactly the marks delivered here.
    marking = (ev.settings or {}).get("marking") or {"mode": "PER_QUESTION"}
    total_marks = Decimal(0)
    order = 0
    for p in papers:
        subject = db.get(Subject, p.subject_id)
        p_id = str(p.source_submission_id) if p.source_submission_id else None
        rows = db.execute(
            select(QuestionVersion, Question.question_type)
            .join(PaperVersionQuestion, PaperVersionQuestion.question_version_id == QuestionVersion.question_version_id)
            .join(Question, Question.question_id == QuestionVersion.question_id)
            .where(PaperVersionQuestion.paper_version_id == p.paper_version_id).order_by(PaperVersionQuestion.position)
        ).all()
        question_types = {q.question_version_id: question_type for q, question_type in rows}
        rows = [q for q, _question_type in rows]
        # picture asset id -> its checksum (the Student service names pictures by content); bytes are never loaded here
        ids = {getattr(q, c) for q in rows for c in IMAGE_FIELD_COLUMNS.values() if getattr(q, c) is not None}
        ids |= {q.explanation_image_id for q in rows if q.explanation_image_id is not None}
        ids |= {UUID(str(o["image"])) for q in rows for o in (q.content or {}).get("options", []) if o.get("image")}
        checksums = dict(db.execute(select(QuestionImageAsset.asset_id, QuestionImageAsset.checksum)
                                    .where(QuestionImageAsset.asset_id.in_(ids))).all()) if ids else {}
        for q in rows:
            order += 1
            marks, negative = question_marks(marking, p.subject_id, question_types[q.question_version_id], q)
            total_marks += marks
            pictures = {f: checksums[getattr(q, c)] for f, c in IMAGE_FIELD_COLUMNS.items() if getattr(q, c) is not None}
            if q.explanation_image_id is not None:          # the solution picture: the student sees it only in the review
                pictures["explanation"] = checksums[q.explanation_image_id]
            qtype = q.question_type or qtypes.MCQ
            if qtype == qtypes.MCQ:
                body = {"options": {"A": q.option_a, "B": q.option_b, "C": q.option_c, "D": q.option_d}, "correct": q.correct_option}
            else:           # payload v2 (QUESTION_TYPES_ARCHITECTURE.md): the typed entry; option pictures travel as checksums
                content = {**q.content, "options": [{**o, "image": checksums[UUID(str(o["image"]))] if o.get("image") else None}
                                                    for o in q.content.get("options", [])]} if q.content.get("options") else q.content
                body = {"type": qtype, "content": content, "key": q.answer_key, "scheme": qtypes.SCHEMES[qtype]}
            payload["questions"].append({
                "order": order, "subject": subject.name if subject else None, "text": q.stem, **body,
                "marks": wire_mark(marks), "negative_marks": wire_mark(negative),
                **({"paper_id": p_id} if p_id else {}),
                **({"explanation": q.explanation} if q.explanation else {}),     # the solution: the student sees it only in the review
                **({"images": pictures} if pictures else {}),      # only questions with pictures: other payloads are unchanged
            })
    payload["total_questions"] = len(payload["questions"])
    payload["total_marks"] = wire_mark(total_marks)       # exact Decimal sum, never a sum of the (int | str) wire values
    if plan.global_occurrence_id and _paper_choice(db, payload, exam, plan, papers):
        return payload
    if sections:     # every configured subject, in order: its delivered question count, or why the student has no paper for it
        from inst_exam.services.global_layout import message
        delivered: dict[str, int] = {}
        for q in payload["questions"]:
            delivered[q["subject"]] = delivered.get(q["subject"], 0) + 1
        payload["sections"] = [{"position": c["position"], "subject": c["subject"], "status": c["status"],
                                "message": None if c["status"] == "PAPER" else message(c["status"], c["subject"]),
                                "question_count": delivered.get(c["subject"], 0) if c["status"] == "PAPER" else 0} for c in sections]
    return payload


def _paper_choice(db: Session, payload: dict, exam: Exam, plan: ExamPlan, papers: list[ExamVersionPaper]) -> bool:
    """A Global Test exam whose students have per-student rows (one exam for a whole date, or a group exam of an earlier date): deliver
    every configured subject with its papers and each student's frozen eligibility, as audiences of students with identical cells. The
    Student services serve each student only the papers they choose. False (nothing changed) when the exam has no such rows."""
    from institute_common.models.exams import (GlobalTestStudent, GlobalTestStudentSubject, GlobalTestStudentSubjectPaper,
                                               GlobalTestSubject)
    from institute_common.models.org import Provider
    from institute_common.models.papers import Paper, PaperVersion
    from inst_exam.services.global_layout import message
    students = payload["student_ids"]
    if not students or not db.scalar(select(GlobalTestStudent.student_id).where(GlobalTestStudent.exam_id == exam.exam_id).limit(1)):
        return False
    if len(payload["questions"]) > settings.global_test_max_questions:
        raise PermanentPublishError(f"QUESTION_LIMIT_EXCEEDED: {len(payload['questions'])} questions; one exam may hold at most "
                                    f"{settings.global_test_max_questions} (questions are never cut).")
    configured = db.execute(select(GlobalTestSubject.subject_id, Subject.name).join(Subject, Subject.subject_id == GlobalTestSubject.subject_id)
                            .where(GlobalTestSubject.test_id == plan.global_test_id).order_by(GlobalTestSubject.position)).all()
    name_of = dict(configured)
    marks: dict[str, Decimal] = {}
    counts: dict[str, int] = {}
    for q in payload["questions"]:
        # wire values are int or an exact decimal string: Decimal(str(...)) reads both without float rounding
        marks[q.get("paper_id")] = marks.get(q.get("paper_id"), Decimal(0)) + Decimal(str(q["marks"]))
        counts[q.get("paper_id")] = counts.get(q.get("paper_id"), 0) + 1
    providers = dict(db.execute(select(Provider.provider_id, Provider.name)).all())
    delivered: dict[UUID, list[dict]] = {}
    for p in papers:
        title = db.scalar(select(Paper.title).join(PaperVersion, PaperVersion.paper_id == Paper.paper_id)
                          .where(PaperVersion.paper_version_id == p.paper_version_id))
        delivered.setdefault(p.subject_id, []).append({"paper_id": str(p.source_submission_id), "label": title or name_of.get(p.subject_id, "Paper"),
                                                       "provider_name": providers.get(p.source_provider_id),
                                                       "question_count": counts.get(str(p.source_submission_id), 0),
                                                       "total_marks": wire_mark(marks.get(str(p.source_submission_id), Decimal(0)))})
    payload["sections"] = [{"position": i, "subject": name, "papers": delivered.get(sid, [])} for i, (sid, name) in enumerate(configured, start=1)]
    occ = plan.global_occurrence_id
    eligible: dict[tuple[str, UUID], list[str]] = {}
    for c in db.scalars(select(GlobalTestStudentSubjectPaper).where(GlobalTestStudentSubjectPaper.occurrence_id == occ,
                                                                   GlobalTestStudentSubjectPaper.student_id.in_(students))):
        eligible.setdefault((c.student_id, c.subject_id), []).append(str(c.submission_id))
    usable = {x["paper_id"] for ps in delivered.values() for x in ps}
    audiences: dict[tuple, dict] = {}
    members: dict[str, list[str]] = {}
    cells_of: dict[str, list] = {}
    for c in db.scalars(select(GlobalTestStudentSubject).where(GlobalTestStudentSubject.occurrence_id == occ,
                                                              GlobalTestStudentSubject.student_id.in_(students))
                        .order_by(GlobalTestStudentSubject.student_id, GlobalTestStudentSubject.position)):
        cells_of.setdefault(c.student_id, []).append(c)
    for sid in sorted(students):
        cells = []
        for c in cells_of.get(sid, []):
            # the delivered papers only (a paper that could not be generated is not offered): one is PAPER, several SELECTABLE
            paper_ids = sorted(x for x in eligible.get((sid, c.subject_id), [str(c.submission_id)] if c.submission_id else []) if x in usable)
            status = ("PAPER" if len(paper_ids) == 1 else "SELECTABLE") if paper_ids else ("NOT_APPROVED" if c.status in ("PAPER", "SELECTABLE") else c.status)
            name = name_of.get(c.subject_id)
            cells.append({"subject": name, "status": status, "message": None if paper_ids else message(status, name), "paper_ids": paper_ids})
        key = tuple((x["subject"], x["status"], tuple(x["paper_ids"])) for x in cells)
        audience = audiences.setdefault(key, {"audience_id": f"a{len(audiences) + 1}", "cells": cells})
        members.setdefault(audience["audience_id"], []).append(sid)
    payload["audiences"] = list(audiences.values())
    payload["student_audiences"] = members
    payload["student_ids"] = []                            # the audiences name the students
    return True


def _ensure_images(db: Session, sender, payload: dict) -> None:
    """Before an exam with pictures is sent, the receiver must hold every picture (publishers without pictures support skip this)."""
    wanted = {cs for q in payload.get("questions", []) for cs in q.get("images", {}).values()}
    wanted |= {o["image"] for q in payload.get("questions", []) for o in (q.get("content") or {}).get("options", []) if o.get("image")}
    if not wanted or not hasattr(sender, "ensure_images"):
        return
    rows = dict(db.execute(select(QuestionImageAsset.checksum, QuestionImageAsset.mime_type)
                           .where(QuestionImageAsset.checksum.in_(wanted))).all())
    missing = wanted - set(rows)
    if missing:
        raise PermanentPublishError(f"{len(missing)} picture(s) of this exam are no longer stored")
    sender.ensure_images({cs: (mime, _bytes_loader(db, cs)) for cs, mime in rows.items()})


def _bytes_loader(db: Session, checksum: str):
    """Reads one picture's bytes only when the receiver says it lacks it."""
    def load() -> bytes:
        asset = db.scalar(select(QuestionImageAsset).where(QuestionImageAsset.checksum == checksum).limit(1))
        if asset is None:
            raise PermanentPublishError("a picture of this exam has no stored bytes")
        try:
            return stored_asset_bytes(asset)          # database or object store, wherever the asset says
        except ObjectMissing as exc:
            raise PermanentPublishError("a picture of this exam has no stored bytes") from exc
        except ObjectStoreError as exc:               # the store is unreachable: try the delivery again later
            raise TransientPublishError("the picture store is unavailable") from exc
    return load


def deliver_due(db: Session, publisher: ExamPublisher | None = None, now=None) -> dict:
    now = now or utcnow()
    stats = {"sent": 0, "retry": 0, "failed": 0}
    rows = db.scalars(select(ExamOutbox).where(ExamOutbox.status == "PENDING", ExamOutbox.next_attempt_at <= now)
                      .order_by(ExamOutbox.created_at).limit(50)).all()
    if rows and publisher is None:
        _refresh_reference_projection()
    for row in rows:
        row.attempts += 1
        try:
            payload = build_payload(db, row.exam_version_id, row.operation)
            sender = publisher or get_publisher()
            _ensure_images(db, sender, payload)
            sender.send(payload)
            row.status, row.sent_at, row.last_error = "SENT", now, None
            stats["sent"] += 1
            _queue_student_notice(db, row, payload)   # students are told only once the exam is really available
        except (PermanentPublishError, TransientPublishError) as exc:
            row.last_error = str(exc)[:500]
            if isinstance(exc, PermanentPublishError) or row.attempts >= MAX_ATTEMPTS:
                row.status = "FAILED"
                stats["failed"] += 1
                _alert(db, row, str(exc))
            else:
                backoff = min(3600, 30 * 2 ** row.attempts) * (0.5 + random.random())
                row.next_attempt_at = now + timedelta(seconds=backoff)
                stats["retry"] += 1
        db.commit()
    return stats


def _refresh_reference_projection() -> None:
    """Best effort: ask the enrollment service to push providers/branches/enrollments to the Student database first, so a newly
    created branch does not delay its first exam until the next periodic pass."""
    try:
        from institute_common.internal_http import peer
        peer("enrollment", timeout=20.0).request("POST", "/reference-sync")
    except Exception:  # noqa: BLE001 - delivery still proceeds; a missing reference is retried by the outbox
        pass


def _alert(db: Session, row: ExamOutbox, message: str) -> None:
    ev = db.get(ExamVersion, row.exam_version_id)
    exam = db.get(Exam, ev.exam_id)
    staff = responsible_staff(db, exam.provider_id, exam.branch_id)
    contributors = {p for (p,) in db.execute(select(ExamVersionPaper.source_provider_id).where(
        ExamVersionPaper.exam_version_id == ev.exam_version_id, ExamVersionPaper.source_submission_id.is_not(None)))}
    if contributors:     # a Global Test exam: its anchor is no owner; the platform and every contributing provider are told
        from inst_exam.routes.global_contributions import _platform_staff
        staff = sorted(set(_platform_staff(db)) | {s for prov in contributors for s in responsible_staff(db, prov, None)}, key=str)
    notify(db, staff, kind="EXAM_PUBLISH_FAILED",
           title=f"Exam could not be delivered to students: {exam.name}", body=message,
           dedupe=f"publishfail:{row.outbox_id}", provider_id=exam.provider_id)


def _queue_student_notice(db: Session, row: ExamOutbox, payload: dict) -> None:
    ev = db.get(ExamVersion, row.exam_version_id)
    exam = db.get(Exam, ev.exam_id)
    students = payload.get("student_ids") or [sid for (sid,) in db.execute(
        select(StudentExamAssignment.student_id).where(StudentExamAssignment.exam_version_id == row.exam_version_id))]
    common = dict(student_ids=students, provider_id=exam.provider_id, branch_id=exam.branch_id,
                  details={"exam_version_id": str(row.exam_version_id), "test_id": str(row.exam_version_id)})
    if row.operation == "PUBLISH":
        enqueue_student_notification(
            db, dedupe_key=f"exam-published:{row.exam_version_id}", event_type="TEST_SCHEDULED", title=f"New test scheduled: {exam.name}",
            message=f"You can start it from {fmt_ist(ev.start_at)} until {fmt_ist(ev.end_at)}. Once started you have {ev.duration_minutes} minutes "
                    f"({ev.total_questions} questions).", **common)
    else:
        enqueue_student_notification(
            db, dedupe_key=f"exam-cancelled:{row.exam_version_id}", event_type="SYSTEM_ANNOUNCEMENT", title=f"Test cancelled: {exam.name}",
            message="This test has been cancelled and can no longer be started.", **common)
