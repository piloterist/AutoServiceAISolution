"""Разметка номеров на кадрах (Настройки -> «Разметка номеров», только Админ - это проверяет
Next.js, как и для остальных настроек). Размеченные рамки идут в набор для дообучения детектора."""

import uuid
from datetime import UTC, datetime
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import verify_api_token
from app.db.session import get_db
from app.models.plate_label import (
    LABEL_DONE,
    LABEL_NO_PLATE,
    LABEL_PENDING,
    LABEL_SKIPPED,
    PlateLabelFrame,
)
from app.schemas.plate_labeling import PlateFrameOut, PlateFramesResponse, PlateFrameWrite

router = APIRouter(
    prefix="/plate-labeling", tags=["plate-labeling"], dependencies=[Depends(verify_api_token)]
)


def _count(db: Session, label: str) -> int:
    return (
        db.scalar(
            select(func.count()).select_from(PlateLabelFrame).where(PlateLabelFrame.status == label)
        )
        or 0
    )


@router.get("/frames", response_model=PlateFramesResponse)
def list_frames(db: Session = Depends(get_db)) -> PlateFramesResponse:
    frames = db.scalars(
        select(PlateLabelFrame).order_by(PlateLabelFrame.reason, PlateLabelFrame.captured_at)
    ).all()
    return PlateFramesResponse(
        frames=[PlateFrameOut.model_validate(frame) for frame in frames],
        pending=_count(db, LABEL_PENDING),
        labeled=_count(db, LABEL_DONE),
        no_plate=_count(db, LABEL_NO_PLATE),
        skipped=_count(db, LABEL_SKIPPED),
    )


@router.put("/frames/{frame_id}", response_model=PlateFrameOut)
def write_frame(
    frame_id: uuid.UUID,
    payload: PlateFrameWrite,
    x_actor_name: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> PlateFrameOut:
    frame = db.get(PlateLabelFrame, frame_id)
    if frame is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Frame not found")
    frame.status = payload.status
    frame.label_box = payload.box if payload.status == LABEL_DONE else None
    if payload.status == LABEL_PENDING:
        frame.labeled_by, frame.labeled_at = None, None
    else:
        frame.labeled_by = unquote(x_actor_name) if x_actor_name else None
        frame.labeled_at = datetime.now(UTC)
    db.commit()
    db.refresh(frame)
    return PlateFrameOut.model_validate(frame)
