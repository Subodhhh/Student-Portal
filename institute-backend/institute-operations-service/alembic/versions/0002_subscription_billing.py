"""Per-student subscription billing, renewals, online payments and refunds

Additive only: new nullable columns, four new tables, and 'DRAFT' added to the allowed invoice statuses.
Safe to run on a database created from the current models (everything is skipped if it already exists).

Revision ID: 0002_subscription_billing
Revises: 0001_operations_baseline
"""
import os

import sqlalchemy as sa
from alembic import op

from institute_common.database import JSONType
from institute_common.migrations import existing_columns
from institute_common.models.ops import PaymentAttempt, RefundRequest, RenewalRequest, StudentBillingRecord

SCHEMA = os.environ.get("DB_SCHEMA", "public")
assert SCHEMA.isidentifier(), "DB_SCHEMA must be a plain identifier"

revision = "0002_subscription_billing"
down_revision = "0001_operations_baseline"
branch_labels = None
depends_on = None

NEW_COLUMNS = {
    "provider_subscriptions": [("academic_year", sa.String(9)), ("unit_price", sa.Numeric(12, 2))],
    "invoices": [("academic_year", sa.String(9)), ("quantity", sa.Integer()), ("unit_price", sa.Numeric(12, 2)), ("details", JSONType)],
}


def upgrade() -> None:
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    if postgres:
        op.execute(f"SET LOCAL search_path TO {SCHEMA}, public")
    for table, columns in NEW_COLUMNS.items():
        have = existing_columns(bind, table)
        for name, kind in columns:
            if name not in have:
                op.add_column(table, sa.Column(name, kind))
    if postgres:     # SQLite (tests) builds the new constraint straight from the models
        op.execute("ALTER TABLE invoices DROP CONSTRAINT IF EXISTS invoices_status_check")
        op.execute("ALTER TABLE invoices ADD CONSTRAINT invoices_status_check "
                   "CHECK (status IN ('DRAFT','ISSUED','PAID','PARTIALLY_PAID','VOID'))")
    for model in (StudentBillingRecord, RenewalRequest, PaymentAttempt, RefundRequest):
        model.__table__.create(bind, checkfirst=True)


def downgrade() -> None:
    raise NotImplementedError("Forward-only: billing history is never dropped.")
