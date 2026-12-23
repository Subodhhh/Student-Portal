"""Online money in and out. Both the webhook and our own "ask Razorpay" check end in apply_gateway_payment(), so the same
safety checks always run: known order, captured, same amount and currency, recorded once."""
import logging
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from institute_common.core import audit
from institute_common.core.payments import PaymentGatewayError, get_gateway, to_paise
from institute_common.database import utcnow
from institute_common.models.ops import BillingAdjustment, Invoice, PaymentAttempt, RefundRequest
from institute_common.models.staff import StaffRoleAssignment
from inst_operations.services.money import add_payment, invoice_view, recompute_status
from inst_operations.services.notify import deliver

log = logging.getLogger("inst_operations.payments")


def _alert_super_admins(db: Session, title: str, body: str, dedupe: str, provider_id) -> None:
    admins = db.scalars(select(StaffRoleAssignment.staff_id).where(StaffRoleAssignment.role == "SUPER_ADMIN",
                                                                   StaffRoleAssignment.status == "ACTIVE")).all()
    deliver(db, admins, kind="billing.alert", title=title, body=body, dedupe=dedupe, provider_id=provider_id)


def apply_gateway_payment(db: Session, payment: dict, *, ip: str | None = None) -> str:
    """Records a Razorpay payment. Returns APPLIED, DUPLICATE, IGNORED (not captured), UNKNOWN_ORDER or MISMATCH."""
    order_id, payment_id = str(payment.get("order_id") or ""), str(payment.get("id") or "")
    attempt = db.scalar(select(PaymentAttempt).where(PaymentAttempt.order_id == order_id)) if order_id else None
    if attempt is None:
        return "UNKNOWN_ORDER"
    if payment.get("status") != "captured":
        return "IGNORED"
    inv = db.scalar(select(Invoice).where(Invoice.invoice_id == attempt.invoice_id).with_for_update())
    if payment.get("amount") != to_paise(attempt.amount) or payment.get("currency") != "INR" or not payment_id.startswith("pay_"):
        audit.record(db, "billing.payment_mismatch", "DENIED", target_type="invoice", target_id=inv.invoice_id,
                     provider_id=inv.provider_id, ip=ip, details={"order_id": order_id[:64], "payment_id": payment_id[:64]})
        return "MISMATCH"
    attempt.status = "PAID"
    amount, invoice_id, provider_id = attempt.amount, inv.invoice_id, inv.provider_id
    # The key is the gateway's own payment id, so the same payment reported twice is stored once.
    if not add_payment(db, inv, amount=amount, method="ONLINE", reference=payment_id, key=f"rzp:{payment_id}", actor=attempt.created_by):
        return "DUPLICATE"
    audit.record(db, "billing.payment_online", "SUCCESS", target_type="invoice", target_id=invoice_id, provider_id=provider_id,
                 ip=ip, details={"amount": str(amount), "payment_id": payment_id[:64]})
    if Decimal(invoice_view(db, inv)["balance"]) < 0:          # money is never thrown away: keep it and ask for a refund
        _alert_super_admins(db, "Over-payment received", f"Invoice {inv.invoice_number} was paid more than it owed.",
                            f"overpay:{payment_id}", provider_id)
    return "APPLIED"


def check_attempt(db: Session, attempt: PaymentAttempt) -> str:
    """Asks Razorpay what happened to this order and records anything captured. Used after checkout and by the worker."""
    gateway = get_gateway()
    if gateway is None:
        return "IGNORED"
    result = "IGNORED"
    for payment in gateway.order_payments(attempt.order_id):
        outcome = apply_gateway_payment(db, {**payment, "order_id": attempt.order_id})
        if outcome in ("APPLIED", "DUPLICATE", "MISMATCH"):
            result = outcome
    return result


def reconcile(db: Session) -> int:
    """Safety net for a webhook that never arrived: check open orders older than 30 minutes; give up on them after 7 days
    (a late webhook is still accepted)."""
    now, applied = utcnow(), 0
    stale = db.scalars(select(PaymentAttempt).where(PaymentAttempt.status == "CREATED",
                                                    PaymentAttempt.created_at < now - timedelta(minutes=30))).all()
    for attempt in stale:
        try:
            outcome = check_attempt(db, attempt)
        except PaymentGatewayError:
            log.warning("could not check payment attempt %s", attempt.attempt_id)
            continue
        applied += outcome == "APPLIED"
        if outcome == "IGNORED" and attempt.created_at < now - timedelta(days=7):
            attempt.status = "EXPIRED"
            db.commit()
    return applied


def finish_refund(db: Session, request: RefundRequest, *, succeeded: bool) -> None:
    """Closes an approved refund. On success the invoice gets one REFUND adjustment (its key stops a second one)."""
    db.flush()            # keep the caller's unsaved bank reference, then re-read the row as it is once we hold the lock
    request = db.scalar(select(RefundRequest).where(RefundRequest.request_id == request.request_id).with_for_update()
                        .execution_options(populate_existing=True))
    if request.status not in ("PROCESSING", "MANUAL"):
        db.commit()
        return
    inv = db.scalar(select(Invoice).where(Invoice.invoice_id == request.invoice_id).with_for_update())
    request.status = "PROCESSED" if succeeded else "FAILED"
    if succeeded:
        db.add(BillingAdjustment(invoice_id=inv.invoice_id, idempotency_key=f"refund:{request.request_id}", kind="REFUND",
                                 amount=request.amount, reason=request.reason, actor_staff_id=request.decided_by))
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return
    recompute_status(db, inv)
    db.commit()
    audit.record(db, "billing.refund", "SUCCESS" if succeeded else "FAILURE", actor=request.decided_by, target_type="invoice",
                 target_id=inv.invoice_id, provider_id=inv.provider_id, reason=request.reason, details={"amount": str(request.amount)})
    if not succeeded:
        _alert_super_admins(db, "Refund failed", f"A refund on invoice {inv.invoice_number} failed at the gateway.",
                            f"refund-failed:{request.request_id}", inv.provider_id)
