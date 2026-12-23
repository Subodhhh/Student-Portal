"""Notification inbox, support tickets, billing, settings, audit view and role dashboards."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, cast, exists, func, literal, or_, select, true, union_all
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from institute_common.core import audit
from institute_common.core.roles import GLOBAL_ROLES, Role
from institute_common.core.security import Principal, api_error, can_see_provider, get_principal
from institute_common.database import get_db, utcnow
from institute_common.models.academics import EnrollmentTransfer, ProviderSubject, Subject, TeacherSubjectAssignment
from institute_common.models.exams import (
    CompositeRequest, Exam, ExamGenerationJob, GlobalTest, GlobalTestStudent, ExamNotificationOutbox, ExamOutbox, ExamVersion, ExamVersionPaper,
    Notification, ResultCorrection,
    StudentNotificationOutbox,
)
from institute_common.models.ops import (
    BillingAdjustment, InstituteSetting, Invoice, PaymentRecord, ProviderSubscription, RenewalRequest, SubscriptionPlan,
    SupportTicket, SupportTicketMessage,
)
from institute_common.models.org import Batch, Branch, Enrollment, Provider
from institute_common.models.papers import Paper, PaperUpload, PaperVersion, Question
from institute_common.models.staff import AuditLog, Staff, StaffRoleAssignment
from institute_common.util import need_reason, paginate
from institute_common.util import Strict
from institute_common.schemas.common import Page
from institute_common.codes import next_code
from institute_common.billing_rules import today_ist
from inst_operations.services import renewals
from inst_operations.services.money import (add_payment, invoice_view, load_invoice, recompute_status,
                                            require_billing_read)

router = APIRouter(prefix="/api/v1", tags=["Operations"])


# ------------------------------------------------------------------ scope helper

def scope_clause(p: Principal, perm: str, provider_col, branch_col):
    """SQL predicate limiting rows to what `p` may see for `perm` (default deny => false())."""
    clauses = []
    for a in p.assignments:
        role = Role(a.role)
        from institute_common.core.roles import ROLE_PERMISSIONS
        if perm not in ROLE_PERMISSIONS[role]:
            continue
        if role in GLOBAL_ROLES:
            return true()
        if role == Role.PROVIDER_ADMIN:
            clauses.append(provider_col == a.provider_id)
        elif role == Role.BRANCH_ADMIN:
            clauses.append(branch_col == a.branch_id)
        elif role == Role.TEACHER:
            clauses += [branch_col == t.branch_id for t in p.teaching]
    return or_(*clauses) if clauses else ~true()


# ------------------------------------------------------------------ notifications inbox

class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    notification_id: UUID
    kind: str
    title: str
    body: str
    created_at: datetime
    read_at: datetime | None


@router.get("/notifications", response_model=Page[NotificationOut])
def my_notifications(unread_only: bool = False, page: int = 1, page_size: int = 25,
                     p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    stmt = select(Notification).where(Notification.recipient_staff_id == p.staff_id)
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    return paginate(db, stmt.order_by(Notification.created_at.desc()), page, page_size)


@router.get("/notifications/unread-count")
def unread_count(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    n = db.scalar(select(func.count()).select_from(Notification).where(
        Notification.recipient_staff_id == p.staff_id, Notification.read_at.is_(None)))
    return {"unread_count": n or 0}


@router.post("/notifications/{notification_id}/read", response_model=NotificationOut)
def mark_read(notification_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    n = db.get(Notification, notification_id)
    if not n or n.recipient_staff_id != p.staff_id:     # only the recipient; others get a plain 404
        raise api_error(404, "NOT_FOUND", "Notification not found.")
    n.read_at = n.read_at or utcnow()
    db.commit()
    return n


@router.post("/notifications/read-all")
def mark_all_read(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.scalars(select(Notification).where(Notification.recipient_staff_id == p.staff_id, Notification.read_at.is_(None))).all()
    for n in rows:
        n.read_at = utcnow()
    db.commit()
    return {"marked": len(rows)}


# ------------------------------------------------------------------ support

class TicketIn(Strict):
    subject: str = Field(min_length=3, max_length=255)
    body: str = Field(min_length=1, max_length=5000)
    provider_id: UUID | None = None
    branch_id: UUID | None = None
    priority: str = Field(default="NORMAL", pattern="^(LOW|NORMAL|HIGH)$")
    linked_ticket_ref: str | None = Field(default=None, max_length=120)


class MessageIn(Strict):
    body: str = Field(min_length=1, max_length=5000)


class TicketStatusIn(Strict):
    status: str = Field(pattern="^(OPEN|IN_PROGRESS|RESOLVED|CLOSED)$")


class TicketOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    ticket_id: UUID
    provider_id: UUID | None
    branch_id: UUID | None
    created_by: UUID
    subject: str
    status: str
    priority: str
    linked_ticket_ref: str | None
    created_at: datetime


def _can_manage_ticket(p: Principal, t: SupportTicket) -> bool:
    if p.is_global:
        return True
    if t.provider_id is None:
        return False
    return p.can("support.manage", provider_id=t.provider_id, branch_id=t.branch_id) if t.branch_id else (
        p.can("support.manage", provider_id=t.provider_id))


def _ticket(db: Session, p: Principal, ticket_id: UUID) -> SupportTicket:
    t = db.get(SupportTicket, ticket_id)
    if not t or not (t.created_by == p.staff_id or _can_manage_ticket(p, t)):
        if t:
            audit.record(db, "authz.out_of_scope", "DENIED", actor=p.staff_id, target_type="ticket", target_id=ticket_id,
                         provider_id=t.provider_id, ip=p.ip)
        raise api_error(404, "NOT_FOUND", "Ticket not found.")      # no existence leak across tenants
    return t


@router.post("/support/tickets", response_model=TicketOut, status_code=201)
def create_ticket(body: TicketIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if body.provider_id and not can_see_provider(p, body.provider_id):
        raise api_error(403, "FORBIDDEN", "You do not belong to that provider.")
    if body.branch_id:
        br = db.get(Branch, body.branch_id)
        if not br or br.provider_id != body.provider_id:
            raise api_error(422, "INVALID_SCOPE", "Branch does not belong to that provider.")
    t = SupportTicket(provider_id=body.provider_id, branch_id=body.branch_id, created_by=p.staff_id, subject=body.subject,
                      priority=body.priority, linked_ticket_ref=body.linked_ticket_ref)
    db.add(t)
    db.flush()
    db.add(SupportTicketMessage(ticket_id=t.ticket_id, author_staff_id=p.staff_id, body=body.body))
    db.commit()
    audit.record(db, "support.create", "SUCCESS", actor=p.staff_id, target_type="ticket", target_id=t.ticket_id,
                 provider_id=t.provider_id, ip=p.ip)
    return t


@router.get("/support/tickets", response_model=Page[TicketOut])
def list_tickets(status: str | None = Query(default=None, pattern="^(OPEN|IN_PROGRESS|RESOLVED|CLOSED)$"), page: int = 1, page_size: int = 25,
                 p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    stmt = select(SupportTicket).where(or_(SupportTicket.created_by == p.staff_id,
                                           scope_clause(p, "support.manage", SupportTicket.provider_id, SupportTicket.branch_id)))
    if status:
        stmt = stmt.where(SupportTicket.status == status)
    return paginate(db, stmt.order_by(SupportTicket.created_at.desc()), page, page_size)


@router.get("/support/tickets/{ticket_id}")
def get_ticket(ticket_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    t = _ticket(db, p, ticket_id)
    msgs = db.scalars(select(SupportTicketMessage).where(SupportTicketMessage.ticket_id == ticket_id).order_by(SupportTicketMessage.created_at)).all()
    return {"ticket": TicketOut.model_validate(t),
            "messages": [{"author": str(m.author_staff_id), "body": m.body, "at": m.created_at.isoformat()} for m in msgs]}


@router.post("/support/tickets/{ticket_id}/messages", status_code=201)
def add_message(ticket_id: UUID, body: MessageIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    t = _ticket(db, p, ticket_id)
    if t.status == "CLOSED":
        raise api_error(409, "TICKET_CLOSED", "This ticket is closed.")
    db.add(SupportTicketMessage(ticket_id=ticket_id, author_staff_id=p.staff_id, body=body.body))
    t.updated_at = utcnow()
    db.commit()
    return {"message": "Added."}


@router.patch("/support/tickets/{ticket_id}", response_model=TicketOut)
def set_ticket_status(ticket_id: UUID, body: TicketStatusIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    t = _ticket(db, p, ticket_id)
    if not _can_manage_ticket(p, t) and not (t.created_by == p.staff_id and body.status == "CLOSED"):
        raise api_error(403, "FORBIDDEN", "You may only close your own tickets.")
    t.status = body.status
    db.commit()
    audit.record(db, "support.status", "SUCCESS", actor=p.staff_id, target_type="ticket", target_id=ticket_id,
                 provider_id=t.provider_id, ip=p.ip, details={"status": body.status})
    return t


# ------------------------------------------------------------------ billing

Money = Field(gt=0, lt=Decimal("100000000"), max_digits=12, decimal_places=2)


class PlanIn(Strict):
    code: str = Field(pattern=r"^[A-Z0-9_]{2,40}$")
    name: str = Field(min_length=2, max_length=120)
    price: Decimal = Field(ge=0, lt=Decimal("100000000"), max_digits=12, decimal_places=2)
    billing_period_days: int = Field(default=30, gt=0, le=366)
    max_students: int | None = Field(default=None, gt=0)


class PlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    plan_id: UUID
    code: str
    name: str
    price: Decimal
    billing_period_days: int
    max_students: int | None
    status: str


class SubscriptionIn(Strict):
    plan_id: UUID | None = None      # not needed for a per-student price
    starts_on: date
    ends_on: date | None = None
    # Per-student billing: give the academic year. unit_price is the price of one student (defaults to the plan's price).
    academic_year: str | None = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{4}$")
    unit_price: Decimal | None = Field(default=None, gt=0, lt=Decimal("100000"), max_digits=12, decimal_places=2)


class InvoiceIn(Strict):
    amount: Decimal = Money
    due_on: date
    subscription_id: UUID | None = None


class PaymentIn(Strict):
    amount: Decimal = Money
    method: str = Field(pattern="^(BANK_TRANSFER|CHEQUE|CASH|UPI|CARD|OTHER)$")
    external_reference: str = Field(min_length=3, max_length=120)


class AdjustmentIn(Strict):
    kind: str = Field(pattern="^(CREDIT|WRITE_OFF)$")          # refunds: see routes/refunds.py
    amount: Decimal = Money
    reason: str


def _require_idem(key: str | None) -> str:
    if not key or not (8 <= len(key) <= 100):
        raise api_error(422, "IDEMPOTENCY_KEY_REQUIRED", "Send an Idempotency-Key header (8-100 characters).")
    return key


@router.post("/billing/plans", response_model=PlanOut, status_code=201)
def create_plan(body: PlanIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if not (p.is_global and p.has_perm("billing.routine")):
        p.require(db, "billing.routine")
    plan = SubscriptionPlan(**body.model_dump())
    db.add(plan)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise api_error(409, "PLAN_EXISTS", "A plan with this code already exists.")
    audit.record(db, "billing.plan_create", "SUCCESS", actor=p.staff_id, target_type="plan", target_id=plan.plan_id, ip=p.ip)
    return plan


@router.get("/billing/plans", response_model=list[PlanOut])
def list_plans(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if not p.has_perm("billing.read"):
        p.require(db, "billing.read")
    return db.scalars(select(SubscriptionPlan).where(SubscriptionPlan.status == "ACTIVE").order_by(SubscriptionPlan.price)).all()


def _per_student_plan(db: Session) -> UUID:
    """Every subscription points at a plan. Per-student prices live on the subscription, so they all share this one."""
    plan = db.scalar(select(SubscriptionPlan).where(SubscriptionPlan.code == "PER_STUDENT"))
    if not plan:
        plan = SubscriptionPlan(code="PER_STUDENT", name="Per student, per year", price=Decimal(0), billing_period_days=365)
        db.add(plan)
        db.flush()
    return plan.plan_id


@router.post("/providers/{provider_id}/subscription", status_code=201)
def assign_subscription(provider_id: UUID, body: SubscriptionIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if not p.is_global:
        p.require(db, "billing.routine")
    if not db.get(Provider, provider_id) or (body.plan_id and not db.get(SubscriptionPlan, body.plan_id)):
        raise api_error(404, "NOT_FOUND", "Provider or plan not found.")
    if not body.plan_id and (body.academic_year is None or body.unit_price is None):
        raise api_error(422, "PLAN_REQUIRED", "Give a plan, or an academic year with the price of one student.")
    if body.ends_on and body.ends_on < body.starts_on:
        raise api_error(422, "INVALID_DATES", "ends_on must not precede starts_on.")
    per_student = body.academic_year is not None
    if not per_student and body.unit_price is not None:
        raise api_error(422, "YEAR_REQUIRED", "A per-student price needs its academic year.")
    price = None
    if per_student:
        if not (p.is_global and p.has_perm("billing.adjust")):              # only Super Admin sets what a student costs
            p.require(db, "billing.adjust")
        price = body.unit_price or db.get(SubscriptionPlan, body.plan_id).price
        if int(body.academic_year[5:]) != int(body.academic_year[:4]) + 1 or price <= 0:
            raise api_error(422, "INVALID_SUBSCRIPTION", "Give a real academic year and a price above zero.")
    # Replace only the same kind for the same year: next year's rate can be set while this year's is running.
    same_year = ProviderSubscription.academic_year == body.academic_year if per_student else ProviderSubscription.academic_year.is_(None)
    for old in db.scalars(select(ProviderSubscription).where(ProviderSubscription.provider_id == provider_id,
                                                             ProviderSubscription.status == "ACTIVE", same_year)):
        old.status = "ENDED"
    plan_id = body.plan_id or _per_student_plan(db)
    s = ProviderSubscription(provider_id=provider_id, plan_id=plan_id, starts_on=body.starts_on, ends_on=body.ends_on,
                             created_by=p.staff_id, academic_year=body.academic_year, unit_price=price)
    db.add(s)
    db.commit()
    audit.record(db, "billing.subscription_assign", "SUCCESS", actor=p.staff_id, target_type="subscription", target_id=s.subscription_id,
                 provider_id=provider_id, ip=p.ip,
                 details={"academic_year": body.academic_year, "unit_price": str(price) if price else None})
    return {"subscription_id": str(s.subscription_id)}


@router.get("/providers/{provider_id}/subscription")
def get_subscription(provider_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_billing_read(db, p, provider_id)
    active = db.scalars(select(ProviderSubscription).where(ProviderSubscription.provider_id == provider_id,
                                                           ProviderSubscription.status == "ACTIVE")).all()
    flat = next((x for x in active if x.academic_year is None), None)
    yearly = sorted((x for x in active if x.academic_year), key=lambda x: x.academic_year, reverse=True)
    out = None
    if flat:
        plan = db.get(SubscriptionPlan, flat.plan_id)
        out = {"plan": plan.name, "code": plan.code, "price": f"{plan.price:.2f}", "starts_on": flat.starts_on.isoformat(),
               "ends_on": flat.ends_on.isoformat() if flat.ends_on else None}
    return {"subscription": out, "per_student": [{"academic_year": x.academic_year, "unit_price": f"{x.unit_price:.2f}"} for x in yearly]}


@router.post("/providers/{provider_id}/invoices", status_code=201)
def create_invoice(provider_id: UUID, body: InvoiceIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if not (p.is_global and p.has_perm("billing.routine")):
        p.require(db, "billing.routine")
    if not db.get(Provider, provider_id):
        raise api_error(404, "NOT_FOUND", "Provider not found.")
    for _ in range(5):
        inv = Invoice(invoice_number=next_code(db, Invoice.invoice_number, f"INV-{utcnow().year}-", 5), provider_id=provider_id,
                      subscription_id=body.subscription_id, amount=body.amount, due_on=body.due_on, created_by=p.staff_id)
        db.add(inv)
        try:
            db.commit()
            break
        except IntegrityError:
            db.rollback()
    else:
        raise api_error(503, "NUMBER_ALLOCATION_FAILED", "Please retry.")
    audit.record(db, "billing.invoice_create", "SUCCESS", actor=p.staff_id, target_type="invoice", target_id=inv.invoice_id,
                 provider_id=provider_id, ip=p.ip, details={"amount": str(body.amount)})
    return invoice_view(db, inv)


@router.get("/providers/{provider_id}/invoices")
def list_invoices(provider_id: UUID, page: int = 1, page_size: int = 25, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    require_billing_read(db, p, provider_id)
    query = select(Invoice).where(Invoice.provider_id == provider_id)
    if not p.is_global:
        query = query.where(Invoice.status != "DRAFT")
    res = paginate(db, query.order_by(Invoice.created_at.desc()), page, page_size)
    res["items"] = [invoice_view(db, i) for i in res["items"]]
    return res


@router.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    inv = load_invoice(db, p, invoice_id, "billing.read")
    view = invoice_view(db, inv)
    view["payments"] = [{"payment_id": str(x.payment_id), "amount": f"{x.amount:.2f}", "method": x.method, "reference": x.external_reference, "at": x.created_at.isoformat()}
                        for x in db.scalars(select(PaymentRecord).where(PaymentRecord.invoice_id == invoice_id).order_by(PaymentRecord.created_at))]
    view["adjustments"] = [{"kind": x.kind, "amount": f"{x.amount:.2f}", "reason": x.reason, "at": x.created_at.isoformat()}
                           for x in db.scalars(select(BillingAdjustment).where(BillingAdjustment.invoice_id == invoice_id).order_by(BillingAdjustment.created_at))]
    return view


@router.post("/invoices/{invoice_id}/payments", status_code=201)
def record_payment(invoice_id: UUID, body: PaymentIn, idempotency_key: str | None = Header(default=None),
                   p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Records a payment confirmed against external proof. No gateway is integrated, so this never
    claims a transaction succeeded on its own."""
    key = _require_idem(idempotency_key)
    if not (p.is_global and p.has_perm("billing.routine")):
        p.require(db, "billing.routine")
    inv = load_invoice(db, p, invoice_id, "billing.routine")
    if key.startswith(("rzp:", "refund:")):                   # reserved for the gateway
        raise api_error(422, "IDEMPOTENCY_KEY_REQUIRED", "Choose another Idempotency-Key.")
    db.refresh(inv, with_for_update=True)                       # two payments at once are checked one after the other
    prior = db.scalar(select(PaymentRecord).where(PaymentRecord.idempotency_key == key))
    if prior:
        if prior.invoice_id != invoice_id or prior.amount != body.amount:
            raise api_error(409, "IDEMPOTENCY_CONFLICT", "That key was used for a different payment.")
        return invoice_view(db, inv)                           # replay: recorded once
    v = invoice_view(db, inv)
    if inv.status in ("VOID", "DRAFT") or body.amount > Decimal(v["balance"]):
        raise api_error(409, "INVALID_PAYMENT", "Payment exceeds the outstanding balance or the invoice is void or not yet issued.")
    if not add_payment(db, inv, amount=body.amount, method=body.method, reference=body.external_reference, key=key, actor=p.staff_id):
        return invoice_view(db, load_invoice(db, p, invoice_id, "billing.routine"))
    audit.record(db, "billing.payment_record", "SUCCESS", actor=p.staff_id, target_type="invoice", target_id=invoice_id,
                 provider_id=inv.provider_id, ip=p.ip, details={"amount": str(body.amount), "method": body.method})
    return invoice_view(db, inv)


