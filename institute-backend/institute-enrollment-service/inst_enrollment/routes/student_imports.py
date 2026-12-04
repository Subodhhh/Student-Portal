"""Bulk student import: upload a CSV / Excel / Word table, review the checked rows, confirm, and watch the students being enrolled.

Branch level: one branch (the uploader needs enrollment.manage there). Institute level: every row names its branch; for the institute's
Provider Admin (or platform administrators). Each student gets a 24-hour password setup link by e-mail (see services/student_import)."""
import csv
import io
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from institute_common.clients.student_client import StudentClient, StudentServiceError, get_student_client
from institute_common.core import audit
from institute_common.core.roles import Role
from institute_common.core.security import Principal, api_error, get_principal
from institute_common.database import get_db, utcnow
from institute_common.models.org import Branch
from institute_common.models.student_import import StudentImportJob, StudentImportRow
from inst_enrollment.services import student_import as si
from inst_enrollment.services.reference_sync import request_sync

router = APIRouter(prefix="/api/v1/student-imports", tags=["Student bulk import"])

Mode = Literal["BRANCH", "INSTITUTE"]


def _authorise(db: Session, p: Principal, mode: str, provider_id: UUID, branch_id: UUID | None) -> None:
    if mode == "BRANCH":
        p.require(db, "enrollment.manage", provider_id=provider_id, branch_id=branch_id)
    elif not (p.is_global or any(a.role == Role.PROVIDER_ADMIN.value and a.provider_id == provider_id for a in p.assignments)):
        audit.record(db, "authz.denied", "DENIED", actor=p.staff_id, ip=p.ip, provider_id=provider_id,
                     details={"permission": "student_import.institute", "reason": "institute_level_needs_provider_admin"})
        raise api_error(403, "FORBIDDEN", "Only the institute's Provider Admin can upload students for the whole institute.")


def _job(db: Session, p: Principal, job_id: UUID) -> StudentImportJob:
    job = db.get(StudentImportJob, job_id)
    allowed = job is not None and (p.can("enrollment.manage", provider_id=job.provider_id, branch_id=job.branch_id) if job.mode == "BRANCH"
                                   else p.is_global or p.can("enrollment.manage", provider_id=job.provider_id, exclude_roles=(Role.BRANCH_ADMIN, Role.TEACHER)))
    if not allowed:                                         # the same answer for a missing job and one of another institute
        raise api_error(404, "NOT_FOUND", "Import not found.")
    return job


def _summary(db: Session, job: StudentImportJob) -> dict:
    counts = si.count_rows(db, job.job_id)
    links = dict(db.execute(select(StudentImportRow.link_status, func.count()).where(StudentImportRow.job_id == job.job_id)
                            .group_by(StudentImportRow.link_status)).all())
    new = db.scalar(select(func.count()).where(StudentImportRow.job_id == job.job_id, StudentImportRow.kind == "NEW")) or 0
    return {"job_id": str(job.job_id), "mode": job.mode, "file_name": job.file_name, "status": job.status, "total": job.total,
            "counts": {k: counts.get(k, 0) for k in ("VALID", "INVALID", "SKIPPED", "ENROLLED", "FAILED")},
            "new_students": new, "links": {k: links.get(k, 0) for k in ("PENDING", "SENT", "FAILED")},
            "started_at": job.started_at, "finished_at": job.finished_at}


def _row_out(r: StudentImportRow) -> dict:
    pl = r.payload
    src = pl.get("raw") or pl
    return {"row_no": r.row_no, "status": r.status, "kind": r.kind, "errors": r.errors or [], "warning": pl.get("warning"),
            "name": " ".join(x for x in (src.get("first_name"), src.get("last_name")) if x), "email": src.get("email"),
            "branch": src.get("branch_name"), "batches": [b["name"] for b in pl.get("batches", [])] or src.get("batches"),
            "student_id": r.student_id, "link_status": r.link_status, "link_error": r.link_error}


