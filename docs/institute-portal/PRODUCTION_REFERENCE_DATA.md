# Production reference data: subjects and the platform Chapters / Topics / Subtopics

Production starts on an EMPTY database. The only data carried over from the development database is the **subject catalogue** and the
**platform Chapter → Topic → Subtopic lists** (with their approved aliases). Everything else is test data and is NOT carried over:
questions, papers, attempts, results, providers, branches, batches, staff, students, provider-owned taxonomy records, alias requests,
notifications, audit logs.

How it travels: as plain JSON files, never as a database copy. Record IDs are new in every database, which is fine because nothing else
refers to them yet. (Do not copy IDs between environments; moving a LIVE database later is a `pg_dump` / restore, not a re-seed.)

## A. Export from the development database (read-only)

Run in the environment whose `DATABASE_URL` points at the development database, into a new empty folder:

    python -m inst_paper.export_taxonomy --out-dir <folder>

It writes `subjects.json` (every ACTIVE subject: code, name) and one file per subject that has platform records (`physics-i.json`, ...), each
with the ACTIVE platform records and the platform's own aliases. Retired and merged records, provider records and any provider's private
spellings are left out. Review the files (they are what production will start with) and keep them in the repository or a release artefact.

The packaged lists in `inst_paper/seed_data/taxonomy/` and `inst_academics/seed_data/subjects.json` are the starting point; the export is
how later edits made by platform administrators in the Chapters & Topics screen are captured.

## B. Load into the fresh production database (operator, after approval)

1. Create the schema: run every service's migrations on the empty database (`alembic upgrade head` per service; each service owns its chain).
2. Create the first Super Admin by the normal bootstrap. Both loaders need an existing staff id (`--actor-staff-id`), recorded as creator.
3. Subjects (dry run first, then `--execute`; matched by CODE, existing subjects are never renamed):

       python -m inst_academics.seed_subjects --actor-staff-id <uuid> --file <folder>/subjects.json
       python -m inst_academics.seed_subjects --actor-staff-id <uuid> --file <folder>/subjects.json --execute

4. Chapters / topics / subtopics (dry run first; it creates and rolls back, so its report is exactly what a run would do):

       python -m inst_paper.seed_taxonomy --actor-staff-id <uuid> --dir <folder>
       python -m inst_paper.seed_taxonomy --actor-staff-id <uuid> --dir <folder> --execute

   Expected: no conflicts, no skipped files. A skipped file means its subject is missing (step 3). Re-running is safe.
5. Check: the Chapters & Topics screen (platform list) shows each subject's tree; counts match the report.

## Not covered here

* The student database is separate; whether the Student portal needs the subject names is not handled by these loaders.
* Backups of the production database (automated snapshots / `pg_dump`) protect everything created after go-live; test one restore before go-live.
* Migrations from an empty database were run on a disposable local PostgreSQL 16 in the two-schema layout (`deploy/db/README.md`): all 13 chains,
  31 Student and 97 Institute tables, a per-schema `pg_dump`/`pg_restore`, and the Institute-to-Student sync over HTTP. Not yet repeated on the
  chosen production server (e.g. a staging RDS) or behind its connection pooler.
* In the two-schema layout run the loaders and exports with the Institute runtime role (`institute_app`), so they see the `institute` schema.
