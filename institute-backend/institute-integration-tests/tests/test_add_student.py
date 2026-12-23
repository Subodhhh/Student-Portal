"""An institute admin adds a student to an already published exam (typically one renewed late)."""
from datetime import timedelta

import pytest

from institute_common.core.roles import Role
from institute_common.database import utcnow
from institute_common.models.academics import EnrollmentAcademicProfile
from institute_common.models.exams import StudentExamAssignment
from institute_common.models.org import Enrollment
from inst_exam.services import outbox
from tests.test_exams import API, FakePublisher, create_plan, ctx, pa  # noqa: F401  (fixtures)


class LatePublisher(FakePublisher):
    def __init__(self):
        super().__init__()
        self.added, self.fail = [], None

    def add_student(self, test_id, student_id):
        if self.fail:
            raise self.fail
        self.added.append((test_id, student_id))


@pytest.fixture()
def pub():
    fake = LatePublisher()
    outbox.set_publisher(fake)
    yield fake
    outbox.set_publisher(None)


@pytest.fixture()
def exam(client, world, ctx, pa, login, db_factory, pub):  # noqa: F811
    """A published, delivered exam assigned to STU000001/2. STU000003 is enrolled in another batch of the same branch."""
    h = login(pa)
    plan = create_plan(client, h, world, ctx)
    exam_id = client.post(f"{API}/exam-plans/{plan['plan_id']}/generate", json={}, headers=h).json()["exam_id"]
    return exam_id


def deliver(db_factory, pub):
    with db_factory() as db:
        assert outbox.deliver_due(db, pub)["sent"] == 1


def add(client, headers, exam_id, student="STU000003"):
    return client.post(f"{API}/exams/{exam_id}/students", json={"student_id": student, "reason": "renewed late"}, headers=headers)


def code(response):
    return response.status_code, response.json()["detail"]["code"]


def test_the_institute_adds_a_student_once(client, world, pa, login, db_factory, pub, exam):  # noqa: F811
    h = login(pa)
    assert code(add(client, h, exam)) == (409, "NOT_DELIVERED_YET")
    deliver(db_factory, pub)
    assert add(client, h, exam).status_code == 201
    assert [s for _, s in pub.added] == ["STU000003"]
    with db_factory() as db:
        assert db.query(StudentExamAssignment).count() == 3
    assert code(add(client, h, exam)) == (409, "ALREADY_ASSIGNED")
    assert code(add(client, h, exam, "STU000004")) == (404, "NOT_ENROLLED")          # inactive enrollment
    assert code(add(client, h, exam, "STU000099")) == (404, "NOT_ENROLLED")


def test_only_the_institutes_own_admins(client, world, ctx, pa, make_staff, login, db_factory, pub, exam):  # noqa: F811
    deliver(db_factory, pub)
    for who in (make_staff([(Role.SUPER_ADMIN, None, None)])[1], make_staff([(Role.ADMIN, None, None)])[1], ctx["tphy"],
                make_staff([(Role.PROVIDER_ADMIN, world["p2"], None)])[1], make_staff([(Role.BRANCH_ADMIN, world["p1"], world["p1b2"])])[1]):
        assert add(client, login(who), exam).status_code == 403
    assert pub.added == []
    branch_admin = make_staff([(Role.BRANCH_ADMIN, world["p1"], world["p1b1"])])[1]
    assert add(client, login(branch_admin), exam).status_code == 201


def test_refused_when_not_renewed_closed_or_the_student_portal_fails(client, pa, login, db_factory, pub, exam, monkeypatch):  # noqa: F811
    deliver(db_factory, pub)
    h = login(pa)
    with db_factory() as db:
        eid = db.query(Enrollment.enrollment_id).filter(Enrollment.student_id == "STU000003").scalar()
        db.add(EnrollmentAcademicProfile(enrollment_id=eid, class_level="11TH", academic_year="2019-2020"))
        db.commit()
    assert code(add(client, h, exam)) == (409, "NOT_RENEWED")
    with db_factory() as db:
        db.get(EnrollmentAcademicProfile, eid).academic_year = "2099-2100"
        db.commit()
    pub.fail = outbox.TransientPublishError("down")
    assert code(add(client, h, exam)) == (502, "STUDENT_PORTAL_UNAVAILABLE")
    with db_factory() as db:
        assert db.query(StudentExamAssignment).count() == 2                         # nothing was recorded
    # a published version is immutable in PostgreSQL, so move the clock past the exam instead
    monkeypatch.setattr("inst_exam.routes.exams.utcnow", lambda: utcnow() + timedelta(days=30))
    assert code(add(client, h, exam)) == (409, "EXAM_CLOSED")