@router.get("/template")
def template(mode: Mode = Query(...), format: Literal["csv", "xlsx", "docx"] = Query("csv"), p: Principal = Depends(get_principal)):
    """The column headings (and one sample row) of the upload for this level, as CSV, Excel or Word."""
    return Response(si.template_file(mode, format), media_type=si.TEMPLATE_TYPES[format], headers={
        "Content-Disposition": f'attachment; filename="students-{mode.lower()}-template.{format}"', "X-Content-Type-Options": "nosniff"})


@router.post("", status_code=201)
def upload(file: UploadFile = File(...), mode: Mode = Form(...), branch_id: UUID | None = Form(None), provider_id: UUID | None = Form(None),
           p: Principal = Depends(get_principal), db: Session = Depends(get_db), sc: StudentClient = Depends(get_student_client)):
    """Check the file and keep the result as a PREVIEW job; no student is created until the job is confirmed and run."""
    if mode == "BRANCH":
        if branch_id is None:
            raise api_error(422, "BRANCH_REQUIRED", "Choose the branch to enroll the students into.")
        br = db.get(Branch, branch_id)
        if not br or br.deleted_at is not None:
            raise api_error(404, "NOT_FOUND", "Branch not found.")
        provider_id = br.provider_id
        if br.status != "ACTIVE":
            raise api_error(409, "BRANCH_INACTIVE", "Branch is inactive.")
    elif provider_id is None:
        raise api_error(422, "PROVIDER_REQUIRED", "Choose the institute to upload for.")
    else:
        branch_id = None
    _authorise(db, p, mode, provider_id, branch_id)
    name = (file.filename or "students")[:255]
    try:
        header, rows = si.read_table(file.file.read(si.MAX_FILE_BYTES + 1), name)
        si.check_header(header, mode)
        checked = si.check_rows(db, sc, provider_id=provider_id, mode=mode, branch_id=branch_id, header=header, rows=rows)
    except si.ImportFileError as exc:
        raise api_error(422, "BAD_FILE", str(exc))
    except StudentServiceError:
        raise api_error(503, "STUDENT_SERVICE_UNAVAILABLE", "The student service is unavailable. Please retry.")
    job = StudentImportJob(provider_id=provider_id, branch_id=branch_id, mode=mode, file_name=name, status="PREVIEW", total=len(checked),
                           created_by=p.staff_id, created_ip=p.ip if p.ip != "unknown" else None)
    db.add(job)
    db.flush()
    db.add_all(StudentImportRow(job_id=job.job_id, row_no=c.row_no, kind=c.kind, student_id=c.student_id, payload=c.payload,
                                errors=c.errors or None, status="SKIPPED" if c.skipped else "INVALID" if c.errors else "VALID")
               for c in checked)
    db.commit()
    audit.record(db, "student_import.preview", "SUCCESS", actor=p.staff_id, target_type="student_import", target_id=job.job_id,
                 provider_id=provider_id, branch_id=branch_id, ip=p.ip, details={"mode": mode, "rows": len(checked), "file": name})
    return _summary(db, job)


