"""Видео механика из ESP Mobile: приём кусками, хранение на Яндекс.Диске (и локально), выдача."""

import base64
import binascii
import hashlib
import hmac
import shutil
import tempfile
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.mechanic_video import MechanicVideo
from app.services import (
    file_store,
    mechanic_comment_service,
    telephony_settings_service,
    yandex_disk_client,
)
from app.services.yandex_disk_client import YaDiskError

logger = structlog.get_logger(__name__)

BASE_PATH = "disk:/MechanicVideos"
MAX_CHUNK_BYTES = 6 * 1024 * 1024
MAX_VIDEO_BYTES = 250 * 1024 * 1024
STALE_UPLOAD_SECONDS = 6 * 3600
SHARE_TTL_SECONDS = 15 * 60
EXTENSIONS = {"video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov"}


class VideoError(Exception):
    """Видео не принято/не сохранено (текст показывается механику)."""


def _upload_root() -> Path:
    return Path(tempfile.gettempdir()) / "esp-mobile-uploads"


def _upload_dir(upload_id: str) -> Path:
    return _upload_root() / upload_id


def _drop_stale_uploads() -> None:
    root = _upload_root()
    if not root.is_dir():
        return
    limit = time.time() - STALE_UPLOAD_SECONDS
    for entry in root.iterdir():
        try:
            if entry.stat().st_mtime < limit:
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            continue


def save_chunk(upload_id: str, index: int, data: bytes) -> None:
    if not data or len(data) > MAX_CHUNK_BYTES:
        raise VideoError("Кусок видео пустой или слишком большой")
    folder = _upload_dir(upload_id)
    folder.mkdir(parents=True, exist_ok=True)
    _drop_stale_uploads()
    (folder / f"{index:05d}").write_bytes(data)


def _assemble(upload_id: str, chunks: int) -> bytes:
    folder = _upload_dir(upload_id)
    parts: list[bytes] = []
    total = 0
    for index in range(chunks):
        part = folder / f"{index:05d}"
        if not part.is_file():
            raise VideoError("Видео загрузилось не полностью - повторите отправку")
        data = part.read_bytes()
        total += len(data)
        if total > MAX_VIDEO_BYTES:
            raise VideoError("Видео слишком большое")
        parts.append(data)
    return b"".join(parts)


def _store(db: Session, path: str, data: bytes) -> bool:
    """Яндекс.Диск (если настроен) и/или локальная копия. False - нигде не сохранилось."""
    stored = False
    # Режим "local" (сервер в сервисе): Яндекс.Диск не используем, только локальная папка.
    token = (
        None
        if file_store.mode() == "local"
        else telephony_settings_service.get_telephony_settings(db).yandex_disk_token
    )
    if token:
        folder = path.rsplit("/", 1)[0]
        base, _, month = folder.rpartition("/")
        try:
            with yandex_disk_client.new_client() as client:
                yandex_disk_client.ensure_path(client, token, base, month)
                yandex_disk_client.upload(client, token, path, data, overwrite=True)
            stored = True
        except (YaDiskError, httpx.HTTPError) as exc:
            logger.error("mechanic_video_upload_failed", path=path, error=str(exc))
    if file_store.mirror_write(path, data):
        stored = True
    elif not stored and file_store.write_local(path, data):
        stored = True  # хранилище Диска недоступно, но локальная папка задана
    return stored


def save_video(
    db: Session,
    *,
    upload_id: str,
    chunks: int,
    plate: str,
    seconds: int,
    mime_type: str,
    thumbnail_base64: str | None,
    author_id: uuid.UUID | None,
    author_name: str,
) -> tuple[MechanicVideo, mechanic_comment_service.Links]:
    base_mime = mime_type.split(";")[0].strip().lower()
    if base_mime not in EXTENSIONS:
        base_mime = "video/mp4"
    data = _assemble(upload_id, chunks)
    video_id = uuid.uuid4()
    month = datetime.now(UTC).strftime("%Y-%m")
    path = f"{BASE_PATH}/{month}/{video_id}.{EXTENSIONS[base_mime]}"
    if not _store(db, path, data):
        raise VideoError("Не удалось сохранить видео в хранилище, попробуйте ещё раз")
    thumb_path = None
    if thumbnail_base64:
        try:
            thumb = base64.b64decode(thumbnail_base64, validate=True)
        except (binascii.Error, ValueError):
            thumb = b""
        candidate = f"{BASE_PATH}/{month}/{video_id}.jpg"
        if thumb and _store(db, candidate, thumb):
            thumb_path = candidate
    links = mechanic_comment_service.resolve_links(db, plate)
    video = MechanicVideo(
        id=video_id,
        plate=links.plate,
        work_order_id=links.work_order_id,
        workshop_job_id=links.workshop_job_id,
        occupancy_id=links.occupancy_id,
        author_id=mechanic_comment_service._known_user(db, author_id),
        author_name=author_name,
        seconds=seconds,
        size_bytes=len(data),
        mime_type=base_mime,
        disk_path=path,
        thumb_path=thumb_path,
    )
    db.add(video)
    db.commit()
    db.refresh(video)
    shutil.rmtree(_upload_dir(upload_id), ignore_errors=True)
    return video, links


