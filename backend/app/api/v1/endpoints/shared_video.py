"""Видео механика по подписанной ссылке - для помощника ESP Send на компьютере (без входа в сайт).

Ссылка выдаётся только вошедшему пользователю (POST /mechanic-videos/share), подписана ключом
сервера и действует 15 минут; больше ничего этим адресам не доступно."""

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.v1.endpoints.mechanic_videos import _attachment, serve_video
from app.db.session import get_db
from app.services import mechanic_video_service

router = APIRouter(prefix="/shared-video", tags=["shared-video"])


@router.get("/bundle/{token}")
def bundle(token: str, db: Session = Depends(get_db)) -> dict:
    """Список файлов: имя и (подписанный) путь каждого."""
    payload = mechanic_video_service.verify(token, "bundle")
    if payload is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Ссылка недействительна или устарела")
    try:
        ids = [uuid.UUID(part) for part in payload.split(",")]
    except ValueError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Ссылка недействительна") from exc
    videos = {v.id: v for v in mechanic_video_service.videos_by_ids(db, ids)}
    files = []
    for video_id in ids:
        video = videos.get(video_id)
        if video is None:
            continue
        name = _attachment(video).split("filename*=UTF-8''", 1)[1]
        file_token = mechanic_video_service.sign("file", str(video_id))
        files.append(
            {
                "name": name,  # уже в виде %-кодировки: помощник раскодирует
                "path": f"/api/v1/shared-video/file/{file_token}",
            }
        )
    return {"files": files}


@router.get("/file/{token}")
def file(
    token: str,
    range_header: str | None = Header(default=None, alias="Range"),
    db: Session = Depends(get_db),
) -> Response:
    payload = mechanic_video_service.verify(token, "file")
    if payload is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Ссылка недействительна или устарела")
    video = mechanic_video_service.videos_by_ids(db, [uuid.UUID(payload)])
    if not video:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Видео не найдено")
    return serve_video(db, video[0], range_header, download=True)
