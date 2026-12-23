"""Бонусный фонд page (Финансы, product ask 2026-12-23): a full copy of the Бюджеты page - the same
per-workshop, per-month grid - with its OWN manually-entered plan (models/bonus_fund_entry.py).
The calculation is budget_service's; this module is where the page's own rules go when the two
start to differ (the first tweaks are expected to land here).
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.bonus_fund_entry import BonusFundEntry
from app.services import budget_service
from app.services.budget_service import BudgetWorkshopRow


def get_bonus_fund_year(
    db: Session, year: int, *, now: datetime | None = None
) -> list[BudgetWorkshopRow]:
    return budget_service.get_budget_year(db, year, now=now, entry_model=BonusFundEntry)


def set_bonus_fund_value(
    db: Session, *, workshop_id: uuid.UUID, year: int, month: int, field: str, value: Decimal
) -> BonusFundEntry:
    return budget_service.set_budget_value(
        db,
        workshop_id=workshop_id,
        year=year,
        month=month,
        field=field,
        value=value,
        entry_model=BonusFundEntry,
    )
