"""Рекомендации по автомобилю (1С: регистр сведений «РекомендацииПоАвтомобилю»).

Привязаны к автомобилю (VIN, как WorkOrder.car_key), а не к заказ-наряду: в карточке ЗН лампочка и
окно показывают рекомендации автомобиля этого ЗН. Грузятся только записи с 01.01.2025.
Статус (актуальна / выполнена / отклонена / устарела) не хранится, а считается при чтении по
дате актуальности, признаку «выполнена» и причине отказа (см. services/recommendation_service.py).
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Index, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CarRecommendation(Base):
    __tablename__ = "car_recommendations"
    __table_args__ = (Index("ix_car_recommendations_car_key_period", "car_key", "period"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    car_key: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    vehicle_description: Mapped[str | None] = mapped_column(String(500), nullable=True)

    item_name: Mapped[str | None] = mapped_column(String(500), nullable=True)  # Рекомендация
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    # «work» / «part» / None - вид номенклатуры (Работы / Детали в окне 1С), если 1С его отдал.
    item_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(14, 3), nullable=True)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)  # сумма справочно
    damage: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)  # ущерб
    criticality: Mapped[str | None] = mapped_column(String(100), nullable=True)

    period: Mapped[date] = mapped_column(Date, nullable=False)  # дата записи
    actual_until: Mapped[date | None] = mapped_column(Date, nullable=True)  # дата актуальности
    done: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    done_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refusal_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)

    author: Mapped[str | None] = mapped_column(String(255), nullable=True)
    executor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    work_order_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # «Идентификатор рекомендации» из 1С - если пуст, запись ключуется составом полей.
    source_key: Mapped[str | None] = mapped_column(String(128), nullable=True)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
