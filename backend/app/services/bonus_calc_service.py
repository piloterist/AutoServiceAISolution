"""Финансы -> Расчет бонусов: расчёт по закладкам, версии, утверждение.
Модель - models/bonus_calculation.py.

У каждой закладки свой алгоритм - функция из CALCULATORS: (db, year, month) -> CalcResult (бонусный
фонд, бонус, слепок исходных цифр, формулы с подстановкой). Алгоритмы закладок задаются продуктом
по очереди; пока для закладки не задан - расчёт создаёт версию с пометкой «алгоритм не задан»
(без цифр), чтобы весь сценарий (версии, «Показать расчет», «Утвердить») работал уже сейчас.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.bonus_calculation import BonusCalcSettings, BonusCalculation
from app.services import insurance_report_service, manager_bonus_service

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


class StaleSheetError(BonusCalcError):
    """Лист «Прибыльность» изменился между «Рассчитать» и «Сохранить»."""


@dataclass
class CalcResult:
    bonus_fund: Decimal | None
    bonus: Decimal | None
    snapshot: list[dict] = field(default_factory=list)
    formulas: list[dict] = field(default_factory=list)
    details: dict | None = None


def _not_defined(group_key: str) -> Callable[..., CalcResult]:
    def calculate(db: Session, year: int, month: int, options: dict | None = None) -> CalcResult:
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


# ---- Страховщик: прогрессивная шкала бонуса (слайд «Расчет ежемесячного дохода») ----------
# Бонус считается по прогрессивной шкале от суммы прибыли (базы бонуса) и складывается с
# фиксированной частью оклада. База - сумма «Бонусного фонда» листа «Прибыльность» отчёта
# «Страховые» за выбранные год и месяц. Источник: BONUS/Презентация (бонус по страховым).pptm.
# Значения по умолчанию; в Настройки -> Расчеты бонусов ступени и фиксированная часть меняются
# (таблица bonus_calc_settings). Ступень: «to» - верхняя граница (None - без границы), «rate» - %.
DEFAULT_CONFIGS: dict[str, dict] = {
    "insurance": {
        "salary": 120000,
        "tiers": [
            {"to": 1500000, "rate": 8.5},
            {"to": 2000000, "rate": 5},
            {"to": None, "rate": 2.5},
        ],
    },
    # Управляющий: оклад + rate% от базы (денежная прибыль + доначисленные оплаты прошлых
    # месяцев); late_coefs - % зачёта оплаты, пришедшей через 1, 2, 3, 4 месяца после закрытия ЗН.
    "manager": manager_bonus_service.default_config(),
}


def validate_config(group_key: str, config: dict) -> dict:
    """Проверенный и приведённый к числам конфиг закладки; BonusCalcError, если что-то не так."""
    if group_key not in GROUPS:
        raise BonusCalcError("Неизвестная закладка")
    if group_key not in DEFAULT_CONFIGS:
        raise BonusCalcError("У этой закладки пока нет настроек")
    try:
        salary = float(config.get("salary"))
    except (TypeError, ValueError) as exc:
        raise BonusCalcError("Фиксированная часть оклада: введите число") from exc
    if salary < 0:
        raise BonusCalcError("Фиксированная часть оклада не может быть отрицательной")
    if group_key == "manager":
        return _validate_manager_config(config, salary)
    tiers_raw = config.get("tiers")
    if not isinstance(tiers_raw, list) or not tiers_raw:
        raise BonusCalcError("Нужна хотя бы одна ступень")
    tiers = []
    previous = 0.0
    for index, tier in enumerate(tiers_raw):
        last = index == len(tiers_raw) - 1
        try:
            rate = float(tier.get("rate"))
        except (TypeError, ValueError) as exc:
            raise BonusCalcError(f"Ступень {index + 1}: введите процент") from exc
        if not 0 <= rate <= 100:
            raise BonusCalcError(f"Ступень {index + 1}: процент от 0 до 100")
        upper = tier.get("to")
        if last:
            upper = None  # последняя ступень - «свыше» предыдущей границы
        else:
            try:
                upper = float(upper)
            except (TypeError, ValueError) as exc:
                raise BonusCalcError(f"Ступень {index + 1}: введите верхнюю границу") from exc
            if upper <= previous:
                raise BonusCalcError(
                    f"Ступень {index + 1}: верхняя граница должна быть больше предыдущей"
                )
            previous = upper
        tiers.append({"to": upper, "rate": rate})
    return {"salary": salary, "tiers": tiers}


def _validate_manager_config(config: dict, salary: float) -> dict:
    try:
        rate = float(config.get("rate"))
    except (TypeError, ValueError) as exc:
        raise BonusCalcError("Процент от базы: введите число") from exc
    if not 0 <= rate <= 100:
        raise BonusCalcError("Процент от базы: от 0 до 100")
    coefs_raw = config.get("late_coefs")
    if not isinstance(coefs_raw, list):
        raise BonusCalcError("Коэффициенты доначисления: нужен список")
    coefs = []
    for index, value in enumerate(coefs_raw):
        try:
            coef = float(value)
        except (TypeError, ValueError) as exc:
            raise BonusCalcError(f"Коэффициент {index + 1}: введите число") from exc
        if not 0 <= coef <= 100:
            raise BonusCalcError(f"Коэффициент {index + 1}: от 0 до 100")
        coefs.append(coef)
    workshops = config.get("workshops")
    if workshops is not None and not isinstance(workshops, list):
        raise BonusCalcError("Цеха: нужен список")
    return {
        "salary": salary,
        "rate": rate,
        "late_coefs": coefs,
        "workshops": [str(w) for w in workshops] if workshops else None,
    }


def get_config(db: Session, group_key: str) -> dict | None:
    """Параметры закладки: сохранённые в настройках или по умолчанию; None - у закладки их нет."""
    if group_key not in DEFAULT_CONFIGS:
        return None
    row = db.get(BonusCalcSettings, group_key)
    if row is None:
        return DEFAULT_CONFIGS[group_key]
    try:
        return validate_config(group_key, row.config)
    except BonusCalcError:
        return DEFAULT_CONFIGS[group_key]


def save_config(db: Session, group_key: str, config: dict) -> dict:
    clean = validate_config(group_key, config)
    row = db.get(BonusCalcSettings, group_key)
    if row is None:
        db.add(BonusCalcSettings(group_key=group_key, config=clean))
    else:
        row.config = clean
    db.commit()
    return clean


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


def progressive_bonus(base: Decimal, config: dict | None = None) -> list[dict]:
    """Части базы по ступеням: [{from, to, rate, part, amount}]. База <= 0 - все части нули.
    rate - доля (0.085 = 8,5%)."""
    config = config or DEFAULT_CONFIGS["insurance"]
    result = []
    lower = Decimal("0")
    for tier in config["tiers"]:
        upper = Decimal(str(tier["to"])) if tier["to"] is not None else None
        rate = Decimal(str(tier["rate"])) / 100
        if base <= lower:
            part = Decimal("0")
        elif upper is None or base < upper:
            part = base - lower
        else:
            part = upper - lower
        result.append(
            {
                "from": float(lower),
                "to": float(upper) if upper is not None else None,
                "rate": float(rate),
                "part": float(_money(part)),
                "amount": float(_money(part * rate)),
            }
        )
        if upper is not None:
            lower = upper
    return result


def insurance_blocks(sheet: dict, year: int, month: int) -> tuple[list[int | None], list[dict]]:
    """Блоки листа «Прибыльность» за год и месяц. Блок - строки автомобиля за месяц; его цифры
    (прибыль, бонусный фонд) стоят в первой строке. Возвращает (номер блока периода для каждой
    строки листа или None, список блоков периода [{first, bonus}])."""
    headers = sheet["headers"]
    year_col = headers.index("Год")
    month_col = headers.index("Месяц")
    profit_col = headers.index("Прибыль/Убыток")
    bonus_col = headers.index("Бонусный фонд")
    month_name = MONTHS_RU[month - 1]
    block_ids: list[int | None] = []
    blocks: list[dict] = []
    current: int | None = None
    for index, row in enumerate(sheet["rows"]):
        if row[profit_col] is not None:  # первая строка блока
            current = None
            if row[year_col] == year and row[month_col] == month_name:
                current = len(blocks)
                value = row[bonus_col]
                blocks.append(
                    {
                        "first": index,
                        "bonus": Decimal(str(value)) if value is not None else Decimal("0"),
                    }
                )
        block_ids.append(current)
    return block_ids, blocks


def insurance_profit_base(
    sheet: dict, year: int, month: int, excluded: set[int] | frozenset[int] = frozenset()
) -> Decimal:
    """Сумма «Бонусного фонда» листа «Прибыльность» за год и месяц без исключённых блоков."""
    _, blocks = insurance_blocks(sheet, year, month)
    total = Decimal("0")
    for number, block in enumerate(blocks):
        if number not in excluded:
            total += block["bonus"]
    return _money(total)


def _sheet_signature(sheet: dict, block_ids: list[int | None]) -> str:
    period_rows = [
        row for row, number in zip(sheet["rows"], block_ids, strict=True) if number is not None
    ]
    return hashlib.sha1(
        json.dumps(period_rows, ensure_ascii=False, default=str).encode()
    ).hexdigest()[:16]


def _calculate_insurance(
    db: Session, year: int, month: int, options: dict | None = None, *, full_sheet: bool = True
) -> CalcResult:
    options = options or {}
    report = insurance_report_service.get_report(db, fresh=True)
    sheet = next(s for s in report["sheets"] if s["key"] == "profitability")
    block_ids, blocks = insurance_blocks(sheet, year, month)
    signature = _sheet_signature(sheet, block_ids)
    expected = options.get("signature")
    if expected and expected != signature:
        raise StaleSheetError(
            "Данные листа «Прибыльность» изменились, пока вы смотрели расчёт. "
            "Нажмите «Рассчитать» заново."
        )
    excluded = {int(n) for n in options.get("excluded") or [] if 0 <= int(n) < len(blocks)}
    config = get_config(db, "insurance") or DEFAULT_CONFIGS["insurance"]
    salary = _money(Decimal(str(config["salary"])))
    base = insurance_profit_base(sheet, year, month, excluded)
    tiers = progressive_bonus(base, config)
    bonus = _money(sum((Decimal(str(t["amount"])) for t in tiers), Decimal("0")))
    total = _money(salary + bonus)
    period = f"{MONTHS_RU[month - 1]} {year}"

    def rub(value: Decimal | float) -> str:
        return f"{Decimal(str(value)):,.2f}".replace(",", " ").replace(".", ",")

    formulas = [
        {
            "title": f"Бонус: часть базы {t['from']:,.0f} - {t['to']:,.0f}".replace(",", " ")
            if t["to"] is not None
            else f"Бонус: часть базы свыше {t['from']:,.0f}".replace(",", " "),
            "formula": f"часть базы x {t['rate'] * 100:g}%",
            "calc": f"{rub(t['part'])} x {t['rate'] * 100:g}%",
            "result": rub(t["amount"]),
        }
        for t in tiers
    ]
    formulas.append(
        {
            "title": "Бонус",
            "formula": "сумма по ступеням",
            "calc": " + ".join(rub(t["amount"]) for t in tiers),
            "result": rub(bonus),
        }
    )
    formulas.append(
        {
            "title": "Общий ежемесячный доход",
            "formula": "фиксированная часть оклада + бонус",
            "calc": f"{rub(salary)} + {rub(bonus)}",
            "result": rub(total),
        }
    )
    snapshot = [
        {"title": "Период", "value": period},
        {
            "title": "База бонуса (сумма прибыли)",
            "value": float(base),
            "note": "сумма поля «Бонусный фонд» листа «Прибыльность» (Страховые) за период"
            + (f", без исключённых блоков: {len(excluded)}" if excluded else ""),
        },
        {"title": "Фиксированная часть оклада", "value": float(salary)},
    ]
    details = {
        "kind": "progressive",
        "year": year,
        "month": month,
        "month_name": MONTHS_RU[month - 1],
        "base": float(base),
        "tiers": tiers,
        "bonus": float(bonus),
        "salary": float(salary),
        "total": float(total),
        "excluded": sorted(excluded),
        "blocks": len(blocks),
        "signature": signature,
        # лист «Прибыльность» на момент расчёта - в версии хранится и больше не меняется;
        # block_ids - номер блока периода у каждой строки (на нём стоит галка «Исключить»)
        "sheet": _sheet_out(sheet, block_ids, report["built_at"], full_sheet),
    }
    return CalcResult(
        bonus_fund=base, bonus=bonus, snapshot=snapshot, formulas=formulas, details=details
    )


def _sheet_out(sheet: dict, block_ids: list[int | None], built_at: str, full: bool) -> dict:
    colors = sheet.get("row_colors")
    keep = [i for i in range(len(sheet["rows"])) if full or block_ids[i] is not None]
    return {
        "title": sheet["title"],
        "headers": sheet["headers"],
        "formats": sheet["formats"],
        "rows": [sheet["rows"][i] for i in keep],
        "row_colors": [colors[i] for i in keep] if colors else None,
        "block_ids": [block_ids[i] for i in keep],
        "built_at": built_at,
    }


def _calculate_manager(
    db: Session, year: int, month: int, options: dict | None = None, *, full_sheet: bool = True
) -> CalcResult:
    config = get_config(db, "manager") or DEFAULT_CONFIGS["manager"]
    details = manager_bonus_service.calculate_month(db, year, month, config)
    period = f"{MONTHS_RU[month - 1]} {year}"

    def rub(value: float) -> str:
        return f"{Decimal(str(value)):,.2f}".replace(",", " ").replace(".", ",")

    snapshot = [
        {"title": "Период", "value": period},
        {"title": "Цеха", "value": ", ".join(details["workshop_labels"])},
        {"title": "Выручка общая", "value": details["revenue"]},
        {"title": "Расходы", "value": details["expenses"]},
        {"title": "Чистая прибыль", "value": details["profit"]},
        {"title": "Неоплаченная выручка на конец месяца", "value": details["unpaid"]},
        {"title": "Денежная прибыль", "value": details["cash_profit"]},
        {"title": "Доначислено оплат прошлых месяцев", "value": details["late_credited"]},
        {"title": "Фиксированная часть оклада", "value": details["salary"]},
    ]
    formulas = [
        {
            "title": "Денежная прибыль",
            "formula": "выручка - расходы - неоплаченная выручка",
            "calc": (
                f"{rub(details['revenue'])} - {rub(details['expenses'])} - {rub(details['unpaid'])}"
            ),
            "result": rub(details["cash_profit"]),
        },
        {
            "title": "База бонуса",
            "formula": "денежная прибыль + доначисленные оплаты прошлых месяцев",
            "calc": f"{rub(details['cash_profit'])} + {rub(details['late_credited'])}",
            "result": rub(details["base"]),
        },
        {
            "title": "Бонус",
            "formula": f"база x {details['rate']:g}% (минус - бонус 0)",
            "calc": f"{rub(max(details['base'], 0))} x {details['rate']:g}%",
            "result": rub(details["bonus"]),
        },
        {
            "title": "Общий доход",
            "formula": "фиксированная часть оклада + бонус",
            "calc": f"{rub(details['salary'])} + {rub(details['bonus'])}",
            "result": rub(details["total"]),
        },
    ]
    return CalcResult(
        bonus_fund=Decimal(str(details["base"])),
        bonus=Decimal(str(details["bonus"])),
        snapshot=snapshot,
        formulas=formulas,
        details=details,
    )


CALCULATORS: dict[str, Callable[..., CalcResult]] = {
    "manager": _calculate_manager,
    "insurance": _calculate_insurance,
    "receptionist": _not_defined("receptionist"),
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
        out["details"] = row.details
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


def calculate(
    db: Session,
    group_key: str,
    year: int,
    month: int,
    actor: str | None,
    options: dict | None = None,
) -> dict:
    """Новая версия расчёта за месяц: первая или следующая по номеру."""
    if group_key not in GROUPS:
        raise BonusCalcError("Неизвестная закладка")
    validate_period(year, month)
    result = CALCULATORS[group_key](db, year, month, options)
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
        details=result.details,
        calculated_by=actor,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _row_out(row, detail=True)


def preview(db: Session, group_key: str, year: int, month: int, excluded: list[int]) -> dict:
    """Расчёт без сохранения (форма «Рассчитать» до «Сохранить»): значения формы и строки листа
    «Прибыльность» за месяц с номерами блоков; excluded - исключённые блоки. Версия не создаётся."""
    if group_key not in ("insurance", "manager"):
        raise BonusCalcError("Для этой закладки расчёт ещё не задан")
    validate_period(year, month)
    if group_key == "manager":
        return _calculate_manager(db, year, month).details or {}
    result = _calculate_insurance(db, year, month, {"excluded": excluded}, full_sheet=False)
    return result.details or {}


def get_version(db: Session, row_id: uuid.UUID) -> dict | None:
    row = db.get(BonusCalculation, row_id)
    return _row_out(row, detail=True) if row is not None else None


def delete_version(db: Session, row_id: uuid.UUID) -> bool:
    """Удалить версию расчёта (в том числе утверждённую - решает вызывающий: только Админ, с
    подтверждением). False - версии нет."""
    row = db.get(BonusCalculation, row_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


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
