"""Paper migration 0019_taxonomy_platform_children on REAL PostgreSQL (each test in its own throwaway database on the TEST_DATABASE_URL
server): a topic / subtopic name (and alias) is unique per parent AND per list, so a provider's topic may share a name with a platform
topic under the same platform chapter, but not repeat inside its own list; the downgrade restores the one-name-per-parent rule and so
fails while two lists share a name under one parent. Skipped on the default SQLite run."""
import pytest
from sqlalchemy.exc import IntegrityError

from tests.test_marking_migrations_pg import PROVIDER, SUBJECT
from tests.test_paper_migration_0006_pg import PAPER_HEAD, alembic, db, head, run, sql  # noqa: F401
from tests.test_paper_migration_0006_pg import pytestmark  # noqa: F401
from tests.test_paper_migration_0017_pg import at_0016_with_a_chapter, chapter  # noqa: F401

BEFORE = "0018_question_bank_search"


def topic(db, name: str, parent: str, provider: str = "null") -> str:
    return sql(db, f"insert into question_taxonomy_nodes(node_id, provider_id, subject_id, parent_id, level, name, name_key, created_by) "
                   f"values (gen_random_uuid(), {provider}, '{SUBJECT}', '{parent}', 'TOPIC', '{name}', lower('{name}'), gen_random_uuid()) "
                   f"returning node_id")[0][0]


def alias(db, node: str, parent: str, text: str, provider: str = "null") -> None:
    sql(db, f"insert into question_taxonomy_aliases(alias_id, node_id, provider_id, subject_id, parent_id, alias, alias_key, approved_by) "
            f"values (gen_random_uuid(), '{node}', {provider}, '{SUBJECT}', '{parent}', '{text}', lower('{text}'), gen_random_uuid())")


def test_names_are_unique_per_parent_and_per_list(db):
    at_0016_with_a_chapter(db)
    run(db, "paper", "upgrade", "head")
    assert head(db) == PAPER_HEAD == "0019_taxonomy_platform_children"
    mine = f"'{PROVIDER}'"
    platform = chapter(db, "Mechanics")
    shared = topic(db, "Dynamics", platform)                                   # the platform's topic ...
    own = topic(db, "Dynamics", platform, mine)                                # ... and a provider's, under the SAME platform chapter
    with pytest.raises(IntegrityError):
        topic(db, "Dynamics", platform)                                        # but never twice in the platform list
    with pytest.raises(IntegrityError):
        topic(db, "Dynamics", platform, mine)                                  # nor twice in one provider's list
    alias(db, shared, platform, "Kinetics")
    alias(db, own, platform, "Kinetics", mine)                                 # the same spelling in two lists
    with pytest.raises(IntegrityError):
        alias(db, shared, platform, "Kinetics")
    with pytest.raises(IntegrityError):
        alias(db, own, platform, "Kinetics", mine)


def test_downgrade_fails_while_two_lists_share_a_name_and_works_after(db):
    at_0016_with_a_chapter(db)
    run(db, "paper", "upgrade", "head")
    platform = chapter(db, "Mechanics")
    topic(db, "Dynamics", platform)
    own = topic(db, "Dynamics", platform, f"'{PROVIDER}'")
    refused = alembic(db, "paper", "downgrade", BEFORE)
    assert refused.returncode != 0 and head(db) == PAPER_HEAD                  # the old per-parent index can not be rebuilt
    sql(db, f"delete from question_taxonomy_nodes where node_id = '{own}'")
    run(db, "paper", "downgrade", BEFORE)
    assert head(db) == BEFORE
    with pytest.raises(IntegrityError):
        topic(db, "Dynamics", platform)                                        # one name per parent again
    run(db, "paper", "upgrade", "head")                                        # and up again
    assert head(db) == PAPER_HEAD
