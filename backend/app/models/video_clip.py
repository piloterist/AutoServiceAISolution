"""Сохранённый клип видеоархива (product ask, 2026-12-27).

Сам файл лежит на узле камер в папке клипов, которую очистка архива не трогает; здесь - метаданные.
Клип создаётся со статусом pending, узел копирует в него сегменты записи и отвечает: done / failed.
"""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

CLIP_PENDING = "pending"
CLIP_DONE = "done"
CLIP_FAILED = "failed"


class VideoClip(Base):
    __tablename__ = "video_clips"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    bay_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bays.id", ondelete="CASCADE"), nullable=False, index=True
    )
    camera_code: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(10), nullable=False, default=CLIP_PENDING, server_default=CLIP_PENDING
    )
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_by_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
