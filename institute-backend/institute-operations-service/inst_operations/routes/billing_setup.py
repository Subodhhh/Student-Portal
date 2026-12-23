"""Billing set-up (who bills, who pays, GST, year end, pause rules) and the invoice actions: issue, PDF, overview.

Billing settings have their OWN endpoints on purpose: the general settings endpoint is open to Institute Admins, who must not
be able to change their pause rules or rate. That endpoint only accepts its own whitelisted keys, so it cannot write these."""
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from institute_common.billing_rules import get_billing_settings, year_end_date
from institute_common.core import audit
from institute_common.core.security import Principal, api_error, get_principal
from institute_common.database import get_db
from institute_common.models.ops import (BillingAdjustment, InstituteSetting, Invoice, PaymentRecord,
                                         StudentBillingRecord)
from institute_common.models.org import Provider
from institute_common.util import Strict, need_reason
from inst_operations.services import billing, notices
from inst_operations.services.invoice_pdf import invoice_pdf
from inst_operations.services.money import invoice_view, load_invoice, require_billing_read

router = APIRouter(prefix="/api/v1", tags=["Billing"])

GSTIN = r"^[0-9]{2}[A-Z0-9]{13}$"
STATE = r"^[0-9]{2}$"                  # GST state code, e.g. "27" for Maharashtra
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def require_platform(db: Session, p: Principal, perm: str) -> None:
    """The permission AND a platform-wide role (an institute role can never pass this)."""
    if not (p.is_global and p.has_perm(perm)):
        p.require(db, perm)


def _provider(db: Session, provider_id: UUID) -> None:
    if not db.get(Provider, provider_id):
        raise api_error(404, "NOT_FOUND", "Institute not found.")


def _get(db: Session, scope: str, scope_id: UUID | None, key: str):
    match = InstituteSetting.scope_id == scope_id if scope_id else InstituteSetting.scope_id.is_(None)
    return db.scalar(select(InstituteSetting).where(InstituteSetting.scope == scope, match, InstituteSetting.key == key))


def _save(db: Session, p: Principal, scope: str, scope_id: UUID | None, key: str, value, reason: str | None = None) -> None:
    row = _get(db, scope, scope_id, key)
    old = row.value if row else None
    if row:
        row.value, row.updated_by = value, p.staff_id
    else:
        db.add(InstituteSetting(scope=scope, scope_id=scope_id, key=key, value=value, updated_by=p.staff_id))
    db.commit()
    audit.record(db, "billing.setting_update", "SUCCESS", actor=p.staff_id, provider_id=scope_id, ip=p.ip, reason=reason,
                 details={"key": key, "old": old, "new": value})


# ------------------------------------------------------------------ platform: issuer details and GST rate (Super Admin)

class IssuerIn(Strict):
    """The company that sends the invoices."""
    legal_name: str = Field(min_length=2, max_length=200)
    gstin: str = Field(pattern=GSTIN)
    address: str = Field(min_length=5, max_length=500)
    state_code: str = Field(pattern=STATE)
    sac_code: str = Field(pattern=r"^[0-9]{4,8}$")
    bank_account_name: str = Field(default="", max_length=200)
    bank_account_number: str = Field(default="", pattern=r"^[0-9]{0,20}$")
    bank_ifsc: str = Field(default="", pattern=r"^([A-Z]{4}0[A-Z0-9]{6})?$")


class PlatformBillingIn(Strict):
    gst_rate: Decimal | None = Field(default=None, ge=0, le=50, max_digits=4, decimal_places=2)
    issuer: IssuerIn | None = None


