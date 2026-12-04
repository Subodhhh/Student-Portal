"""Bulk student import: CSV / Excel / Word, branch level and institute level, preview -> confirm -> run, setup links."""
import io
import zipfile
from xml.sax.saxutils import escape

import pytest
from sqlalchemy import select

from institute_common.core.roles import Role
from institute_common.models.academics import BatchSubject, EnrollmentAcademicProfile, EnrollmentBatchSubject, Subject
from institute_common.models.org import Batch, Enrollment, EnrollmentBatch
from tests.test_academics_enrollment import FakeStudents, students  # noqa: F401  (fixture)

API = "/api/v1/student-imports"
BRANCH_HEAD = "first_name,last_name,email,phone,class_level,academic_year,batches"
INST_HEAD = "branch_name," + BRANCH_HEAD


@pytest.fixture()
def org(client, world, make_staff, db_factory, students):  # noqa: F811
    """Physics + Chemistry; branch p1-b1 has batches JEE-A (both) and NEET-B (Physics), p1-b2 has JEE-A too."""
    with db_factory() as db:
        phy, chem = Subject(code="PHYSICS", name="Physics"), Subject(code="CHEM", name="Chemistry")
        db.add_all([phy, chem])
        db.flush()
        ids = {"phy": phy.subject_id, "chem": chem.subject_id}
        for branch, name, subs in (("p1b1", "JEE-A", (phy, chem)), ("p1b1", "NEET-B", (phy,)), ("p1b2", "JEE-A", (phy,))):
            b = Batch(branch_id=world[branch], name=name)
            db.add(b)
            db.flush()
            ids[f"{branch}:{name}"] = b.batch_id
            db.add_all(BatchSubject(batch_id=b.batch_id, subject_id=s.subject_id) for s in subs)
        db.commit()
    ids["pa1"] = make_staff([(Role.PROVIDER_ADMIN, world["p1"], None)])[1]
    ids["ba1"] = make_staff([(Role.BRANCH_ADMIN, world["p1"], world["p1b1"])])[1]
    ids["pa2"] = make_staff([(Role.PROVIDER_ADMIN, world["p2"], None)])[1]
    return ids


def upload(client, headers, rows, head=BRANCH_HEAD, mode="BRANCH", branch=None, provider=None, name="students.csv", raw=None):
    data = {"mode": mode, **({"branch_id": str(branch)} if branch else {}), **({"provider_id": str(provider)} if provider else {})}
    body = raw if raw is not None else (head + "\n" + "\n".join(rows) + "\n").encode()
    return client.post(API, data=data, files={"file": (name, body, "application/octet-stream")}, headers=headers)


def run_all(client, headers, job_id):
    assert client.post(f"{API}/{job_id}/confirm", headers=headers).status_code == 200
    for _ in range(20):
        s = client.post(f"{API}/{job_id}/run", headers=headers).json()
        if s["status"] == "DONE":
            return s
    raise AssertionError("the import did not finish")


def test_branch_import_enrolls_with_batches_subjects_profile_and_setup_links(client, world, org, login, students, db_factory):  # noqa: F811
    students.add("STU900001", "Ravi", "Kumar", "ravi@example.com", "9000000001")      # exists, no password yet
    students.rows["STU900001"].has_password = False
    students.add("STU900002", "Meera", "Joshi", "meera@example.com", "9000000002")    # exists, already has a password
    students.rows["STU900002"].has_password = True
    h = login(org["pa1"])
    r = upload(client, h, ["Asha,Patil,Asha.Patil@Example.com,98765 43210,11th,2026-2027,JEE-A[Physics] | NEET-B",
                           "Ravi,Kumar,ravi@example.com,9000000001,12th,2026-2027,jee-a",
                           "Meera,Joshi,meera@example.com,9000000002,12th,2026-2027,NEET-B"], branch=world["p1b1"])
    assert r.status_code == 201, r.text
    s = r.json()
    assert (s["status"], s["counts"]["VALID"], s["new_students"]) == ("PREVIEW", 3, 1)
    assert students.created == 0                                                       # a preview creates nothing

    done = run_all(client, h, s["job_id"])
    assert done["counts"]["ENROLLED"] == 3 and students.created == 1
    with db_factory() as db:
        asha = db.scalar(select(Enrollment).where(Enrollment.student_id == "STU000003"))
        assert asha.branch_id == world["p1b1"] and asha.status == "ACTIVE"
        links = {b.batch_id: b.enrollment_batch_id for b in db.scalars(select(EnrollmentBatch).where(EnrollmentBatch.enrollment_id == asha.enrollment_id))}
        assert set(links) == {org["p1b1:JEE-A"], org["p1b1:NEET-B"]}
        picked = db.scalars(select(EnrollmentBatchSubject.subject_id).where(EnrollmentBatchSubject.enrollment_batch_id == links[org["p1b1:JEE-A"]])).all()
        assert picked == [org["phy"]]                                                   # only Physics chosen in JEE-A
        assert not db.scalars(select(EnrollmentBatchSubject).where(EnrollmentBatchSubject.enrollment_batch_id == links[org["p1b1:NEET-B"]])).all()
        prof = db.get(EnrollmentAcademicProfile, asha.enrollment_id)
        assert (prof.class_level, prof.academic_year) == ("11TH", "2026-2027")
    # a link for the new student and for the existing one without a password; none for the one who has a password
    assert set(students.setup_links) == {"STU000003", "STU900001"} and done["links"]["SENT"] == 2

    # confirming or running again changes nothing
    assert client.post(f"{API}/{s['job_id']}/confirm", headers=h).status_code == 409
    assert client.post(f"{API}/{s['job_id']}/run", headers=h).json()["counts"]["ENROLLED"] == 3 and students.created == 1


