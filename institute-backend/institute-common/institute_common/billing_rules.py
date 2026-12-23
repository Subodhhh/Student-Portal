"""Academic-year and renewal rules, shared by the operations service (billing, renewals) and the exam service (pause).

Words used here:
  academic year  a label such as "2026-2027". It ENDS in the second year, on the "year end" day (default 31 March).
  grace days     how long after the year end a student may still be given new tests (default 90).
  paused         a student who was not renewed in time: left out of NEWLY generated tests. Nothing is deleted or deactivated.
"""
import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from institute_common.database import utcnow
from institute_common.models.academics import EnrollmentAcademicProfile
from institute_common.models.ops import InstituteSetting
from institute_common.models.org import Enrollment

DEFAULT_YEAR_END = "03-31"      # month-day
DEFAULT_GRACE_DAYS = 90

# Current class -> (class next year, ticked by default on the renewal screen).
NEXT_CLASS = {
    "6TH": ("7TH", True), "7TH": ("8TH", True), "8TH": ("9TH", True), "9TH": ("10TH", True), "10TH": ("11TH", True),
    "11TH": ("12TH", True), "12TH": ("DROPPER", False), "DROPPER": ("DROPPER", False), "OTHER": ("OTHER", False),
}


def today_ist() -> date:
    """Today's date in India. Due dates and year ends are Indian calendar dates, the database stores UTC."""
    return (utcnow() + timedelta(hours=5, minutes=30)).date()


def next_year(label: str) -> str:
    """"2026-2027" -> "2027-2028"."""
    start = int(label[:4])
    return f"{start + 1}-{start + 2}"


def year_end_date(label: str, month_day: str = DEFAULT_YEAR_END) -> date:
    """The last day of an academic year. A day the month does not have (29 Feb) becomes the month's last day."""
    year = int(label[5:])
    month, day = (int(part) for part in month_day.split("-"))
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


@dataclass
class BillingSettings:
    year_end: str               # "MM-DD"
    grace_days: int
    pause_exempt: bool          # True: this institute's students are never paused
    gst_rate: Decimal | None    # percent; None until the platform sets it (invoices cannot be issued without it)


def get_billing_settings(db: Session, provider_id: UUID) -> BillingSettings:
    """Platform-wide values with this institute's own values on top."""
    rows = db.scalars(select(InstituteSetting).where(
        InstituteSetting.key.like("billing.%"),
        (InstituteSetting.scope == "PLATFORM") | ((InstituteSetting.scope == "PROVIDER") & (InstituteSetting.scope_id == provider_id)),
    )).all()
    values = {r.key: r.value for r in sorted(rows, key=lambda r: r.scope)}      # "PLATFORM" sorts first, "PROVIDER" overrides
    rate = values.get("billing.gst_rate")
    return BillingSettings(
        year_end=values.get("billing.academic_year_end") or DEFAULT_YEAR_END,
        grace_days=values["billing.pause_grace_days"] if values.get("billing.pause_grace_days") is not None else DEFAULT_GRACE_DAYS,
        pause_exempt=bool(values.get("billing.pause_exempt")),
        gst_rate=Decimal(rate) if rate is not None else None,
    )


def pause_date(label: str, settings: BillingSettings) -> date:
    """The last day a student of this academic year may still get new tests."""
    return year_end_date(label, settings.year_end) + timedelta(days=settings.grace_days)


def paused_student_ids(db: Session, provider_id: UUID, student_ids, *, today: date | None = None) -> set[str]:
    """Which of these students are paused at this institute (student_ids=None: every student of the institute).

    Paused = the student has at least one ACTIVE enrollment and EVERY one of them belongs to an academic year that is past its
    pause date. An enrollment without an academic profile never counts as past (we do not know its year)."""
    ids = None if student_ids is None else list(set(student_ids))
    if ids == []:
        return set()
    settings = get_billing_settings(db, provider_id)
    if settings.pause_exempt:
        return set()
    today = today or today_ist()
    lapsed: dict[str, bool] = {}
    query = (select(Enrollment.student_id, EnrollmentAcademicProfile.academic_year)
             .outerjoin(EnrollmentAcademicProfile, EnrollmentAcademicProfile.enrollment_id == Enrollment.enrollment_id)
             .where(Enrollment.provider_id == provider_id, Enrollment.status == "ACTIVE"))
    if ids is not None:
        query = query.where(Enrollment.student_id.in_(ids))
    for student_id, year in db.execute(query):
        is_past = bool(year) and today > pause_date(year, settings)
        lapsed[student_id] = lapsed.get(student_id, True) and is_past
    return {student_id for student_id, past in lapsed.items() if past}
