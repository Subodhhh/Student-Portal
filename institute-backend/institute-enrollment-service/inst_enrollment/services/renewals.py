"""Creates next year's enrollments when platform staff confirm a renewal (called by the operations service)."""
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from institute_common.billing_rules import next_year
from institute_common.models.academics import EnrollmentAcademicProfile, EnrollmentBatchSubject
from institute_common.models.org import Batch, Branch, Enrollment, EnrollmentBatch
from inst_enrollment.routes.enrollments import _event, create_enrollment


def renew_students(db: Session, *, provider_id: UUID, to_year: str, actor: UUID, students: list[tuple[str, str]]) -> dict:
    """`students` is [(student_id, class for the new year)]. The old enrollment is closed, never rewritten, and the new one
    keeps the branch, batches and chosen subjects. Students already enrolled for `to_year` are left alone (safe to retry)."""
    renewed: dict[str, str] = {}
    skipped: dict[str, str] = {}
    for student_id, class_level in students:
        rows = db.execute(select(Enrollment, EnrollmentAcademicProfile)
                          .join(EnrollmentAcademicProfile, EnrollmentAcademicProfile.enrollment_id == Enrollment.enrollment_id)
                          .where(Enrollment.provider_id == provider_id, Enrollment.student_id == student_id)
                          .order_by(Enrollment.enrolled_at)).all()
        if any(profile.academic_year == to_year for _e, profile in rows):
            skipped[student_id] = "ALREADY_RENEWED"
            continue
        current = [(e, profile) for e, profile in rows if e.status == "ACTIVE" and next_year(profile.academic_year) == to_year]
        if not current:
            skipped[student_id] = "NO_ACTIVE_ENROLLMENT"
            continue
        for old, profile in current:          # a student can be active in more than one branch
            if db.get(Branch, old.branch_id).status != "ACTIVE":
                skipped[student_id] = "BRANCH_INACTIVE"
                continue
            batches = []
            for link in db.scalars(select(EnrollmentBatch).join(Batch, Batch.batch_id == EnrollmentBatch.batch_id)
                                   .where(EnrollmentBatch.enrollment_id == old.enrollment_id, Batch.status == "ACTIVE")):
                subjects = list(db.scalars(select(EnrollmentBatchSubject.subject_id).where(
                    EnrollmentBatchSubject.enrollment_batch_id == link.enrollment_batch_id)))
                batches.append((link.batch_id, subjects or None))
            old.status = "INACTIVE"
            _event(db, old, "RENEWED_OUT", actor)
            db.flush()
            new = create_enrollment(db, provider_id=provider_id, branch_id=old.branch_id, student_id=student_id, batches=batches,
                                    class_level=class_level, academic_year=to_year,
                                    other=profile.other_class_description if class_level == "OTHER" else None, actor=actor)
            _event(db, new, "RENEWED_IN", actor)
            renewed[student_id] = new.enrollment_id
            skipped.pop(student_id, None)
    db.commit()
    return {"renewed": renewed, "skipped": skipped}
