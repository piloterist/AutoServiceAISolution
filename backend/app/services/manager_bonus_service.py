"""Расчёт бонуса управляющего (Финансы -> Расчет бонусов -> Управляющий, product ask 2026-12-26).

Источник - закладка «Бонусный фонд» (те же выручка, расходы и привязка внутренних ЗН к внешним
страховым). Оклад - фиксированная часть (120 000), плюс `rate`% (10) от базы.

База месяца = денежная прибыль месяца + доначисленные оплаты прошлых месяцев:
  * денежная прибыль = выручка - расходы - НЕОПЛАЧЕННАЯ выручка месяца (ЗН, закрытые в месяце, на
    конец расчётного месяца: результат не зависит от того, когда нажали «Рассчитать»);
  * доначисление: оплата, пришедшая в месяц расчёта по ЗН, закрытым в прошлых месяцах (уже вычтенным
    из их денежной прибыли), прибавляется с коэффициентом по давности: в следующем месяце 100%,
    через один - 75%, через два - 50%, через три - 25%, дальше - 0 (настраивается, `late_coefs`);
  * база < 0 - бонус 0, минус дальше не переносится.

Оплата ЗН: основной ЗН - его платежи (work_order_payment_events по дате проводки; нет платежей -
поле «оплачено» из 1С); внутренний страховой ЗН - по группе, как в Бонусном фонде: деньги, что
пришли на связанные внешние ЗН, покрывают сумму группы внутренних ЗН (см. bonus_fund_service), с
датами платежей внешних ЗН. Платёж, не попавший в выручку цеха, не считается.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.cost_expense import CostExpense
from app.models.cost_item import CostItem
from app.models.department import Department
from app.models.work_order import WorkOrder
from app.models.work_order_payment_event import WorkOrderPaymentEvent
from app.models.workshop import Workshop
from app.services import bonus_fund_service as fund
from app.services import finance_service
from app.services.cockpit_service import MSK, _mapped_source_departments, period_bounds
from app.services.order_exclusion import order_exclusion
from app.services.settings_service import get_app_settings, revenue_excluded_repair_types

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

DEFAULT_WORKSHOPS = (("Каховка", "Кузовной"), ("Каховка", "Слесарный"))
DEFAULT_LATE_COEFS = [100, 75, 50, 25]
ZERO = Decimal(0)


def default_config() -> dict:
    return {"salary": 120000, "rate": 10, "late_coefs": list(DEFAULT_LATE_COEFS), "workshops": None}


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


def scope_workshops(db: Session, config: dict) -> list[Workshop]:
    """Цеха расчёта: из настроек (список id) или по умолчанию Каховка - кузов и слесарка."""
    ids = config.get("workshops")
    rows = db.execute(
        select(Workshop, Department.name).join(Department, Department.id == Workshop.department_id)
    ).all()
    if ids:
        wanted = {str(i) for i in ids}
        return [w for w, _ in rows if str(w.id) in wanted]
    return [w for w, dept in rows if (dept, w.workshop_type) in DEFAULT_WORKSHOPS]


def workshop_options(db: Session) -> list[dict]:
    rows = db.execute(
        select(Workshop, Department.name)
        .join(Department, Department.id == Workshop.department_id)
        .order_by(Department.name, Workshop.workshop_type)
    ).all()
    return [{"id": str(w.id), "label": f"{dept} — {w.workshop_type}"} for w, dept in rows]


def _month_start(year: int, month: int) -> datetime:
    return datetime(year, month, 1, tzinfo=MSK).astimezone(UTC)


def _shift(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def _month_key(moment: datetime) -> tuple[int, int]:
    local = moment.astimezone(MSK)
    return local.year, local.month


def _lag_coef(lag: int, coefs: list[float]) -> Decimal:
    if 1 <= lag <= len(coefs):
        return Decimal(str(coefs[lag - 1])) / 100
    return ZERO


def _events(
    db: Session, order_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[datetime, Decimal]]]:
    """Платежи ЗН по датам (строки «Истории оплат»). Оплата по полю 1С не берётся: 1С считает
    оплаченным и ЗН, закрытый зачётом аванса, деньги которого уже учтены в других ЗН."""
    result: dict[uuid.UUID, list[tuple[datetime, Decimal]]] = {}
    if not order_ids:
        return result
    for order_id, paid_at, amount in db.execute(
        select(
            WorkOrderPaymentEvent.work_order_id,
            WorkOrderPaymentEvent.paid_at,
            WorkOrderPaymentEvent.amount,
        ).where(
            WorkOrderPaymentEvent.work_order_id.in_(order_ids),
            WorkOrderPaymentEvent.is_fictitious.is_(False),
        )
    ):
        result.setdefault(order_id, []).append((paid_at, Decimal(amount)))
    return result


def _sum_until(events: list[tuple[datetime, Decimal]], moment: datetime) -> Decimal:
    return sum((a for t, a in events if t < moment), ZERO)


def _sum_between(events: list[tuple[datetime, Decimal]], start: datetime, end: datetime) -> Decimal:
    return sum((a for t, a in events if start <= t < end), ZERO)


def _count_between(events: list[tuple[datetime, Decimal]], start: datetime, end: datetime) -> int:
    return sum(1 for t, _ in events if start <= t < end)


def calculate_month(
    db: Session,
    year: int,
    month: int,
    config: dict,
    *,
    now: datetime | None = None,
    as_of: datetime | None = None,
) -> dict:
    now = now or datetime.now(UTC)
    workshops = scope_workshops(db, config)
    coefs = [float(c) for c in config.get("late_coefs") or []]
    max_lag = len(coefs)
    rate = Decimal(str(config.get("rate", 10)))
    salary = Decimal(str(config.get("salary", 120000)))

    settings = get_settings()
    app_settings = get_app_settings(db)
    revenue_statuses = settings.revenue_statuses_list
    exclusion = order_exclusion(app_settings)
    excluded_types = revenue_excluded_repair_types(app_settings)
    insurance_type = app_settings.insurance_repair_type
    source_departments = sorted(
        {d for w in workshops for d in _mapped_source_departments(db, workshop_id=w.id)}
    )

    month_start, month_end = period_bounds(now, year=year, month=month)
    # на какую дату считаем оплату ЗН месяца: по умолчанию конец месяца (as_of - сверка с «сегодня»)
    asof = as_of or month_end
    lookback_year, lookback_month = _shift(year, month, -max_lag)
    lookback_start = _month_start(lookback_year, lookback_month)

    common = dict(
        source_departments=source_departments,
        revenue_statuses=revenue_statuses,
        exclusion=exclusion,
        excluded_repair_types=excluded_types,
    )

    def main_rows(start: datetime, end: datetime):
        return db.execute(
            select(
                WorkOrder.id,
                WorkOrder.external_number,
                WorkOrder.customer_name,
                WorkOrder.amount,
                WorkOrder.closed_date,
            ).where(*fund._main_filters(period_start=start, period_end=end, **common))
        ).all()

    def internal_rows(start: datetime, end: datetime):
        return fund._internal_revenue_orders(
            db,
            source_departments=source_departments,
            period_start=start,
            period_end=end,
            revenue_statuses=revenue_statuses,
            excluded_repair_types=excluded_types,
            insurance_type=insurance_type,
        )

    # ---- заказ-наряды выручки месяца -----------------------------------------------------
    main_month = main_rows(month_start, month_end)
    internal_month = internal_rows(month_start, month_end)
    # прошлые месяцы окна давности (для доначисления)
    main_prior = main_rows(lookback_start, month_start) if max_lag else []
    internal_prior = internal_rows(lookback_start, month_start) if max_lag else []

    main_events = _events(db, [r[0] for r in main_month] + [r[0] for r in main_prior])

    # Группы внутренних ЗН и деньги на их внешних ЗН (по датам платежей).
    internals_all = internal_month + internal_prior
    car_keys = (
        {
            key
            for (key,) in db.execute(
                select(WorkOrder.car_key).where(WorkOrder.id.in_([o.id for o in internals_all]))
            )
            if key
        }
        if internals_all
        else set()
    )
    _links, _unpaid_now, groups = fund._load_links(db, car_keys, insurance_type, excluded_types)
    ext_ids = [e.id for _, exts in groups for e in exts]
    ext_events = _events(db, ext_ids)
    group_of: dict[uuid.UUID, int] = {}
    for index, (members, _) in enumerate(groups):
        for member in members:
            group_of[member.id] = index

    def ext_paid_until(ext: fund.LinkRow, moment: datetime) -> Decimal:
        if ext.refused:
            return ZERO
        return _sum_until(ext_events.get(ext.id, []), moment)

    def group_money_until(index: int, moment: datetime) -> Decimal:
        total = sum((ext_paid_until(e, moment) for e in groups[index][1]), ZERO)
        return min(total, sum((m.amount for m in groups[index][0]), ZERO))

    def group_events(index: int) -> list[tuple[datetime, Decimal]]:
        out: list[tuple[datetime, Decimal]] = []
        for ext in groups[index][1]:
            out.extend(ext_events.get(ext.id, []))
        return out

    # ---- выручка месяца: список ЗН, оплаты на конец месяца, неоплаченная часть -----------
    revenue_rows: list[dict] = []
    revenue = unpaid_total = ZERO
    for order_id, number, customer, amount, _closed in main_month:
        amount = Decimal(amount)
        events = main_events.get(order_id)
        paid = _sum_until(events or [], asof)
        paid = min(max(paid, ZERO), amount) if amount > 0 else paid
        unpaid = amount - paid
        count = len([1 for t, _ in (events or []) if t < asof])
        revenue += amount
        unpaid_total += unpaid
        revenue_rows.append(
            {
                "id": str(order_id),
                "number": number,
                "kind": "main",
                "payer": customer,
                "amount": float(amount),
                "payments": count,
                "paid": float(paid),
                "unpaid": float(unpaid),
            }
        )
    for order in internal_month:
        index = group_of.get(order.id)
        if index is None:
            unpaid = order.amount
            count = 0
        else:
            members, _ = groups[index]
            total = sum((m.amount for m in members), ZERO)
            share = fund.group_shortfall(total, group_money_until(index, asof))
            unpaid = order.amount * share
            count = len([1 for t, _ in group_events(index) if t < asof])
        revenue += order.amount
        unpaid_total += unpaid
        revenue_rows.append(
            {
                "id": str(order.id),
                "number": order.number,
                "kind": "internal",
                "payer": order.customer,
                "amount": float(order.amount),
                "payments": count,
                "paid": float(order.amount - unpaid),
                "unpaid": float(unpaid),
            }
        )
    revenue_rows.sort(key=lambda r: (r["kind"], r["number"]))

    # ---- расходы месяца (по закладке «Бонусный фонд»: без статей «только для бюджета») ----
    expense_totals = finance_service.monthly_expense_totals(db, year, exclude_budget_only=True)
    expenses = sum((expense_totals.get((w.id, month), ZERO) for w in workshops), ZERO)

    labels = {
        w.id: f"{dept} — {w.workshop_type}"
        for w, dept in db.execute(
            select(Workshop, Department.name).join(
                Department, Department.id == Workshop.department_id
            )
        ).all()
    }
    profit = revenue - expenses
    cash_profit = profit - unpaid_total

    # ---- доначисление: оплаты месяца по ЗН прошлых месяцев --------------------------------
    late_rows: list[dict] = []
    for order_id, number, customer, amount, closed in main_prior:
        events = main_events.get(order_id) or []
        received = _sum_between(events, month_start, month_end)
        if received == 0:
            continue
        closed_year, closed_month = _month_key(closed)
        lag = (year * 12 + month) - (closed_year * 12 + closed_month)
        coef = _lag_coef(lag, coefs)
        late_rows.append(
            {
                "id": str(order_id),
                "number": number,
                "kind": "main",
                "payer": customer,
                "closed_month": f"{MONTHS_RU[closed_month - 1]} {closed_year}",
                "lag": lag,
                "coef": float(coef),
                "amount": float(Decimal(amount)),
                "payments": _count_between(events, month_start, month_end),
                "received": float(received),
                "credited": float(_money(received * coef)),
            }
        )
    for order in internal_prior:
        index = group_of.get(order.id)
        if index is None:
            continue
        members, _ = groups[index]
        total = sum((m.amount for m in members), ZERO)
        if total <= 0:
            continue
        delta = group_money_until(index, month_end) - group_money_until(index, month_start)
        received = delta * order.amount / total
        if received <= 0:
            continue
        closed_year, closed_month = _month_key(order.closed)
        lag = (year * 12 + month) - (closed_year * 12 + closed_month)
        coef = _lag_coef(lag, coefs)
        late_rows.append(
            {
                "id": str(order.id),
                "number": order.number,
                "kind": "internal",
                "payer": order.customer,
                "closed_month": f"{MONTHS_RU[closed_month - 1]} {closed_year}",
                "lag": lag,
                "coef": float(coef),
                "amount": float(order.amount),
                "payments": _count_between(group_events(index), month_start, month_end),
                "received": float(_money(received)),
                "credited": float(_money(received * coef)),
            }
        )
    late_rows.sort(key=lambda r: (r["lag"], r["number"]))
    late_received = sum((Decimal(str(r["received"])) for r in late_rows), ZERO)
    late_credited = sum((Decimal(str(r["credited"])) for r in late_rows), ZERO)

    by_lag: list[dict] = []
    for lag in range(1, max_lag + 1):
        ly, lm = _shift(year, month, -lag)
        part = [r for r in late_rows if r["lag"] == lag]
        by_lag.append(
            {
                "lag": lag,
                "month_name": f"{MONTHS_RU[lm - 1]} {ly}",
                "coef": float(_lag_coef(lag, coefs)),
                "received": float(sum((Decimal(str(r["received"])) for r in part), ZERO)),
                "credited": float(sum((Decimal(str(r["credited"])) for r in part), ZERO)),
            }
        )

    base = cash_profit + late_credited
    bonus = _money(max(base, ZERO) * rate / 100)
    total = _money(salary + bonus)
    return {
        "kind": "manager",
        "year": year,
        "month": month,
        "month_name": MONTHS_RU[month - 1],
        "workshops": [str(w.id) for w in workshops],
        "workshop_labels": [labels[w.id] for w in workshops],
        "as_of": asof.isoformat(),
        "revenue": float(_money(revenue)),
        "expenses": float(_money(expenses)),
        "profit": float(_money(profit)),
        "paid": float(_money(revenue - unpaid_total)),
        "unpaid": float(_money(unpaid_total)),
        "cash_profit": float(_money(cash_profit)),
        "late_received": float(_money(late_received)),
        "late_credited": float(_money(late_credited)),
        "late_by_lag": by_lag,
        "base": float(_money(base)),
        "rate": float(rate),
        "bonus": float(bonus),
        "salary": float(_money(salary)),
        "total": float(total),
        "late_coefs": coefs,
        "orders": revenue_rows,
        "late_orders": late_rows,
    }


# Статьи расходов, которые растут вместе с выручкой (в «Калькуляторе» меняются пропорционально
# выручке); остальные расходы цеха постоянные.
VARIABLE_COST_ITEMS = frozenset(
    {
        "Себестоимость",
        "Налоги",
        "Зарплата основных сотрудников",
        "Премия сотрудникам",
        "Комиссия поставщику (нал)",
        "Рекламация",
        "Подрядные работы",
        "Расходные материалы для сервиса",
        "Расходные материалы (колористика)",
        "Откат",
        "Мойка машин",
        "Расходы на услуги банков",
    }
)

CALCULATOR_FIRST_YEAR = 2026
CALCULATOR_FIRST_MONTH = (CALCULATOR_FIRST_YEAR, 1)


def _variable_expenses(db: Session, months: list[tuple[int, int]]) -> dict[uuid.UUID, Decimal]:
    """Сумма «растущих» статей расходов по цехам за месяцы периода (без статей «только для бюджета»,
    как в «Бонусном фонде»)."""
    totals: dict[uuid.UUID, Decimal] = {}
    for year in sorted({y for y, _ in months}):
        rows = db.execute(
            select(CostExpense.workshop_id, CostExpense.month, func.sum(CostExpense.amount))
            .join(CostItem, CostItem.id == CostExpense.cost_item_id)
            .where(
                CostExpense.year == year,
                CostExpense.budget_only.is_(False),
                CostItem.name.in_(VARIABLE_COST_ITEMS),
            )
            .group_by(CostExpense.workshop_id, CostExpense.month)
        ).all()
        for workshop_id, month, amount in rows:
            if (year, month) in months:
                totals[workshop_id] = totals.get(workshop_id, ZERO) + Decimal(amount)
    return totals


def calculator_defaults(db: Session, config: dict, *, now: datetime | None = None) -> dict:
    """Значения по умолчанию для «Калькулятора» бонуса управляющего (форма моделирования).

    По каждому цеху расчёта из «Бонусного фонда»: средняя месячная выручка и средние расходы за
    период с 01.01.2026 по последний целый месяц включительно; процент дебиторки - доля
    неоплаченной выручки (по состоянию на сегодня) к выручке за тот же период без последнего
    месяца (за свежий месяц оплаты ещё не пришли). Оклад и процент - из настроек расчёта."""
    now = (now or datetime.now(UTC)).astimezone(MSK)
    last_year, last_month = _shift(now.year, now.month, -1)  # последний целый месяц
    debt_year, debt_month = _shift(last_year, last_month, -1)  # окно процента дебиторки
    months = [
        (year, month)
        for year in range(CALCULATOR_FIRST_YEAR, last_year + 1)
        for month in range(1, 13)
        if (year, month) <= (last_year, last_month)
    ]
    by_workshop: dict[uuid.UUID, dict] = {}
    for year in sorted({y for y, _ in months}):
        for row in fund.get_bonus_fund_year(db, year, now=now):
            entry = by_workshop.setdefault(
                row.workshop_id,
                {
                    "label": row.workshop_label,
                    "revenue": ZERO,
                    "expenses": ZERO,
                    "debt_revenue": ZERO,
                    "unpaid": ZERO,
                    "count": 0,
                },
            )
            for item in row.months:
                if (year, item.month) not in months:
                    continue
                entry["revenue"] += item.fact_revenue
                entry["expenses"] += item.expenses
                entry["count"] += 1
                if (year, item.month) <= (debt_year, debt_month):
                    entry["debt_revenue"] += item.fact_revenue
                    entry["unpaid"] += item.revenue_unpaid
    variable_by_workshop = _variable_expenses(db, months)
    shops = []
    for workshop in scope_workshops(db, config):
        entry = by_workshop.get(workshop.id)
        if entry is None or entry["count"] == 0:
            continue
        count = Decimal(entry["count"])
        debt_percent = (
            entry["unpaid"] / entry["debt_revenue"] * 100 if entry["debt_revenue"] > 0 else ZERO
        )
        variable = min(variable_by_workshop.get(workshop.id, ZERO), entry["expenses"])
        shops.append(
            {
                "workshop_id": str(workshop.id),
                "label": entry["label"],
                "revenue": float(_money(entry["revenue"] / count)),
                "expenses": float(_money(entry["expenses"] / count)),
                # расходы при другой выручке: постоянные + переменные x (выручка / средняя выручка)
                "variable_expenses": float(_money(variable / count)),
                "fixed_expenses": float(_money((entry["expenses"] - variable) / count)),
                "debt_percent": float(debt_percent.quantize(Decimal("0.01"))),
            }
        )
    return {
        "salary": float(config.get("salary", 120000)),
        "rate": float(config.get("rate", 10)),
        "period_from": f"{MONTHS_RU[CALCULATOR_FIRST_MONTH[1] - 1]} {CALCULATOR_FIRST_YEAR}",
        "period_to": f"{MONTHS_RU[last_month - 1]} {last_year}",
        "months": len(months),
        "debt_period_to": f"{MONTHS_RU[debt_month - 1]} {debt_year}",
        "workshops": shops,
    }
