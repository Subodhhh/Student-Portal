"""Per-student yearly billing: who is billable, the draft invoice, GST, and issuing.

Flow:  sync_ledger  ->  draft_invoice  ->  issue_invoice
"""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from institute_common.billing_rules import get_billing_settings, today_ist
from institute_common.codes import next_code
from institute_common.core.security import api_error
from institute_common.database import utcnow
from institute_common.models.academics import EnrollmentAcademicProfile
from institute_common.models.ops import InstituteSetting, Invoice, ProviderSubscription, StudentBillingRecord
from institute_common.models.org import Enrollment

PAYMENT_TERM_DAYS = 15
CENT = Decimal("0.01")
ISSUER_FIELDS = ("legal_name", "gstin", "address", "state_code", "sac_code")
RECIPIENT_FIELDS = ("legal_name", "address", "state_code")


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def gst_split(taxable: Decimal, rate: Decimal, same_state: bool) -> dict:
    """Inside one state GST is split into CGST + SGST (half each); between states it is IGST."""
    zero = Decimal("0.00")
    if same_state:
        half = money(taxable * rate / 200)
        return {"cgst": half, "sgst": half, "igst": zero}
    return {"cgst": zero, "sgst": zero, "igst": money(taxable * rate / 100)}


def per_student_subscriptions(db: Session) -> list[ProviderSubscription]:
    return db.scalars(select(ProviderSubscription).where(ProviderSubscription.status == "ACTIVE",
                                                         ProviderSubscription.unit_price.is_not(None))).all()


def sync_ledger(db: Session, sub: ProviderSubscription) -> int:
    """Adds a ledger row for every student of this institute and year that does not have one yet. Returns how many were added.

    A student counts once however many branches or enrollments they have, and stays billed even if later deactivated."""
    # Lock the subscription so two workers (or a worker and a staff click) take turns.
    db.execute(select(ProviderSubscription).where(ProviderSubscription.subscription_id == sub.subscription_id).with_for_update())
    enrolled = select(Enrollment.student_id).join(
        EnrollmentAcademicProfile, EnrollmentAcademicProfile.enrollment_id == Enrollment.enrollment_id).where(
        Enrollment.provider_id == sub.provider_id, EnrollmentAcademicProfile.academic_year == sub.academic_year).distinct()
    billed = set(db.scalars(select(StudentBillingRecord.student_id).where(
        StudentBillingRecord.provider_id == sub.provider_id, StudentBillingRecord.academic_year == sub.academic_year)))
    new = [student_id for student_id in db.scalars(enrolled) if student_id not in billed]
    db.add_all(StudentBillingRecord(provider_id=sub.provider_id, student_id=s, academic_year=sub.academic_year) for s in new)
    db.commit()
    return len(new)


def draft_invoice(db: Session, sub: ProviderSubscription) -> Invoice | None:
    """Puts every not-yet-invoiced student on the institute's ONE open draft for the year. None when there is nothing to bill."""
    db.execute(select(ProviderSubscription).where(ProviderSubscription.subscription_id == sub.subscription_id).with_for_update())
    mine = (StudentBillingRecord.provider_id == sub.provider_id, StudentBillingRecord.academic_year == sub.academic_year)
    unbilled = db.scalars(select(StudentBillingRecord).where(*mine, StudentBillingRecord.invoice_id.is_(None))).all()
    if not unbilled:
        db.commit()
        return None
    inv = db.scalar(select(Invoice).where(Invoice.provider_id == sub.provider_id, Invoice.academic_year == sub.academic_year,
                                          Invoice.status == "DRAFT"))
    if inv is None:
        inv = Invoice(invoice_id=uuid4(), invoice_number=f"DRAFT-{uuid4().hex[:12]}", provider_id=sub.provider_id,
                      subscription_id=sub.subscription_id, academic_year=sub.academic_year, status="DRAFT",
                      amount=sub.unit_price, due_on=today_ist(), created_by=sub.created_by)
        db.add(inv)
        db.flush()
    for row in unbilled:
        row.invoice_id = inv.invoice_id
    db.flush()
    inv.quantity = db.scalar(select(func.count()).select_from(StudentBillingRecord).where(StudentBillingRecord.invoice_id == inv.invoice_id))
    inv.unit_price = sub.unit_price
    inv.amount = money(sub.unit_price * inv.quantity)          # before GST; GST is added when the invoice is issued
    db.commit()
    return inv


def incomplete_enrollments(db: Session, provider_id: UUID) -> list[str]:
    """Students with an ACTIVE enrollment that has no academic year. They are neither billed nor paused, so staff should fix them."""
    return sorted(set(db.scalars(select(Enrollment.student_id).outerjoin(
        EnrollmentAcademicProfile, EnrollmentAcademicProfile.enrollment_id == Enrollment.enrollment_id).where(
        Enrollment.provider_id == provider_id, Enrollment.status == "ACTIVE", EnrollmentAcademicProfile.enrollment_id.is_(None)))))


def _setting(db: Session, scope: str, scope_id: UUID | None, key: str):
    match = InstituteSetting.scope_id == scope_id if scope_id else InstituteSetting.scope_id.is_(None)
    return db.scalar(select(InstituteSetting.value).where(InstituteSetting.scope == scope, match, InstituteSetting.key == key))


def issue_invoice(db: Session, invoice_id: UUID) -> Invoice:
    """DRAFT -> ISSUED: adds GST, takes the next consecutive number, freezes both parties' details, sets the due date."""
    inv = db.scalar(select(Invoice).where(Invoice.invoice_id == invoice_id).with_for_update())
    if inv.status != "DRAFT":
        raise api_error(409, "NOT_A_DRAFT", "Only a draft invoice can be issued.")
    issuer = _setting(db, "PLATFORM", None, "billing.issuer") or {}
    recipient = _setting(db, "PROVIDER", inv.provider_id, "billing.profile") or {}
    rate = get_billing_settings(db, inv.provider_id).gst_rate
    missing = ([f"issuer.{f}" for f in ISSUER_FIELDS if not issuer.get(f)]
               + [f"institute.{f}" for f in RECIPIENT_FIELDS if not recipient.get(f)] + (["gst_rate"] if rate is None else []))
    if missing:
        raise api_error(409, "BILLING_PROFILE_INCOMPLETE", "Fill in before issuing: " + ", ".join(missing))
    taxable = money(inv.unit_price * inv.quantity)
    tax = gst_split(taxable, rate, issuer["state_code"] == recipient["state_code"])
    inv.amount = taxable + sum(tax.values())
    inv.details = {"tax": {"taxable": f"{taxable:.2f}", "rate": f"{rate}", **{k: f"{v:.2f}" for k, v in tax.items()}},
                   "issuer": issuer, "recipient": recipient, "issued_at": utcnow().isoformat()}
    today = today_ist()
    start = today.year if today.month >= 4 else today.year - 1          # Indian financial year starts 1 April
    prefix = f"INV-{start % 100:02d}{(start + 1) % 100:02d}-"
    inv.invoice_number = next_code(db, Invoice.invoice_number, prefix, 5)
    inv.status, inv.due_on = "ISSUED", today + timedelta(days=PAYMENT_TERM_DAYS)
    try:
        db.commit()
    except IntegrityError:          # someone else took the same number at the same moment
        db.rollback()
        raise api_error(409, "NUMBER_TAKEN", "Another invoice was issued at the same moment. Please try again.")
    return inv
