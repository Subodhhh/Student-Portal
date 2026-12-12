"""Paper-owned questions: bank_questions.paper_only (expand only)

A question read from an uploaded paper (or copied from one paper into another) belongs to that paper: paper_only = TRUE keeps it out of
the question bank's search. It is still an ordinary question with immutable versions, so papers, exams and delivery are unchanged.
Existing rows get FALSE. Downgrade refuses while a paper-only question exists.

Revision ID: 0020_paper_only_questions
Revises: 0019_taxonomy_platform_children
"""
import sqlalchemy as sa

from alembic import op

revision = "0020_paper_only_questions"
down_revision = "0019_taxonomy_platform_children"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A database created after this column joined the models already has it (0001_paper_baseline): accept it only when it is exactly
    # what this migration creates, as 0006 does.
    existing = {c["name"]: c for c in sa.inspect(op.get_bind()).get_columns("bank_questions")}
    if "paper_only" in existing:
        have = existing["paper_only"]
        if have["nullable"] or not isinstance(have["type"], sa.Boolean):
            raise RuntimeError("bank_questions.paper_only already exists but is not BOOLEAN NOT NULL. Fix the column by hand before upgrading.")
        return
    op.add_column("bank_questions", sa.Column("paper_only", sa.Boolean(), nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    owned = op.get_bind().execute(sa.text("SELECT count(*) FROM bank_questions WHERE paper_only")).scalar()
    if owned:
        raise RuntimeError(f"{owned} paper-only question(s) exist; they would appear in the bank. Downgrade refused.")
    op.drop_column("bank_questions", "paper_only")
