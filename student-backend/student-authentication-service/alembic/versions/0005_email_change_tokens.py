"""password_setup_reset_tokens.new_email + token type EMAIL_CHANGE: a student's email change takes effect only after the link sent to the new address is opened

Additive: one nullable column, and the token_type CHECK now also allows EMAIL_CHANGE. Existing rows are untouched.

Revision ID: 0005_email_change_tokens
Revises: 0004_student_privacy_acceptance
"""
import os

import sqlalchemy as sa
from alembic import op

SCHEMA = os.environ.get("DB_SCHEMA", "public")  # the schema this chain lives in; unset keeps today's "public"
assert SCHEMA.isidentifier(), "DB_SCHEMA must be a plain identifier"

revision = "0005_email_change_tokens"
down_revision = "0004_student_privacy_acceptance"
branch_labels = None
depends_on = None

TABLE = "password_setup_reset_tokens"
CHECK = "password_setup_reset_tokens_type_check"


def _public_search_path() -> None:
    # Transaction-local: a pooled connection may carry an empty session search_path (see alembic/env.py and 0002).
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"SET LOCAL search_path TO {SCHEMA}, public")


def _set_check(types: str) -> None:
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CHECK}")
    op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {CHECK} CHECK (token_type IN ({types}))")


def upgrade() -> None:
    _public_search_path()
    if "new_email" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}:
        op.add_column(TABLE, sa.Column("new_email", sa.String(255), nullable=True))
    _set_check("'PASSWORD_SETUP', 'PASSWORD_RESET', 'EMAIL_CHANGE'")


def downgrade() -> None:
    _public_search_path()
    op.execute(f"DELETE FROM {TABLE} WHERE token_type = 'EMAIL_CHANGE'")
    _set_check("'PASSWORD_SETUP', 'PASSWORD_RESET'")
    op.drop_column(TABLE, "new_email")
