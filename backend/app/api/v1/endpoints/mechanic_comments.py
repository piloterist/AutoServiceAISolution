"""Комментарии механика (из ESP Mobile) для карточки ЗН, записи планировщика и заезда."""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import verify_api_token
from app.db.session import get_db
from app.schemas.mechanic_comment import MechanicCommentOut
from app.services import mechanic_comment_service

router = APIRouter(
    prefix="/mechanic-comments",
    tags=["mechanic-comments"],
    dependencies=[Depends(verify_api_token)],
)


@router.get("", response_model=list[MechanicCommentOut])
def list_mechanic_comments(
    work_order_id: uuid.UUID | None = None,
    workshop_job_id: uuid.UUID | None = None,
    occupancy_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
) -> list[MechanicCommentOut]:
    """Комментарии одного объекта (ЗН, записи планировщика или заезда), свежие сверху."""
    rows = mechanic_comment_service.list_comments(
        db,
        work_order_id=work_order_id,
        workshop_job_id=workshop_job_id,
        occupancy_id=occupancy_id,
    )
    return [MechanicCommentOut.model_validate(row) for row in rows]
