"""Финансы -> Расчет бонусов: расчёт по закладкам, версии, утверждение.
Модель - models/bonus_calculation.py.

У каждой закладки свой алгоритм - функция из CALCULATORS: (db, year, month) -> CalcResult (бонусный
фонд, бонус, слепок исходных цифр, формулы с подстановкой). Алгоритмы закладок задаются продуктом
по очереди; пока для закладки не задан - расчёт создаёт версию с пометкой «алгоритм не задан»
(без цифр), чтобы весь сценарий (версии, «Показать расчет», «Утвердить») работал уже сейчас.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.bonus_calculation import BonusCalculation

GROUPS: dict[str, str] = {
    "manager": "Управляющий",
    "insurance": "Страховщик",
    "receptionist": "Приемщики",
}

MONTHS_RU = [
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
]


class BonusCalcError(Exception):
    pass


@dataclass
class CalcResult:
    bonus_fund: Decimal | None
    bonus: Decimal | None
    snapshot: list[dict] = field(default_factory=list)
    formulas: list[dict] = field(default_factory=list)


def _not_defined(group_key: str) -> Callable[[Session, int, int], CalcResult]:
    def calculate(db: Session, year: int, month: int) -> CalcResult:
        return CalcResult(
            bonus_fund=None,
            bonus=None,
            snapshot=[
                {"title": "Закладка", "value": GROUPS[group_key]},
                {"title": "Период", "value": f"{MONTHS_RU[month - 1]} {year}"},
            ],
            formulas=[
                {
                    "title": "Алгоритм расчёта",
                    "formula": "Алгоритм расчёта для этой закладки ещё не задан",
                    "calc": "",
                    "result": "",
                }
            ],
        )

    return calculate


CALCULATORS: dict[str, Callable[[Session, int, int], CalcResult]] = {
    key: _not_defined(key) for key in GROUPS
}


def validate_period(year: int, month: int) -> None:
    if not 1 <= month <= 12:
        raise BonusCalcError("Месяц должен быть от 1 до 12")
    if not 2020 <= year <= 2100:
        raise BonusCalcError("Год указан неверно")


def _row_out(row: BonusCalculation, *, detail: bool = False) -> dict:
    out = {
        "id": str(row.id),
        "group_key": row.group_key,
        "year": row.year,
        "month": row.month,
        "month_name": MONTHS_RU[row.month - 1],
        "version": row.version,
        "bonus_fund": float(row.bonus_fund) if row.bonus_fund is not None else None,
        "bonus": float(row.bonus) if row.bonus is not None else None,
        "calculated_at": row.calculated_at.isoformat(),
        "calculated_by": row.calculated_by,
        "paid": row.paid,
        "paid_at": row.paid_at.isoformat() if row.paid_at else None,
        "paid_by": row.paid_by,
    }
    if detail:
        out["snapshot"] = row.snapshot
        out["formulas"] = row.formulas
    return out


def list_versions(db: Session, group_key: str) -> list[dict]:
    """Все версии закладки, свежие периоды первыми; внутри периода - старшая версия первой."""
    if group_key not in GROUPS:
        raise BonusCalcError("Неизвестная закладка")
    rows = db.scalars(
        select(BonusCalculation)
        .where(BonusCalculation.group_key == group_key)
        .order_by(
            BonusCalculation.year.desc(),
            BonusCalculation.month.desc(),
            BonusCalculation.version.desc(),
        )
    ).all()
    return [_row_out(row) for row in rows]


def calculate(db: Session, group_key: str, year: int, month: int, actor: str | None) -> dict:
    """Новая версия расчёта за месяц: первая или следующая по номеру."""
    if group_key not in GROUPS:
        raise BonusCalcError("Неизвестная закладка")
    validate_period(year, month)
    result = CALCULATORS[group_key](db, year, month)
    last = db.scalar(
        select(func.max(BonusCalculation.version)).where(
            BonusCalculation.group_key == group_key,
            BonusCalculation.year == year,
            BonusCalculation.month == month,
        )
    )
    row = BonusCalculation(
        group_key=group_key,
        year=year,
        month=month,
        version=(last or 0) + 1,
        bonus_fund=result.bonus_fund,
        bonus=result.bonus,
        snapshot=result.snapshot,
        formulas=result.formulas,
        calculated_by=actor,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _row_out(row)


def get_version(db: Session, row_id: uuid.UUID) -> dict | None:
    row = db.get(BonusCalculation, row_id)
    return _row_out(row, detail=True) if row is not None else None


def approve(db: Session, row_id: uuid.UUID, actor: str | None) -> dict | None:
    """Утвердить версию: ставит «Выплачено» (по этой версии оплата произведена)."""
    row = db.get(BonusCalculation, row_id)
    if row is None:
        return None
    if not row.paid:
        row.paid = True
        row.paid_at = datetime.datetime.now(datetime.UTC)
        row.paid_by = actor
        db.commit()
        db.refresh(row)
    return _row_out(row)
