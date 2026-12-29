"""Исполнители строк работ заказ-наряда (1С: табличная часть «Исполнители» документа ЗаказНаряд).

У строки работ может быть несколько исполнителей (каждый со своим цехом и процентом участия).
Связь со строкой - по `line_key` (1С: «Идентификатор строки работы»), он же лежит в
WorkOrderLaborLine.line_key. При каждом импорте ЗН список заменяется целиком (источник - 1С).
"""

import uuid
from decimal import Decimal

from sqlalchemy import ForeignKey, Numeric, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WorkOrderExecutor(Base):
    __tablename__ = "work_order_executors"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    work_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("work_orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # «Идентификатор строки работы» (строка-GUID из 1С) - к какой строке работ относится.
    line_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    employee_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    workshop_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    percent: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