@router.get("/{job_id}")
def get_job(job_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return _summary(db, _job(db, p, job_id))


@router.get("/{job_id}/rows")
def rows(job_id: UUID, status: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
         p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    job = _job(db, p, job_id)
    where = [StudentImportRow.job_id == job.job_id] + ([StudentImportRow.status == status] if status else [])
    total = db.scalar(select(func.count()).where(*where)) or 0
    items = db.scalars(select(StudentImportRow).where(*where).order_by(StudentImportRow.row_no).offset((page - 1) * page_size).limit(page_size))
    return {"items": [_row_out(r) for r in items], "total": total, "page": page, "page_size": page_size}


@router.post("/{job_id}/confirm")
def confirm(job_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """The uploader accepts the preview: the VALID rows will be enrolled (INVALID rows are left out). Run it with POST .../run."""
    job = _job(db, p, job_id)
    _authorise(db, p, job.mode, job.provider_id, job.branch_id)
    if job.status != "PREVIEW":
        raise api_error(409, "NOT_IN_PREVIEW", "This import was already confirmed.")
    if not si.count_rows(db, job.job_id).get("VALID"):
        raise api_error(422, "NOTHING_TO_IMPORT", "No row is ready to import. Fix the file and upload it again.")
    job.status, job.started_at = "RUNNING", utcnow()
    db.commit()
    audit.record(db, "student_import.confirm", "SUCCESS", actor=p.staff_id, target_type="student_import", target_id=job.job_id,
                 provider_id=job.provider_id, branch_id=job.branch_id, ip=p.ip)
    return _summary(db, job)


@router.post("/{job_id}/run")
def run(job_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db), sc: StudentClient = Depends(get_student_client)):
    """Enroll the next few rows of a confirmed import and report progress; call again until its status is DONE. Safe to repeat or to
    resume later: a row is never enrolled twice."""
    job = _job(db, p, job_id)
    _authorise(db, p, job.mode, job.provider_id, job.branch_id)
    if job.status == "PREVIEW":
        raise api_error(409, "NOT_CONFIRMED", "Confirm the import first.")
    if job.status == "RUNNING":
        si.run_chunk(db, sc, job, p.staff_id, p.ip if p.ip != "unknown" else None)
        request_sync()
    return _summary(db, job)


@router.post("/{job_id}/resend-links")
def resend_links(job_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db), sc: StudentClient = Depends(get_student_client)):
    """Send the setup link again to the enrolled students whose e-mail failed, and to those who have still not set a password."""
    job = _job(db, p, job_id)
    _authorise(db, p, job.mode, job.provider_id, job.branch_id)
    enrolled = db.scalars(select(StudentImportRow).where(StudentImportRow.job_id == job.job_id, StudentImportRow.status == "ENROLLED",
                                                         StudentImportRow.link_status != "NONE")).all()
    try:
        has_password = {}
        for i in range(0, len(enrolled), 200):
            has_password.update({s.student_id: s.has_password for s in sc.get_many([r.student_id for r in enrolled[i:i + 200]]).values()})
    except StudentServiceError:
        raise api_error(503, "STUDENT_SERVICE_UNAVAILABLE", "The student service is unavailable. Please retry.")
    sent = 0
    for r in enrolled:
        if has_password.get(r.student_id) is True:
            continue
        si.send_link(db, sc, r)
        sent += r.link_status == "SENT"
    audit.record(db, "student_import.resend_links", "SUCCESS", actor=p.staff_id, target_type="student_import", target_id=job.job_id,
                 provider_id=job.provider_id, branch_id=job.branch_id, ip=p.ip, details={"sent": sent})
    return {**_summary(db, job), "resent": sent}


@router.get("/{job_id}/report.csv")
def report(job_id: UUID, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Every row with its outcome (what was wrong, who was enrolled, whether the link went out) for the uploader to keep or correct."""
    job = _job(db, p, job_id)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["row", "status", "student_id", "name", "email", "branch", "batches", "setup_link", "problems"])
    for r in db.scalars(select(StudentImportRow).where(StudentImportRow.job_id == job.job_id).order_by(StudentImportRow.row_no)):
        o = _row_out(r)
        w.writerow([si.csv_safe(x) for x in (o["row_no"], o["status"], o["student_id"], o["name"], o["email"], o["branch"],
                                             " | ".join(o["batches"]) if isinstance(o["batches"], list) else o["batches"],
                                             r.link_status if r.link_status != "NONE" else "", " ".join(o["errors"]) + (f" {o['link_error']}" if o["link_error"] else ""))])
    return Response(out.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="student-import-{job.job_id}.csv"', "X-Content-Type-Options": "nosniff"})