def list_videos(
    db: Session,
    *,
    work_order_id: uuid.UUID | None = None,
    workshop_job_id: uuid.UUID | None = None,
    occupancy_id: uuid.UUID | None = None,
) -> list[MechanicVideo]:
    query = select(MechanicVideo).order_by(MechanicVideo.created_at.desc())
    if work_order_id is not None:
        query = query.where(MechanicVideo.work_order_id == work_order_id)
    elif workshop_job_id is not None:
        query = query.where(MechanicVideo.workshop_job_id == workshop_job_id)
    elif occupancy_id is not None:
        query = query.where(MechanicVideo.occupancy_id == occupancy_id)
    else:
        return []
    return list(db.scalars(query).all())


def read_file(db: Session, path: str) -> bytes | None:
    """Целиком (для миниатюры): локальная копия, иначе Яндекс.Диск."""
    local = file_store.local_path(path)
    if local is not None and local.is_file():
        return local.read_bytes()
    if file_store.mode() == "local":
        return None
    token = telephony_settings_service.get_telephony_settings(db).yandex_disk_token
    if not token:
        return None
    try:
        with yandex_disk_client.new_client() as client:
            return yandex_disk_client.download(client, token, path)
    except (YaDiskError, httpx.HTTPError) as exc:
        logger.warning("mechanic_video_read_failed", path=path, error=str(exc))
        return None


def disk_download_href(db: Session, path: str) -> str | None:
    token = telephony_settings_service.get_telephony_settings(db).yandex_disk_token
    if not token:
        return None
    try:
        with yandex_disk_client.new_client() as client:
            response = client.get(
                f"{yandex_disk_client.API_BASE}/resources/download",
                params={"path": path},
                headers=yandex_disk_client._headers(token),
            )
        if response.status_code != 200:
            return None
        return response.json()["href"]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        logger.warning("mechanic_video_href_failed", path=path, error=str(exc))
        return None


def iter_local(path: Path, start: int, end: int, chunk: int = 256 * 1024) -> Iterator[bytes]:
    with path.open("rb") as handle:
        handle.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            data = handle.read(min(chunk, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


def sign(kind: str, payload: str, ttl: int = SHARE_TTL_SECONDS) -> str:
    """Подписанная недолговечная ссылка (список файлов или файл) для помощника на компьютере."""
    expires = int(time.time()) + ttl
    body = base64.urlsafe_b64encode(f"{kind}|{payload}|{expires}".encode()).decode().rstrip("=")
    mac = hmac.new(get_settings().api_token.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{mac[:32]}"


def verify(token: str, kind: str) -> str | None:
    """Содержимое ссылки, если подпись верна, срок не вышел и тип совпал; иначе None."""
    body, _, mac = token.partition(".")
    expected = hmac.new(
        get_settings().api_token.encode(), body.encode(), hashlib.sha256
    ).hexdigest()
    if not body or not hmac.compare_digest(mac, expected[:32]):
        return None
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode()
        token_kind, payload, expires = raw.split("|", 2)
        if token_kind != kind or int(expires) < time.time():
            return None
    except (ValueError, binascii.Error, UnicodeDecodeError):
        return None
    return payload


def videos_by_ids(db: Session, ids: list[uuid.UUID]) -> list[MechanicVideo]:
    return list(db.scalars(select(MechanicVideo).where(MechanicVideo.id.in_(ids))).all())
