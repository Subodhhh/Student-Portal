"""The platform taxonomy seed (services/taxonomy_seed.py): the shipped lists are valid, and loading them is idempotent, platform-only,
rolled back in a dry run and reports problems instead of guessing."""
from uuid import uuid4


from institute_common.models.academics import Subject
from institute_common.models.papers import QuestionTaxonomyNode
from inst_paper.services import taxonomy, taxonomy_seed
from sqlalchemy import func, select
from tests.test_question_bank import bank  # noqa: F401  (fixture)

FILES = taxonomy_seed.load_files()


def test_four_lists_ship_and_each_is_valid():
    assert sorted(d["subject"] for _n, d in FILES) == ["Biology", "Chemistry", "Mathematics", "Physics"]
    for name, data in FILES:
        assert taxonomy_seed.validate(data) == [], name
        assert len(data["chapters"]) >= 25 and all(len(c["topics"]) >= 2 for c in data["chapters"]), name
        assert {c["part"] for c in data["chapters"]} == {1, 2}, name                         # every chapter belongs to Part I or Part II


def counts(db):
    return dict(db.execute(select(QuestionTaxonomyNode.level, func.count()).where(QuestionTaxonomyNode.provider_id.is_(None))
                           .group_by(QuestionTaxonomyNode.level)).all())


def test_validate_reports_bad_files():
    assert taxonomy_seed.validate({}) == ["missing \"subject\""]
    bad = {"subject": "X", "chapters": [{"name": "A", "topics": [{"name": "t"}, {"name": " T "}]}, {"name": "a"}, {"name": ""}]}
    problems = taxonomy_seed.validate(bad)
    assert any("appears twice" in p for p in problems) and len(problems) == 3


def test_seeding_is_idempotent_platform_only_and_dry_run_writes_nothing(bank, db_factory, world):    # noqa: F811
    data = next(d for _n, d in FILES if d["subject"] == "Physics")
    staff = uuid4()
    with db_factory() as db:
        p1, p2 = Subject(code="SUB004", name="Physics-I"), Subject(code="SUB005", name="Physics-II")        # the catalogue's numbered subjects
        db.add_all([p1, p2])
        db.flush()
        before = taxonomy.create_node(db, provider_id=world["p1"], subject_id=p1.subject_id, level="CHAPTER", parent_id=None,
                                      name="Kinematics", staff_id=staff, ip=None)             # a provider's own record with a seeded name
        db.commit()
        dry = taxonomy_seed.seed(db, [("physics.json", data)], staff_id=staff, dry_run=True)
        assert dry["totals"]["created"] > 0 and counts(db) == {}                            # reported, then rolled back
        real = taxonomy_seed.seed(db, [("physics.json", data)], staff_id=staff, dry_run=False)
        n = counts(db)
        assert real["totals"]["created"] == n["CHAPTER"] + n["TOPIC"] == len(data["chapters"]) + sum(len(c["topics"]) for c in data["chapters"])
        # each chapter went to the subject of its part, and only there
        for part, subject in ((1, p1), (2, p2)):
            names = {c["name"] for c in data["chapters"] if c["part"] == part}
            got = set(db.scalars(select(QuestionTaxonomyNode.name).where(
                QuestionTaxonomyNode.subject_id == subject.subject_id, QuestionTaxonomyNode.level == "CHAPTER", QuestionTaxonomyNode.provider_id.is_(None))))
            assert got == names and names
        by_part = {r["part"]: r for r in real["subjects"]}
        assert [(d["level"], d["name"]) for d in by_part[1]["provider_duplicates"]] == [("CHAPTER", "Kinematics")] and by_part[2]["provider_duplicates"] == []
        again = taxonomy_seed.seed(db, [("physics.json", data)], staff_id=staff, dry_run=False)
        assert again["totals"]["created"] == 0 and counts(db) == n                          # nothing duplicated
        assert db.get(QuestionTaxonomyNode, before.node_id).provider_id == world["p1"]       # the provider's record is untouched
        assert all(node.provider_id is None for node in db.scalars(select(QuestionTaxonomyNode).where(QuestionTaxonomyNode.node_id != before.node_id)))


