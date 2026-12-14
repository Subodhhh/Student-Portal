"""Answers and solutions at paper upload (expand only: three new nullable / defaulted columns, nothing existing changes)

question_versions.explanation_image_id   the solution as a picture (the text stays in `explanation`)
paper_read_jobs.answer_files             which upload layout was chosen and the answer key / solutions files that came with the paper
paper_read_jobs.solutions_waiting        staff asked for the text of some solution pictures; the reader worker picks these up

Revision ID: 0022_answers_and_solutions
Revises: 0021_paper_read_jobs
"""
import sqlalchemy as sa

from alembic import op
from institute_common.database import JSONType

revision = "0022_answers_and_solutions"
down_revision = "0021_paper_read_jobs"
branch_labels = None
depends_on = None


def _missing(table: str, column: str) -> bool:
    # a database created from the current models already has the column (see 0021): then there is nothing to add
    return column not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if _missing("question_versions", "explanation_image_id"):
        with op.batch_alter_table("question_versions") as batch:      # batch: SQLite cannot add a foreign key with ALTER TABLE
            batch.add_column(sa.Column("explanation_image_id", sa.Uuid(), nullable=True))
            # the name PostgreSQL gives the same key when the table is created from the models (0001 baseline)
            batch.create_foreign_key("question_versions_explanation_image_id_fkey", "question_image_assets",
                                     ["explanation_image_id"], ["asset_id"])
    if _missing("paper_read_jobs", "answer_files"):
        op.add_column("paper_read_jobs", sa.Column("answer_files", JSONType, nullable=True))
    if _missing("paper_read_jobs", "solutions_waiting"):
        op.add_column("paper_read_jobs", sa.Column("solutions_waiting", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("paper_read_jobs", "solutions_waiting")
    op.drop_column("paper_read_jobs", "answer_files")
    with op.batch_alter_table("question_versions") as batch:
        batch.drop_constraint("question_versions_explanation_image_id_fkey", type_="foreignkey")
        batch.drop_column("explanation_image_id")
