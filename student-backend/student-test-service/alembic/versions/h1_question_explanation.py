"""Question solution text (expand only)

questions.explanation (TEXT, nullable): the solution the Institute wrote for the question. It is never served during an attempt, only
in the result review. Existing rows stay NULL; old code runs unchanged on the upgraded schema.

Revision ID: h1_question_explanation
Revises: g1_question_types
"""
import sqlalchemy as sa

from alembic import op

revision = "h1_question_explanation"
down_revision = "g1_question_types"
branch_labels = None
depends_on = None


def upgrade():
    if "explanation" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("questions")}:
        op.add_column("questions", sa.Column("explanation", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("questions", "explanation")