def test_bad_rows_are_reported_and_only_good_rows_are_enrolled(client, world, org, login, students):  # noqa: F811
    students.add("STU900001", "Ravi", "Kumar", "ravi@example.com", "9000000001")
    h = login(org["pa1"])
    ravi = "Ravi,Kumar,ravi@example.com,9000000001,12th,2026-2027,NEET-B"
    run_all(client, h, upload(client, h, [ravi], branch=world["p1b1"]).json()["job_id"])        # Ravi is enrolled in p1-b1 now
    rows = ["Good,One,good@example.com,9111111111,11th,2026-2027,NEET-B",
            "Bad,Phone,badphone@example.com,12345,11th,2026-2027,NEET-B",
            "No,Batch,nobatch@example.com,9111111112,11th,2026-2027,",
            "Wrong,Batch,wrongbatch@example.com,9111111113,11th,2026-2027,Nope",
            "Wrong,Subject,wrongsub@example.com,9111111114,11th,2026-2027,NEET-B[Chemistry]",
            "Bad,Year,badyear@example.com,9111111115,11th,2026-2028,NEET-B",
            "Bad,Class,badclass@example.com,9111111116,15th,2026-2027,NEET-B",
            "Good,One,good@example.com,9111111111,11th,2026-2027,NEET-B", ravi]
    s = upload(client, h, rows, branch=world["p1b1"]).json()
    assert (s["counts"]["VALID"], s["counts"]["INVALID"], s["counts"]["SKIPPED"]) == (1, 7, 1)      # Ravi: already enrolled here
    items = client.get(f"{API}/{s['job_id']}/rows?status=INVALID", headers=h).json()["items"]
    text = " ".join(" ".join(i["errors"]) for i in items)
    for expect in ("10 digits", "At least one batch", "Batch 'Nope' was not found", "not offered", "Academic year", "Class:", "same student and branch as row"):
        assert expect.lower() in text.lower(), expect
    assert "badphone@example.com" in client.get(f"{API}/{s['job_id']}/report.csv", headers=h).text
    assert run_all(client, h, s["job_id"])["counts"]["ENROLLED"] == 1 and students.created == 1

    # wrong columns, an unsupported file type and an empty file are refused as a whole
    for bad in (upload(client, h, [], head="name,email", branch=world["p1b1"]), upload(client, h, [], branch=world["p1b1"], name="x.pdf"),
                upload(client, h, [], branch=world["p1b1"], raw=b"")):
        assert bad.status_code == 422 and bad.json()["detail"]["code"] == "BAD_FILE"