@router.post("/invoices/{invoice_id}/adjustments", status_code=201)
def create_adjustment(invoice_id: UUID, body: AdjustmentIn, idempotency_key: str | None = Header(default=None),
                      p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Credits and write-offs: Super Admin only; reason, actor and amount are permanent."""
    key = _require_idem(idempotency_key)
    perm = "billing.adjust"
    inv = db.get(Invoice, invoice_id, with_for_update=True)
    if not inv:
        raise api_error(404, "NOT_FOUND", "Invoice not found.")
    p.require(db, perm, provider_id=inv.provider_id)
    reason = need_reason(body.reason)
    prior = db.scalar(select(BillingAdjustment).where(BillingAdjustment.idempotency_key == key))
    if prior:
        if prior.invoice_id != invoice_id or prior.amount != body.amount or prior.kind != body.kind:
            raise api_error(409, "IDEMPOTENCY_CONFLICT", "That key was used for a different adjustment.")
        return invoice_view(db, inv)
    if inv.status in ("VOID", "DRAFT") or body.amount > Decimal(invoice_view(db, inv)["balance"]):
        raise api_error(409, "INVALID_ADJUSTMENT", "Amount exceeds what can be adjusted.")
    db.add(BillingAdjustment(invoice_id=invoice_id, idempotency_key=key, kind=body.kind, amount=body.amount, reason=reason, actor_staff_id=p.staff_id))
    db.flush()
    recompute_status(db, inv)
    db.commit()
    audit.record(db, f"billing.{body.kind.lower()}", "SUCCESS", actor=p.staff_id, target_type="invoice", target_id=invoice_id,
                 provider_id=inv.provider_id, reason=reason, ip=p.ip, details={"amount": str(body.amount)})
    return invoice_view(db, inv)


# ------------------------------------------------------------------ settings

SETTING_KEYS: dict[str, tuple[type, Any]] = {
    "exam.default_duration_minutes": (int, lambda v: 1 <= v <= 720),
    "notifications.email_enabled": (bool, lambda v: True),
    "branding.display_name": (str, lambda v: 1 <= len(v) <= 100),
}


class SettingIn(Strict):
    key: str
    value: Any


def _check_setting(key: str, value: Any) -> None:
    spec = SETTING_KEYS.get(key)
    ok = spec and type(value) is spec[0] and spec[1](value)
    if not ok:
        raise api_error(422, "INVALID_SETTING", "Unknown setting key or invalid value.")


def _put_setting(db: Session, p: Principal, scope: str, scope_id: UUID | None, body: SettingIn, provider_id=None, branch_id=None):
    _check_setting(body.key, body.value)
    row = db.scalar(select(InstituteSetting).where(InstituteSetting.scope == scope, InstituteSetting.key == body.key,
                                                   InstituteSetting.scope_id == scope_id if scope_id else InstituteSetting.scope_id.is_(None)))
    old = row.value if row else None
    if row:
        row.value, row.updated_by = body.value, p.staff_id
    else:
        db.add(InstituteSetting(scope=scope, scope_id=scope_id, key=body.key, value=body.value, updated_by=p.staff_id))
    db.commit()
    audit.record(db, "settings.update", "SUCCESS", actor=p.staff_id, target_type=f"setting:{scope.lower()}", target_id=scope_id,
                 provider_id=provider_id, branch_id=branch_id, ip=p.ip, details={"key": body.key, "old": old, "new": body.value})
    return {body.key: body.value}


def _get_settings(db: Session, scope: str, scope_id: UUID | None) -> dict:
    cond = InstituteSetting.scope_id == scope_id if scope_id else InstituteSetting.scope_id.is_(None)
    return {r.key: r.value for r in db.scalars(select(InstituteSetting).where(InstituteSetting.scope == scope, cond))}


@router.get("/settings/platform")
def get_platform_settings(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if not p.is_global:
        p.require(db, "settings.platform")
    return _get_settings(db, "PLATFORM", None)


@router.put("/settings/platform")
def put_platform_settings(body: SettingIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    p.require(db, "settings.platform")                       # Super Admin only
    return _put_setting(db, p, "PLATFORM", None, body)


@router.get("/settings/providers/{provider_id}")
def get_provider_settings(provider_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    p.require(db, "settings.provider", provider_id=provider_id)
    return _get_settings(db, "PROVIDER", provider_id)


@router.put("/settings/providers/{provider_id}")
def put_provider_settings(provider_id: UUID, body: SettingIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    p.require(db, "settings.provider", provider_id=provider_id)
    return _put_setting(db, p, "PROVIDER", provider_id, body, provider_id=provider_id)


@router.get("/settings/branches/{branch_id}")
def get_branch_settings(branch_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    br = db.get(Branch, branch_id)
    if not br:
        raise api_error(404, "NOT_FOUND", "Branch not found.")
    p.require(db, "settings.branch", provider_id=br.provider_id, branch_id=branch_id)
    return _get_settings(db, "BRANCH", branch_id)


@router.put("/settings/branches/{branch_id}")
def put_branch_settings(branch_id: UUID, body: SettingIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    br = db.get(Branch, branch_id)
    if not br:
        raise api_error(404, "NOT_FOUND", "Branch not found.")
    p.require(db, "settings.branch", provider_id=br.provider_id, branch_id=branch_id)
    return _put_setting(db, p, "BRANCH", branch_id, body, provider_id=br.provider_id, branch_id=branch_id)


# ------------------------------------------------------------------ service health (platform operators)

@router.get("/system/health")
def system_health(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Readiness of every Institute service plus the failure queues that need an operator. Super Admin only (settings.platform)."""
    p.require(db, "settings.platform")
    from institute_common.config import SERVICES
    from institute_common.internal_http import readiness
    services = {name: ({"status": "ok", "database": "ok"} if name == "operations" else readiness(name)) for name in SERVICES}
    queues = {
        "failed_exam_deliveries": _count(db, select(ExamOutbox).where(ExamOutbox.status == "FAILED")),
        "failed_generation_jobs": _count(db, select(ExamGenerationJob).where(ExamGenerationJob.status == "FAILED")),
        "failed_student_notifications": _count(db, select(StudentNotificationOutbox).where(StudentNotificationOutbox.status == "FAILED")),
        "failed_staff_notifications": _count(db, select(ExamNotificationOutbox).where(ExamNotificationOutbox.status == "FAILED")),
        "unfinished_result_corrections": _count(db, select(ResultCorrection).where(ResultCorrection.status != "APPLIED")),
    }
    return {"checked_at": utcnow().isoformat(), "services": services, "queues": queues,
            "healthy": all(v.get("status") == "ok" for v in services.values()) and not any(queues.values())}


# ------------------------------------------------------------------ dashboards (real data only)

def _count(db: Session, stmt) -> int:
    return db.scalar(select(func.count()).select_from(stmt.subquery())) or 0


class _Counts:
    """Independent counts of one response, run as ONE statement (a scalar subquery each) instead of one round trip per count. add()
    returns a placeholder; resolve() runs the statement and replaces every placeholder in the (nested) result with its number."""

    def __init__(self, db: Session):
        self.db, self.stmts, self.groups = db, [], []

    def add(self, stmt) -> "_Pending":
        self.stmts.append(select(func.count()).select_from(stmt.subquery()).scalar_subquery())
        return _Pending(len(self.stmts) - 1)

    def group(self, stmt, column) -> "_Pending":
        """`stmt` (key, count) grouped by `column` -> {key: count}. Every group of the response is read by ONE more statement (UNION ALL of
        the unchanged grouped queries), not one round trip each."""
        key, count = stmt.group_by(column).subquery().c
        self.groups.append(select(literal(len(self.groups)).label("g"), cast(key, String).label("k"), count.label("n")))
        return _Pending(len(self.groups) - 1, grouped=True)

    def resolve(self, out):
        values = list(self.db.execute(select(*[q.label(f"c{i}") for i, q in enumerate(self.stmts)])).one()) if self.stmts else []
        grouped: list[dict] = [{} for _ in self.groups]
        if self.groups:
            for g, k, n in self.db.execute(self.groups[0] if len(self.groups) == 1 else union_all(*self.groups)):
                grouped[g][k] = n

        def walk(v):
            if isinstance(v, _Pending):
                return grouped[v.index] if v.grouped else (values[v.index] or 0)
            if isinstance(v, dict):
                return {k: walk(x) for k, x in v.items()}
            return v
        return walk(out)


class _Pending:
    def __init__(self, index: int, grouped: bool = False):
        self.index, self.grouped = index, grouped


def _paper_status_counts(p: Principal, counts: _Counts) -> "_Pending":
    stmt = (select(PaperVersion.status, func.count()).join(Paper, Paper.paper_id == PaperVersion.paper_id)
            .where(scope_clause(p, "paper.read", Paper.provider_id, Paper.branch_id)))
    if not p.can("paper.read", exclude_roles=(Role.TEACHER,), provider_id=None) and not p.is_global:
        taught = {t.subject_id for t in p.teaching}
        non_teacher = [a for a in p.assignments if Role(a.role) != Role.TEACHER]
        if not non_teacher:
            stmt = stmt.where(Paper.subject_id.in_(taught) if taught else false_())
    return counts.group(stmt, PaperVersion.status)


def _unified(exam_id_column):
    """A unified Global Test exam (several providers' papers, inst_exam/services/unified.py): it belongs to the platform, never to the
    provider/branch it is anchored on."""
    return or_(exists().where(GlobalTestStudent.exam_id == exam_id_column),
               exists().where(ExamVersion.exam_id == exam_id_column, ExamVersionPaper.exam_version_id == ExamVersion.exam_version_id,
                              ExamVersionPaper.source_submission_id.is_not(None)))


def false_():
    return ~true()


def _platform_overview(db: Session, now: datetime, counts: _Counts) -> dict[str, Any]:
    """Platform-wide counts for the global (Super Admin / Admin) dashboard. Read-only; every number comes from a table."""
    by_status = lambda col, stmt: counts.group(stmt, col)  # noqa: E731
    latest = (select(ExamVersion.exam_id, func.max(ExamVersion.version_no).label("v")).group_by(ExamVersion.exam_id).subquery())
    current = (select(Exam, ExamVersion).join(latest, latest.c.exam_id == Exam.exam_id)
               .join(ExamVersion, (ExamVersion.exam_id == Exam.exam_id) & (ExamVersion.version_no == latest.c.v))
               .where(Exam.status != "CANCELLED"))
    upcoming = db.execute(current.where(ExamVersion.start_at >= now).order_by(ExamVersion.start_at).limit(5)).all()
    unified = set(db.scalars(select(Exam.exam_id).where(Exam.exam_id.in_([e.exam_id for e, _ in upcoming] or [None]), _unified(Exam.exam_id))))
    providers = {pid: name for pid, name in db.execute(select(Provider.provider_id, Provider.name).where(
        Provider.provider_id.in_({e.provider_id for e, _ in upcoming}))).all()} if upcoming else {}
    branches = {bid: name for bid, name in db.execute(select(Branch.branch_id, Branch.name).where(
        Branch.branch_id.in_({e.branch_id for e, _ in upcoming}))).all()} if upcoming else {}
    return {
        "providers_by_status": by_status(Provider.status, select(Provider.status, func.count()).where(Provider.deleted_at.is_(None))),
        "branches_by_status": by_status(Branch.status, select(Branch.status, func.count()).where(Branch.deleted_at.is_(None))),
        "students": counts.add(select(Enrollment.student_id).where(Enrollment.status == "ACTIVE").distinct()),
        "active_enrollments": counts.add(select(Enrollment).where(Enrollment.status == "ACTIVE")),
        # people (not assignments) per role: one person can hold several roles
        "staff_by_role": by_status(StaffRoleAssignment.role, select(StaffRoleAssignment.role, func.count(func.distinct(StaffRoleAssignment.staff_id)))
                                   .join(Staff, Staff.staff_id == StaffRoleAssignment.staff_id)
                                   .where(StaffRoleAssignment.status == "ACTIVE", Staff.status == "ACTIVE")),
        "subjects": counts.add(select(Subject).where(Subject.status == "ACTIVE")),
        "subjects_offered": counts.add(select(ProviderSubject.subject_id).join(Subject, Subject.subject_id == ProviderSubject.subject_id)
                                   .where(Subject.status == "ACTIVE").distinct()),
        "questions": counts.add(select(Question)),
        "composite_by_status": by_status(CompositeRequest.status, select(CompositeRequest.status, func.count())),
        "recent_exams_30d": counts.add(current.where(ExamVersion.end_at < now, ExamVersion.end_at >= now - timedelta(days=30))),
        "papers_awaiting_approval": counts.add(select(PaperVersion).where(PaperVersion.status == "VALIDATED")),
        "rejected_uploads_7d": counts.add(select(PaperUpload).where(PaperUpload.status == "REJECTED", PaperUpload.created_at >= now - timedelta(days=7))),
        "global_tests_published": counts.add(select(GlobalTest).where(GlobalTest.status == "PUBLISHED")),
        "upcoming_exam_list": [
            {"exam_id": str(e.exam_id), "name": e.name, "status": e.status, "start_at": v.start_at.isoformat(),
             "provider_name": None if e.exam_id in unified else providers.get(e.provider_id),
             "branch_name": None if e.exam_id in unified else branches.get(e.branch_id), "unified_global": e.exam_id in unified}
            for e, v in upcoming],
    }


@router.get("/dashboard")
def dashboard(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    role = p.highest_role()
    now = utcnow()
    exam_scope = scope_clause(p, "exam.read", Exam.provider_id, Exam.branch_id)
    if role not in GLOBAL_ROLES:
        exam_scope = exam_scope & ~_unified(Exam.exam_id)
    out: dict[str, Any] = {"role": role.value}
    counts = _Counts(db)
    upcoming = (select(Exam).join(ExamVersion, ExamVersion.exam_id == Exam.exam_id)
                .where(exam_scope, Exam.status != "CANCELLED", ExamVersion.start_at >= now))
    out["upcoming_exams"] = counts.add(upcoming)
    out["papers_by_status"] = _paper_status_counts(p, counts)
    out["unread_notifications"] = counts.add(select(Notification).where(
        Notification.recipient_staff_id == p.staff_id, Notification.read_at.is_(None)))

    if role in GLOBAL_ROLES:
        out["providers"] = counts.add(select(Provider).where(Provider.status == "ACTIVE", Provider.deleted_at.is_(None)))
        out["branches"] = counts.add(select(Branch).where(Branch.status == "ACTIVE", Branch.deleted_at.is_(None)))
        out["staff"] = counts.add(select(Staff).where(Staff.status == "ACTIVE"))
        out["exams_by_status"] = counts.group(select(Exam.status, func.count()), Exam.status)
        out["open_tickets"] = counts.add(select(SupportTicket).where(SupportTicket.status.in_(("OPEN", "IN_PROGRESS"))))
        out["security"] = {
            "denied_events_24h": counts.add(select(AuditLog).where(AuditLog.outcome == "DENIED", AuditLog.occurred_at >= now - timedelta(hours=24))),
            "failed_logins_24h": counts.add(select(AuditLog).where(AuditLog.action == "auth.login", AuditLog.outcome == "FAILURE",
                                                                    AuditLog.occurred_at >= now - timedelta(hours=24))),
        }
        out["operations"] = {
            "failed_deliveries": counts.add(select(ExamOutbox).where(ExamOutbox.status == "FAILED")),
            "pending_deliveries": counts.add(select(ExamOutbox).where(ExamOutbox.status == "PENDING")),
            "failed_generation_jobs": counts.add(select(ExamGenerationJob).where(ExamGenerationJob.status == "FAILED")),
            "failed_student_notifications": counts.add(select(StudentNotificationOutbox).where(StudentNotificationOutbox.status == "FAILED")),
            "unfinished_corrections": counts.add(select(ResultCorrection).where(ResultCorrection.status != "APPLIED")),
        }
        out["unpaid_invoices"] = counts.add(select(Invoice).where(Invoice.status.in_(("ISSUED", "PARTIALLY_PAID"))))
        if p.has_perm("billing.renewal_confirm"):
            out["renewal_requests_pending"] = counts.add(select(RenewalRequest).where(RenewalRequest.status == "PENDING"))
        out.update(_platform_overview(db, now, counts))
    elif role == Role.PROVIDER_ADMIN:
        provs = {a.provider_id for a in p.assignments if Role(a.role) == Role.PROVIDER_ADMIN}
        out["branches"] = counts.add(select(Branch).where(Branch.provider_id.in_(provs), Branch.status == "ACTIVE", Branch.deleted_at.is_(None)))
        out["teachers"] = counts.add(select(StaffRoleAssignment).where(StaffRoleAssignment.provider_id.in_(provs), StaffRoleAssignment.role == "TEACHER",
                                                                       StaffRoleAssignment.status == "ACTIVE"))
        out["students"] = counts.add(select(Enrollment.student_id).where(Enrollment.provider_id.in_(provs), Enrollment.status == "ACTIVE").distinct())
        out["pending_transfers"] = counts.add(select(EnrollmentTransfer).where(EnrollmentTransfer.provider_id.in_(provs), EnrollmentTransfer.status == "PENDING"))
        out["open_tickets"] = counts.add(select(SupportTicket).where(SupportTicket.provider_id.in_(provs), SupportTicket.status.in_(("OPEN", "IN_PROGRESS"))))
        out["unpaid_invoices"] = counts.add(select(Invoice).where(Invoice.provider_id.in_(provs), Invoice.status.in_(("ISSUED", "PARTIALLY_PAID"))))
    elif role == Role.BRANCH_ADMIN:
        brs = {a.branch_id for a in p.assignments if Role(a.role) == Role.BRANCH_ADMIN}
        out["batches"] = counts.add(select(Batch).where(Batch.branch_id.in_(brs), Batch.status == "ACTIVE"))
        out["students"] = counts.add(select(Enrollment.student_id).where(Enrollment.branch_id.in_(brs), Enrollment.status == "ACTIVE").distinct())
        out["pending_transfers"] = counts.add(select(EnrollmentTransfer).where(EnrollmentTransfer.from_branch_id.in_(brs), EnrollmentTransfer.status == "PENDING"))
        out["teachers"] = counts.add(select(TeacherSubjectAssignment.staff_id).where(TeacherSubjectAssignment.branch_id.in_(brs),
                                                                                     TeacherSubjectAssignment.status == "ACTIVE").distinct())
    else:
        subjects = db.scalars(select(Subject).where(Subject.subject_id.in_({t.subject_id for t in p.teaching}))).all() if p.teaching else []
        out["teaching"] = [{"subject": s.name, "branch_id": str(t.branch_id), "batch_id": str(t.batch_id) if t.batch_id else None}
                           for t in p.teaching for s in subjects if s.subject_id == t.subject_id]
        out["my_papers"] = counts.add(select(Paper).where(Paper.created_by == p.staff_id))
    out = counts.resolve(out)
    if role in (Role.PROVIDER_ADMIN, Role.BRANCH_ADMIN):
        out["renewal"] = _renewal_banner(db, p, role)
    return out


def _renewal_banner(db: Session, p: Principal, role: Role) -> list[dict]:
    """"Do you want to continue these students next year?" One entry per institute and ending year; no end date."""
    banner = []
    for provider_id in {a.provider_id for a in p.assignments if Role(a.role) == role}:
        branches = p.scope_branch_ids("billing.read", provider_id)           # None for the Institute Admin
        waiting = db.scalar(select(func.count()).select_from(RenewalRequest).where(
            RenewalRequest.provider_id == provider_id, RenewalRequest.status == "PENDING"))
        banner += [{**year, "provider_id": str(provider_id), "has_pending_request": bool(waiting)}
                   for year in renewals.due_years(db, provider_id, today_ist(), branches)]
    return banner
