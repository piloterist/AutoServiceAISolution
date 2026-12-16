"""Кадры для разметки номеров (Настройки -> «Разметка номеров»): снимок въезда/выезда бокса и
рамка номера, обведённая вручную. Из размеченных кадров собирается набор для дообучения детектора
номеров узла камер. Сам снимок хранится у события (bay_events.snapshot_path)."""

import uuid
from datetime import datetime

from sqlalchemy import ARRAY, DateTime, Float, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

LABEL_PENDING = "pending"
LABEL_DONE = "labeled"  # рамка номера обведена
LABEL_NO_PLATE = "no_plate"  # номера на кадре нет / не виден
LABEL_SKIPPED = "skipped"
LABEL_STATUSES = (LABEL_PENDING, LABEL_DONE, LABEL_NO_PLATE, LABEL_SKIPPED)


class PlateLabelFrame(Base):
    __tablename__ = "plate_label_frames"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bay_events.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    bay_name: Mapped[str] = mapped_column(String(100), nullable=False)
    camera_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Почему кадр в выборке: "hard" - узел номер не нашёл, "fixed" - номер правили вручную,
    # "easy" - обычный кадр для сравнения.
    reason: Mapped[str] = mapped_column(String(20), nullable=False, default="hard")
    # Рамка, которую предложил детектор (доли кадра x1, y1, x2, y2), чтобы не рисовать с нуля.
    auto_box: Mapped[list[float] | None] = mapped_column(ARRAY(Float), nullable=True)
    auto_conf: Mapped[float | None] = mapped_column(Float, nullable=True)
    label_box: Mapped[list[float] | None] = mapped_column(ARRAY(Float), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=LABEL_PENDING)
    labeled_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    labeled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
