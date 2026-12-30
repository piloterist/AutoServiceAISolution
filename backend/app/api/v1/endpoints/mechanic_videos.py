"""Видео механика (из ESP Mobile): список, миниатюра, потоковый просмотр с поддержкой Range."""

import re
import uuid
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.api.deps import verify_api_token
from app.db.session import get_db
from app.models.mechanic_video import MechanicVideo
from app.schemas.mechanic_video import (
    MechanicVideoOut,
    MechanicVideoShare,
    MechanicVideoShareRequest,
)
from app.services import file_store, mechanic_video_service
from app.services.bay_service import SHOP_TZ

router = APIRouter(
    prefix="/mechanic-videos", tags=["mechanic-videos"], dependencies=[Depends(verify_api_token)]
)

_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _out(video: MechanicVideo) -> MechanicVideoOut:
    return MechanicVideoOut(
        id=video.id,
        plate=video.plate,
        author_name=video.author_name,
        seconds=video.seconds,
        size_bytes=video.size_bytes,
        mime_type=video.mime_type,
        has_thumbnail=video.thumb_path is not None,
        created_at=video.created_at,
    )


def _attachment(video: MechanicVideo) -> str:
    """Имя файла при «Скачать»: номер и время записи (по Москве), кириллица - по RFC 5987."""
    stamp = video.created_at.astimezone(SHOP_TZ).strftime("%Y%m%d-%H%M")
    extension = "webm" if video.mime_type == "video/webm" else "mp4"
    name = quote(f"{video.plate}_{stamp}.{extension}")
    return f"attachment; filename=\"video.{extension}\"; filename*=UTF-8''{name}"


def _get(db: Session, video_id: uuid.UUID) -> MechanicVideo:
    video = db.get(MechanicVideo, video_id)
    if video is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Видео не найдено")
    return video


@router.get("", response_model=list[MechanicVideoOut])
def list_mechanic_videos(
    work_order_id: uuid.UUID | None = None,
    workshop_job_id: uuid.UUID | None = None,
    occupancy_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
) -> list[MechanicVideoOut]:
    rows = mechanic_video_service.list_videos(
        db,
        work_order_id=work_order_id,
        workshop_job_id=workshop_job_id,
        occupancy_id=occupancy_id,
    )
    return [_out(row) for row in rows]


@router.get("/{video_id}/thumbnail")
def thumbnail(video_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    video = _get(db, video_id)
    data = mechanic_video_service.read_file(db, video.thumb_path) if video.thumb_path else None
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Нет миниатюры")
    return Response(
        data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"}
    )


def serve_video(
    db: Session, video: MechanicVideo, range_header: str | None, download: bool
) -> Response:
    """Файл видео с поддержкой Range (Safari, перемотка): локальная копия или поток с Диска."""
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"}
    if download:
        headers["Content-Disposition"] = _attachment(video)

    local = file_store.local_path(video.disk_path)
    if local is not None and local.is_file():
        size = local.stat().st_size
        start, end, partial = 0, size - 1, False
        match = _RANGE.match(range_header or "")
        if match and (match.group(1) or match.group(2)):
            if match.group(1):
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else size - 1
            else:  # "bytes=-N": последние N байт
                start = max(0, size - int(match.group(2)))
            end = min(end, size - 1)
            if start > end:
                raise HTTPException(
                    status.HTTP_416_RANGE_NOT_SATISFIABLE,
                    headers={"Content-Range": f"bytes */{size}"},
                )
            partial = True
        headers["Content-Length"] = str(end - start + 1)
        if partial:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return StreamingResponse(
            mechanic_video_service.iter_local(local, start, end),
            status_code=206 if partial else 200,
            media_type=video.mime_type,
            headers=headers,
        )

    href = mechanic_video_service.disk_download_href(db, video.disk_path)
    if href is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Файл видео недоступен")
    client = httpx.Client(timeout=60.0, follow_redirects=True)
    upstream_headers = {"Range": range_header} if range_header else {}
    try:
        upstream = client.send(
            client.build_request("GET", href, headers=upstream_headers), stream=True
        )
    except httpx.HTTPError as exc:
        client.close()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="Хранилище не отвечает") from exc
    for name in ("content-length", "content-range"):
        if name in upstream.headers:
            headers[name.title()] = upstream.headers[name]

    def _close() -> None:
        upstream.close()
        client.close()

    return StreamingResponse(
        upstream.iter_bytes(),
        status_code=upstream.status_code if upstream.status_code in (200, 206) else 502,
        media_type=video.mime_type,
        headers=headers,
        background=BackgroundTask(_close),
    )


@router.get("/{video_id}/stream")
def stream(
    video_id: uuid.UUID,
    range_header: str | None = Header(default=None, alias="Range"),
    download: bool = False,
    db: Session = Depends(get_db),
) -> Response:
    """Видео для <video> и «Скачать»."""
    return serve_video(db, _get(db, video_id), range_header, download)


@router.post("/share", response_model=MechanicVideoShare)
def share(payload: MechanicVideoShareRequest, db: Session = Depends(get_db)) -> MechanicVideoShare:
    """Ссылка-список выбранных видео для помощника на компьютере (кладёт файлы в буфер обмена):
    действует недолго, пароля не требует - её видит только тот, кому её отдал сайт."""
    found = {row.id for row in mechanic_video_service.videos_by_ids(db, payload.ids)}
    ids = [video_id for video_id in payload.ids if video_id in found]
    if not ids:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Видео не найдены")
    token = mechanic_video_service.sign("bundle", ",".join(str(i) for i in ids))
    return MechanicVideoShare(
        manifest_path=f"/api/v1/shared-video/bundle/{token}",
        expires_in=mechanic_video_service.SHARE_TTL_SECONDS,
        files=len(ids),
    )
