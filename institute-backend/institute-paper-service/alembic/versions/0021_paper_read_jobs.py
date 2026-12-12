"""Question paper upload: paper_read_jobs and paper_read_questions (expand only; new tables, nothing existing changes)

One job per uploaded PDF/Word paper, one row per question read from it (a draft that staff confirm). Downgrade drops both tables.

Revision ID: 0021_paper_read_jobs
Revises: 0020_paper_only_questions
"""
import sqlalchemy as sa

from alembic import op
from institute_common.database import IPAddress, JSONType

revision = "0021_paper_read_jobs"
down_revision = "0020_paper_only_questions"
branch_labels = None
depends_on = None

STATUSES = "'UPLOADED', 'READING', 'REVIEW', 'DONE', 'FAILED', 'CANCELLED'"


def upgrade() -> None:
    # A database created after these tables joined the models already has them (0001_paper_baseline creates missing tables from the
    # current models): then there is nothing to add. One table without the other means something else went wrong: stop.
    tables = set(sa.inspect(op.get_bind()).get_table_names()) & {"paper_read_jobs", "paper_read_questions"}
    if tables == {"paper_read_jobs", "paper_read_questions"}:
        return
    if tables:
        raise RuntimeError(f"Only {sorted(tables)} exists; 0021_paper_read_jobs creates both tables. Fix the schema by hand before upgrading.")
    op.create_table(
        "paper_read_jobs",
        sa.Column("job_id", sa.Uuid(), primary_key=True),
        sa.Column("scope", sa.String(10), nullable=False, server_default="PROVIDER"),
        sa.Column("provider_id", sa.Uuid(), sa.ForeignKey("providers.provider_id")),
        sa.Column("branch_id", sa.Uuid(), sa.ForeignKey("branches.branch_id")),
        sa.Column("subject_id", sa.Uuid(), sa.ForeignKey("subjects.subject_id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="UPLOADED"),
        sa.Column("file_format", sa.String(4), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("source_key", sa.String(300)),
        sa.Column("source_size", sa.BigInteger(), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pages_done", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("question_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("flagged_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("paper_flags", JSONType),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(timezone=True)),
        sa.Column("worker", sa.String(120)),
        sa.Column("paper_id", sa.Uuid(), sa.ForeignKey("papers.paper_id")),
        sa.Column("paper_version_id", sa.Uuid()),
        sa.Column("last_error", sa.String(500)),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("created_ip", IPAddress),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(f"status IN ({STATUSES})", name="paper_read_jobs_status_check"),
        sa.CheckConstraint("file_format IN ('PDF','DOCX')", name="paper_read_jobs_format_check"),
        sa.CheckConstraint("(scope = 'GLOBAL' AND provider_id IS NULL AND branch_id IS NULL) OR (scope = 'PROVIDER' AND provider_id IS NOT NULL)",
                           name="paper_read_jobs_scope_check"),
    )
    op.create_index("ix_paper_read_jobs_claim", "paper_read_jobs", ["status", "locked_until"])
    op.create_index("ix_paper_read_jobs_owner_created", "paper_read_jobs", ["scope", "provider_id", "created_at"])
    op.create_table(
        "paper_read_questions",
        sa.Column("job_id", sa.Uuid(), sa.ForeignKey("paper_read_jobs.job_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("number", sa.Integer(), primary_key=True),
        sa.Column("data", JSONType, nullable=False),
        sa.Column("flags", JSONType, nullable=False),
        sa.Column("confirmed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_table("paper_read_questions")
    op.drop_table("paper_read_jobs")
