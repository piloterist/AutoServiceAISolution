"""Видеоархив бокса: закладка «Видео» (product ask, 2026-12-27).

Запись камер лежит на узле (см. services/archive_relay.py и Camera/archive.py), сюда она приходит
по запросу. Право смотреть - галка «Видеоархив» у роли (по умолчанию Админ и Директор); пользователя
бэкенду называет Next.js заголовком X-Actor-User-Id.
"""

import re
import uuid
from datetime import UTC, date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import verify_api_token
from app.api.v1.endpoints.planner import actor
from app.db.session import get_db
from app.models.bay import Bay
from app.models.user import ROLE_ADMIN, User
from app.models.video_clip import CLIP_DONE, CLIP_FAILED, CLIP_PENDING, VideoClip
from app.schemas.archive import (
    ArchiveMarker,
    ArchiveOverview,
    ClipCreate,
    ClipOut,
    ClipsResponse,
    NodePendingResponse,
    NodeRequestOut,
    NodeResult,
)
from app.services import bay_service
from app.services.archive_relay import (
    KIND_CLIP_DELETE,
    KIND_CLIP_SAVE,
    KIND_DAYS,
    KIND_OVERVIEW,
    relay,
)
from app.services.role_permissions import FLAG_VIDEO_ARCHIVE, user_has_flag

router = APIRouter(prefix="/bays", tags=["archive"], dependencies=[Depends(verify_api_token)])

_NO_STORE = {"Cache-Control": "no-store"}
_SEGMENT_NAME = re.compile(r"^\d{1,12}$")
MAX_CLIP = timedelta(hours=2)
CLIP_PENDING_GIVE_UP = timedelta(minutes=3)


# ---- узел камер ---------------------------------------------------------------------------


@router.get("/archive/pending", response_model=NodePendingResponse)
def node_pending() -> NodePendingResponse:
    """Узел: «что у вас спрашивают» (раз в секунду)."""
    return NodePendingResponse(
        requests=[
            NodeRequestOut(id=r.id, camera_code=r.camera_code, kind=r.kind, params=r.params)
            for r in relay.pending()
        ]
    )


@router.post("/archive/requests/{request_id}/result", status_code=status.HTTP_204_NO_CONTENT)
def node_result(request_id: str, payload: NodeResult, db: Session = Depends(get_db)) -> Response:
    request = relay.complete(request_id, ok=payload.ok, result=payload.result, error=payload.error)
    if request is not None and request.kind == KIND_CLIP_SAVE:
        _finish_clip(db, request.params.get("clip_id"), payload)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/archive/requests/{request_id}/segment", status_code=status.HTTP_204_NO_CONTENT)
async def node_segment(request_id: str, request: Request) -> Response:
    data = await request.body()
    if not data or len(data) > 32 * 1024 * 1024:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Некорректный сегмент")
    relay.complete(request_id, ok=True, data=data)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _finish_clip(db: Session, clip_id: str | None, payload: NodeResult) -> None:
    try:
        clip = db.get(VideoClip, uuid.UUID(str(clip_id)))
    except ValueError:
        return
    if clip is None:
        return
    if payload.ok:
        clip.status = CLIP_DONE
        clip.size_bytes = int((payload.result or {}).get("size_bytes") or 0)
        clip.error = None
    else:
        clip.status = CLIP_FAILED
        clip.error = (payload.error or "не удалось сохранить")[:300]
    db.commit()


# ---- страница «Видео» -----------------------------------------------------------------------


def _require_access(db: Session, who: tuple[uuid.UUID | None, str]) -> None:
    if not user_has_flag(db, who[0], FLAG_VIDEO_ARCHIVE):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Нет права на видеоархив")


def _camera_code(db: Session, bay_id: uuid.UUID) -> str:
    bay = db.get(Bay, bay_id)
    if bay is None or not bay.camera_code:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="У бокса нет камеры")
    return bay.camera_code


def _epoch(moment: datetime) -> int:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return int(moment.timestamp())


