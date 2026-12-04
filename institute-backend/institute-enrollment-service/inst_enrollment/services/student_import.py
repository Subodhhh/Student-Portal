"""Bulk student import: reading the uploaded table (CSV, Excel .xlsx, Word .docx), checking every row against the institute's
branches, batches and subjects, and enrolling the checked rows.

Reading never trusts the file: size and row limits, XML parsed with defusedxml, zip members counted before they are read. Checking
creates nothing. Enrolling goes through the same helper as the single "Enroll a student" form (routes.enrollments.create_enrollment).
"""
import csv
import hashlib
import io
import logging
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from uuid import UUID

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring as parse_xml
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from institute_common.clients.student_client import StudentClient, StudentRateLimited, StudentServiceError, StudentSummary
from institute_common.core import audit
from institute_common.core.class_levels import check_academic_year, check_profile
from institute_common.database import utcnow
from institute_common.models.academics import BatchSubject, Subject
from institute_common.models.org import Batch, Branch, Enrollment
from institute_common.models.student_import import StudentImportJob, StudentImportRow

log = logging.getLogger("inst-enrollment.student-import")

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_UNZIPPED_BYTES = 50 * 1024 * 1024          # what an .xlsx / .docx may expand to (a zip bomb is refused before reading)
MAX_ROWS = 5000
CHUNK = 25                                      # rows enrolled per /run call

COMMON_COLUMNS = ["first_name", "last_name", "email", "phone", "class_level", "academic_year", "batches"]
ALIASES = {"class": "class_level", "year": "academic_year", "batch": "batches", "batch_names": "batches", "branch": "branch_name",
           "mobile": "phone", "phone_number": "phone", "email_address": "email"}
TEMPLATE_SAMPLE = {"branch_name": "Main Branch", "first_name": "Asha", "last_name": "Patil", "email": "asha.patil@example.com",
                   "phone": "9876543210", "class_level": "11th", "academic_year": "2026-2027", "batches": "JEE-A[Physics;Chemistry] | NEET-B"}


def columns(mode: str) -> list[str]:
    return (["branch_name"] if mode == "INSTITUTE" else []) + COMMON_COLUMNS


