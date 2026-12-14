"""Paper migrations 0020_paper_only_questions and 0021_paper_read_jobs on REAL PostgreSQL (each test in its own throwaway database on the
TEST_DATABASE_URL server). A database that existed before them gets the column and both tables; existing questions stay in the bank
(paper_only FALSE); the downgrade refuses while a paper-only question exists. Skipped on the default SQLite run."""
import pytest
from sqlalchemy.exc import IntegrityError

from tests.test_marking_migrations_pg import BRANCH, PROVIDER, QUESTION, SUBJECT, seed_whole_number_data
from tests.test_paper_migration_0006_pg import AFTER_PAPER, PAPER_HEAD, alembic, db, head, paper_at, run, sql  # noqa: F401
from tests.test_paper_migration_0006_pg import pytestmark  # noqa: F401

BEFORE = "0019_taxonomy_platform_children"


def an_older_database(db) -> None:
    """0001 builds missing tables from the current models, so take the new column and tables away again: this is what a database
    that existed before them (every real one) looks like."""
    paper_at(db, BEFORE)
    for s in AFTER_PAPER:
        run(db, s, "upgrade", "head")
    seed_whole_number_data(db)
    sql(db, "drop table if exists paper_read_questions, paper_read_jobs")
    sql(db, "alter table bank_questions drop column if exists paper_only")


def test_an_older_database_gets_the_column_and_both_tables(db):
    an_older_database(db)
    run(db, "paper", "upgrade", "head")
    assert head(db) == PAPER_HEAD == "0022_answers_and_solutions"
    assert sql(db, f"select paper_only from bank_questions where question_id = '{QUESTION}'") == [(False,)]      # still in the bank
    sql(db, f"insert into paper_read_jobs(job_id, scope, provider_id, branch_id, subject_id, file_format, file_name, source_size, source_sha256, created_by) "
            f"values ('00000000-0000-0000-0000-0000000000a1', 'PROVIDER', '{PROVIDER}', '{BRANCH}', '{SUBJECT}', 'PDF', 'p.pdf', 1, 'h', gen_random_uuid())")
    sql(db, "insert into paper_read_questions(job_id, number, data, flags) values ('00000000-0000-0000-0000-0000000000a1', 1, '{}', '[]')")
    with pytest.raises(IntegrityError):
        sql(db, "update paper_read_jobs set status = 'BOGUS'")
    sql(db, "update paper_read_jobs set status = 'DONE'")
    sql(db, "delete from paper_read_jobs")                                              # the questions go with their job (cascade)
    assert sql(db, "select count(*) from paper_read_questions") == [(0,)]


def test_a_database_that_already_has_them_is_accepted_as_it_is(db):
    paper_at(db, BEFORE)
    run(db, "paper", "upgrade", "head")                                                 # 0001 created them from the models
    assert head(db) == PAPER_HEAD


def test_downgrade_refuses_while_a_paper_only_question_exists(db):
    an_older_database(db)
    run(db, "paper", "upgrade", "head")
    sql(db, "update bank_questions set paper_only = true")
    assert alembic(db, "paper", "downgrade", BEFORE).returncode != 0 and head(db) == PAPER_HEAD
    sql(db, "update bank_questions set paper_only = false")
    run(db, "paper", "downgrade", BEFORE)
    assert head(db) == BEFORE and sql(db, "select to_regclass('paper_read_jobs')") == [(None,)]
    run(db, "paper", "upgrade", "head")                                                 # and up again
