"""Create the platform subject catalogue from inst_academics/seed_data/subjects.json (or --file): [{"code": "SUB004", "name": "Physics-I"}, ...].
Run by an operator only, and only after reviewing the dry run. A fresh production database starts with no subjects; the taxonomy seed
(inst_paper.seed_taxonomy) attaches chapters and topics to these subjects by name.

    python -m inst_academics.seed_subjects --actor-staff-id <uuid> [--file path.json]             dry run: a JSON report, nothing written
    python -m inst_academics.seed_subjects --actor-staff-id <uuid> [--file path.json] --execute   create the missing subjects

Safe to re-run: a subject is matched by CODE; an existing one is never renamed, re-activated or deleted (a different name under an
existing code is reported). --actor-staff-id is recorded as creator and in the audit log. Uses DATABASE_URL of the environment."""
import argparse
import json
import re
import sys
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from institute_common.context import service_context
from institute_common.core import audit
from institute_common.database import new_session
from institute_common.models.academics import Subject
from institute_common.models.staff import Staff

DEFAULT_FILE = Path(__file__).resolve().parent / "seed_data" / "subjects.json"
CODE = re.compile(r"^[A-Z0-9_]{2,30}$")                     # the same rules as POST /subjects (SubjectIn)


def seed(db: Session, items: list[dict], *, staff_id: UUID, dry_run: bool = True) -> dict:
    """Create the subjects of `items` that do not exist yet (by code). A dry run rolls back; a real run commits."""
    report = {"dry_run": dry_run, "created": [], "existing": [], "name_differs": [], "invalid": []}
    seen: set[str] = set()
    for item in items:
        code, name = item.get("code"), (item.get("name") or "").strip()
        if not isinstance(code, str) or not CODE.match(code) or not 2 <= len(name) <= 120 or code in seen:
            report["invalid"].append(item)
            continue
        seen.add(code)
        row = db.scalar(select(Subject).where(Subject.code == code))
        if row is None:
            db.add(Subject(code=code, name=name, created_by=staff_id))
            report["created"].append(code)
        else:
            report["existing"].append(code)
            if row.name != name:
                report["name_differs"].append({"code": code, "in_database": row.name, "in_file": name})
    if dry_run or report["invalid"]:
        db.rollback()
        report["rolled_back"] = True
    else:
        db.flush()
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m inst_academics.seed_subjects", description=__doc__.split("\n\n")[0])
    ap.add_argument("--actor-staff-id", type=UUID, required=True, help="the operator's staff id (recorded as creator and in the audit)")
    ap.add_argument("--file", type=Path, default=DEFAULT_FILE, help="subjects JSON (default: the packaged list)")
    ap.add_argument("--execute", action="store_true", help="really create the subjects (without it: a dry run)")
    a = ap.parse_args(argv)
    items = json.loads(a.file.read_text(encoding="utf-8"))
    with service_context("academics"), new_session() as db:
        if db.get(Staff, a.actor_staff_id) is None:            # never attribute records to an id nobody can trace
            print("Unknown --actor-staff-id.", file=sys.stderr)
            return 2
        report = seed(db, items, staff_id=a.actor_staff_id, dry_run=not a.execute)
        if a.execute and not report["invalid"]:
            audit.record(db, "subject.seed", "SUCCESS", actor=a.actor_staff_id, details={"created": report["created"]})
            db.commit()
    print(json.dumps(report, indent=1))
    return 1 if report["invalid"] else 0


if __name__ == "__main__":
    sys.exit(main())
