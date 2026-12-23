"""Emails and in-app notices about billing. Every reminder has a fixed "dedupe" key, so it is sent once however often this runs."""
import logging
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from institute_common.core.email import Mail, get_sender
from institute_common.models.ops import Invoice
from institute_common.models.org import Provider
from institute_common.models.staff import Staff, StaffRoleAssignment
from inst_operations.services import renewals
from inst_operations.services.invoice_pdf import invoice_pdf
from inst_operations.services.money import invoice_view
from inst_operations.services.notify import deliver

log = logging.getLogger("inst_operations.notices")

# Days before the due date. With the current 15-day payment term the 30-day one never fires; it starts working if the term grows.
PAYMENT_OFFSETS = (30, 15, 7, 3, 1, 0)
YEAR_END_OFFSETS = (60, 30, 14, 7)
PAUSE_OFFSETS = (30, 14, 7, 1)


def provider_admin_ids(db: Session, provider_id) -> list:
    return list(db.scalars(select(StaffRoleAssignment.staff_id).where(
        StaffRoleAssignment.provider_id == provider_id, StaffRoleAssignment.role == "PROVIDER_ADMIN",
        StaffRoleAssignment.status == "ACTIVE")))


def _bucket(days_left: int, offsets: tuple[int, ...]) -> int | None:
    """The reminder that covers today: the smallest offset not below days_left. A day the worker missed is still covered."""
    due = [o for o in offsets if o >= days_left]
    return min(due) if days_left >= 0 and due else None


def send_invoice_email(db: Session, inv: Invoice) -> None:
    """Called once, when the invoice is issued: in-app notice plus the PDF by email. A mail failure never undoes the issue."""
    title = f"Invoice {inv.invoice_number}: INR {inv.amount:.2f}"
    body = f"Invoice {inv.invoice_number} for INR {inv.amount:.2f} is due on {inv.due_on.isoformat()}. A copy is attached."
    admins = provider_admin_ids(db, inv.provider_id)
    deliver(db, admins, kind="billing.invoice_issued", title=title, body=body, dedupe=f"invoice-issued:{inv.invoice_id}",
            provider_id=inv.provider_id, email=False)
    to = {s.email for s in db.scalars(select(Staff).where(Staff.staff_id.in_(admins), Staff.status == "ACTIVE",
                                                          Staff.email_verified_at.is_not(None)))}
    extra = (inv.details or {}).get("recipient", {}).get("invoice_email")
    if extra:
        to.add(extra)
    pdf = invoice_pdf(invoice_view(db, inv), inv.details or {})
    for address in sorted(to):
        try:
            get_sender().send(Mail(to=address, subject=title, body=body,
                                   attachments=((f"{inv.invoice_number}.pdf", pdf, "application/pdf"),)))
        except Exception:  # noqa: BLE001  (the invoice stays issued; it can be downloaded from the portal)
            log.exception("invoice email failed for invoice %s", inv.invoice_id)


def send_payment_reminders(db: Session, today: date) -> int:
    sent = 0
    for inv in db.scalars(select(Invoice).where(Invoice.status.in_(("ISSUED", "PARTIALLY_PAID")))).all():
        days_left = (inv.due_on - today).days
        offset = _bucket(days_left, PAYMENT_OFFSETS)
        if offset is None:
            continue
        when = "today" if days_left == 0 else f"in {days_left} day(s)"
        sent += deliver(db, provider_admin_ids(db, inv.provider_id), kind="billing.payment_due",
                        title=f"Payment due {when}: {inv.invoice_number}",
                        body=f"Invoice {inv.invoice_number} is due on {inv.due_on.isoformat()}.",
                        dedupe=f"inv-reminder:{inv.invoice_id}:{offset}", provider_id=inv.provider_id)
    return sent


def send_renewal_reminders(db: Session, today: date) -> int:
    sent = 0
    for provider_id in db.scalars(select(Provider.provider_id)).all():
        for year in renewals.due_years(db, provider_id, today):
            to_end = year["days_to_year_end"]
            to_pause = (date.fromisoformat(year["pause_date"]) - today).days
            if to_end >= 0:
                key, offset = "end", _bucket(to_end, YEAR_END_OFFSETS)
                body = f"{year['candidates']} student(s) of {year['academic_year']} are not yet renewed. The year ends on {year['year_end']}."
            else:
                key, offset = "pause", _bucket(to_pause, PAUSE_OFFSETS)
                body = f"{year['candidates']} student(s) will stop getting new tests after {year['pause_date']} unless renewed."
            if offset is None:
                continue
            sent += deliver(db, provider_admin_ids(db, provider_id), kind="billing.renewal",
                            title=f"Renew students for {year['next_year']}", body=body,
                            dedupe=f"renewal:{provider_id}:{year['academic_year']}:{key}:{offset}", provider_id=provider_id)
    return sent