@router.put("/billing/settings")
def put_platform_billing(body: PlatformBillingIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_platform(db, p, "billing.adjust")               # Super Admin only
    if body.gst_rate is not None:
        _save(db, p, "PLATFORM", None, "billing.gst_rate", str(body.gst_rate))
    if body.issuer is not None:
        _save(db, p, "PLATFORM", None, "billing.issuer", body.issuer.model_dump())
    return get_platform_billing(p, db)


@router.get("/billing/settings")
def get_platform_billing(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_platform(db, p, "billing.read")
    rate, issuer = _get(db, "PLATFORM", None, "billing.gst_rate"), _get(db, "PLATFORM", None, "billing.issuer")
    return {"gst_rate": rate.value if rate else None, "issuer": issuer.value if issuer else None}


# ------------------------------------------------------------------ per institute: invoice details and pause rules

class ProfileIn(Strict):
    """How the institute appears on its invoices."""
    legal_name: str = Field(min_length=2, max_length=200)
    gstin: str | None = Field(default=None, pattern=GSTIN)
    address: str = Field(min_length=5, max_length=500)
    state_code: str = Field(pattern=STATE)
    invoice_email: str | None = Field(default=None, max_length=200, pattern=EMAIL)


class RulesIn(Strict):
    academic_year_end: str | None = Field(default=None, pattern=r"^(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
    pause_grace_days: int | None = Field(default=None, ge=0, le=730)
    pause_exempt: bool | None = None
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("academic_year_end")
    @classmethod
    def real_date(cls, value):
        # 2001 is not a leap year, so 02-29 and 02-30 are refused.
        if value is not None and year_end_date("2000-2001", value).strftime("%m-%d") != value:
            raise ValueError("not a date that exists every year")
        return value


@router.put("/providers/{provider_id}/billing-profile")
def put_profile(provider_id: UUID, body: ProfileIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_platform(db, p, "billing.routine")
    _provider(db, provider_id)
    _save(db, p, "PROVIDER", provider_id, "billing.profile", body.model_dump())
    return body


@router.get("/providers/{provider_id}/billing-profile")
def get_profile(provider_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_billing_read(db, p, provider_id)
    row = _get(db, "PROVIDER", provider_id, "billing.profile")
    return {"profile": row.value if row else None}


@router.put("/providers/{provider_id}/billing-rules")
def put_rules(provider_id: UUID, body: RulesIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Year end: platform staff. Grace days and "never pause": Super Admin only, with a reason."""
    require_platform(db, p, "billing.routine")
    _provider(db, provider_id)
    reason = None
    if body.pause_grace_days is not None or body.pause_exempt is not None:
        require_platform(db, p, "billing.adjust")
        reason = need_reason(body.reason)
    for key, value in (("billing.academic_year_end", body.academic_year_end), ("billing.pause_grace_days", body.pause_grace_days),
                       ("billing.pause_exempt", body.pause_exempt)):
        if value is not None:
            _save(db, p, "PROVIDER", provider_id, key, value, reason)
    return get_rules(provider_id, p, db)


@router.get("/providers/{provider_id}/billing-rules")
def get_rules(provider_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_billing_read(db, p, provider_id)
    s = get_billing_settings(db, provider_id)
    return {"academic_year_end": s.year_end, "pause_grace_days": s.grace_days, "pause_exempt": s.pause_exempt}


# ------------------------------------------------------------------ invoice actions

@router.post("/providers/{provider_id}/billing/build-draft")
def build_draft(provider_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """What the worker does every few minutes, on demand."""
    require_platform(db, p, "billing.routine")
    drafts = []
    for sub in billing.per_student_subscriptions(db):
        if sub.provider_id == provider_id:
            billing.sync_ledger(db, sub)
            inv = billing.draft_invoice(db, sub)
            if inv is not None:
                drafts.append(invoice_view(db, inv))
    return {"drafts": drafts}


@router.post("/invoices/{invoice_id}/issue")
def issue(invoice_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_platform(db, p, "billing.routine")
    load_invoice(db, p, invoice_id, "billing.routine")
    inv = billing.issue_invoice(db, invoice_id)
    audit.record(db, "billing.invoice_issue", "SUCCESS", actor=p.staff_id, target_type="invoice", target_id=invoice_id,
                 provider_id=inv.provider_id, ip=p.ip, details={"number": inv.invoice_number, "amount": str(inv.amount)})
    notices.send_invoice_email(db, inv)
    return invoice_view(db, inv)


@router.delete("/invoices/{invoice_id}", status_code=204)
def delete_draft(invoice_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Only a draft can be deleted (an issued number must never disappear). Its students go back to "not invoiced"."""
    require_platform(db, p, "billing.routine")
    inv = load_invoice(db, p, invoice_id, "billing.routine")
    if inv.status != "DRAFT":
        raise api_error(409, "NOT_A_DRAFT", "Only a draft invoice can be deleted.")
    for row in db.scalars(select(StudentBillingRecord).where(StudentBillingRecord.invoice_id == invoice_id)):
        row.invoice_id = None
    db.flush()
    provider_id = inv.provider_id
    db.delete(inv)
    db.commit()
    audit.record(db, "billing.draft_delete", "SUCCESS", actor=p.staff_id, target_type="invoice", target_id=invoice_id,
                 provider_id=provider_id, ip=p.ip)


@router.get("/invoices/{invoice_id}/pdf")
def pdf(invoice_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    inv = load_invoice(db, p, invoice_id, "billing.read")
    if inv.status == "DRAFT":
        raise api_error(409, "NOT_ISSUED", "A draft has no invoice copy yet.")
    return Response(invoice_pdf(invoice_view(db, inv), inv.details or {}), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{inv.invoice_number}.pdf"'})


@router.get("/billing/overview")
def overview(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Every institute on one screen (Super Admin). Three grouped queries, not one per institute."""
    require_platform(db, p, "billing.overview")

    def totals(model, *where):
        return dict(db.execute(select(Invoice.provider_id, func.sum(model.amount)).join(Invoice, Invoice.invoice_id == model.invoice_id)
                               .where(*where).group_by(Invoice.provider_id)).all())

    billed = dict(db.execute(select(Invoice.provider_id, func.sum(Invoice.amount))
                             .where(Invoice.status.in_(("ISSUED", "PARTIALLY_PAID", "PAID"))).group_by(Invoice.provider_id)).all())
    paid = totals(PaymentRecord)
    refunded = totals(BillingAdjustment, BillingAdjustment.kind == "REFUND")
    forgiven = totals(BillingAdjustment, BillingAdjustment.kind.in_(("CREDIT", "WRITE_OFF")))
    rates = {s.provider_id: s.unit_price for s in sorted(billing.per_student_subscriptions(db), key=lambda s: s.academic_year)}
    out = []
    for provider_id, name in db.execute(select(Provider.provider_id, Provider.name).order_by(Provider.name)):
        total = Decimal(billed.get(provider_id) or 0)
        net = Decimal(paid.get(provider_id) or 0) - Decimal(refunded.get(provider_id) or 0)
        rate = rates.get(provider_id)
        out.append({"provider_id": str(provider_id), "name": name, "rate": f"{rate:.2f}" if rate is not None else None,
                    "billed": f"{total:.2f}", "net_paid": f"{net:.2f}",
                    "outstanding": f"{total - net - Decimal(forgiven.get(provider_id) or 0):.2f}"})
    return out


@router.get("/providers/{provider_id}/billing/incomplete-enrollments")
def incomplete(provider_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_billing_read(db, p, provider_id)
    if p.scope_branch_ids("billing.read", provider_id) is not None:          # not for Branch Admins (institute-wide list)
        raise api_error(403, "FORBIDDEN", "You do not have permission for this action.")
    return {"student_ids": billing.incomplete_enrollments(db, provider_id)}
