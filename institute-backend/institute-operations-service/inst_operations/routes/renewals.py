"""Renewal: the institute ASKS to continue students; platform staff CONFIRM. Nothing changes until confirmation."""
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from institute_common.billing_rules import NEXT_CLASS, next_year, today_ist
from institute_common.core import audit
from institute_common.core.security import Principal, api_error, get_principal
from institute_common.database import get_db, utcnow
from institute_common.internal_http import InternalServiceError, peer
from institute_common.models.ops import ProviderSubscription, RenewalRequest
from institute_common.util import Strict, need_reason
from inst_operations.routes.billing_setup import require_platform
from inst_operations.services import billing, renewals
from inst_operations.services.money import require_billing_read

router = APIRouter(prefix="/api/v1", tags=["Renewals"])


class StudentIn(Strict):
    student_id: str = Field(min_length=1, max_length=20)
    class_level: str = Field(max_length=12)


class RequestIn(Strict):
    academic_year: str = Field(pattern=r"^[0-9]{4}-[0-9]{4}$")          # the year that is ENDING
    students: list[StudentIn] = Field(min_length=1, max_length=5000)


class ConfirmIn(Strict):
    students: list[StudentIn] | None = None          # staff may drop students or change their class


class RejectIn(Strict):
    note: str = Field(max_length=1000)


def _view(r: RenewalRequest) -> dict:
    return {"request_id": str(r.request_id), "provider_id": str(r.provider_id), "academic_year": r.academic_year, "status": r.status,
            "students": r.students, "created_at": r.created_at.isoformat(), "note": r.note}


@router.get("/providers/{provider_id}/renewals/due")
def due(provider_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_billing_read(db, p, provider_id)
    return renewals.due_years(db, provider_id, today_ist(), p.scope_branch_ids("billing.read", provider_id))


@router.get("/providers/{provider_id}/renewals/candidates")
def candidates(provider_id: UUID, academic_year: str = Query(pattern=r"^[0-9]{4}-[0-9]{4}$"),
               p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_billing_read(db, p, provider_id)
    return renewals.candidates(db, provider_id, academic_year, p.scope_branch_ids("billing.read", provider_id))


@router.post("/providers/{provider_id}/renewal-requests", status_code=201)
def submit(provider_id: UUID, body: RequestIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    p.require(db, "billing.renewal_request", provider_id=provider_id)
    eligible = {c["student_id"] for c in renewals.candidates(db, provider_id, body.academic_year)}
    waiting = {s["student_id"] for r in db.scalars(select(RenewalRequest).where(
        RenewalRequest.provider_id == provider_id, RenewalRequest.status == "PENDING")) for s in r.students}
    ids = [s.student_id for s in body.students]
    if len(set(ids)) != len(ids) or not set(ids) <= eligible or set(ids) & waiting:
        raise api_error(422, "INVALID_STUDENTS", "Some students are repeated, not due for renewal, or already in a pending request.")
    if any(s.class_level not in NEXT_CLASS for s in body.students):
        raise api_error(422, "INVALID_CLASS", "Unknown class.")
    request = RenewalRequest(provider_id=provider_id, academic_year=next_year(body.academic_year), requested_by=p.staff_id,
                             students=[s.model_dump() for s in body.students])
    db.add(request)
    db.commit()
    audit.record(db, "billing.renewal_request", "SUCCESS", actor=p.staff_id, provider_id=provider_id, ip=p.ip,
                 details={"students": len(ids), "academic_year": request.academic_year})
    return _view(request)


@router.get("/renewal-requests")
def list_requests(provider_id: UUID | None = None, status: str | None = Query(default=None, pattern="^(PENDING|CONFIRMED|REJECTED)$"),
                  p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    query = select(RenewalRequest).order_by(RenewalRequest.created_at.desc()).limit(200)
    if not (p.is_global and p.has_perm("billing.renewal_confirm")):
        if provider_id is None:
            raise api_error(403, "FORBIDDEN", "You do not have permission for this action.")
        p.require(db, "billing.renewal_request", provider_id=provider_id)       # the Institute Admin's own requests
    if provider_id is not None:
        query = query.where(RenewalRequest.provider_id == provider_id)
    if status:
        query = query.where(RenewalRequest.status == status)
    return [_view(r) for r in db.scalars(query)]


def _pending(db: Session, request_id: UUID) -> RenewalRequest:
    """The request, locked until commit, so it cannot be confirmed twice at once."""
    request = db.scalar(select(RenewalRequest).where(RenewalRequest.request_id == request_id).with_for_update())
    if request is None:
        raise api_error(404, "NOT_FOUND", "Renewal request not found.")
    if request.status != "PENDING":
        raise api_error(409, "ALREADY_DECIDED", "This request was already decided.")
    return request


@router.post("/renewal-requests/{request_id}/confirm")
def confirm(request_id: UUID, body: ConfirmIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_platform(db, p, "billing.renewal_confirm")
    request = _pending(db, request_id)
    students = request.students if body.students is None else [s.model_dump() for s in body.students]
    if not students or not {s["student_id"] for s in students} <= {s["student_id"] for s in request.students} \
            or any(s["class_level"] not in NEXT_CLASS for s in students):
        raise api_error(422, "INVALID_STUDENTS", "Confirm only students of this request, with a known class.")
    sub = db.scalar(select(ProviderSubscription).where(
        ProviderSubscription.provider_id == request.provider_id, ProviderSubscription.status == "ACTIVE",
        ProviderSubscription.academic_year == request.academic_year))
    if sub is None:
        raise api_error(409, "NO_SUBSCRIPTION_FOR_YEAR", f"Set the rate for {request.academic_year} first (Super Admin).")
    # Enrollments belong to the enrollment service, so it creates them. It skips students already renewed, so retrying is safe.
    try:
        response = peer("enrollment", timeout=60).request("POST", "/renewals", json={
            "provider_id": str(request.provider_id), "to_year": request.academic_year, "actor_staff_id": str(p.staff_id),
            "students": students})
    except InternalServiceError:
        response = None
    if response is None or response.status_code != 200:
        raise api_error(502, "ENROLLMENT_UNAVAILABLE", "Renewal could not be completed. Nothing was confirmed; please try again.")
    result = response.json()
    request.status, request.decided_by, request.decided_at = "CONFIRMED", p.staff_id, utcnow()
    request.students = [{**s, "skipped": result["skipped"][s["student_id"]]} if s["student_id"] in result["skipped"] else s
                        for s in students]
    db.commit()
    billing.sync_ledger(db, sub)
    billing.draft_invoice(db, sub)
    audit.record(db, "billing.renewal_confirm", "SUCCESS", actor=p.staff_id, provider_id=request.provider_id, ip=p.ip,
                 details={"renewed": len(result["renewed"]), "skipped": len(result["skipped"])})
    return _view(request)


@router.post("/renewal-requests/{request_id}/reject")
def reject(request_id: UUID, body: RejectIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_platform(db, p, "billing.renewal_confirm")
    note = need_reason(body.note)
    request = _pending(db, request_id)
    request.status, request.decided_by, request.decided_at, request.note = "REJECTED", p.staff_id, utcnow(), note
    db.commit()
    audit.record(db, "billing.renewal_reject", "SUCCESS", actor=p.staff_id, provider_id=request.provider_id, ip=p.ip, reason=note)
    return _view(request)
