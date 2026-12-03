"""Chapters & Topics management (docs/institute-portal/TAXONOMY_ALIASES_PLAN.md): "Did you mean …?" suggestions, the tree with
counts, merging duplicates, removing aliases, alias requests (anyone asks, the Provider Admin decides, the requester is told), the
platform list for platform questions, restoring retired records and the "Unlinked names" queue."""
from uuid import UUID, uuid4

from institute_common.models.bulk_import import PaperNotificationOutbox
from institute_common.models.papers import Question
from tests.test_question_bank import bank, q_body  # noqa: F401  (fixture)
from tests.test_question_taxonomy import API, node, tree  # noqa: F401  (fixture)


def suggest(client, h, world, bank, level, value, parent=None, provider="p1"):
    url = f"{API}/question-taxonomy/suggest?subject_id={bank['phy']}&level={level}&value={value}"
    url += f"&provider_id={world[provider]}" if provider else ""
    r = client.get(url + (f"&parent_id={parent}" if parent else ""), headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_suggestions_preselect_the_one_clearly_meant_and_say_where_else_a_name_lives(client, world, bank, tree):
    h, ch = tree["h"], tree["chapter"]
    node(client, h, world["p1"], bank["phy"], "CHAPTER", "Gravitation")
    s = suggest(client, h, world, bank, "CHAPTER", "Law of Motions")
    assert s["match"] is None and s["preselect"] == ch["node_id"] and s["in_use"] is True
    assert s["suggestions"][0]["band"] == "HIGH" and s["suggestions"][0]["matched"] == "Laws of Motion"
    assert suggest(client, h, world, bank, "CHAPTER", "laws of motion")["match"]["node_id"] == ch["node_id"]
    assert suggest(client, h, world, bank, "CHAPTER", "Optics")["suggestions"] == []
    other = node(client, h, world["p1"], bank["phy"], "CHAPTER", "Kinematics")
    s = suggest(client, h, world, bank, "TOPIC", "Forces", parent=other["node_id"])        # "Force" is a topic of another chapter
    assert s["in_use"] is False and [(e["name"], e["parent_name"]) for e in s["elsewhere"]] == [("Force", "Laws of Motion")]


def test_the_tree_nests_records_with_aliases_and_question_counts(client, world, bank, tree, login):
    h = tree["h"]
    client.post(f"{API}/question-taxonomy/nodes/{tree['chapter']['node_id']}/aliases", json={"alias": "Newton's Laws"}, headers=h)
    assert client.post(f"{API}/questions", json=q_body(bank["phy"], branch_id=str(world["p1b1"])), headers=h).status_code == 201
    r = client.get(f"{API}/question-taxonomy/tree?provider_id={world['p1']}&subject_id={bank['phy']}", headers=login(bank["teacher"]))
    assert r.status_code == 200, r.text
    [chapter] = r.json()
    assert chapter["name"] == "Laws of Motion" and [a["alias"] for a in chapter["aliases"]] == ["Newton's Laws"]
    assert chapter["questions"] == 1 and chapter["children"][0]["name"] == "Force"
    assert chapter["children"][0]["children"][0]["name"] == "Units"
    url = f"{API}/question-taxonomy/tree?provider_id={world['p1']}&subject_id={bank['phy']}"
    assert client.get(url, headers=login(bank["pa2"])).status_code == 403                    # another provider


def test_merging_moves_questions_children_and_aliases_and_keeps_the_name_as_an_alias(client, world, bank, tree, db_factory):
    h, keep = tree["h"], tree["chapter"]
    dup = node(client, h, world["p1"], bank["phy"], "CHAPTER", "Newtons Laws")
    node(client, h, world["p1"], bank["phy"], "TOPIC", "Force", dup["node_id"])                     # same-named topic: merged too
    extra = node(client, h, world["p1"], bank["phy"], "TOPIC", "Inertia", dup["node_id"])
    client.post(f"{API}/question-taxonomy/nodes/{dup['node_id']}/aliases", json={"alias": "Motion laws"}, headers=h)
    r = client.post(f"{API}/questions", json=q_body(bank["phy"], branch_id=str(world["p1b1"]), chapter="Newtons Laws", topic="Inertia"),
                    headers=h)
    qid = r.json()["question_id"]
    r = client.post(f"{API}/question-taxonomy/nodes/{dup['node_id']}/merge", json={"into_id": keep["node_id"]}, headers=h)
    assert r.status_code == 200, r.text
    assert {a["alias"] for a in r.json()["aliases"]} == {"Newtons Laws", "Motion laws"}
    q = client.get(f"{API}/questions/{qid}", headers=h).json()["question"]
    assert (q["chapter_id"], q["chapter"], q["topic_id"]) == (keep["node_id"], "Laws of Motion", extra["node_id"])
    tree_now = client.get(f"{API}/question-taxonomy/tree?provider_id={world['p1']}&subject_id={bank['phy']}", headers=h).json()
    assert [c["name"] for c in tree_now] == ["Laws of Motion"]
    assert sorted(t["name"] for t in tree_now[0]["children"]) == ["Force", "Inertia"]
    # the old name now links new questions to the kept record
    s = suggest(client, h, world, bank, "CHAPTER", "newtons laws")
    assert s["match"]["node_id"] == keep["node_id"] and s["matched_by"] == "ALIAS"
    again = client.post(f"{API}/question-taxonomy/nodes/{dup['node_id']}/merge", json={"into_id": keep["node_id"]}, headers=h)
    assert again.status_code == 409
    other = node(client, h, world["p1"], bank["phy"], "CHAPTER", "Optics")
    bad = client.post(f"{API}/question-taxonomy/nodes/{tree['topic']['node_id']}/merge", json={"into_id": other["node_id"]}, headers=h)
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "NOT_SAME_PLACE"


def test_an_alias_can_be_removed(client, world, bank, tree):
    h, ch = tree["h"], tree["chapter"]
    alias = client.post(f"{API}/question-taxonomy/nodes/{ch['node_id']}/aliases", json={"alias": "Newton's Laws"}, headers=h).json()["aliases"][0]
    r = client.delete(f"{API}/question-taxonomy/aliases/{alias['alias_id']}", headers=h)
    assert r.status_code == 200 and r.json()["aliases"] == []
    assert suggest(client, h, world, bank, "CHAPTER", "Newton's Laws")["match"] is None
    assert client.delete(f"{API}/question-taxonomy/aliases/{alias['alias_id']}", headers=h).status_code == 404


def test_alias_requests_are_decided_by_the_provider_admin_and_the_requester_is_told(client, world, bank, tree, login, db_factory):
    ch = tree["chapter"]
    teacher = login(bank["teacher"])                     # one client: each login replaces the session, so log in again per actor
    body = {"node_id": ch["node_id"], "alias": "Newtons1st Law of Motion", "source": "QUESTION"}
    r = client.post(f"{API}/question-taxonomy/alias-requests", json=body, headers=teacher)
    assert r.status_code == 201 and r.json()["approved"] is False
    rid = r.json()["request"]["request_id"]
    assert client.post(f"{API}/question-taxonomy/alias-requests", json=body, headers=teacher).json()["request"]["request_id"] == rid
    mine = client.get(f"{API}/question-taxonomy/alias-requests?provider_id={world['p1']}", headers=teacher).json()
    assert [m["request_id"] for m in mine] == [rid] and mine[0]["node_name"] == "Laws of Motion"
    assert client.post(f"{API}/question-taxonomy/alias-requests/{rid}/approve", headers=teacher).status_code == 404     # not theirs
    assert client.post(f"{API}/question-taxonomy/alias-requests/{rid}/approve", headers=login(bank["pa2"])).status_code == 404
    h = login(bank["pa1"])
    assert suggest(client, h, world, bank, "CHAPTER", "Newtons1st Law of Motion")["match"] is None          # not yet an alias
    r = client.post(f"{API}/question-taxonomy/alias-requests/{rid}/approve", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "APPROVED", r.text
    assert suggest(client, h, world, bank, "CHAPTER", "newtons1st law of motion")["matched_by"] == "ALIAS"
    assert client.post(f"{API}/question-taxonomy/alias-requests/{rid}/reject", headers=h).status_code == 409    # already decided
    other = client.post(f"{API}/question-taxonomy/alias-requests", json={**body, "alias": "LOM"}, headers=login(bank["teacher"])).json()["request"]
    h = login(bank["pa1"])
    r = client.post(f"{API}/question-taxonomy/alias-requests/{other['request_id']}/reject", json={"reason": "Too short"}, headers=h)
    assert r.json()["status"] == "REJECTED" and r.json()["decision_reason"] == "Too short"
    with db_factory() as db:
        sent = [row.payload for row in db.query(PaperNotificationOutbox).order_by(PaperNotificationOutbox.created_at)]
    assert [p["kind"] for p in sent] == ["TAXONOMY_ALIAS_DECIDED"] * 2
    assert "approved" in sent[0]["title"] and "Reason: Too short" in sent[1]["body"]
    # the provider admin's own "remember this spelling" is approved at once
    r = client.post(f"{API}/question-taxonomy/alias-requests", json={**body, "alias": "Motion laws"}, headers=h)
    assert r.json()["approved"] is True and "Motion laws" in [a["alias"] for a in r.json()["node"]["aliases"]]


def test_the_platform_list_is_managed_by_platform_administrators_and_links_platform_questions(client, world, bank, login):
    body = {"subject_id": str(bank["phy"]), "level": "CHAPTER", "name": "Laws of Motion"}
    assert client.post(f"{API}/question-taxonomy/nodes", json=body, headers=login(bank["pa1"])).status_code == 403
    sa = login(bank["sa"])
    ch = client.post(f"{API}/question-taxonomy/nodes", json=body, headers=sa)
    assert ch.status_code == 201 and ch.json()["provider_id"] is None, ch.text
    assert client.post(f"{API}/question-taxonomy/nodes", json=body, headers=sa).status_code == 409
    r = client.post(f"{API}/questions", json=q_body(bank["phy"], scope="GLOBAL", chapter="laws of MOTION"), headers=sa)
    q = client.get(f"{API}/questions/{r.json()['question_id']}", headers=sa).json()["question"]
    assert q["chapter_id"] == ch.json()["node_id"] and q["chapter"] == "Laws of Motion"
    pa = login(bank["pa1"])
    tree_ = client.get(f"{API}/question-taxonomy/tree?subject_id={bank['phy']}", headers=pa)                 # readable by provider staff
    assert [c["name"] for c in tree_.json()] == ["Laws of Motion"] and tree_.json()[0]["questions"] == 1
    r = node(client, pa, world["p1"], bank["phy"], "CHAPTER", "Laws of Motion", status=409)              # the platform already has this name
    assert r["detail"]["code"] == "NAME_TAKEN"
    nid = ch.json()["node_id"]
    assert client.patch(f"{API}/question-taxonomy/nodes/{nid}", json={"name": "x"}, headers=pa).status_code == 404


def test_a_retired_record_can_be_restored(client, world, bank, tree):
    h, sub = tree["h"], tree["subtopic"]["node_id"]
    assert client.patch(f"{API}/question-taxonomy/nodes/{sub}", json={"status": "RETIRED"}, headers=h).json()["status"] == "RETIRED"
    assert client.patch(f"{API}/question-taxonomy/nodes/{sub}", json={"status": "ACTIVE"}, headers=h).json()["status"] == "ACTIVE"


def test_unlinked_names_are_grouped_and_resolving_links_every_question(client, world, bank, tree, login, db_factory):
    h, ch = tree["h"], tree["chapter"]
    with db_factory() as db:
        ids = []
        for chapter in ("Law of Motions", "law of  motions", "Optics"):
            q = Question(provider_id=world["p1"], branch_id=world["p1b1"], subject_id=bank["phy"], owner_staff_id=uuid4(), chapter=chapter)
            db.add(q)
            db.flush()
            ids.append(q.question_id)
        db.commit()
    url = f"{API}/question-taxonomy/unlinked?provider_id={world['p1']}&subject_id={bank['phy']}"
    assert client.get(url, headers=login(bank["teacher"])).status_code == 403
    h = login(bank["pa1"])
    groups = client.get(url, headers=h).json()
    motion = next(g for g in groups if g["level"] == "CHAPTER" and g["questions"] == 2)
    assert motion["preselect"] == ch["node_id"]
    r = client.post(f"{API}/question-taxonomy/unlinked/resolve", headers=h, json={
        "subject_id": str(bank["phy"]), "provider_id": str(world["p1"]), "level": "CHAPTER", "value": motion["value"],
        "node_id": ch["node_id"], "remember": True})
    assert r.status_code == 200, r.text
    assert r.json()["questions"] == 2 and r.json()["remembered"] is True
    with db_factory() as db:
        linked = [db.get(Question, i) for i in ids]
        assert [(q.chapter_id, q.chapter) for q in linked[:2]] == [(UUID(ch["node_id"]), "Laws of Motion")] * 2
        assert linked[2].chapter_id is None
    assert [g["value"] for g in client.get(url, headers=h).json() if g["level"] == "CHAPTER"] == ["Optics"]


def test_providers_use_the_platform_list_alongside_their_own(client, world, bank, login, db_factory):
    # the CSRF cookie belongs to the last login (and logins are rate limited): log in again only when the user changes
    last = {}

    def H(code):
        if last.get("code") != code:
            last["code"], last["h"] = code, login(code)
        return last["h"]
    plat = lambda level, name, parent=None: client.post(f"{API}/question-taxonomy/nodes", headers=H(bank["sa"]), json={   # noqa: E731
        "subject_id": str(bank["phy"]), "level": level, "name": name, "parent_id": parent}).json()
    mech = plat("CHAPTER", "Mechanics")
    kin = plat("TOPIC", "Kinematics", mech["node_id"])
    # a provider adds its own topic under the platform chapter; two providers may use the same new name without seeing each other
    dyn1 = node(client, H(bank["pa1"]), world["p1"], bank["phy"], "TOPIC", "Dynamics", mech["node_id"])
    dyn2 = node(client, H(bank["pa2"]), world["p2"], bank["phy"], "TOPIC", "Dynamics", mech["node_id"])
    assert dyn1["provider_id"] == str(world["p1"]) and dyn2["node_id"] != dyn1["node_id"]
    # ...but never a name the platform already has, at the same place or as a chapter
    assert node(client, H(bank["pa1"]), world["p1"], bank["phy"], "TOPIC", "kinematics", mech["node_id"], status=409)["detail"]["code"] == "NAME_TAKEN"
    node(client, H(bank["pa1"]), world["p1"], bank["phy"], "CHAPTER", "mechanics", status=409)
    optics = node(client, H(bank["pa1"]), world["p1"], bank["phy"], "CHAPTER", "Optics")
    # a platform record can not be the parent of a record on the platform list that belongs to a provider, nor a provider's the platform's
    r = client.post(f"{API}/question-taxonomy/nodes", headers=H(bank["sa"]), json={"subject_id": str(bank["phy"]), "level": "TOPIC", "name": "X",
                                                                         "parent_id": optics["node_id"]})
    assert r.status_code == 422
    # matching looks in both lists, and a provider's topic is found only by that provider
    url = f"{API}/question-taxonomy/match?subject_id={bank['phy']}&provider_id=%s"
    m = client.get(url % world["p1"] + "&level=CHAPTER&value=MECHANICS", headers=H(bank["pa1"])).json()
    assert m["match"]["node_id"] == mech["node_id"] and m["match"]["provider_id"] is None
    m = client.get(url % world["p1"] + f"&level=TOPIC&value=dynamics&parent_id={mech['node_id']}", headers=H(bank["pa1"])).json()
    assert m["match"]["node_id"] == dyn1["node_id"]
    m = client.get(url % world["p2"] + f"&level=TOPIC&value=dynamics&parent_id={mech['node_id']}", headers=H(bank["pa2"])).json()
    assert m["match"]["node_id"] == dyn2["node_id"]
    # a question is linked across both lists: platform chapter + the provider's own topic
    r = client.post(f"{API}/questions", headers=H(bank["pa1"]), json=q_body(bank["phy"], branch_id=str(world["p1b1"]), chapter="mechanics",
                                                                  topic="DYNAMICS", subtopic=None))
    assert r.status_code == 201, r.text
    q = client.get(f"{API}/questions/{r.json()['question_id']}", headers=H(bank["pa1"])).json()["question"]
    assert (q["chapter_id"], q["topic_id"], q["chapter"], q["topic"]) == (mech["node_id"], dyn1["node_id"], "Mechanics", "Dynamics")
    # an unknown chapter is refused once either list has records for the subject
    r = client.post(f"{API}/questions", headers=H(bank["pa1"]), json=q_body(bank["phy"], branch_id=str(world["p1b1"]), chapter="Atoms", topic=None,
                                                                  subtopic=None))
    assert r.status_code in (409, 422), r.text
    # the combined tree: platform records read-only, only this provider's topics and counts
    tree_url = f"{API}/question-taxonomy/tree?subject_id={bank['phy']}&include_platform=true&provider_id=%s"
    [t1, o1] = sorted(client.get(tree_url % world["p1"], headers=H(bank["pa1"])).json(), key=lambda c: c["name"] != "Mechanics")
    assert t1["name"] == "Mechanics" and t1["provider_id"] is None and t1["questions"] == 1
    assert sorted(c["name"] for c in t1["children"]) == ["Dynamics", "Kinematics"] and o1["name"] == "Optics"
    [t2] = client.get(tree_url % world["p2"], headers=H(bank["pa2"])).json()
    assert [c["name"] for c in t2["children"]] == ["Dynamics", "Kinematics"] and t2["questions"] == 0      # no counts of other providers
    assert {c["node_id"] for c in t2["children"]} == {dyn2["node_id"], kin["node_id"]}
    # providers may not change platform records
    assert client.patch(f"{API}/question-taxonomy/nodes/{kin['node_id']}", json={"name": "x"}, headers=H(bank["pa1"])).status_code == 404
    # ...but may ask for another spelling of one
    r = client.post(f"{API}/question-taxonomy/alias-requests", headers=H(bank["pa1"]), json={"node_id": mech["node_id"], "alias": "Mech", "source": "QUESTION"})
    assert r.status_code == 201 and r.json()["approved"] is False


def test_a_typo_of_a_platform_name_is_suggested_while_typing(client, world, bank, login):
    sa = login(bank["sa"])
    plat = lambda level, name, parent=None: client.post(f"{API}/question-taxonomy/nodes", headers=sa, json={   # noqa: E731
        "subject_id": str(bank["phy"]), "level": level, "name": name, "parent_id": parent}).json()
    mech = plat("CHAPTER", "Mechanics")
    kin = plat("TOPIC", "Kinematics", mech["node_id"])
    pa = login(bank["pa1"])
    for typo in ("Kinmatics", "Kinematic", "kinematics ", "KINEMATICS"):
        r = client.get(f"{API}/question-taxonomy/suggest?subject_id={bank['phy']}&provider_id={world['p1']}&level=TOPIC&value={typo}"
                       f"&parent_id={mech['node_id']}", headers=pa).json()
        found = (r["match"] or {}).get("node_id") or r["preselect"]
        assert found == kin["node_id"], typo                      # exact for case/spacing, suggested (never applied) for a typo
        assert (r["match"] is None) == (typo in ("Kinmatics", "Kinematic"))


def _platform(client, login, bank):
    sa = login(bank["sa"])
    mk = lambda level, name, parent=None: client.post(f"{API}/question-taxonomy/nodes", headers=sa, json={   # noqa: E731
        "subject_id": str(bank["phy"]), "level": level, "name": name, "parent_id": parent}).json()
    mech = mk("CHAPTER", "Mechanics")
    return mech, mk("TOPIC", "Kinematics", mech["node_id"]), mk


def test_creating_a_name_close_to_an_existing_one_must_be_confirmed(client, world, bank, login):
    mech, kin, _ = _platform(client, login, bank)
    h = login(bank["pa1"])
    body = lambda level, name, parent=None, **extra: {"provider_id": str(world["p1"]), "subject_id": str(bank["phy"]), "level": level,   # noqa: E731
                                                       "name": name, "parent_id": parent, **extra}
    url = f"{API}/question-taxonomy/nodes"
    # a typo of a platform topic, and of a platform chapter: refused until confirmed; an exact (case/space) repeat is simply taken
    r = client.post(url, json=body("TOPIC", "Kinmatics", mech["node_id"]), headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "SIMILAR_NAME" and "Kinematics" in r.json()["detail"]["message"]
    assert client.post(url, json=body("CHAPTER", "Mechanic"), headers=h).json()["detail"]["code"] == "SIMILAR_NAME"
    assert client.post(url, json=body("TOPIC", " kinematics", mech["node_id"]), headers=h).json()["detail"]["code"] == "NAME_TAKEN"
    # an unrelated name needs no confirmation; a confirmed look-alike is created
    assert client.post(url, json=body("TOPIC", "Optics lab", mech["node_id"]), headers=h).status_code == 201
    r = client.post(url, json=body("TOPIC", "Kinmatics", mech["node_id"], allow_similar=True), headers=h)
    assert r.status_code == 201 and r.json()["provider_id"] == str(world["p1"])


def test_a_providers_record_is_merged_into_the_platform_record_and_its_name_stays_a_private_spelling(client, world, bank, login):
    mech, kin, mk = _platform(client, login, bank)
    h = login(bank["pa1"])
    typo = client.post(f"{API}/question-taxonomy/nodes", headers=h, json={
        "provider_id": str(world["p1"]), "subject_id": str(bank["phy"]), "level": "TOPIC", "name": "Kinmatics", "parent_id": mech["node_id"],
        "allow_similar": True}).json()
    r = client.post(f"{API}/questions", headers=h, json=q_body(bank["phy"], branch_id=str(world["p1b1"]), chapter="Mechanics",
                                                                topic="Kinmatics", subtopic=None))
    assert r.status_code == 201, r.text
    qid = r.json()["question_id"]
    assert client.get(f"{API}/questions/{qid}", headers=h).json()["question"]["topic_id"] == typo["node_id"]
    # the platform record can not be folded into a provider's; another provider can not touch it; the owner may fold it into the platform's
    assert client.post(f"{API}/question-taxonomy/nodes/{kin['node_id']}/merge", json={"into_id": typo["node_id"]}, headers=h).status_code == 404
    h2 = login(bank["pa2"])
    assert client.post(f"{API}/question-taxonomy/nodes/{typo['node_id']}/merge", json={"into_id": kin["node_id"]}, headers=h2).status_code == 404
    h = login(bank["pa1"])
    r = client.post(f"{API}/question-taxonomy/nodes/{typo['node_id']}/merge", json={"into_id": kin["node_id"]}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["node_id"] == kin["node_id"] and [a["alias"] for a in r.json()["aliases"]] == ["Kinmatics"]       # the owner sees its spelling
    q = client.get(f"{API}/questions/{qid}", headers=h).json()["question"]
    assert (q["topic_id"], q["topic"]) == (kin["node_id"], "Kinematics")                                      # the question follows
    # the spelling is recognised for this provider only
    url = f"{API}/question-taxonomy/match?subject_id={bank['phy']}&level=TOPIC&value=kinmatics&parent_id={mech['node_id']}&provider_id=%s"
    m = client.get(url % world["p1"], headers=h).json()
    assert m["match"]["node_id"] == kin["node_id"] and m["matched_by"] == "ALIAS"
    h2 = login(bank["pa2"])
    assert client.get(url % world["p2"], headers=h2).json()["match"] is None                                  # another provider: only a suggestion
    tree_url = f"{API}/question-taxonomy/tree?subject_id={bank['phy']}&include_platform=true&provider_id=%s"
    [t2] = client.get(tree_url % world["p2"], headers=h2).json()
    assert all(c["aliases"] == [] for c in t2["children"])                                                    # ...and never shown to it
    h = login(bank["pa1"])
    [t1] = client.get(tree_url % world["p1"], headers=h).json()
    assert [a["alias"] for c in t1["children"] for a in c["aliases"]] == ["Kinmatics"]
    # the provider may withdraw its own spelling, though the record is the platform's
    alias_id = t1["children"][0]["aliases"][0]["alias_id"]
    assert client.delete(f"{API}/question-taxonomy/aliases/{alias_id}", headers=login(bank["pa2"])).status_code == 404
    assert client.delete(f"{API}/question-taxonomy/aliases/{alias_id}", headers=login(bank["pa1"])).status_code == 200


def test_a_provider_chapter_merged_into_a_platform_chapter_brings_its_topics_along(client, world, bank, login):
    mech, kin, mk = _platform(client, login, bank)
    h = login(bank["pa1"])
    own = node(client, h, world["p1"], bank["phy"], "CHAPTER", "Mech")                              # unrelated enough to be taken as typed
    node(client, h, world["p1"], bank["phy"], "TOPIC", "Kinematics", own["node_id"])        # same name as a platform topic of the target
    lab = node(client, h, world["p1"], bank["phy"], "TOPIC", "Lab skills", own["node_id"])
    r = client.post(f"{API}/questions", headers=h, json=q_body(bank["phy"], branch_id=str(world["p1b1"]), chapter="Mech", topic="Kinematics",
                                                                subtopic=None))
    qid = r.json()["question_id"]
    r = client.post(f"{API}/question-taxonomy/nodes/{own['node_id']}/merge", json={"into_id": mech["node_id"]}, headers=h)
    assert r.status_code == 200, r.text
    q = client.get(f"{API}/questions/{qid}", headers=h).json()["question"]
    assert (q["chapter_id"], q["topic_id"]) == (mech["node_id"], kin["node_id"])                    # chapter and the same-named topic: both platform's
    [t] = client.get(f"{API}/question-taxonomy/tree?subject_id={bank['phy']}&include_platform=true&provider_id={world['p1']}", headers=h).json()
    assert sorted((c["name"], c["provider_id"]) for c in t["children"]) == sorted([("Kinematics", None), ("Lab skills", str(world["p1"]))])
    assert lab["node_id"] in {c["node_id"] for c in t["children"]}                                  # the provider's other topic moved under it


def test_the_bank_filters_offer_the_syllabus_names_even_before_any_question_uses_them(client, world, bank, login):
    mech, kin, mk = _platform(client, login, bank)
    h = login(bank["pa1"])
    own = client.post(f"{API}/question-taxonomy/nodes", headers=h, json={"provider_id": str(world["p1"]), "subject_id": str(bank["phy"]),
                                                                          "level": "CHAPTER", "name": "Our own chapter"}).json()
    url = f"{API}/question-taxonomy?scope=ALL&subject_id={bank['phy']}"
    r = client.get(url, headers=h).json()
    assert {"Mechanics", "Our own chapter"} <= set(r["chapter"]) and "Kinematics" in r["topic"]      # platform + own list
    assert own["name"] not in client.get(url, headers=login(bank["pa2"])).json()["chapter"]            # another provider's list stays private
    assert "Mechanics" not in client.get(f"{API}/question-taxonomy?scope=ALL", headers=h).json()["chapter"]   # no subject: used names only
