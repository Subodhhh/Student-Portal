"""Billing background tasks:
    python -m inst_operations.worker run-once
Builds draft invoices, sends reminders and checks unconfirmed online payments. Safe to run repeatedly or concurrently."""
import logging
import sys

from institute_common.audit_forward import forward_spool
from institute_common.billing_rules import today_ist
from institute_common.context import service_context
from institute_common.database import new_session
from inst_operations.services import billing, notices, payments

log = logging.getLogger("inst_operations.worker")


def build_drafts(db) -> int:
    drafts = 0
    for sub in billing.per_student_subscriptions(db):
        billing.sync_ledger(db, sub)
        drafts += billing.draft_invoice(db, sub) is not None
    return drafts


def run_once() -> dict:
    """One pass. A step that fails is rolled back and logged without stopping the others."""
    out: dict = {}
    with service_context("operations"), new_session() as db:
        for name, step in (("drafts", build_drafts),
                           ("payment_reminders", lambda d: notices.send_payment_reminders(d, today_ist())),
                           ("renewal_reminders", lambda d: notices.send_renewal_reminders(d, today_ist())),
                           ("reconciled", payments.reconcile),
                           ("audit", lambda d: forward_spool(d, "operations"))):
            try:
                out[name] = step(db)
            except Exception:  # noqa: BLE001
                db.rollback()
                log.exception("worker step %s failed", name)
                out[name] = "FAILED"
    return out


if __name__ == "__main__":
    if sys.argv[1:] != ["run-once"]:
        raise SystemExit(__doc__)
    print(run_once())
