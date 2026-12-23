"""Refunds need two people: one files the request, a Super Admin who is NOT that person approves it."""
from datetime import timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from institute_common.core import audit
from institute_common.core.payments import PaymentGatewayError, get_gateway, to_paise
from institute_common.core.security import Principal, api_error, get_principal
from institute_common.database import get_db, utcnow
from institute_common.models.ops import Invoice, PaymentRecord, RefundRequest
from institute_common.util import Strict, need_reason
from inst_operations.routes.billing_setup import require_platform
from inst_operations.services import payments
from inst_operations.services.money import invoice_view

router = APIRouter(prefix="/api/v1", tags=["Refunds"])

ONLINE_REFUND_DAYS = 180          # Razorpay cannot refund payments older than about six months


class RefundIn(Strict):
    payment_id: UUID
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    reason: str = Field(max_length=1000)


class CompleteIn(Strict):
    reference: str = Field(min_length=3, max_length=120)        # the bank transfer reference


def _view(db: Session, r: RefundRequest) -> dict:
    inv = db.get(Invoice, r.invoice_id)
    return {"request_id": str(r.request_id), "invoice_id": str(r.invoice_id), "invoice_number": inv.invoice_number,
            "provider_id": str(inv.provider_id), "payment_id": str(r.payment_id), "amount": f"{r.amount:.2f}", "reason": r.reason,
            "status": r.status, "requested_by": str(r.requested_by), "created_at": r.created_at.isoformat(), "reference": r.reference}


def _locked(db: Session, request_id: UUID) -> RefundRequest:
    """The request, locked until commit, so two approvals at once cannot both act."""
    request = db.scalar(select(RefundRequest).where(RefundRequest.request_id == request_id).with_for_update())
    if request is None:
        raise api_error(404, "NOT_FOUND", "Refund request not found.")
    return request


@router.post("/invoices/{invoice_id}/refund-requests", status_code=201)
def request_refund(invoice_id: UUID, body: RefundIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_platform(db, p, "billing.refund_request")
    inv = db.scalar(select(Invoice).where(Invoice.invoice_id == invoice_id).with_for_update())
    payment = db.get(PaymentRecord, body.payment_id)
    if inv is None or payment is None or payment.invoice_id != invoice_id:
        raise api_error(404, "NOT_FOUND", "Payment not found on this invoice.")
    reason = need_reason(body.reason)
    # Money already promised back must be counted, or two requests could together refund more than was paid.
    live = RefundRequest.status.not_in(("REJECTED", "FAILED"))
    on_payment = db.scalar(select(func.coalesce(func.sum(RefundRequest.amount), 0)).where(RefundRequest.payment_id == body.payment_id, live))
    waiting = db.scalar(select(func.coalesce(func.sum(RefundRequest.amount), 0)).where(
        RefundRequest.invoice_id == invoice_id, live, RefundRequest.status != "PROCESSED"))
    if body.amount > payment.amount - Decimal(on_payment) or body.amount > Decimal(invoice_view(db, inv)["net_paid"]) - Decimal(waiting):
        raise api_error(409, "REFUND_TOO_LARGE", "The amount is more than what can still be refunded.")
    request = RefundRequest(invoice_id=invoice_id, payment_id=body.payment_id, amount=body.amount, reason=reason, requested_by=p.staff_id)
    db.add(request)
    db.commit()
    audit.record(db, "billing.refund_request", "SUCCESS", actor=p.staff_id, target_type="invoice", target_id=invoice_id,
                 provider_id=inv.provider_id, ip=p.ip, reason=reason, details={"amount": str(body.amount)})
    return _view(db, request)


@router.get("/refund-requests")
def list_refunds(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_platform(db, p, "billing.refund_request")
    return [_view(db, r) for r in db.scalars(select(RefundRequest).order_by(RefundRequest.created_at.desc()).limit(200))]


@router.post("/refund-requests/{request_id}/approve")
def approve(request_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_platform(db, p, "billing.refund")               # Super Admin only
    request = _locked(db, request_id)
    # PROCESSING without a reference = an earlier gateway call got no clear answer; approving again retries it safely.
    retry = request.status == "PROCESSING" and request.reference is None
    if request.status != "PENDING" and not retry:
        raise api_error(409, "ALREADY_DECIDED", "This refund request was already decided.")
    payment = db.get(PaymentRecord, request.payment_id)
    gateway = get_gateway()
    online = payment.method == "ONLINE" and gateway is not None and payment.created_at > utcnow() - timedelta(days=ONLINE_REFUND_DAYS)
    if retry and not online:        # the first call may have moved the money, so never fall back to paying by hand
        raise api_error(409, "CHECK_GATEWAY", "Online refunds are not available. Check this refund in the Razorpay dashboard.")
    request.status = "PROCESSING" if online else "MANUAL"
    request.decided_by, request.decided_at = p.staff_id, utcnow()
    db.commit()                                              # saved BEFORE money moves
    audit.record(db, "billing.refund_approve", "SUCCESS", actor=p.staff_id, target_type="invoice", target_id=request.invoice_id,
                 ip=p.ip,
                 details={"amount": str(request.amount), "online": online, "own_request": request.requested_by == p.staff_id})
    if online:
        try:
            refund_id, status = gateway.refund(payment.external_reference, to_paise(request.amount), str(request.request_id))
        except PaymentGatewayError as exc:
            if exc.refused:                                  # Razorpay said no: nothing was refunded
                payments.finish_refund(db, request, succeeded=False)
            raise api_error(502, "GATEWAY_UNAVAILABLE", str(exc))
        request.reference = refund_id
        db.commit()
        if status == "processed":                            # otherwise the refund webhook closes it
            payments.finish_refund(db, request, succeeded=True)
    db.refresh(request)
    return _view(db, request)


@router.post("/refund-requests/{request_id}/reject")
def reject(request_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_platform(db, p, "billing.refund")
    request = _locked(db, request_id)
    if request.status != "PENDING":
        raise api_error(409, "ALREADY_DECIDED", "This refund request was already decided.")
    request.status, request.decided_by, request.decided_at = "REJECTED", p.staff_id, utcnow()
    db.commit()
    audit.record(db, "billing.refund_reject", "SUCCESS", actor=p.staff_id, target_type="invoice", target_id=request.invoice_id, ip=p.ip)
    return _view(db, request)


@router.post("/refund-requests/{request_id}/manual-complete")
def manual_complete(request_id: UUID, body: CompleteIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """For offline or old payments: record the bank reference once the money has been sent back by hand."""
    require_platform(db, p, "billing.refund")
    request = _locked(db, request_id)
    if request.status != "MANUAL":
        raise api_error(409, "NOT_MANUAL", "Only an approved manual refund can be completed.")
    request.reference = body.reference
    payments.finish_refund(db, request, succeeded=True)
    db.refresh(request)
    return _view(db, request)