TEMPLATE_TYPES = {"csv": "text/csv", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                  "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def template_file(mode: str, fmt: str) -> bytes:
    """The heading row plus one sample row as a CSV, a minimal Excel workbook or a Word document with one table (what read_table reads back)."""
    import csv
    import io
    import zipfile
    from xml.sax.saxutils import escape
    cols = columns(mode)
    rows = [cols, [TEMPLATE_SAMPLE[c] for c in cols]]
    if fmt == "csv":
        out = io.StringIO()
        csv.writer(out).writerows(rows)
        return out.getvalue().encode("utf-8")
    ct = "http://schemas.openxmlformats.org/package/2006/content-types"
    rel = "http://schemas.openxmlformats.org/package/2006/relationships"
    ro = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if fmt == "xlsx":
            sheet = "".join(f'<row r="{i}">' + "".join(f'<c r="{chr(65 + j)}{i}" t="inlineStr"><is><t>{escape(v)}</t></is></c>' for j, v in enumerate(r)) + "</row>"
                            for i, r in enumerate(rows, start=1))
            z.writestr("[Content_Types].xml", f'<Types xmlns="{ct}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
            z.writestr("_rels/.rels", f'<Relationships xmlns="{rel}"><Relationship Id="rId1" Type="{ro}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
            z.writestr("xl/workbook.xml", f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="{ro}"><sheets><sheet name="Students" sheetId="1" r:id="rId1"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{rel}"><Relationship Id="rId1" Type="{ro}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
            z.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{sheet}</sheetData></worksheet>')
        else:
            table = "".join("<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{escape(v)}</w:t></w:r></w:p></w:tc>" for v in r) + "</w:tr>" for r in rows)
            z.writestr("[Content_Types].xml", f'<Types xmlns="{ct}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            z.writestr("_rels/.rels", f'<Relationships xmlns="{rel}"><Relationship Id="rId1" Type="{ro}/officeDocument" Target="word/document.xml"/></Relationships>')
            z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                       f'<w:tbl><w:tblPr><w:tblBorders><w:top w:val="single" w:sz="4"/><w:left w:val="single" w:sz="4"/><w:bottom w:val="single" w:sz="4"/><w:right w:val="single" w:sz="4"/><w:insideH w:val="single" w:sz="4"/><w:insideV w:val="single" w:sz="4"/></w:tblBorders></w:tblPr>{table}</w:tbl><w:p/></w:body></w:document>')
    return buf.getvalue()


class ImportFileError(ValueError):
    """The file cannot be read at all (wrong type, too big, columns missing); the message is shown to the uploader."""


# ----------------------------------------------------------------------------------------------------------- reading the file

def read_table(data: bytes, filename: str) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """(normalised header, [(row number in the file, cells)]) of a CSV, .xlsx (first sheet) or .docx (first table). Empty rows are
    dropped; the row numbers stay those of the file so messages point at the right line."""
    if not data:
        raise ImportFileError("The file is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise ImportFileError(f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    reader = {"csv": _read_csv, "xlsx": _read_xlsx, "docx": _read_docx}.get(ext)
    if reader is None:
        raise ImportFileError("Upload a .csv, .xlsx (Excel) or .docx (Word) file.")
    try:
        raw = reader(data)
    except (zipfile.BadZipFile, DefusedXmlException, ValueError, KeyError, IndexError) as exc:
        raise ImportFileError(f"The {ext} file could not be read ({type(exc).__name__}). Check that it is the student template.") from exc
    rows = [(n, [c.strip() for c in cells]) for n, cells in raw if any(c.strip() for c in cells)]
    if not rows:
        raise ImportFileError("The file has no rows.")
    header = [ALIASES.get(h, h) for h in (re.sub(r"[^a-z0-9]+", "_", c.lower()).strip("_") for c in rows[0][1])]
    if len(rows) - 1 > MAX_ROWS:
        raise ImportFileError(f"The file has {len(rows) - 1} students; at most {MAX_ROWS} per file. Split it and upload the parts.")
    return header, rows[1:]


def _read_csv(data: bytes):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")           # Excel's "CSV (comma delimited)" on Windows
    return list(enumerate(csv.reader(io.StringIO(text)), start=1))


def _zip(data: bytes) -> zipfile.ZipFile:
    zf = zipfile.ZipFile(io.BytesIO(data))
    if sum(i.file_size for i in zf.infolist()) > MAX_UNZIPPED_BYTES:
        raise ValueError("expands too large")
    return zf


def _xml(zf: zipfile.ZipFile, name: str):
    return parse_xml(zf.read(name))


def _text(el, tag: str) -> str:
    return "".join(t.text or "" for t in el.iter(tag))


def _read_xlsx(data: bytes):
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    zf = _zip(data)
    shared = [_text(si, ns + "t") for si in _xml(zf, "xl/sharedStrings.xml").iter(ns + "si")] if "xl/sharedStrings.xml" in zf.namelist() else []
    sheets = sorted((n for n in zf.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
    out = []
    for row in _xml(zf, sheets[0]).iter(ns + "row"):
        cells: dict[int, str] = {}
        for c in row.iter(ns + "c"):
            col = 0
            for ch in re.match(r"[A-Z]+", c.get("r", "A")).group():
                col = col * 26 + ord(ch) - 64
            v, kind = c.find(ns + "v"), c.get("t")
            if kind == "s":
                val = shared[int(v.text)]
            elif kind == "inlineStr":
                val = _text(c, ns + "t")
            else:
                val = _plain_number(v.text) if v is not None and v.text else ""
            cells[col] = val
        out.append((int(row.get("r", len(out) + 1)), [cells.get(i, "") for i in range(1, max(cells, default=0) + 1)]))
    return out


def _plain_number(text: str) -> str:
    """Excel keeps 9876543210 as a number (maybe 9.87654321E9): give back the digits, not the notation."""
    try:
        d = Decimal(text)
    except InvalidOperation:
        return text
    return str(int(d)) if d == d.to_integral_value() else text


def _read_docx(data: bytes):
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    table = next(_xml(_zip(data), "word/document.xml").iter(ns + "tbl"), None)
    if table is None:
        raise ValueError("no table")
    return [(i, [" ".join(_text(p, ns + "t") for p in tc.iter(ns + "p")) for tc in tr.findall(ns + "tc")])
            for i, tr in enumerate(table.findall(ns + "tr"), start=1)]


# ----------------------------------------------------------------------------------------------------------- checking the rows

_EMAIL = TypeAdapter(EmailStr)
_BATCH_ITEM = re.compile(r"^([^\[\]]+?)\s*(?:\[([^\[\]]*)\])?$")


def _key(name: str) -> str:
    return " ".join(name.split()).lower()


@dataclass
class Checked:
    row_no: int
    errors: list[str] = field(default_factory=list)
    payload: dict = field(default_factory=dict)
    kind: str | None = None
    student_id: str | None = None
    skipped: bool = False


def check_header(header: list[str], mode: str) -> None:
    want = columns(mode)
    missing = [c for c in want if c not in header]
    unknown = [c for c in header if c not in want]
    if missing or unknown:
        raise ImportFileError("The columns do not match the template for this upload. " + (f"Missing: {', '.join(missing)}. " if missing else "")
                              + (f"Not recognised: {', '.join(c or '(blank)' for c in unknown)}. " if unknown else "")
                              + f"Expected: {', '.join(want)}.")


def check_rows(db: Session, sc: StudentClient, *, provider_id: UUID, mode: str, branch_id: UUID | None,
               header: list[str], rows: list[tuple[int, list[str]]]) -> list[Checked]:
    """Check every row (nothing is created). Branch, batch and subject names are matched exactly (spaces and capitals ignored) and must
    identify one active record; nothing is guessed or created from a typo."""
    branches = {}
    for b in db.scalars(select(Branch).where(Branch.provider_id == provider_id, Branch.status == "ACTIVE", Branch.deleted_at.is_(None))):
        branches.setdefault(_key(b.name), []).append(b)
    batches: dict[UUID, dict[str, list[Batch]]] = {}
    for b in db.scalars(select(Batch).where(Batch.status == "ACTIVE", Batch.branch_id.in_([x.branch_id for v in branches.values() for x in v] or [None]))):
        batches.setdefault(b.branch_id, {}).setdefault(_key(b.name), []).append(b)
    subjects: dict[UUID, dict[str, UUID]] = {}
    for bid, sid, name in db.execute(select(BatchSubject.batch_id, Subject.subject_id, Subject.name).join(
            Subject, Subject.subject_id == BatchSubject.subject_id).where(BatchSubject.batch_id.in_(
                [b.batch_id for per in batches.values() for v in per.values() for b in v] or [None]))):
        subjects.setdefault(bid, {})[_key(name)] = sid

    out: list[Checked] = []
    for row_no, cells in rows:
        cell = dict(zip(header, cells + [""] * (len(header) - len(cells)), strict=False))
        c = Checked(row_no)
        _check_row(c, cell, mode, branch_id, branches, batches, subjects)
        if c.errors:
            c.payload = {"raw": cell}                  # kept so the report can show what was in the file
        out.append(c)

    # one student + branch only once per file
    seen: dict[tuple, int] = {}
    for c in out:
        if not c.errors:
            k = (c.payload["email"], c.payload["branch_id"])
            if k in seen:
                c.errors.append(f"The same student and branch as row {seen[k]}.")
            else:
                seen[k] = c.row_no

    # who already has a student identity, and who is already enrolled in the branch
    ok = [c for c in out if not c.errors]
    emails = sorted({c.payload["email"] for c in ok})

    def find(email: str):
        try:
            return email, sc.search(email=email)
        except StudentServiceError:
            return email, None
    with ThreadPoolExecutor(max_workers=8) as pool:
        found = dict(pool.map(find, emails))
    if any(v is None for v in found.values()):
        raise StudentServiceError("The student service is unavailable.")
    known: dict[str, StudentSummary] = {e: v[0] for e, v in found.items() if v}
    enrolled = set(db.execute(select(Enrollment.student_id, Enrollment.branch_id).where(
        Enrollment.status == "ACTIVE", Enrollment.student_id.in_([s.student_id for s in known.values()] or [None]))).all())
    for c in ok:
        s = known.get(c.payload["email"])
        if s is None:
            c.kind, c.payload["send_link"] = "NEW", True
            continue
        c.kind, c.student_id = "EXISTING", s.student_id
        c.payload["send_link"] = s.has_password is False         # a student who already has a password gets no link
        if (s.student_id, UUID(c.payload["branch_id"])) in enrolled:
            c.skipped = True
            c.errors.append("Already enrolled in this branch.")
        elif _key(f"{s.first_name} {s.last_name}") != _key(f"{c.payload['first_name']} {c.payload['last_name']}"):
            c.payload["warning"] = f"The email already belongs to {s.first_name} {s.last_name} ({s.student_id}); that student is enrolled and their details are not changed."
    return out


def _check_row(c: Checked, cell: dict, mode: str, branch_id: UUID | None, branches: dict, batches: dict, subjects: dict) -> None:
    err = c.errors
    names = {}
    for col, label in (("first_name", "First name"), ("last_name", "Last name")):
        names[col] = " ".join(cell.get(col, "").split())
        if not names[col] or len(names[col]) > 100:
            err.append(f"{label} is required (up to 100 characters).")
    try:
        email = _EMAIL.validate_python(cell.get("email", "")).lower()
    except ValidationError:
        email = ""
        err.append("Email is missing or not a valid address.")
    phone = re.sub(r"[\s-]", "", cell.get("phone", ""))
    if not re.fullmatch(r"\d{10}", phone):
        err.append("Phone must be exactly 10 digits.")
    try:
        class_level, _ = check_profile(cell.get("class_level", ""), None)
    except ValueError as exc:
        class_level = ""
        err.append(f"Class: {exc}" if "describe" not in str(exc) else "Class 'Other' cannot be imported in bulk; enroll that student by hand.")
    try:
        year = check_academic_year(cell.get("academic_year", ""))
    except ValueError as exc:
        year = ""
        err.append(f"Academic year {exc}.")

    branch = None
    if mode == "INSTITUTE":
        hits = branches.get(_key(cell.get("branch_name", "")), [])
        if len(hits) != 1:
            err.append(f"Branch '{cell.get('branch_name', '')}' " + ("was not found among the active branches." if not hits else "matches more than one branch."))
        else:
            branch = hits[0]
    else:
        branch = next((b for v in branches.values() for b in v if b.branch_id == branch_id), None)
        if branch is None:
            err.append("The branch is not active.")

    chosen = []
    if branch is not None:
        for item in [i.strip() for i in cell.get("batches", "").split("|") if i.strip()]:
            m = _BATCH_ITEM.match(item)
            if not m:
                err.append(f"Batch '{item}': write it as Name or Name[Subject;Subject].")
                continue
            hits = batches.get(branch.branch_id, {}).get(_key(m.group(1)), [])
            if len(hits) != 1:
                err.append(f"Batch '{m.group(1).strip()}' " + ("was not found (active batches of this branch)." if not hits else "matches more than one batch in this branch."))
                continue
            batch, subject_ids = hits[0], None
            if m.group(2) is not None:
                wanted = [s for s in (_key(x) for x in m.group(2).split(";")) if s]
                offered = subjects.get(batch.batch_id, {})
                bad = [s for s in wanted if s not in offered]
                if not wanted or bad or len(set(wanted)) != len(wanted):
                    err.append(f"Batch '{batch.name}': " + (f"subject '{bad[0]}' is not offered by this batch." if bad else "list each subject once, or remove the brackets for all subjects."))
                    continue
                subject_ids = [str(offered[s]) for s in wanted]
            if any(x["batch_id"] == str(batch.batch_id) for x in chosen):
                err.append(f"Batch '{batch.name}' is listed twice.")
                continue
            chosen.append({"batch_id": str(batch.batch_id), "name": batch.name, "subject_ids": subject_ids})
        if not chosen and not any("Batch" in e for e in err):
            err.append("At least one batch is required.")

    if not err:
        c.payload = {"first_name": names["first_name"], "last_name": names["last_name"], "email": email, "phone": phone,
                     "class_level": class_level, "academic_year": year, "branch_id": str(branch.branch_id), "branch_name": branch.name,
                     "batches": chosen}


# ----------------------------------------------------------------------------------------------------------- enrolling

def run_chunk(db: Session, sc: StudentClient, job: StudentImportJob, staff_id: UUID, ip: str | None, size: int = CHUNK) -> None:
    """Enroll the next `size` VALID rows of a RUNNING job. A row is handled once: a failure marks it FAILED and the job moves on."""
    from inst_enrollment.routes.enrollments import create_enrollment

    rows = db.scalars(select(StudentImportRow).where(StudentImportRow.job_id == job.job_id, StudentImportRow.status == "VALID")
                      .order_by(StudentImportRow.row_no).limit(size)).all()
    for row in rows:
        pl = row.payload
        try:
            branch_id = UUID(pl["branch_id"])
            branch = db.get(Branch, branch_id)
            if not branch or branch.status != "ACTIVE" or branch.deleted_at is not None:
                raise ValueError("The branch is no longer active.")
            plan = []
            for b in pl["batches"]:
                batch = db.get(Batch, UUID(b["batch_id"]))
                if not batch or batch.branch_id != branch_id or batch.status != "ACTIVE":
                    raise ValueError(f"Batch '{b['name']}' is no longer active in this branch.")
                plan.append((batch.batch_id, [UUID(s) for s in b["subject_ids"]] if b["subject_ids"] is not None else None))

            student_id = row.student_id
            if student_id is None:
                hits = sc.search(email=pl["email"])
                if hits:                                    # created by someone else since the preview: link, never duplicate
                    student_id, row.kind = hits[0].student_id, "EXISTING"
                    pl["send_link"] = hits[0].has_password is False
                else:
                    key = hashlib.sha256(f"{job.provider_id}:{pl['email']}".encode()).hexdigest()
                    student_id = sc.create(first_name=pl["first_name"], last_name=pl["last_name"], email=pl["email"], phone=pl["phone"],
                                           idempotency_key=key).student_id
                    audit.record(db, "student.create", "SUCCESS", actor=staff_id, target_type="student", target_id=student_id,
                                 provider_id=job.provider_id, branch_id=branch_id, ip=ip, details={"import_job": str(job.job_id)})
            if db.scalar(select(Enrollment.enrollment_id).where(Enrollment.student_id == student_id, Enrollment.branch_id == branch_id,
                                                                Enrollment.status == "ACTIVE")):
                row.status, row.student_id, row.errors = "SKIPPED", student_id, ["Already enrolled in this branch."]
                db.commit()
                continue
            e = create_enrollment(db, provider_id=job.provider_id, branch_id=branch_id, student_id=student_id, batches=plan,
                                  class_level=pl["class_level"], academic_year=pl["academic_year"], other=None, actor=staff_id)
            row.status, row.student_id, row.enrollment_id = "ENROLLED", student_id, e.enrollment_id
            row.link_status = "PENDING" if pl.get("send_link") else "NONE"
            row.payload = {**pl}                                # reassigned so the JSON change is saved
            audit.record(db, "enrollment.create", "SUCCESS", actor=staff_id, target_type="enrollment", target_id=e.enrollment_id,
                         provider_id=job.provider_id, branch_id=branch_id, ip=ip,
                         details={"import_job": str(job.job_id), "academic": {"class_level": pl["class_level"], "academic_year": pl["academic_year"]}})
            db.commit()
        except StudentServiceError:
            db.rollback()
            _fail(db, job, row, "The student service was unavailable. Upload this row again later.")
        except Exception as exc:                            # one bad row must never stop the others
            db.rollback()
            log.exception("student import row %s of job %s failed", row.row_no, job.job_id)
            _fail(db, job, row, str(exc)[:200] if isinstance(exc, ValueError) else "The row could not be enrolled.")
        if row.status == "ENROLLED" and row.link_status == "PENDING":
            send_link(db, sc, row)
    if not db.scalar(select(StudentImportRow.row_no).where(StudentImportRow.job_id == job.job_id, StudentImportRow.status == "VALID").limit(1)):
        job.status, job.finished_at = "DONE", utcnow()
    db.commit()


def _fail(db: Session, job: StudentImportJob, row: StudentImportRow, message: str) -> None:
    row.status, row.errors = "FAILED", [message]
    db.commit()


def send_link(db: Session, sc: StudentClient, row: StudentImportRow) -> None:
    """Ask the Student service to e-mail the password setup link (24 h). A failure is recorded on the row, never raised."""
    try:
        out = sc.send_setup_link(row.student_id)
        row.link_status, row.link_error = ("SENT", None) if out is not None else ("FAILED", "The student was not found or is inactive.")
    except StudentRateLimited as exc:
        row.link_status, row.link_error = "FAILED", str(exc)[:300]
    except StudentServiceError:
        row.link_status, row.link_error = "FAILED", "The student service was unavailable."
    db.commit()


def csv_safe(value) -> str:
    """A cell that a spreadsheet would read as a formula is shown as text."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


def count_rows(db: Session, job_id: UUID) -> dict[str, int]:
    return dict(db.execute(select(StudentImportRow.status, func.count()).where(StudentImportRow.job_id == job_id).group_by(StudentImportRow.status)).all())
