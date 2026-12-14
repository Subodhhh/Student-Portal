"""Paper migration 0022_answers_and_solutions on REAL PostgreSQL (throwaway database on the TEST_DATABASE_URL server): a database
migrated before the three columns joined the models gets them; downgrade removes them; upgrade again works."""
import os

import pytest

from tests.test_paper_migration_0006_pg import PAPER_HEAD, db, head, paper_at, run, sql  # noqa: F401

pytestmark = pytest.mark.skipif(not (os.environ.get("TEST_DATABASE_URL") or "").startswith("postgresql"),
                                reason="needs a disposable PostgreSQL (TEST_DATABASE_URL)")

ADDED = [("paper_read_jobs", "answer_files"), ("paper_read_jobs", "solutions_waiting"), ("question_versions", "explanation_image_id")]


def columns(url) -> list[tuple]:
    rows = sql(url, "select table_name, column_name from information_schema.columns where column_name in "
                    "('answer_files', 'solutions_waiting', 'explanation_image_id') order by 1, 2")
    return [tuple(r) for r in rows]


def test_0022_adds_its_columns_to_an_older_database_and_takes_them_back(db):
    paper_at(db, "0021_paper_read_jobs")
    for table, column in ADDED:                      # 0001 builds tables from today's models: make the database look older
        sql(db, f"alter table {table} drop column if exists {column}")
    run(db, "paper", "upgrade", "head")
    assert head(db) == PAPER_HEAD and columns(db) == ADDED
    assert sql(db, "select count(*) from pg_constraint where conname = 'question_versions_explanation_image_id_fkey'") == [(1,)]
    run(db, "paper", "downgrade", "0021_paper_read_jobs")
    assert columns(db) == []
    run(db, "paper", "upgrade", "head")
    assert columns(db) == ADDED
