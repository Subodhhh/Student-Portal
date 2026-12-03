"""Seed the PLATFORM Chapter -> Topic -> Subtopic list of each subject from seed_data/taxonomy/*.json (docs/institute-portal/TAXONOMY_ALIASES_PLAN.md).

One list per subject, irrespective of the exam (JEE Main / Advanced, NEET UG, MHT-CET). The files are data a person reviews, not code:
  {"subject": "Physics", "aliases": ["..."], "chapters": [{"name": "Kinematics", "part": 1, "topics": [{"name": "...", "subtopics": ["..."]}]}]}
The catalogue has numbered subjects (Physics-I, Physics-II, ...): a chapter's `part` (1 or 2) says which one it belongs to, so one file
feeds both. A file whose chapters carry no `part` is loaded into the plain subject of that name or code (the export of a live database is
such a file: one per subject, named like the numbered subject). Any chapter, topic or subtopic may also carry "aliases": ["..."]
(approved other spellings of the PLATFORM record) - they are added when missing.
Rules:
  * Safe to re-run: a record that already exists on the platform list (by name or approved alias) is reused, never duplicated or renamed.
  * Only the platform list is written (provider_id NULL). Provider lists are never touched; provider records that duplicate a seeded
    name are REPORTED so a provider admin can merge them into the platform record.
  * The subject must already exist and be ACTIVE. Numbered subjects are matched by name, case-insensitive: "<subject or alias>" + "-", " " or
    nothing + "I"/"II" or "1"/"2" (Physics-I, Physics II, Maths 2 ...); a missing subject is reported and skipped - this never creates subjects.
  * A name that cannot be created (e.g. a RETIRED platform record with that name) is reported as a conflict and its subtree is skipped.
  * `dry_run=True` (the default everywhere) runs the real creation and rolls everything back, so the report is exactly what a run would do.
"""
import json
from collections import Counter
from pathlib import Path
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from institute_common.models.academics import Subject
from institute_common.models.papers import QuestionTaxonomyAlias, QuestionTaxonomyNode

from inst_paper.services import taxonomy
from inst_paper.services.taxonomy import TaxonomyError

SEED_DIR = Path(__file__).resolve().parent.parent / "seed_data" / "taxonomy"


def load_files(directory: Path = SEED_DIR) -> list[tuple[str, dict]]:
    """[(file name, parsed content)] of every taxonomy seed file, sorted by name (an exported subjects.json belongs to the subject seed)."""
    return [(f.name, json.loads(f.read_text(encoding="utf-8"))) for f in sorted(directory.glob("*.json")) if f.name != "subjects.json"]


def validate(data: dict) -> list[str]:
    """Everything wrong with one seed file (empty list: it is valid): structure, label rules and duplicate names under one parent."""
    problems: list[str] = []
    if not isinstance(data.get("subject"), str) or not data["subject"].strip():
        return ["missing \"subject\""]

    def names(level: str, items, where: str) -> list[dict]:
        seen: set[str] = set()
        out = []
        for item in items if isinstance(items, list) else []:
            raw = item if isinstance(item, str) else (item or {}).get("name")
            try:
                name, key = taxonomy.clean_name(level, raw)
            except TaxonomyError as exc:
                problems.append(f"{where}: {exc.message}")
                continue
            if key in seen:
                problems.append(f"{where}: “{name}” appears twice")
            seen.add(key)
            for alias in (item.get("aliases") or []) if isinstance(item, dict) else []:
                try:
                    taxonomy.clean_name(level, alias)
                except TaxonomyError as exc:
                    problems.append(f"{where} / {name}: alias {exc.message}")
            out.append({"name": name, **({} if isinstance(item, str) else item)})
        return out

    for chapter in names("CHAPTER", data.get("chapters"), data["subject"]):
        for topic in names("TOPIC", chapter.get("topics"), f"{data['subject']} / {chapter['name']}"):
            names("SUBTOPIC", topic.get("subtopics"), f"{data['subject']} / {chapter['name']} / {topic['name']}")
    chapters = [c for c in data.get("chapters") or [] if isinstance(c, dict)]
    parts = [c.get("part") for c in chapters]
    if any(p not in (None, 1, 2) for p in parts):
        problems.append(f"{data['subject']}: a chapter's part must be 1 or 2")
    if len({p is None for p in parts}) > 1:
        problems.append(f"{data['subject']}: either every chapter has a part or none does")
    if not all(isinstance(a, str) and a.strip() for a in data.get("aliases") or []):
        problems.append(f"{data['subject']}: aliases must be non-empty text")
    return problems


ROMAN = {1: "I", 2: "II"}


def _subject(db: Session, data: dict, part: int | None) -> Subject | None:
    """The active-or-not catalogue subject a group of chapters belongs to: the numbered one for a part, else the plain name or code."""
    names = [data["subject"], *(data.get("aliases") or [])]
    if part is None:
        lowered = [n.lower() for n in names]
        return db.scalar(select(Subject).where(func.lower(Subject.name).in_(lowered) | (func.upper(Subject.code) == data["subject"].upper())))
    wanted = {f"{n}{sep}{p}".lower() for n in names for sep in ("-", " ", "") for p in (ROMAN[part], str(part))}
    return db.scalar(select(Subject).where(func.lower(Subject.name).in_(wanted)))


