import re
import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

_UPLOAD_ID = re.compile(r"^[0-9a-f-]{16,64}$")


class MechanicVideoFinish(BaseModel):
    """Телефон загрузил видео кусками и просит собрать из них файл."""

    upload_id: str
    chunks: int = Field(ge=1, le=200)
    plate: str = Field(min_length=1, max_length=20)
    seconds: int = Field(default=0, ge=0, le=36000)
    mime_type: str = Field(default="video/mp4", max_length=50)
    thumbnail_base64: str | None = Field(default=None, max_length=400_000)

    @field_validator("upload_id")
    @classmethod
    def _check_upload_id(cls, value: str) -> str:
        if not _UPLOAD_ID.match(value):
            raise ValueError("bad upload_id")
        return value


class MechanicVideoOut(BaseModel):
    id: uuid.UUID
    plate: str
    author_name: str
    seconds: int
    size_bytes: int
    mime_type: str
    has_thumbnail: bool
    created_at: datetime


class MechanicVideoSaved(MechanicVideoOut):
    work_order_number: str | None = None
    linked_work_order: bool
    linked_job: bool
    linked_stay: bool


class MechanicVideoShareRequest(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=20)


class MechanicVideoShare(BaseModel):
    manifest_path: str  # путь к списку файлов (подписанный, действует недолго)
    expires_in: int
    files: int