def test_numbered_subject_names_are_matched_in_every_spelling(bank, db_factory):    # noqa: F811
    staff = uuid4()
    data = {"subject": "Mathematics", "aliases": ["Maths"], "chapters": [{"name": "Limits", "part": 2, "topics": []}, {"name": "Sets", "part": 1, "topics": []}]}
    with db_factory() as db:
        db.add_all([Subject(code="M1", name="Maths 1"), Subject(code="M2", name="mathematics-II")])
        db.commit()
        r = taxonomy_seed.seed(db, [("m.json", data)], staff_id=staff, dry_run=False)["subjects"]
        assert [(x["part"], x["subject_name"], x["created"]) for x in r] == [(1, "Maths 1", {"CHAPTER": 1}), (2, "mathematics-II", {"CHAPTER": 1})]


def test_a_part_without_its_subject_is_skipped_and_a_mixed_file_is_invalid(bank, db_factory):    # noqa: F811
    staff = uuid4()
    data = {"subject": "Biology", "chapters": [{"name": "Cell", "part": 1, "topics": []}, {"name": "Evolution", "part": 2, "topics": []}]}
    with db_factory() as db:
        db.add(Subject(code="SUB002", name="Biology-I"))
        db.commit()
        r = taxonomy_seed.seed(db, [("b.json", data)], staff_id=staff, dry_run=False)
        assert [(x["part"], "skipped" in x) for x in r["subjects"]] == [(1, False), (2, True)]
        assert counts(db) == {"CHAPTER": 1}
    assert any("every chapter has a part or none" in p for p in taxonomy_seed.validate({"subject": "X", "chapters": [{"name": "A", "part": 1}, {"name": "B"}]}))
    assert any("part must be 1 or 2" in p for p in taxonomy_seed.validate({"subject": "X", "chapters": [{"name": "A", "part": 3}]}))


def test_a_missing_subject_and_a_retired_name_are_reported_not_guessed(bank, db_factory):    # noqa: F811
    staff = uuid4()
    with db_factory() as db:
        missing = taxonomy_seed.seed(db, [("x.json", {"subject": "Astrology", "chapters": [{"name": "A", "topics": []}]})], staff_id=staff, dry_run=False)
        assert missing["totals"]["skipped"] == ["x.json"] and counts(db) == {}
        node = taxonomy.create_node(db, provider_id=None, subject_id=bank["phy"], level="CHAPTER", parent_id=None, name="Optics",
                                    staff_id=staff, ip=None)
        taxonomy.retire(db, node, staff)
        db.commit()
        data = {"subject": "PHYSICS", "chapters": [{"name": "Optics", "topics": [{"name": "Lenses"}]}, {"name": "Waves", "topics": []}]}
        r = taxonomy_seed.seed(db, [("p.json", data)], staff_id=staff, dry_run=False)["subjects"][0]
        assert [c["name"] for c in r["conflicts"]] == ["Optics"] and r["created"] == {"CHAPTER": 1}      # code match, retired name skipped with its topics
        assert db.scalar(select(func.count()).select_from(Subject).where(Subject.subject_id == bank["phy"])) == 1