def test_levels_and_who_may_use_them(client, world, org, login, students):  # noqa: F811
    row = lambda branch, email: f"{branch},Asha,Patil,{email},9876543210,11th,2026-2027,JEE-A"  # noqa: E731
    h = login(org["pa1"])
    r = upload(client, h, [row("p1-b1", "a@example.com"), row("P1-B2", "b@example.com"), row("nowhere", "c@example.com"),
                           row("p1-b1", "a@example.com")], head=INST_HEAD, mode="INSTITUTE", provider=world["p1"])
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["counts"]["VALID"] == 2 and s["counts"]["INVALID"] == 2                  # unknown branch; same student + branch twice
    done = run_all(client, h, s["job_id"])
    assert done["counts"]["ENROLLED"] == 2 and students.created == 2
    # the Provider Admin may also use the branch level; but not for another institute
    assert upload(client, h, [], mode="BRANCH", branch=world["p2b1"]).status_code == 403
    assert upload(client, h, [], head=INST_HEAD, mode="INSTITUTE", provider=world["p2"]).status_code == 403

    h = login(org["ba1"])                                                              # Branch Admin of p1-b1
    assert upload(client, h, [row("p1-b1", "d@example.com")], head=INST_HEAD, mode="INSTITUTE", provider=world["p1"]).status_code == 403
    assert upload(client, h, ["Dev,Rao,d@example.com,9876543211,11th,2026-2027,JEE-A"], branch=world["p1b2"]).status_code == 403
    ok = upload(client, h, ["Dev,Rao,d@example.com,9876543211,11th,2026-2027,JEE-A"], branch=world["p1b1"])
    assert ok.status_code == 201 and ok.json()["counts"]["VALID"] == 1
    # an import of one institute is invisible to another
    h = login(org["pa2"])
    assert client.get(f"{API}/{s['job_id']}", headers=h).status_code == 404


def _xlsx(rows):
    def cell(ref, v):
        return f'<c r="{ref}"><v>{v}</v></c>' if isinstance(v, int) else f'<c r="{ref}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
    sheet = "".join(f'<row r="{i}">' + "".join(cell(f"{chr(65 + j)}{i}", v) for j, v in enumerate(r)) + "</row>" for i, r in enumerate(rows, start=1))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{sheet}</sheetData></worksheet>')
    return buf.getvalue()


def _docx(rows):
    table = "".join("<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{escape(str(v))}</w:t></w:r></w:p></w:tc>" for v in r) + "</w:tr>" for r in rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                                        f"<w:p><w:r><w:t>Students</w:t></w:r></w:p><w:tbl>{table}</w:tbl></w:body></w:document>")
    return buf.getvalue()


def test_excel_and_word_files_read_like_csv(client, world, org, login, students):  # noqa: F811
    table = [BRANCH_HEAD.split(","), ["Asha", "Patil", "asha@example.com", 9876543210, "11th", "2026-2027", "JEE-A[Physics;Chemistry]"],
             ["Ravi", "Kumar", "ravi@example.com", 9876543211, "12th", "2026-2027", "NEET-B"]]
    h = login(org["pa1"])
    for name, raw in (("s.xlsx", _xlsx(table)), ("s.docx", _docx(table))):
        s = upload(client, h, [], branch=world["p1b1"], name=name, raw=raw)
        assert s.status_code == 201, s.text
        assert s.json()["counts"] == {"VALID": 2, "INVALID": 0, "SKIPPED": 0, "ENROLLED": 0, "FAILED": 0}
    broken = upload(client, h, [], branch=world["p1b1"], name="s.xlsx", raw=b"not a zip")
    assert broken.status_code == 422 and broken.json()["detail"]["code"] == "BAD_FILE"


def test_failed_setup_links_can_be_sent_again_without_failing_the_enrollment(client, world, org, login, students):  # noqa: F811
    h = login(org["pa1"])
    s = upload(client, h, ["Asha,Patil,asha@example.com,9876543210,11th,2026-2027,JEE-A"], branch=world["p1b1"]).json()
    students.setup_links = {"STU000001": 3}                                           # the Student service will refuse the next link
    client.post(f"{API}/{s['job_id']}/confirm", headers=h)
    done = client.post(f"{API}/{s['job_id']}/run", headers=h).json()
    assert done["counts"]["ENROLLED"] == 1 and done["links"]["FAILED"] == 1            # enrolled, the e-mail failed
    students.setup_links = {}
    again = client.post(f"{API}/{s['job_id']}/resend-links", headers=h).json()
    assert again["resent"] == 1 and again["links"]["SENT"] == 1
    students.rows["STU000001"].has_password = True                                    # once they set a password nothing more is sent
    assert client.post(f"{API}/{s['job_id']}/resend-links", headers=h).json()["resent"] == 0

    t = client.get(f"{API}/template?mode=INSTITUTE", headers=h)
    assert t.status_code == 200 and t.text.splitlines()[0] == INST_HEAD


def test_templates_in_every_format_read_back(client, world, org, login, students):  # noqa: F811
    from inst_enrollment.services import student_import as si
    for mode in ("BRANCH", "INSTITUTE"):
        for fmt in ("csv", "xlsx", "docx"):
            head, rows = si.read_table(si.template_file(mode, fmt), f"t.{fmt}")
            assert head == si.columns(mode) and len(rows) == 1
