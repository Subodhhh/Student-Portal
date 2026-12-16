"""Bulk student import: one job per uploaded file, one row per student

Additive only: creates `student_import_jobs` and `student_import_rows`; no existing table, column or row is changed.

Revision ID: 0006_student_import
Revises: 0005_enrollment_list_indexes
"""
import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import INET, JSONB

SCHEMA = os.environ.get("DB_SCHEMA", "public")  # the schema this chain lives in; unset keeps today's "public"
assert SCHEMA.isidentifier(), "DB_SCHEMA must be a plain identifier"

revision = "0006_student_import"
down_revision = "0005_enrollment_list_indexes"
branch_labels = None
depends_on = None

JSON = JSONB().with_variant(sa.JSON(), "sqlite")


def _public_search_path() -> None:
    # Transaction-local: a pooled connection may carry an empty session search_path (see alembic/env.py).
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"SET LOCAL search_path TO {SCHEMA}, public")


def upgrade() -> None:
    _public_search_path()
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "student_import_jobs" not in existing:
        op.create_table(
            "student_import_jobs",
            sa.Column("job_id", sa.Uuid(), primary_key=True),
            sa.Column("provider_id", sa.Uuid(), sa.ForeignKey("providers.provider_id"), nullable=False),
            sa.Column("branch_id", sa.Uuid(), sa.ForeignKey("branches.branch_id")),
            sa.Column("mode", sa.String(10), nullable=False),
            sa.Column("file_name", sa.String(255), nullable=False),
            sa.Column("status", sa.String(10), nullable=False),
            sa.Column("total", sa.Integer(), nullable=False),
            sa.Column("created_by", sa.Uuid(), nullable=False),
            sa.Column("created_ip", INET().with_variant(sa.String(45), "sqlite")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("started_at", sa.DateTime(timezone=True)),
            sa.Column("finished_at", sa.DateTime(timezone=True)),
            sa.CheckConstraint("mode IN ('BRANCH', 'INSTITUTE')", name="student_import_jobs_mode_check"),
            sa.CheckConstraint("status IN ('PREVIEW', 'RUNNING', 'DONE')", name="student_import_jobs_status_check"),
            sa.CheckConstraint("(mode = 'BRANCH') = (branch_id IS NOT NULL)", name="student_import_jobs_branch_check"),
        )
        op.create_index("ix_student_import_jobs_provider_id", "student_import_jobs", ["provider_id"])
    if "student_import_rows" not in existing:
        op.create_table(
            "student_import_rows",
            sa.Column("job_id", sa.Uuid(), sa.ForeignKey("student_import_jobs.job_id", ondelete="CASCADE"), nullable=False),
            sa.Column("row_no", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(10), nullable=False),
            sa.Column("kind", sa.String(10)),
            sa.Column("errors", JSON),
            sa.Column("payload", JSON, nullable=False),
            sa.Column("student_id", sa.String(20)),
            sa.Column("enrollment_id", sa.String(36)),
            sa.Column("link_status", sa.String(10), nullable=False, server_default="NONE"),
            sa.Column("link_error", sa.String(300)),
            sa.PrimaryKeyConstraint("job_id", "row_no"),
            sa.CheckConstraint("status IN ('VALID', 'INVALID', 'SKIPPED', 'ENROLLED', 'FAILED')", name="student_import_rows_status_check"),
            sa.CheckConstraint("link_status IN ('NONE', 'PENDING', 'SENT', 'FAILED')", name="student_import_rows_link_check"),
        )


def downgrade() -> None:
    _public_search_path()
    op.drop_table("student_import_rows")
    op.drop_table("student_import_jobs")
