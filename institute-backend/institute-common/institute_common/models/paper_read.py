"""Question paper upload (paper service): one job per uploaded PDF/Word paper, one row per question read from it.

The rows are a DRAFT that staff review and confirm in the Import Processing tab. A draft is not part of the Question Bank and not usable
in a test until every question is confirmed.

Job status (the worker moves a job forward; staff only upload or cancel):

    UPLOADED -> READING -> REVIEW          (reading finished, staff check the questions)
    REVIEW   -> DONE                        (every question confirmed, the paper was created: paper_id)
    READING  -> FAILED                      (unreadable file, or it kept crashing)
    UPLOADED / READING / REVIEW -> CANCELLED (staff)

READING is held by one worker through a lease (`locked_until`): a crashed worker's lease runs out and another worker resumes the job.
"""
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, Boolean, CheckConstraint, ForeignKey, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from institute_common.database import Base, IPAddress, JSONType, UTCDateTime, utcnow

JOB_STATUSES = ("UPLOADED", "READING", "REVIEW", "DONE", "FAILED", "CANCELLED")


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


class PaperReadJob(Base):
    """One uploaded question paper being read for one subject."""

    __tablename__ = "paper_read_jobs"
    __table_args__ = (
        CheckConstraint(f"status IN ({_in(JOB_STATUSES)})", name="paper_read_jobs_status_check"),
        CheckConstraint("file_format IN ('PDF','DOCX')", name="paper_read_jobs_format_check"),
        # same targets as a bulk import: GLOBAL (no provider, no branch) or PROVIDER (branch optional)
        CheckConstraint("(scope = 'GLOBAL' AND provider_id IS NULL AND branch_id IS NULL) OR (scope = 'PROVIDER' AND provider_id IS NOT NULL)",
                        name="paper_read_jobs_scope_check"),
        Index("ix_paper_read_jobs_claim", "status", "locked_until"),
        Index("ix_paper_read_jobs_owner_created", "scope", "provider_id", "created_at"),
    )

    job_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    scope: Mapped[str] = mapped_column(String(10), nullable=False, default="PROVIDER", server_default="PROVIDER")
    provider_id: Mapped[UUID | None] = mapped_column(ForeignKey("providers.provider_id"))
    branch_id: Mapped[UUID | None] = mapped_column(ForeignKey("branches.branch_id"))
    subject_id: Mapped[UUID] = mapped_column(ForeignKey("subjects.subject_id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="UPLOADED", server_default="UPLOADED")
    file_format: Mapped[str] = mapped_column(String(4), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)          # as uploaded; shown only, never used as a path
    source_key: Mapped[str | None] = mapped_column(String(300))                   # object-store key of the uploaded file
    source_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # progress, for the screen: pages read so far out of all pages, then how many questions were found and how many need a look
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    pages_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    question_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    flagged_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    paper_flags: Mapped[list | None] = mapped_column(JSONType)                    # problems with the whole paper (numbers missing, ...)
    # worker lease: who reads the job right now and until when; attempts counts claims, so a job that keeps crashing stops
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    worker: Mapped[str | None] = mapped_column(String(120))
    paper_id: Mapped[UUID | None] = mapped_column(ForeignKey("papers.paper_id"))          # the paper made from this draft (status DONE)
    paper_version_id: Mapped[UUID | None] = mapped_column()
    # the answer key / solutions files uploaded with the paper: {"layout": "ONE"|"TWO"|"THREE", "key": {...}, "solutions": {...}}
    answer_files: Mapped[dict | None] = mapped_column(JSONType)
    # staff asked for the text of some solution pictures: the reader worker picks these up (each question keeps its own state)
    solutions_waiting: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    last_error: Mapped[str | None] = mapped_column(String(500))                   # safe summary; details stay in the worker's log
    created_by: Mapped[UUID] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow, server_default=text("CURRENT_TIMESTAMP"))
    created_ip: Mapped[str | None] = mapped_column(IPAddress)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow,
                                                 server_default=text("CURRENT_TIMESTAMP"))
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class PaperReadQuestion(Base):
    """One question read from the paper. `data` is what the reader found (type, stem parts, options, answer, solution);
    `flags` are the doubts staff must clear; a question counts only once staff confirmed it."""

    __tablename__ = "paper_read_questions"

    job_id: Mapped[UUID] = mapped_column(ForeignKey("paper_read_jobs.job_id", ondelete="CASCADE"), primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)               # position in the paper, 1..n
    data: Mapped[dict] = mapped_column(JSONType, nullable=False)
    flags: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
