"""Видеоархив бокса: ответы страницы «Видео» и обмен с узлом камер."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class ArchiveMarker(BaseModel):
    """Заезд бокса за день: метка на шкале времени."""

    stay_id: uuid.UUID
    plate: str | None
    work_order_number: str | None
    started_at: datetime
    ended_at: datetime | None


class ArchiveOverview(BaseModel):
    online: bool  # узел камер ответил
    error: str | None = None
    days: list[str] = []  # даты, за которые есть запись («YYYY-MM-DD»)
    ranges: list[tuple[int, int]] = []  # непрерывные куски записи выбранного дня, секунды Unix
    markers: list[ArchiveMarker] = []


class ClipCreate(BaseModel):
    title: str = Field(default="", max_length=200)
    started_at: datetime
    ended_at: datetime


class ClipOut(BaseModel):
    id: uuid.UUID
    title: str
    started_at: datetime
    ended_at: datetime
    status: str
    size_bytes: int | None
    error: str | None
    created_by_name: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ClipsResponse(BaseModel):
    items: list[ClipOut]


class NodeRequestOut(BaseModel):
    id: str
    camera_code: str
    kind: str
    params: dict


class NodePendingResponse(BaseModel):
    requests: list[NodeRequestOut]


class NodeResult(BaseModel):
    ok: bool
    result: dict | None = None
    error: str | None = None
