"""Финансы -> Расчет бонусов: версии расчёта бонуса за месяц (product ask, 2026-12-25).

Три закладки (группы): «Управляющий», «Страховщик», «Приемщики». Каждый запуск «Рассчитать бонус» за
месяц создаёт НОВУЮ версию строки (year, month, group): первую или следующую по номеру.
В каждой версии хранится слепок исходных цифр (snapshot) и формулы с расчётом (formulas) - по ним
форма «Показать расчет» объясняет результат. «Утвердить» ставит признак «Выплачено»: по этой
версии оплата произведена.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    DateTime,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class BonusCalculation(Base):
    __tablename__ = "bonus_calculations"
    __table_args__ = (
        UniqueConstraint("group_key", "year", "month", "version", name="uq_bonus_calc_version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    group_key: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-12
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    bonus_fund: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    bonus: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    # Слепок исходных цифр на момент расчёта: [{"title": ..., "value": ..., "note": ...}].
    snapshot: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # Формулы с подстановкой: [{"title": ..., "formula": ..., "calc": ..., "result": ...}].
    formulas: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)

    # Данные версии для формы «Показать расчет»: значения формы расчёта и замороженный на момент
    # расчёта лист («Прибыльность» у закладки «Страховщик»). None - у закладок без формы.
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    calculated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)

    paid: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<BonusCalculation {self.group_key} {self.year}-{self.month:02d} v{self.version}>"


class BonusCalcSettings(Base):
    """Параметры расчёта по закладке (Настройки -> Расчеты бонусов): для «Страховщика» - ступени
    шкалы (до какой суммы, какой процент) и фиксированная часть оклада. Нет строки - значения
    по умолчанию из services/bonus_calc_service.py."""

    __tablename__ = "bonus_calc_settings"

    group_key: Mapped[str] = mapped_column(String(20), primary_key=True)
    config: Mapped[dict] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
