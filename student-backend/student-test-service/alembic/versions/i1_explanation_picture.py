"""Solution picture of a question (expand only)

questions.explanation_image (VARCHAR(64), nullable, -> question_images.checksum): the solution as a picture. Like `explanation` it is
never served during an attempt, only in the result review. Existing rows stay NULL; old code runs unchanged on the upgraded schema.

Revision ID: i1_explanation_picture
Revises: h1_question_explanation
"""
import sqlalchemy as sa

from alembic import op

revision = "i1_explanation_picture"
down_revision = "h1_question_explanation"
branch_labels = None
depends_on = None


def upgrade():
    if "explanation_image" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("questions")}:
        with op.batch_alter_table("questions") as batch:        # batch: SQLite cannot add a foreign key with ALTER TABLE
            batch.add_column(sa.Column("explanation_image", sa.String(64), nullable=True))
            # the name PostgreSQL gives the same key when the table is created from the models
            batch.create_foreign_key("questions_explanation_image_fkey", "question_images", ["explanation_image"], ["checksum"])


def downgrade():
    with op.batch_alter_table("questions") as batch:
        batch.drop_constraint("questions_explanation_image_fkey", type_="foreignkey")
        batch.drop_column("explanation_image")
