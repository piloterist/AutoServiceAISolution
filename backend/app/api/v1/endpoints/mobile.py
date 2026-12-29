"""ESP Mobile: номер машины с телефона механика (фото -> номер -> заказ-наряд)."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import verify_api_token
from app.api.v1.endpoints.planner import actor
from app.db.session import get_db
from app.schemas.mechanic_comment import MechanicCommentCreate, MechanicCommentSaved
from app.schemas.mechanic_video import MechanicVideoFinish, MechanicVideoSaved
from app.schemas.mobile import MobilePlateResponse, MobileWorkOrder
from app.services import bay_service, mechanic_comment_service, mechanic_video_service, plate_reader

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/mobile", tags=["mobile"], dependencies=[Depends(verify_api_token)])

MAX_PHOTO_BYTES = 15 * 1024 * 1024


def _with_work_order(db: Session, plate: str | None, **extra) -> MobilePlateResponse:
    match = bay_service.open_work_order_for_plate(db, plate)
    return MobilePlateResponse(
        plate=plate,
        work_order=MobileWorkOrder(**match) if match else None,
        **extra,
    )


@router.get("/work-order", response_model=MobilePlateResponse)
def work_order_by_plate(
    plate: str = Query(..., min_length=1, max_length=20), db: Session = Depends(get_db)
) -> MobilePlateResponse:
    """Номер введён руками: нормализуем и ищем открытый заказ-наряд."""
    return _with_work_order(db, bay_service.normalize_plate(plate))


@router.post("/plate-recognition", response_model=MobilePlateResponse)
async def recognize_plate(
    request: Request,
    tight: bool = Query(False, description="снимок уже вырезан по рамке номера"),
    db: Session = Depends(get_db),
) -> MobilePlateResponse:
    """Фото (тело запроса - JPEG/PNG) -> номер -> открытый заказ-наряд."""
    image = await request.body()
    if not image:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Пустое изображение")
    if len(image) > MAX_PHOTO_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Фото слишком большое")
    try:
        reading = plate_reader.read_plate(image, tight=tight)
    except plate_reader.PlateReaderUnavailable as exc:
        logger.warning("plate reader unavailable: %s", exc)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Распознавание номера на сервере недоступно, введите номер вручную",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return _with_work_order(
        db,
        reading.plate,
        confidence=reading.confidence,
        reliable=reading.reliable,
        method=reading.method,
        elapsed_ms=reading.elapsed_ms,
    )


@router.post("/comment", response_model=MechanicCommentSaved, status_code=status.HTTP_201_CREATED)
def save_comment(
    payload: MechanicCommentCreate,
    who: tuple = Depends(actor),
    db: Session = Depends(get_db),
) -> MechanicCommentSaved:
    """Комментарий механика: привязывается к ЗН, записи планировщика и заезду, что нашлись."""
    text = payload.text.strip()
    if not text:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Пустой комментарий")
    user_id, user_name = who
    comment, number, has_job, has_stay = mechanic_comment_service.add_comment(
        db, plate=payload.plate, text=text, author_id=user_id, author_name=user_name
    )
    return MechanicCommentSaved(
        id=comment.id,
        plate=comment.plate,
        text=comment.text,
        author_name=comment.author_name,
        created_at=comment.created_at,
        work_order_number=number,
        linked_work_order=comment.work_order_id is not None,
        linked_job=has_job,
        linked_stay=has_stay,
    )


@router.post("/video/chunk", status_code=status.HTTP_204_NO_CONTENT)
async def upload_video_chunk(
    request: Request,
    upload_id: str = Query(..., pattern=r"^[0-9a-f-]{16,64}$"),
    index: int = Query(..., ge=0, le=199),
) -> Response:
    """Один кусок видео (телефон шлёт по 2 МБ: так проходит и слабая сеть, и лимиты прокси)."""
    try:
        mechanic_video_service.save_chunk(upload_id, index, await request.body())
    except mechanic_video_service.VideoError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/video", response_model=MechanicVideoSaved, status_code=status.HTTP_201_CREATED)
def finish_video(
    payload: MechanicVideoFinish,
    who: tuple = Depends(actor),
    db: Session = Depends(get_db),
) -> MechanicVideoSaved:
    """Куски загружены: собрать видео, сохранить в хранилище и привязать к ЗН/записи/заезду."""
    user_id, user_name = who
    try:
        video, links = mechanic_video_service.save_video(
            db,
            upload_id=payload.upload_id,
            chunks=payload.chunks,
            plate=payload.plate,
            seconds=payload.seconds,
            mime_type=payload.mime_type,
            thumbnail_base64=payload.thumbnail_base64,
            author_id=user_id,
            author_name=user_name,
        )
    except mechanic_video_service.VideoError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return MechanicVideoSaved(
        id=video.id,
        plate=video.plate,
        author_name=video.author_name,
        seconds=video.seconds,
        size_bytes=video.size_bytes,
        mime_type=video.mime_type,
        has_thumbnail=video.thumb_path is not None,
        created_at=video.created_at,
        work_order_number=links.work_order_number,
        linked_work_order=links.work_order_id is not None,
        linked_job=links.workshop_job_id is not None,
        linked_stay=links.occupancy_id is not None,
    )