def _provider_duplicates(db: Session, subject_id: UUID) -> list[dict]:
    """Provider records of this subject whose name equals a platform chapter / topic (same level): candidates to merge into it."""
    platform = {(n.level, n.name_key) for n in db.scalars(select(QuestionTaxonomyNode).where(
        QuestionTaxonomyNode.provider_id.is_(None), QuestionTaxonomyNode.subject_id == subject_id, QuestionTaxonomyNode.status == "ACTIVE"))}
    return [{"provider_id": str(n.provider_id), "level": n.level, "name": n.name} for n in db.scalars(select(QuestionTaxonomyNode).where(
        QuestionTaxonomyNode.provider_id.is_not(None), QuestionTaxonomyNode.subject_id == subject_id, QuestionTaxonomyNode.status == "ACTIVE",
        QuestionTaxonomyNode.level.in_(("CHAPTER", "TOPIC")))) if (n.level, n.name_key) in platform][:200]


def seed_file(db: Session, data: dict, *, staff_id: UUID) -> list[dict]:
    """Create the platform records of one seed file that are missing (flushed, not committed): one report per target subject
    (per part when the chapters carry one)."""
    problems = validate(data)
    if problems:
        return [{"subject": data.get("subject"), "problems": problems, "skipped": "the file is not valid"}]
    groups: dict[int | None, list] = {}
    for chapter in data["chapters"]:
        groups.setdefault(chapter.get("part"), []).append(chapter)
    return [_seed_group(db, data, part, chapters, staff_id) for part, chapters in sorted(groups.items(), key=lambda kv: kv[0] or 0)]


def _seed_group(db: Session, data: dict, part: int | None, chapters: list[dict], staff_id: UUID) -> dict:
    label = data["subject"] + (f" part {part}" if part else "")
    subject = _subject(db, data, part)
    report: dict = {"subject": label, "part": part, "chapters_in_file": len(chapters)}
    if subject is None or subject.status != "ACTIVE":
        return {**report, "skipped": "no active subject with this name" if part is None else f"no active subject named like {data['subject']}-{ROMAN[part]}"}
    report["subject_name"] = subject.name
    created, existing, conflicts, aliases = Counter(), Counter(), [], Counter()

    def place(level: str, item, parent: QuestionTaxonomyNode | None) -> QuestionTaxonomyNode | None:
        name = item if isinstance(item, str) else item["name"]
        parent_id = parent.node_id if parent else None
        node, _how = taxonomy.find(db, None, subject.subject_id, level, parent_id, name)
        if node is not None:
            existing[level] += 1
        else:
            try:
                node = taxonomy.create_node(db, provider_id=None, subject_id=subject.subject_id, level=level, parent_id=parent_id, name=name,
                                            staff_id=staff_id, ip=None)
            except TaxonomyError as exc:
                conflicts.append({"level": level, "name": name, "reason": exc.message})
                return None
            created[level] += 1
        for alias in (item.get("aliases") or []) if isinstance(item, dict) else []:
            _text, key = taxonomy.clean_name(level, alias)
            if key == node.name_key or db.scalar(select(QuestionTaxonomyAlias.alias_id).where(QuestionTaxonomyAlias.node_id == node.node_id,
                                                                                              QuestionTaxonomyAlias.alias_key == key)):
                continue
            try:
                with db.begin_nested():
                    taxonomy.add_alias(db, node, alias, staff_id, None)
                aliases[level] += 1
            except TaxonomyError as exc:
                conflicts.append({"level": level, "name": f"{name} / alias {alias}", "reason": exc.message})
        return node

    for chapter in chapters:
        ch = place("CHAPTER", chapter, None)
        for topic in (chapter.get("topics") or []) if ch else []:
            tp = place("TOPIC", topic, ch)
            for sub in (topic.get("subtopics") or []) if tp else []:
                place("SUBTOPIC", sub, tp)
    db.flush()
    return {**report, "subject_id": str(subject.subject_id), "created": dict(created), "existing": dict(existing), "aliases_added": dict(aliases),
            "conflicts": conflicts,
            "provider_duplicates": _provider_duplicates(db, subject.subject_id)}


def seed(db: Session, files: list[tuple[str, dict]], *, staff_id: UUID, dry_run: bool = True) -> dict:
    """Seed every file. A dry run rolls everything back; a real run commits after each subject (a re-run continues where it stopped)."""
    reports = []
    for file_name, data in files:
        reports += [{"file": file_name, **r} for r in seed_file(db, data, staff_id=staff_id)]
        db.rollback() if dry_run else db.commit()
    return {"dry_run": dry_run, "subjects": reports,
            "totals": {"created": sum(sum(r.get("created", {}).values()) for r in reports),
                       "conflicts": sum(len(r.get("conflicts", [])) for r in reports),
                       "skipped": [r["file"] for r in reports if "skipped" in r]}}
