"""students.privacy_accepted_at / privacy_version: when and which Privacy Notice a student accepted (additive, both optional)

A student accepts the notice when choosing a password from a setup link. Existing rows stay NULL.

Revision ID: 0004_student_privacy_acceptance
Revises: 0003_students_date_of_birth
"""
import os

import sqlalchemy as sa
from alembic import op

SCHEMA = os.environ.get("DB_SCHEMA", "public")  # the schema this chain lives in; unset keeps today's "public"
assert SCHEMA.isidentifier(), "DB_SCHEMA must be a plain identifier"

revision = "0004_student_privacy_acceptance"
down_revision = "0003_students_date_of_birth"
branch_labels = None
depends_on = None


def _public_search_path() -> None:
    # Transaction-local: a pooled connection may carry an empty session search_path (see alembic/env.py and 0002).
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"SET LOCAL search_path TO {SCHEMA}, public")


def upgrade() -> None:
    _public_search_path()
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("students")}
    if "privacy_accepted_at" not in have:
        op.add_column("students", sa.Column("privacy_accepted_at", sa.DateTime(timezone=True), nullable=True))
    if "privacy_version" not in have:
        op.add_column("students", sa.Column("privacy_version", sa.String(20), nullable=True))


def downgrade() -> None:
    _public_search_path()
    op.drop_column("students", "privacy_version")
    op.drop_column("students", "privacy_accepted_at")
