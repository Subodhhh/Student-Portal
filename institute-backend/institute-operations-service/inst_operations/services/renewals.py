"""Who is due for renewal at an institute. Read-only; the enrollments themselves are written by the enrollment service."""
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from institute_common.billing_rules import NEXT_CLASS, get_billing_settings, next_year, pause_date, year_end_date
from institute_common.models.academics import EnrollmentAcademicProfile
from institute_common.models.org import Enrollment

BANNER_DAYS = 60        # the dashboard question starts this many days before the year ends, and has no end date


def candidates(db: Session, provider_id: UUID, academic_year: str, branch_ids: set[UUID] | None = None) -> list[dict]:
    """Active students of `academic_year` who have no enrollment for the year after it. `branch_ids` limits a Branch Admin."""
    enrolled = (select(Enrollment.student_id, Enrollment.branch_id, EnrollmentAcademicProfile.class_level)
                .join(EnrollmentAcademicProfile, EnrollmentAcademicProfile.enrollment_id == Enrollment.enrollment_id)
                .where(Enrollment.provider_id == provider_id))
    renewed = set(db.scalars(select(Enrollment.student_id).join(
        EnrollmentAcademicProfile, EnrollmentAcademicProfile.enrollment_id == Enrollment.enrollment_id).where(
        Enrollment.provider_id == provider_id, EnrollmentAcademicProfile.academic_year == next_year(academic_year))))
    query = enrolled.where(Enrollment.status == "ACTIVE", EnrollmentAcademicProfile.academic_year == academic_year)
    if branch_ids is not None:
        query = query.where(Enrollment.branch_id.in_(branch_ids))
    out: dict[str, dict] = {}
    for student_id, branch_id, class_level in db.execute(query.order_by(Enrollment.student_id, Enrollment.enrolled_at)):
        if student_id not in renewed:
            to_class, selected = NEXT_CLASS.get(class_level, ("OTHER", False))
            out[student_id] = {"student_id": student_id, "branch_id": str(branch_id), "class_level": class_level,
                               "to_class": to_class, "selected": selected}
    return list(out.values())


def due_years(db: Session, provider_id: UUID, today: date, branch_ids: set[UUID] | None = None) -> list[dict]:
    """The years the institute should be asked about now: ending within 60 days (or already over) and still with students."""
    settings = get_billing_settings(db, provider_id)
    years = db.scalars(select(EnrollmentAcademicProfile.academic_year).join(
        Enrollment, Enrollment.enrollment_id == EnrollmentAcademicProfile.enrollment_id).where(
        Enrollment.provider_id == provider_id, Enrollment.status == "ACTIVE").distinct())
    out = []
    for year in sorted(y for y in years if y):
        ends = year_end_date(year, settings.year_end)
        if today < ends - timedelta(days=BANNER_DAYS):
            continue
        students = candidates(db, provider_id, year, branch_ids)
        if students:
            paused_from = pause_date(year, settings)
            out.append({"academic_year": year, "next_year": next_year(year), "year_end": ends.isoformat(),
                        "days_to_year_end": (ends - today).days, "pause_date": paused_from.isoformat(),
                        "candidates": len(students), "paused_count": len(students) if today > paused_from and not settings.pause_exempt else 0})
    return out
