"""Seed the platform Chapters / Topics / Subtopics from inst_paper/seed_data/taxonomy/*.json (services/taxonomy_seed.py).
Run by an operator only, and only after reviewing the dry run.

    python -m inst_paper.seed_taxonomy --actor-staff-id <uuid> [--dir <folder>] [--file physics.json]             dry run: a JSON report, nothing written
    python -m inst_paper.seed_taxonomy --actor-staff-id <uuid> [--dir <folder>] [--file physics.json] --execute   create the missing platform records

--dir: read the seed files from another folder (default: the packaged lists) - e.g. the output of inst_paper.export_taxonomy.
--actor-staff-id is the operator's staff id; it is recorded as the creator of every new record and in the audit log.
Uses the database in DATABASE_URL of the environment it runs in. Re-running is safe (existing records are reused)."""
import argparse
import json
import sys
from pathlib import Path
from uuid import UUID

from institute_common.context import service_context
from institute_common.core import audit
from institute_common.database import new_session
from institute_common.models.staff import Staff
from inst_paper.services.taxonomy_seed import SEED_DIR, load_files, seed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m inst_paper.seed_taxonomy", description=__doc__.split("\n\n")[0])
    ap.add_argument("--actor-staff-id", type=UUID, required=True, help="the operator's staff id (recorded as creator and in the audit)")
    ap.add_argument("--dir", type=Path, default=SEED_DIR, help="folder of seed files (default: the packaged lists)")
    ap.add_argument("--file", action="append", help=f"only this file of {SEED_DIR.name}/ (repeatable; default: all)")
    ap.add_argument("--execute", action="store_true", help="really create records (without it: a dry run)")
    a = ap.parse_args(argv)
    files = [(n, d) for n, d in load_files(a.dir) if not a.file or n in a.file]
    if not files or (a.file and len(files) != len(set(a.file))):
        print("No such seed file.", file=sys.stderr)
        return 2
    with service_context("paper"), new_session() as db:
        if db.get(Staff, a.actor_staff_id) is None:            # never attribute records to an id nobody can trace
            print("Unknown --actor-staff-id.", file=sys.stderr)
            return 2
        report = seed(db, files, staff_id=a.actor_staff_id, dry_run=not a.execute)
        if a.execute:
            audit.record(db, "taxonomy.seed", "SUCCESS", actor=a.actor_staff_id, details={"totals": report["totals"]})
            db.commit()
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
