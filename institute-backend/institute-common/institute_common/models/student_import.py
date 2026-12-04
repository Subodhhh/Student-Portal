"""Bulk student import (enrollment service): one job per uploaded CSV / Excel / Word file, one row per student in it.

A job is first a PREVIEW (rows validated, nothing created). After the uploader confirms, rows are processed in small chunks
(RUNNING) until none is left to do (DONE). Every row is processed at most once, so a chunk that is repeated or resumed after a
closed browser never enrolls or e-mails anybody twice.

Row status: VALID -> ENROLLED | FAILED;  INVALID (never processed);  SKIPPED (already enrolled in that branch).
Setup link (`link_status`): NONE (not needed) | PENDING | SENT | FAILED. A failed e-mail never fails the enrollment.
"""
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, ForeignKey, Integer, PrimaryKeyConstraint, String, text
from sqlalchemy.orm import Mapped, mapped_column

from institute_common.database import Base, IPAddress, JSONType, UTCDateTime, utcnow

JOB_MODES = ("BRANCH", "INSTITUTE")
JOB_STATUSES = ("PREVIEW", "RUNNING", "DONE")
ROW_STATUSES = ("VALID", "INVALID", "SKIPPED", "ENROLLED", "FAILED")
LINK_STATUSES = ("NONE", "PENDING", "SENT", "FAILED")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


class StudentImportJob(Base):
    __tablename__ = "student_import_jobs"
    __table_args__ = (
        CheckConstraint(f"mode IN ({_in(JOB_MODES)})", name="student_import_jobs_mode_check"),
        CheckConstraint(f"status IN ({_in(JOB_STATUSES)})", name="student_import_jobs_status_check"),
        # a branch-level job names its branch; an institute-level job names none (each row names its own)
        CheckConstraint("(mode = 'BRANCH') = (branch_id IS NOT NULL)", name="student_import_jobs_branch_check"),
    )

    job_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    provider_id: Mapped[UUID] = mapped_column(ForeignKey("providers.provider_id"), nullable=False, index=True)
    branch_id: Mapped[UUID | None] = mapped_column(ForeignKey("branches.branch_id"))
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PREVIEW")
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[UUID] = mapped_column(nullable=False)
    created_ip: Mapped[str | None] = mapped_column(IPAddress)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow, server_default=text("CURRENT_TIMESTAMP"))
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class StudentImportRow(Base):
    __tablename__ = "student_import_rows"
    __table_args__ = (
        PrimaryKeyConstraint("job_id", "row_no"),
        CheckConstraint(f"status IN ({_in(ROW_STATUSES)})", name="student_import_rows_status_check"),
        CheckConstraint(f"link_status IN ({_in(LINK_STATUSES)})", name="student_import_rows_link_check"),
    )

    job_id: Mapped[UUID] = mapped_column(ForeignKey("student_import_jobs.job_id", ondelete="CASCADE"), nullable=False)
    row_no: Mapped[int] = mapped_column(Integer, nullable=False)              # the row's number in the uploaded file (header = 1)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    kind: Mapped[str | None] = mapped_column(String(10))                      # NEW student identity | EXISTING one (linked)
    errors: Mapped[list | None] = mapped_column(JSONType)                     # why the row is INVALID / FAILED / SKIPPED; warnings too
    payload: Mapped[dict] = mapped_column(JSONType, nullable=False)           # the checked row: names, email, phone, class, year, branch, batches
    student_id: Mapped[str | None] = mapped_column(String(20))
    enrollment_id: Mapped[str | None] = mapped_column(String(36))
    link_status: Mapped[str] = mapped_column(String(10), nullable=False, default="NONE", server_default="NONE")
    link_error: Mapped[str | None] = mapped_column(String(300))
