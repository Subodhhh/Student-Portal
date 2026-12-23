"""Fee status of each student, worked out from the ledger and the invoices (nothing extra is stored).

An institute pays invoices, not students. Payments are counted against the students of an invoice in the order they were added,
and a student shows PAID only when their whole share is covered."""
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from institute_common.clients.student_client import StudentClient, StudentServiceError, get_student_client
from institute_common.core.security import Principal, api_error, get_principal
from institute_common.database import get_db
from institute_common.models.academics import EnrollmentAcademicProfile
from institute_common.models.ops import Invoice, PaymentRecord, StudentBillingRecord
from institute_common.models.org import Enrollment, Provider
from inst_operations.services.billing import money
from inst_operations.services.invoice_pdf import lines_to_pdf
from inst_operations.services.money import invoice_view, require_billing_read

router = APIRouter(prefix="/api/v1", tags=["Student fees"])

YEAR = r"^[0-9]{4}-[0-9]{4}$"


def _rows(db: Session, provider_id: UUID, academic_year: str, branches: set[UUID] | None) -> list[dict]:
    records = db.scalars(select(StudentBillingRecord).where(
        StudentBillingRecord.provider_id == provider_id, StudentBillingRecord.academic_year == academic_year)
        .order_by(StudentBillingRecord.created_at, StudentBillingRecord.student_id)).all()
    by_invoice: dict = {}
    for record in records:
        by_invoice.setdefault(record.invoice_id, []).append(record)
    fees: dict[str, dict] = {}
    for invoice_id, group in by_invoice.items():
        inv = db.get(Invoice, invoice_id) if invoice_id else None
        if inv is None or inv.status in ("DRAFT", "VOID"):
            for record in group:
                fees[record.student_id] = {"fee": None, "status": "NOT_INVOICED", "invoice_number": None}
            continue
        available = Decimal(invoice_view(db, inv)["net_paid"])
        last_payment = db.scalar(select(PaymentRecord).where(PaymentRecord.invoice_id == invoice_id)
                                 .order_by(PaymentRecord.created_at.desc()).limit(1))
        share, used = money(inv.amount / len(group)), Decimal(0)
        for position, record in enumerate(group, start=1):
            fee = share if position < len(group) else inv.amount - share * (len(group) - 1)      # last one takes the remainder
            used += fee
            paid = inv.status == "PAID" or used <= available
            fees[record.student_id] = {
                "fee": f"{fee:.2f}", "status": "PAID" if paid else "AWAITING_PAYMENT", "invoice_number": inv.invoice_number,
                "paid_on": last_payment.created_at.date().isoformat() if paid and last_payment else None,
                "payment_method": last_payment.method if paid and last_payment else None,
                "payment_reference": last_payment.external_reference if paid and last_payment else None}
    # Where each student studies that year (their newest enrollment of the year).
    places = {}
    for student_id, branch_id, class_level in db.execute(
            select(Enrollment.student_id, Enrollment.branch_id, EnrollmentAcademicProfile.class_level)
            .join(EnrollmentAcademicProfile, EnrollmentAcademicProfile.enrollment_id == Enrollment.enrollment_id)
            .where(Enrollment.provider_id == provider_id, EnrollmentAcademicProfile.academic_year == academic_year)
            .order_by(Enrollment.enrolled_at)):
        places[student_id] = (branch_id, class_level)
    mine = None if branches is None else set(db.scalars(select(Enrollment.student_id).where(
        Enrollment.provider_id == provider_id, Enrollment.status == "ACTIVE", Enrollment.branch_id.in_(branches))))
    out = []
    for record in records:
        if mine is not None and record.student_id not in mine:
            continue
        branch_id, class_level = places.get(record.student_id, (None, None))
        out.append({"student_id": record.student_id, "academic_year": academic_year, "class_level": class_level,
                    "branch_id": str(branch_id) if branch_id else None, **fees[record.student_id]})
    return out


def _with_names(sc: StudentClient, rows: list[dict]) -> list[dict]:
    """Names come from the Student service; without it the screen still works with student ids."""
    try:
        names = sc.get_many([r["student_id"] for r in rows]) if rows else {}
    except StudentServiceError:
        names = {}
    for r in rows:
        s = names.get(r["student_id"])
        r["name"] = f"{s.first_name} {s.last_name}".strip() if s else None
    return rows


@router.get("/providers/{provider_id}/student-fees")
def student_fees(provider_id: UUID, academic_year: str = Query(pattern=YEAR), branch_id: UUID | None = None,
                 status: str | None = Query(default=None, pattern="^(PAID|AWAITING_PAYMENT|NOT_INVOICED)$"),
                 q: str | None = Query(default=None, max_length=20), page: int = Query(default=1, ge=1),
                 page_size: int = Query(default=25, ge=1, le=100),
                 p: Principal = Depends(get_principal), db: Session = Depends(get_db),
                 sc: StudentClient = Depends(get_student_client)):
    require_billing_read(db, p, provider_id)
    rows = _rows(db, provider_id, academic_year, p.scope_branch_ids("billing.read", provider_id))
    rows = [r for r in rows if (not branch_id or r["branch_id"] == str(branch_id)) and (not status or r["status"] == status)
            and (not q or q.upper() in r["student_id"])]
    items = _with_names(sc, rows[(page - 1) * page_size: page * page_size])
    return {"items": items, "total": len(rows), "page": page, "page_size": page_size}


@router.get("/providers/{provider_id}/students/{student_id}/receipt.pdf")
def receipt(provider_id: UUID, student_id: str, academic_year: str = Query(pattern=YEAR),
            p: Principal = Depends(get_principal), db: Session = Depends(get_db), sc: StudentClient = Depends(get_student_client)):
    require_billing_read(db, p, provider_id)
    rows = [r for r in _rows(db, provider_id, academic_year, p.scope_branch_ids("billing.read", provider_id))
            if r["student_id"] == student_id]
    if not rows or rows[0]["status"] != "PAID":
        raise api_error(404, "NOT_FOUND", "No paid fee for this student and year.")
    row = _with_names(sc, rows)[0]
    pdf = lines_to_pdf("FEE RECEIPT", [
        f"Institute: {db.get(Provider, provider_id).name}", f"Student: {row['name'] or ''} ({row['student_id']})",
        f"Academic year: {academic_year}", f"Fee (including GST): INR {row['fee']}", f"Invoice: {row['invoice_number']}",
        f"Paid on: {row['paid_on']}     Method: {row['payment_method']}", f"Reference: {row['payment_reference']}"])
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="receipt-{academic_year}.pdf"'})
