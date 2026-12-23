"""Pay an invoice online with Razorpay, and receive Razorpay's webhook.

The browser only ever receives an order id and the PUBLIC key id. It never sends an amount, and nothing it says is treated
as proof of payment."""
import json
import logging
from datetime import timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from institute_common.config import settings
from institute_common.core import audit
from institute_common.core.payments import PaymentGatewayError, get_gateway, to_paise, valid_webhook_signature
from institute_common.core.security import Principal, api_error, client_ip, get_principal
from institute_common.database import get_db, utcnow
from institute_common.models.ops import PaymentAttempt, RefundRequest
from institute_common.util import Strict
from inst_operations.services import payments
from inst_operations.services.money import invoice_view, load_invoice

router = APIRouter(prefix="/api/v1", tags=["Online payments"])
log = logging.getLogger("inst_operations.webhook")

MAX_WEBHOOK_BYTES = 64 * 1024
MAX_ORDERS_PER_15_MIN = 10


class Nothing(Strict):
    """An empty body. Any field (an "amount", say) is rejected with 422."""


def _gateway_or_503():
    gateway = get_gateway()
    if gateway is None:
        raise api_error(503, "ONLINE_PAYMENT_DISABLED", "Online payment is not switched on.")
    return gateway


def _order_view(attempt: PaymentAttempt) -> dict:
    return {"attempt_id": str(attempt.attempt_id), "order_id": attempt.order_id, "key_id": settings.razorpay_key_id,
            "amount": to_paise(attempt.amount), "currency": "INR", "status": attempt.status}


def _open_attempt(db: Session, invoice_id: UUID) -> PaymentAttempt | None:
    return db.scalar(select(PaymentAttempt).where(PaymentAttempt.invoice_id == invoice_id, PaymentAttempt.status == "CREATED"))


@router.post("/invoices/{invoice_id}/pay-online")
def pay_online(invoice_id: UUID, body: Nothing | None = None, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    inv = load_invoice(db, p, invoice_id, "billing.pay")
    gateway = _gateway_or_503()
    balance = Decimal(invoice_view(db, inv)["balance"])
    if inv.status not in ("ISSUED", "PARTIALLY_PAID") or balance <= 0:
        raise api_error(409, "NOTHING_TO_PAY", "This invoice has nothing to pay.")
    attempt = _open_attempt(db, invoice_id)
    if attempt is not None and attempt.amount == balance:
        return _order_view(attempt)                                 # a second click gets the same order
    recent = db.scalar(select(func.count()).select_from(PaymentAttempt).where(
        PaymentAttempt.invoice_id == invoice_id, PaymentAttempt.created_at > utcnow() - timedelta(minutes=15)))
    if recent >= MAX_ORDERS_PER_15_MIN:
        raise api_error(429, "TOO_MANY_ATTEMPTS", "Too many payment attempts. Please wait a few minutes.")
    if attempt is not None:                                          # the balance changed since that order was made
        attempt.status = "EXPIRED"
        db.commit()
    number, provider_id = inv.invoice_number, inv.provider_id
    try:
        order_id = gateway.create_order(to_paise(balance), number)
    except PaymentGatewayError as exc:
        raise api_error(502, "GATEWAY_UNAVAILABLE", str(exc))
    attempt = PaymentAttempt(invoice_id=invoice_id, order_id=order_id, amount=balance, created_by=p.staff_id)
    db.add(attempt)
    try:
        db.commit()
    except IntegrityError:                                           # two clicks at once: use the one that won
        db.rollback()
        return _order_view(_open_attempt(db, invoice_id))
    audit.record(db, "billing.payment_start", "SUCCESS", actor=p.staff_id, target_type="invoice", target_id=invoice_id,
                 provider_id=provider_id, ip=p.ip, details={"amount": str(balance), "order_id": order_id})
    return _order_view(attempt)


@router.post("/payment-attempts/{attempt_id}/check")
def check(attempt_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Called after checkout closes: our server asks Razorpay directly, so a slow or missing webhook does not matter."""
    attempt = db.get(PaymentAttempt, attempt_id)
    if attempt is None:
        raise api_error(404, "NOT_FOUND", "Payment attempt not found.")
    load_invoice(db, p, attempt.invoice_id, "billing.pay")
    _gateway_or_503()
    if attempt.status != "PAID":
        try:
            payments.check_attempt(db, attempt)
        except PaymentGatewayError as exc:
            raise api_error(502, "GATEWAY_UNAVAILABLE", str(exc))
    db.refresh(attempt)
    return {"status": attempt.status, "invoice": invoice_view(db, load_invoice(db, p, attempt.invoice_id, "billing.read"))}


# ------------------------------------------------------------------ webhook (no login: the signature is the proof)

@router.post("/payments/razorpay/webhook")
async def webhook(request: Request, db: Session = Depends(get_db)):
    if not settings.razorpay_webhook_secret:
        raise api_error(503, "ONLINE_PAYMENT_DISABLED", "Online payment is not switched on.")
    raw = bytearray()
    async for chunk in request.stream():                 # stop reading as soon as the body is too big
        raw += chunk
        if len(raw) > MAX_WEBHOOK_BYTES:
            raise api_error(413, "TOO_LARGE", "Body too large.")
    return await run_in_threadpool(_handle, db, bytes(raw), request.headers.get("x-razorpay-signature"), client_ip(request))


def _entity(event: dict, name: str) -> dict:
    """event["payload"][name]["entity"], or {} for anything shaped differently."""
    node = event
    for key in ("payload", name, "entity"):
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else {}


def _handle(db: Session, raw: bytes, signature: str | None, ip: str) -> dict:
    # Check the signature on the exact bytes BEFORE reading them as JSON.
    if not valid_webhook_signature(raw, signature, settings.razorpay_webhook_secret):
        audit.record(db, "billing.webhook_bad_signature", "DENIED", ip=ip)
        raise api_error(400, "INVALID_SIGNATURE", "Invalid signature.")
    try:
        event = json.loads(raw)
        name = event.get("event")
    except (ValueError, AttributeError):
        raise api_error(400, "INVALID_BODY", "Invalid body.")
    # Repeats of an event are harmless: payments are unique by gateway payment id, refunds by request.
    outcome = "IGNORED"
    if name in ("payment.captured", "order.paid"):
        outcome = payments.apply_gateway_payment(db, _entity(event, "payment"), ip=ip)
    elif name in ("refund.processed", "refund.failed"):
        outcome = _refund_event(db, _entity(event, "refund"), succeeded=name == "refund.processed")
    if outcome in ("UNKNOWN_ORDER", "MISMATCH"):
        log.warning("webhook %s: %s", name, outcome)
    return {"status": outcome}                            # 200 for everything signed, so Razorpay stops retrying


def _refund_event(db: Session, refund: dict, *, succeeded: bool) -> str:
    notes = refund.get("notes")
    try:
        request = db.get(RefundRequest, UUID(str(notes.get("request_id")))) if isinstance(notes, dict) else None
    except ValueError:
        request = None
    if request is None or refund.get("amount") != to_paise(request.amount):
        return "UNKNOWN_REFUND"
    payments.finish_refund(db, request, succeeded=succeeded)
    return "APPLIED"
