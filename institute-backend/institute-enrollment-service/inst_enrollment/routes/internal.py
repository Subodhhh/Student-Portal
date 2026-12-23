"""Internal API of the enrollment service (service key only, never proxied by the gateway)."""
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy.orm import Session

from institute_common.database import get_db
from institute_common.internal_http import require_internal_key
from institute_common.util import Strict
from inst_enrollment.services import reference_sync, renewals

router = APIRouter(prefix="/internal/v1", tags=["Internal"], dependencies=[Depends(require_internal_key)])


class RenewStudent(Strict):
    student_id: str = Field(min_length=1, max_length=20)
    class_level: str = Field(max_length=12)


class RenewIn(Strict):
    provider_id: UUID
    to_year: str = Field(pattern=r"^[0-9]{4}-[0-9]{4}$")
    actor_staff_id: UUID
    students: list[RenewStudent] = Field(max_length=5000)


@router.post("/renewals")
def renew(body: RenewIn, db: Session = Depends(get_db)):
    result = renewals.renew_students(db, provider_id=body.provider_id, to_year=body.to_year, actor=body.actor_staff_id,
                                     students=[(s.student_id, s.class_level) for s in body.students])
    reference_sync.request_sync()          # so the Student database learns about the new enrollments
    return result


@router.post("/reference-sync")
def sync_now():
    """Push changed providers/branches/batches/enrollments to the Student database now (used before exam delivery)."""
    return reference_sync.run_once()


@router.get("/reference-sync")
def sync_status():
    return reference_sync.status()
