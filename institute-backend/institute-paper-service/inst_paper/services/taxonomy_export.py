"""Export the PLATFORM taxonomy (and the subject catalogue) of a live database as files the seed loaders read back, so a fresh database
(another server, production) can start with exactly these reference records and nothing else - no questions, providers, staff, students.

  * One file per subject, named after it (physics-i.json), in the taxonomy_seed format: {"subject", "chapters": [{"name", "aliases", "topics":
    [{"name", "aliases", "subtopics": [{"name", "aliases"}]}]}]} - without "part", the subject name is the numbered subject itself.
  * Only ACTIVE platform records and the platform's own aliases: provider records, retired and merged records and other providers'
    private spellings are test data or private and are not exported.
  * subjects.json: [{"code", "name"}] of every ACTIVE subject (the format of inst_academics.seed_subjects).
Read-only: nothing is written to the database.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from institute_common.models.academics import Subject
from institute_common.models.papers import QuestionTaxonomyAlias, QuestionTaxonomyNode


def slug(name: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")


def _build(node: QuestionTaxonomyNode, child_key: str | None, aliases: dict, children: dict) -> dict:
    out = {"name": node.name, "aliases": aliases.get(node.node_id, [])}
    if child_key:
        out[child_key] = [_build(c, {"TOPIC": "subtopics"}.get(c.level), aliases, children) for c in children.get(node.node_id, [])]
    return out


def export_platform(db: Session) -> dict[str, object]:
    """{file name: content} - subjects.json plus one taxonomy file per subject that has platform records."""
    subjects = db.scalars(select(Subject).where(Subject.status == "ACTIVE").order_by(Subject.code)).all()
    files: dict[str, object] = {"subjects.json": [{"code": s.code, "name": s.name} for s in subjects]}
    for subject in subjects:
        nodes = db.scalars(select(QuestionTaxonomyNode).where(
            QuestionTaxonomyNode.provider_id.is_(None), QuestionTaxonomyNode.subject_id == subject.subject_id,
            QuestionTaxonomyNode.status == "ACTIVE").order_by(QuestionTaxonomyNode.name)).all()
        if not nodes:
            continue
        aliases: dict = {}
        for a in db.scalars(select(QuestionTaxonomyAlias).where(QuestionTaxonomyAlias.node_id.in_([n.node_id for n in nodes]),
                                                                QuestionTaxonomyAlias.provider_id.is_(None)).order_by(QuestionTaxonomyAlias.alias)):
            aliases.setdefault(a.node_id, []).append(a.alias)
        children: dict = {}
        for n in nodes:
            children.setdefault(n.parent_id, []).append(n)

        files[f"{slug(subject.name)}.json"] = {"subject": subject.name,
                                               "chapters": [_build(c, "topics", aliases, children) for c in children.get(None, [])]}
    return files