@router.get("/{bay_id}/archive/overview", response_model=ArchiveOverview)
def archive_overview(
    bay_id: uuid.UUID,
    date_: date | None = Query(default=None, alias="date"),
    who: tuple[uuid.UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> ArchiveOverview:
    """Дни с записью, куски записи выбранного дня и заезды бокса (метки шкалы)."""
    _require_access(db, who)
    code = _camera_code(db, bay_id)
    day = date_ or datetime.now(bay_service.SHOP_TZ).date()
    days_reply = relay.ask(code, KIND_DAYS, {}, timeout=15.0)
    if not days_reply.ok:
        return ArchiveOverview(online=False, error=days_reply.error)
    ranges_reply = relay.ask(code, KIND_OVERVIEW, {"date": day.isoformat()}, timeout=15.0)
    markers = [
        ArchiveMarker(
            stay_id=item["id"],
            plate=item["plate"],
            work_order_number=item["work_order_number"],
            started_at=item["started_at"],
            ended_at=item["ended_at"],
        )
        for item in bay_service.list_history(db, bay_id=bay_id, date_from=day, date_to=day)
    ]
    return ArchiveOverview(
        online=True,
        days=list((days_reply.result or {}).get("days", [])),
        ranges=[tuple(r) for r in (ranges_reply.result or {}).get("ranges", [])],
        markers=sorted(markers, key=lambda m: m.started_at),
    )


def _playlist_response(code: str, params: dict) -> Response:
    text = relay.playlist(code, params)
    if text is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Записи нет или узел не отвечает")
    return Response(content=text, media_type="application/vnd.apple.mpegurl", headers=_NO_STORE)


def _segment_response(code: str, name: str, clip: str = "") -> Response:
    number = name.removesuffix(".ts")
    if not _SEGMENT_NAME.match(number):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Сегмента нет")
    data = relay.segment(code, number, clip)
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Сегмент не получен от узла")
    return Response(content=data, media_type="video/mp2t", headers=_NO_STORE)


@router.get("/{bay_id}/archive/playlist.m3u8")
def archive_playlist(
    bay_id: uuid.UUID,
    date_: date | None = Query(default=None, alias="date"),
    from_ts: int | None = None,
    to_ts: int | None = None,
    who: tuple[uuid.UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> Response:
    """Плейлист записи: целый день (date_) или отрезок (from_ts-to_ts, секунды Unix)."""
    _require_access(db, who)
    code = _camera_code(db, bay_id)
    if from_ts is not None and to_ts is not None:
        params = {"from_ts": from_ts, "to_ts": to_ts}
    else:
        day = date_ or datetime.now(bay_service.SHOP_TZ).date()
        start = datetime.combine(day, time.min, tzinfo=bay_service.SHOP_TZ)
        params = {"from_ts": _epoch(start), "to_ts": _epoch(start + timedelta(days=1))}
    return _playlist_response(code, params)


@router.get("/{bay_id}/archive/seg/{name}")
def archive_segment(
    bay_id: uuid.UUID,
    name: str,
    who: tuple[uuid.UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> Response:
    _require_access(db, who)
    return _segment_response(_camera_code(db, bay_id), name)


# ---- клипы ------------------------------------------------------------------------------------


def _expire_stale(db: Session, clips: list[VideoClip]) -> None:
    now = datetime.now(UTC)
    changed = False
    for clip in clips:
        if clip.status == CLIP_PENDING and now - clip.created_at > CLIP_PENDING_GIVE_UP:
            clip.status, clip.error = CLIP_FAILED, "узел камер не ответил (выключен или нет связи)"
            changed = True
    if changed:
        db.commit()


@router.get("/{bay_id}/archive/clips", response_model=ClipsResponse)
def list_clips(
    bay_id: uuid.UUID,
    who: tuple[uuid.UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> ClipsResponse:
    _require_access(db, who)
    clips = list(
        db.scalars(
            select(VideoClip)
            .where(VideoClip.bay_id == bay_id)
            .order_by(VideoClip.created_at.desc())
        )
    )
    _expire_stale(db, clips)
    return ClipsResponse(items=[ClipOut.model_validate(c) for c in clips])


@router.post("/{bay_id}/archive/clips", response_model=ClipOut, status_code=status.HTTP_201_CREATED)
def create_clip(
    bay_id: uuid.UUID,
    payload: ClipCreate,
    who: tuple[uuid.UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> ClipOut:
    """«Сохранить клип»: узел копирует отрезок записи в папку, которую очистка архива не трогает."""
    _require_access(db, who)
    code = _camera_code(db, bay_id)
    started, ended = payload.started_at, payload.ended_at
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    if ended.tzinfo is None:
        ended = ended.replace(tzinfo=UTC)
    if ended <= started:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Конец раньше начала")
    if ended - started > MAX_CLIP:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Клип длиннее 2 часов")
    title = payload.title.strip() or f"Клип {started.astimezone(bay_service.SHOP_TZ):%d.%m %H:%M}"
    clip = VideoClip(
        bay_id=bay_id,
        camera_code=code,
        title=title,
        started_at=started,
        ended_at=ended,
        created_by_name=who[1],
    )
    db.add(clip)
    db.commit()
    db.refresh(clip)
    relay.submit(
        code,
        KIND_CLIP_SAVE,
        {"clip_id": str(clip.id), "from_ts": _epoch(started), "to_ts": _epoch(ended)},
    )
    return ClipOut.model_validate(clip)


@router.delete("/{bay_id}/archive/clips/{clip_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_clip(
    bay_id: uuid.UUID,
    clip_id: uuid.UUID,
    who: tuple[uuid.UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> Response:
    """Удалить клип: только Админ (клипы хранятся без срока)."""
    _require_access(db, who)
    user = db.get(User, who[0]) if who[0] else None
    if user is None or user.role != ROLE_ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Удалять клипы может только Админ")
    clip = db.get(VideoClip, clip_id)
    if clip is None or clip.bay_id != bay_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Клипа нет")
    relay.submit(clip.camera_code, KIND_CLIP_DELETE, {"clip_id": str(clip.id)})
    db.delete(clip)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _done_clip(db: Session, bay_id: uuid.UUID, clip_id: uuid.UUID) -> VideoClip:
    clip = db.get(VideoClip, clip_id)
    if clip is None or clip.bay_id != bay_id or clip.status != CLIP_DONE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Клип не готов")
    return clip


@router.get("/{bay_id}/archive/clips/{clip_id}/playlist.m3u8")
def clip_playlist(
    bay_id: uuid.UUID,
    clip_id: uuid.UUID,
    who: tuple[uuid.UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> Response:
    _require_access(db, who)
    clip = _done_clip(db, bay_id, clip_id)
    return _playlist_response(clip.camera_code, {"clip": str(clip.id)})


@router.get("/{bay_id}/archive/clips/{clip_id}/seg/{name}")
def clip_segment(
    bay_id: uuid.UUID,
    clip_id: uuid.UUID,
    name: str,
    who: tuple[uuid.UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> Response:
    _require_access(db, who)
    clip = _done_clip(db, bay_id, clip_id)
    return _segment_response(clip.camera_code, name, str(clip.id))
