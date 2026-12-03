"""Export the platform subject catalogue and Chapters / Topics / Subtopics of the current database to JSON files (services/taxonomy_export.py),
so a fresh database can be seeded with them (inst_academics.seed_subjects, inst_paper.seed_taxonomy --file). Read-only.

    python -m inst_paper.export_taxonomy --out-dir <new or empty directory>

Nothing else is exported: no questions, papers, attempts, providers, staff or students. Uses DATABASE_URL of the environment it runs in."""
import argparse
import json
import sys
from pathlib import Path

from institute_common.context import service_context
from institute_common.database import new_session
from inst_paper.services.taxonomy_export import export_platform


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m inst_paper.export_taxonomy", description=__doc__.split("\n\n")[0])
    ap.add_argument("--out-dir", type=Path, required=True, help="directory to write into (created; must be empty)")
    a = ap.parse_args(argv)
    if a.out_dir.exists() and any(a.out_dir.iterdir()):
        print("--out-dir must be empty.", file=sys.stderr)
        return 2
    with service_context("paper"), new_session() as db:
        files = export_platform(db)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (a.out_dir / name).write_text(json.dumps(content, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"written": sorted(files), "directory": str(a.out_dir)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
