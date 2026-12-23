"""Invoice money: who may see it, what is owed, and how a payment is recorded. Everything that touches a balance goes through here."""
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from institute_common.core import audit
from institute_common.core.roles import GLOBAL_ROLES, ROLE_PERMISSIONS, Role
from institute_common.core.security import Principal, api_error
from institute_common.models.ops import BillingAdjustment, Invoice, PaymentRecord


def may_read_billing(p: Principal, provider_id: UUID) -> bool:
    """Read access to one institute's billing: platform staff, or anyone with billing.read inside that institute.

    Principal.can() is not used because it only lets a Branch Admin through when a branch is named, and an invoice has none."""
    return any("billing.read" in ROLE_PERMISSIONS[Role(a.role)] and (Role(a.role) in GLOBAL_ROLES or a.provider_id == provider_id)
               for a in p.assignments)


def require_billing_read(db: Session, p: Principal, provider_id: UUID) -> None:
    if not may_read_billing(p, provider_id):
        audit.record(db, "authz.denied", "DENIED", actor=p.staff_id, ip=p.ip, provider_id=provider_id,
                     details={"permission": "billing.read"})
        raise api_error(403, "FORBIDDEN", "You do not have permission for this action.")


def load_invoice(db: Session, p: Principal, invoice_id: UUID, perm: str) -> Invoice:
    """The invoice, only if `p` may do `perm` on it. Otherwise 404, so other institutes' invoice ids cannot be discovered."""
    inv = db.get(Invoice, invoice_id)
    if inv is not None:
        allowed = may_read_billing(p, inv.provider_id) if perm == "billing.read" else p.can(perm, provider_id=inv.provider_id)
        if inv.status == "DRAFT" and not p.is_global:
            allowed = False                       # drafts are not yet the institute's business
        if allowed:
            return inv
        audit.record(db, "authz.out_of_scope", "DENIED", actor=p.staff_id, target_type="invoice", target_id=invoice_id,
                     provider_id=inv.provider_id, ip=p.ip)
    raise api_error(404, "NOT_FOUND", "Invoice not found.")


def invoice_view(db: Session, inv: Invoice) -> dict:
    """The invoice with its money worked out: paid, refunded, credited and what is still owed."""
    paid = db.scalar(select(func.coalesce(func.sum(PaymentRecord.amount), 0)).where(PaymentRecord.invoice_id == inv.invoice_id)) or Decimal(0)
    adj = {k: (a or Decimal(0)) for k, a in db.execute(select(BillingAdjustment.kind, func.sum(BillingAdjustment.amount))
                                                      .where(BillingAdjustment.invoice_id == inv.invoice_id).group_by(BillingAdjustment.kind))}
    net_paid = Decimal(paid) - Decimal(adj.get("REFUND", 0))
    balance = Decimal(inv.amount) - net_paid - Decimal(adj.get("CREDIT", 0)) - Decimal(adj.get("WRITE_OFF", 0))
    details = inv.details or {}
    return {"invoice_id": str(inv.invoice_id), "invoice_number": inv.invoice_number, "provider_id": str(inv.provider_id),
            "amount": f"{inv.amount:.2f}", "currency": inv.currency, "due_on": inv.due_on.isoformat(), "status": inv.status,
            "paid": f"{paid:.2f}", "refunded": f"{Decimal(adj.get('REFUND', 0)):.2f}", "net_paid": f"{net_paid:.2f}",
            "credited": f"{Decimal(adj.get('CREDIT', 0)):.2f}", "written_off": f"{Decimal(adj.get('WRITE_OFF', 0)):.2f}",
            "balance": f"{balance:.2f}", "academic_year": inv.academic_year, "quantity": inv.quantity,
            "unit_price": f"{inv.unit_price:.2f}" if inv.unit_price is not None else None, "tax": details.get("tax")}


def recompute_status(db: Session, inv: Invoice) -> None:
    if inv.status in ("VOID", "DRAFT"):
        return
    v = invoice_view(db, inv)
    inv.status = "PAID" if Decimal(v["balance"]) <= 0 else ("PARTIALLY_PAID" if Decimal(v["net_paid"]) > 0 else "ISSUED")


def add_payment(db: Session, inv: Invoice, *, amount: Decimal, method: str, reference: str, key: str, actor: UUID) -> bool:
    """Writes one payment and updates the invoice status, then commits. False when `key` was already used (recorded once only):
    the unique constraint on payment_records.idempotency_key is what guarantees this, even for two requests at the same moment."""
    db.add(PaymentRecord(invoice_id=inv.invoice_id, idempotency_key=key, amount=amount, method=method,
                         external_reference=reference, recorded_by=actor))
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return False
    recompute_status(db, inv)
    db.commit()
    return True
