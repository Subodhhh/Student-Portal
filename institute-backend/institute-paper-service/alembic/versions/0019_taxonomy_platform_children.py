"""Chapters & Topics: a provider's topics may sit under a platform chapter

Topic/subtopic names and aliases were unique per parent. A platform chapter is now the parent of topics of many providers, so
uniqueness becomes per parent AND per list (a provider's, or the platform's): two providers may both add "Dynamics" under the same
platform chapter. Existing rows already satisfy the narrower indexes (every child so far shares its parent's single list), so
nothing is rewritten. Downgrade refuses while two lists share a parent with the same name (the old index would fail).

Revision ID: 0019_taxonomy_platform_children
Revises: 0018_question_bank_search
"""
from alembic import op

revision = "0019_taxonomy_platform_children"
down_revision = "0018_question_bank_search"
branch_labels = None
depends_on = None

# (table, column, old index, provider index, platform index)
TARGETS = (
    ("question_taxonomy_nodes", "name_key", "uq_question_taxonomy_child_name", "uq_question_taxonomy_platform_child_name"),
    ("question_taxonomy_aliases", "alias_key", "uq_question_taxonomy_child_alias", "uq_question_taxonomy_platform_child_alias"),
)


def upgrade() -> None:
    for table, column, own, platform in TARGETS:
        op.execute(f"DROP INDEX IF EXISTS {own}")
        op.execute(f"CREATE UNIQUE INDEX {own} ON {table} (parent_id, provider_id, {column}) "
                   "WHERE parent_id IS NOT NULL AND provider_id IS NOT NULL")
        op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {platform} ON {table} (parent_id, {column}) "
                   "WHERE parent_id IS NOT NULL AND provider_id IS NULL")


def downgrade() -> None:
    for table, column, own, platform in TARGETS:
        op.execute(f"DROP INDEX IF EXISTS {own}")
        op.execute(f"DROP INDEX IF EXISTS {platform}")
        op.execute(f"CREATE UNIQUE INDEX {own} ON {table} (parent_id, {column}) WHERE parent_id IS NOT NULL")
