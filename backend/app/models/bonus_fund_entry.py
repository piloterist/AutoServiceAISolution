"""Бонусный фонд page's own manually-entered numbers - the same shape as
models/budget_entry.py (a copy of the Бюджеты page, product ask 2026-12-23), but its own table,
so the plan typed on one page never touches the other: "Выручка план" per workshop/year/month.
Everything else on the page (факт, оплаты, прибыль, деньги) is computed on the fly, exactly as
for the Бюджеты page (see services/bonus_fund_service.py -> budget_service).

One row per (workshop, year, month) that actually has a manually-entered value.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Integer, Numeric, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class BonusFundEntry(Base):
    __tablename__ = "bonus_fund_entries"
    __table_args__ = (
        UniqueConstraint("workshop_id", "year", "month", name="uq_bonus_fund_entry_period"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workshop_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workshops.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-12

    plan_revenue: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    expenses: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<BonusFundEntry {self.workshop_id} {self.year}-{self.month:02d}>"