def test_a_live_database_is_exported_and_a_fresh_one_is_seeded_from_it(bank, db_factory, world):    # noqa: F811
    """Production starts with the subjects and the platform lists of the old database - and nothing else."""
    from sqlalchemy import delete
    from institute_common.models.papers import QuestionTaxonomyAlias
    from inst_paper.services.taxonomy_export import export_platform
    staff = uuid4()
    with db_factory() as db:
        p1 = Subject(code="SUB004", name="Physics-I")
        db.add(p1)
        db.flush()
        data = {"subject": "Physics", "chapters": [{"name": "Kinematics", "part": 1, "aliases": ["Motion"], "topics": [
            {"name": "Projectile motion", "subtopics": [{"name": "Range", "aliases": ["Horizontal range"]}]}, {"name": "Relative velocity"}]}]}
        assert taxonomy_seed.seed(db, [("p.json", data)], staff_id=staff, dry_run=False)["totals"]["conflicts"] == 0
        # test data that must NOT travel: a provider's own record, a retired platform record, a provider's private spelling
        taxonomy.create_node(db, provider_id=world["p1"], subject_id=p1.subject_id, level="CHAPTER", parent_id=None, name="Kinematics (our notes)",
                             staff_id=staff, ip=None)
        retired = taxonomy.create_node(db, provider_id=None, subject_id=p1.subject_id, level="CHAPTER", parent_id=None, name="Old chapter",
                                       staff_id=staff, ip=None)
        taxonomy.retire(db, retired, staff)
        db.commit()
        files = export_platform(db)
    assert {"subjects.json", "physics-i.json"} <= set(files)
    [chapter] = files["physics-i.json"]["chapters"]
    assert chapter["name"] == "Kinematics" and chapter["aliases"] == ["Motion"] and [t["name"] for t in chapter["topics"]] == ["Projectile motion", "Relative velocity"]
    assert chapter["topics"][0]["subtopics"] == [{"name": "Range", "aliases": ["Horizontal range"]}]
    assert {"code": "SUB004", "name": "Physics-I"} in files["subjects.json"]

    def tree(db):
        return {(n.level, n.name): n.parent_id and db.get(QuestionTaxonomyNode, n.parent_id).name
                for n in db.scalars(select(QuestionTaxonomyNode).where(QuestionTaxonomyNode.provider_id.is_(None), QuestionTaxonomyNode.status == "ACTIVE"))}

    with db_factory() as db:
        expected = tree(db)
        db.execute(delete(QuestionTaxonomyAlias))                       # an empty "fresh database": no platform records at all
        for level in ("SUBTOPIC", "TOPIC", "CHAPTER"):                  # children first
            db.execute(delete(QuestionTaxonomyNode).where(QuestionTaxonomyNode.level == level))
        db.commit()
        assert counts(db) == {}
        r = taxonomy_seed.seed(db, [("physics-i.json", files["physics-i.json"])], staff_id=staff, dry_run=False)
        assert r["totals"]["conflicts"] == 0 and tree(db) == expected
        assert sorted(a.alias for a in db.scalars(select(QuestionTaxonomyAlias))) == ["Horizontal range", "Motion"]
        again = taxonomy_seed.seed(db, [("physics-i.json", files["physics-i.json"])], staff_id=staff, dry_run=False)
        assert again["totals"]["created"] == 0 and sum(again["subjects"][0]["aliases_added"].values()) == 0


def test_the_subject_catalogue_seed_is_by_code_and_never_changes_existing_subjects(db_factory):
    import json
    from inst_academics import seed_subjects
    items = json.loads(seed_subjects.DEFAULT_FILE.read_text())
    assert len(items) == 8 and {i["name"] for i in items} >= {"Physics-I", "Physics-II", "Biology-II", "Mathematics-I"}
    staff = uuid4()
    with db_factory() as db:
        db.add(Subject(code="SUB004", name="Physics 1 (renamed)"))
        db.commit()
        dry = seed_subjects.seed(db, items, staff_id=staff, dry_run=True)
        assert len(dry["created"]) == 7 and db.scalar(select(func.count()).select_from(Subject)) == 1          # nothing written
        real = seed_subjects.seed(db, items, staff_id=staff, dry_run=False)
        db.commit()
        assert real["existing"] == ["SUB004"] and real["name_differs"] == [{"code": "SUB004", "in_database": "Physics 1 (renamed)", "in_file": "Physics-I"}]
        assert db.scalar(select(func.count()).select_from(Subject)) == 8
        assert db.scalar(select(Subject.name).where(Subject.code == "SUB004")) == "Physics 1 (renamed)"          # never renamed
        assert seed_subjects.seed(db, items, staff_id=staff, dry_run=False)["created"] == []                                     # idempotent
        bad = seed_subjects.seed(db, [{"code": "bad code", "name": "X"}], staff_id=staff, dry_run=False)
        assert bad["invalid"] and bad["rolled_back"]
