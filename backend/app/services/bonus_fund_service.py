"""Бонусный фонд page (Финансы, product ask 2026-12-23): the Бюджеты grid with its OWN plan
(models/bonus_fund_entry.py) and a different idea of the insurance revenue.

What differs from budget_service (product ask, 2026-12-23):
  * "Выручка факт страховые" are the INTERNAL work orders closed in the period (is_internal),
    not the external insurance ones. External (insurance) orders are not counted anywhere: not in
    revenue, not in payments, not in debts.
  * An internal order has no payments of its own, so its payment is taken from the external
    orders it is linked to (below). The internal orders sharing external orders form a group;
    when the money paid on the group's external orders reaches the group's internal total, all
    of them are paid (Оплачено) - e.g. internal 150k, external 200k paid 180k: paid in full;
    otherwise only the shortfall (spread by sums) goes to «Без оплат» (product ask, 2026-12-26;
    before that a not fully paid external order made the WHOLE internal order unpaid).
    "Оплаты" of a month are the paid parts of the internal orders by the month of their closing.
  * "Выручка основные" are as in Бюджеты (non-internal orders of the main repair type).

Linking internal -> external orders (VIN = WorkOrder.car_key; dates are creation dates):
  1. a CLOSED external order takes the internal orders created no later than its closing - every
     internal order goes to the earliest closed external order that closed after it was created;
  2. internal orders left (created after the last closed external order, or there are no closed
     ones) are paired in order of creation with the OPEN external orders (not closed yet), one to
     one; extra internal orders go to the last open external order;
  3. open external orders left without a pair are linked to the LAST of those internal orders
     (the internal order is paid only when every external order linked to it is paid);
  4. when no external order was created or closed after an internal order (nothing open, every
     closed one closed before it was created), it is linked to the LAST external order there was.
A REFUSED external order (status «Отказ») is linked only when the car has no other external
order: the internal order stays in the revenue and is never paid (it waits for a refused order).
Warranty/virtual repair types are not revenue at all (same rule as in Бюджеты), so such an
internal order is neither counted nor waited for.
An internal order with no external order at all (UNLINKED_AS_UNPAID) stays in the revenue and
goes to «Без оплат».
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.bonus_fund_entry import BonusFundEntry
from app.models.department import Department
from app.models.work_order import WorkOrder
from app.models.work_order_line import WorkOrderLaborLine, WorkOrderPartLine
from app.models.work_order_payment_event import WorkOrderPaymentEvent
from app.models.workshop import Workshop
from app.services import budget_service, finance_service
from app.services.budget_service import (
    MAIN_REPAIR_TYPE,
    OVERDUE_DAYS_INDIVIDUAL,
    OVERDUE_DAYS_LEGAL,
    BudgetMonth,
    BudgetWorkshopRow,
    classify_unpaid_orders,
)
from app.services.cockpit_service import (
    MSK,
    _closed_revenue_filters,
    _mapped_source_departments,
    period_bounds,
)
from app.services.internal_order_rules import is_physical_person
from app.services.order_exclusion import order_exclusion
from app.services.order_payments import effective_paid
from app.services.settings_service import get_app_settings, revenue_excluded_repair_types

# An internal order that has no external order to be linked to counts in the revenue and in
# «Без оплат» (product decision pending, 2026-12-23: the list of such orders was shown to the
# owner) - flip to False to leave such orders out of the figures instead.
UNLINKED_AS_UNPAID = True

# An external (or internal) order refused by the client carries no weight.
REFUSED_STATUS = "Отказ"

PAID_TOLERANCE = Decimal("0.5")


@dataclass(frozen=True)
class LinkRow:
    """One order for the linking: the creation moment, the closing (None - still open)."""

    id: uuid.UUID
    number: str
    created: datetime
    closed: datetime | None
    amount: Decimal = Decimal(0)
    paid: Decimal = Decimal(0)
    refused: bool = False

    @property
    def is_paid(self) -> bool:
        # a refused order (its sum is 0) is never "paid in full": nobody will pay it
        return not self.refused and self.paid >= self.amount - PAID_TOLERANCE


def link_internal_orders(
    internals: list[LinkRow], externals: list[LinkRow]
) -> dict[uuid.UUID, list[LinkRow]]:
    """internal order id -> the external orders it depends on (see the module docstring).
    An internal order with no external order maps to an empty list. All orders belong to ONE car."""
    ordered_internals = sorted(internals, key=lambda i: (i.created, i.number))
    # refused external orders are only a last resort: used when the car has no other ones
    pool = [e for e in externals if not e.refused] or list(externals)
    ordered_externals = sorted(pool, key=lambda e: (e.created, e.number))
    closed = sorted(
        (e for e in ordered_externals if e.closed is not None),
        key=lambda e: (e.closed, e.number),
    )
    opened = [e for e in ordered_externals if e.closed is None]

    result: dict[uuid.UUID, list[LinkRow]] = {i.id: [] for i in ordered_internals}
    rest: list[LinkRow] = []
    for internal in ordered_internals:
        target = next((e for e in closed if e.closed >= internal.created), None)
        if target is not None:
            result[internal.id].append(target)
        else:
            rest.append(internal)
    if not opened:
        if closed:
            for (
                internal
            ) in rest:  # nothing later than these internal orders: the last one there was
                result[internal.id].append(closed[-1])
        return result
    for index, internal in enumerate(rest):
        result[internal.id].append(opened[min(index, len(opened) - 1)])
    if rest and len(opened) > len(rest):
        result[rest[-1].id].extend(opened[len(rest) :])
    return result


def internal_paid(links: list[LinkRow]) -> bool | None:
    """True/False - paid or not by the linked external orders; None - nothing to link to."""
    if not links:
        return None
    return all(link.is_paid for link in links)


@dataclass
class InternalOrder:
    id: uuid.UUID
    number: str
    customer: str | None
    department: str | None
    closed: datetime
    amount: Decimal
    # The part of `amount` still waiting for money (see unpaid_by_internal_order); 0 - paid.
    unpaid: Decimal

    @property
    def paid(self) -> bool:
        return self.unpaid <= 0

    @property
    def paid_amount(self) -> Decimal:
        return self.amount - self.unpaid


def internal_groups(
    internals: list[LinkRow], links: dict[uuid.UUID, list[LinkRow]]
) -> list[tuple[list[LinkRow], list[LinkRow]]]:
    """Groups of the internal orders that share external orders (directly or through a chain):
    [(internal orders, external orders)]. Internal orders with no external order are not in."""
    by_id = {i.id: i for i in internals}
    parent: dict[uuid.UUID, uuid.UUID] = {}

    def find(x: uuid.UUID) -> uuid.UUID:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for internal_id, externals in links.items():
        for external in externals:
            parent[find(internal_id)] = find(external.id)
    members: dict[uuid.UUID, list[LinkRow]] = {}
    exts: dict[uuid.UUID, dict[uuid.UUID, LinkRow]] = {}
    for internal_id, externals in links.items():
        if not externals or internal_id not in by_id:
            continue
        root = find(internal_id)
        members.setdefault(root, []).append(by_id[internal_id])
        bucket = exts.setdefault(root, {})
        for external in externals:
            bucket[external.id] = external
    return [(members[root], list(exts[root].values())) for root in members]


def group_shortfall(total: Decimal, money: Decimal) -> Decimal:
    """The share (0..1) of the group's internal orders still unpaid when `money` is paid on its
    external orders against the internal total `total`."""
    shortfall = total - money
    if shortfall <= PAID_TOLERANCE or total <= 0:
        return Decimal(0)
    return min(shortfall / total, Decimal(1))


def unpaid_by_internal_order(
    internals: list[LinkRow], links: dict[uuid.UUID, list[LinkRow]]
) -> dict[uuid.UUID, Decimal]:
    """internal order id -> the part of its sum that is still unpaid (product ask, 2026-12-26).

    The internal orders that share external orders form one group (internal_groups); the money
    paid on the group's external orders covers the group's internal orders: when it reaches
    their total, they are all paid, otherwise the shortfall is spread over them in proportion to
    their sums. An internal order with no external order is unpaid in full; a refused external
    order has no money (its `paid` is 0)."""
    result: dict[uuid.UUID, Decimal] = {i.id: i.amount for i in internals if not links.get(i.id)}
    for members, externals in internal_groups(internals, links):
        total = sum((m.amount for m in members), Decimal(0))
        money = sum(
            (Decimal(0) if e.refused else max(e.paid, Decimal(0)) for e in externals), Decimal(0)
        )
        share = group_shortfall(total, money)
        for member in members:
            result[member.id] = member.amount * share
    return result


def _load_links(
    db: Session,
    car_keys: set[str],
    insurance_type: str | None,
    excluded_repair_types: list[str] | None = None,
) -> tuple[dict, dict[uuid.UUID, Decimal], list]:
    """(internal order id -> linked external orders, internal order id -> its unpaid part,
    the groups of internal orders sharing external ones), for the cars given."""
    if not car_keys or not insurance_type:
        return {}, {}, []
    paid = func.coalesce(effective_paid(), 0)
    created = func.coalesce(WorkOrder.created_date, WorkOrder.document_date)
    columns = (
        WorkOrder.id,
        WorkOrder.external_number,
        created,
        WorkOrder.closed_date,
        WorkOrder.amount,
        paid,
        WorkOrder.car_key,
        func.coalesce(WorkOrder.status, "") == REFUSED_STATUS,
    )
    not_refused = or_(WorkOrder.status.is_(None), WorkOrder.status != REFUSED_STATUS)
    internal_filters = [
        WorkOrder.car_key.in_(car_keys),
        WorkOrder.is_internal.is_(True),
        not_refused,
    ]
    if excluded_repair_types:
        # Гарантийные/виртуальные внутренние ЗН не оплачивают никогда (чистый расход): в выручку
        # не входят и в группу оплаты внешними ЗН не попадают (product ask, 2026-12-26).
        internal_filters.append(
            or_(
                WorkOrder.repair_type.is_(None),
                WorkOrder.repair_type.not_in(excluded_repair_types),
            )
        )
    by_car_internal: dict[str, list[LinkRow]] = {}
    by_car_external: dict[str, list[LinkRow]] = {}
    for row in db.execute(select(*columns).where(*internal_filters)):
        by_car_internal.setdefault(row[6], []).append(LinkRow(*row[:6]))  # refused: never selected
    for row in db.execute(
        select(*columns).where(
            WorkOrder.car_key.in_(car_keys),
            WorkOrder.is_internal.is_(False),
            WorkOrder.repair_type == insurance_type,
        )
    ):
        by_car_external.setdefault(row[6], []).append(LinkRow(*row[:6], refused=row[7]))
    links: dict[uuid.UUID, list[LinkRow]] = {}
    unpaid: dict[uuid.UUID, Decimal] = {}
    groups: list = []
    for car in car_keys:
        car_links = link_internal_orders(by_car_internal.get(car, []), by_car_external.get(car, []))
        links.update(car_links)
        unpaid.update(unpaid_by_internal_order(by_car_internal.get(car, []), car_links))
        groups.extend(internal_groups(by_car_internal.get(car, []), car_links))
    return links, unpaid, groups


def _internal_revenue_orders(
    db: Session,
    *,
    source_departments: list[str] | None,
    period_start: datetime,
    period_end: datetime,
    revenue_statuses: list[str],
    excluded_repair_types: list[str] | None,
    insurance_type: str | None,
) -> list[InternalOrder]:
    """The internal orders that make the «страховые» revenue of the period, each with its
    paid/unpaid decision (UNLINKED_AS_UNPAID decides for the ones with no external order)."""
    filters = _closed_revenue_filters(
        source_departments=source_departments,
        period_start=period_start,
        period_end=period_end,
        revenue_statuses=revenue_statuses,
        exclusion=None,
        excluded_repair_types=excluded_repair_types,
    )
    rows = db.execute(
        select(
            WorkOrder.id,
            WorkOrder.external_number,
            WorkOrder.customer_name,
            WorkOrder.department,
            WorkOrder.closed_date,
            WorkOrder.amount,
            WorkOrder.car_key,
        ).where(*filters, WorkOrder.is_internal.is_(True))
    ).all()
    links, unpaid_parts, _groups = _load_links(
        db, {r[6] for r in rows if r[6]}, insurance_type, excluded_repair_types
    )
    result: list[InternalOrder] = []
    for order_id, number, customer, department, closed, amount, _car in rows:
        if not links.get(order_id):
            if not UNLINKED_AS_UNPAID:
                continue
            unpaid = Decimal(amount)
        else:
            unpaid = unpaid_parts.get(order_id, Decimal(amount))
        result.append(
            InternalOrder(order_id, number, customer, department, closed, Decimal(amount), unpaid)
        )
    return result


def _line_sums(db: Session, order_ids: list[uuid.UUID], line) -> dict[uuid.UUID, Decimal]:
    if not order_ids:
        return {}
    rows = db.execute(
        select(line.work_order_id, func.sum(func.coalesce(line.total_amount, line.amount)))
        .where(line.work_order_id.in_(order_ids))
        .group_by(line.work_order_id)
    ).all()
    return {order_id: Decimal(total or 0) for order_id, total in rows}


def _main_filters(**common) -> list:
    """The «основные» revenue orders: the main repair type, never internal."""
    return [
        *_closed_revenue_filters(**common, only_repair_types=[MAIN_REPAIR_TYPE]),
        WorkOrder.is_internal.is_(False),
    ]


def _payments_without_insurance(
    db: Session,
    *,
    source_departments: list[str] | None,
    period_start: datetime,
    period_end: datetime,
    insurance_type: str | None,
) -> Decimal:
    """Money received in the period by payment date - for the orders that are neither internal
    nor external insurance ones (the insurance money comes in through the internal orders)."""
    filters = [
        WorkOrderPaymentEvent.paid_at >= period_start,
        WorkOrderPaymentEvent.paid_at < period_end,
        WorkOrderPaymentEvent.is_fictitious.is_(False),
        WorkOrder.is_internal.is_(False),
    ]
    if source_departments is not None:
        filters.append(WorkOrder.department.in_(source_departments))
    if insurance_type:
        filters.append(
            or_(WorkOrder.repair_type.is_(None), WorkOrder.repair_type != insurance_type)
        )
    total = db.execute(
        select(func.sum(WorkOrderPaymentEvent.amount))
        .join(WorkOrder, WorkOrder.id == WorkOrderPaymentEvent.work_order_id)
        .where(*filters)
    ).scalar_one()
    return total or Decimal("0")


def _overdue(order: InternalOrder, today) -> bool:
    days = OVERDUE_DAYS_INDIVIDUAL if is_physical_person(order.customer) else OVERDUE_DAYS_LEGAL
    return today >= order.closed.astimezone(MSK).date() + timedelta(days=days)


def get_bonus_fund_year(
    db: Session, year: int, *, now: datetime | None = None
) -> list[BudgetWorkshopRow]:
    now = now or datetime.now(UTC)
    settings = get_settings()
    app_settings = get_app_settings(db)
    revenue_statuses = settings.revenue_statuses_list
    exclusion = order_exclusion(app_settings)
    excluded_types = revenue_excluded_repair_types(app_settings)
    insurance_type = app_settings.insurance_repair_type
    today = now.astimezone(MSK).date()

    workshops = db.execute(
        select(Workshop, Department.name)
        .join(Department, Department.id == Workshop.department_id)
        .order_by(Department.name, Workshop.workshop_type)
    ).all()
    expense_totals = finance_service.monthly_expense_totals(db, year, exclude_budget_only=True)
    entries = {
        (entry.workshop_id, entry.month): entry
        for entry in db.scalars(select(BonusFundEntry).where(BonusFundEntry.year == year))
    }

    rows: list[BudgetWorkshopRow] = []
    for workshop, department_name in workshops:
        source_departments = _mapped_source_departments(db, workshop_id=workshop.id)
        months: list[BudgetMonth] = []
        for month in range(1, 13):
            period_start, period_end = period_bounds(now, year=year, month=month)
            common = dict(
                source_departments=source_departments,
                period_start=period_start,
                period_end=period_end,
                revenue_statuses=revenue_statuses,
                exclusion=exclusion,
                excluded_repair_types=excluded_types,
            )
            # «страховые»: the internal orders closed in the month
            internal = _internal_revenue_orders(
                db,
                source_departments=source_departments,
                period_start=period_start,
                period_end=period_end,
                revenue_statuses=revenue_statuses,
                excluded_repair_types=excluded_types,
                insurance_type=insurance_type,
            )
            internal_ids = [o.id for o in internal]
            fact_insurance = sum((o.amount for o in internal), Decimal(0))
            insurance_labor = sum(
                _line_sums(db, internal_ids, WorkOrderLaborLine).values(), Decimal(0)
            )
            insurance_parts = sum(
                _line_sums(db, internal_ids, WorkOrderPartLine).values(), Decimal(0)
            )
            internal_paid_sum = sum((o.paid_amount for o in internal), Decimal(0))
            internal_unpaid = [o for o in internal if not o.paid]
            unpaid = sum((o.unpaid for o in internal_unpaid), Decimal(0))
            overdue = sum((o.unpaid for o in internal_unpaid if _overdue(o, today)), Decimal(0))

            # «основные»: as in Бюджеты, internal orders never
            main_filters = _main_filters(**common)
            fact_main = db.execute(
                select(func.sum(WorkOrder.amount)).where(*main_filters)
            ).scalar_one() or Decimal(0)
            main_labor = db.execute(
                select(
                    func.sum(
                        func.coalesce(WorkOrderLaborLine.total_amount, WorkOrderLaborLine.amount)
                    )
                )
                .select_from(WorkOrderLaborLine)
                .join(WorkOrder, WorkOrder.id == WorkOrderLaborLine.work_order_id)
                .where(*main_filters)
            ).scalar_one() or Decimal(0)
            main_parts = db.execute(
                select(
                    func.sum(
                        func.coalesce(WorkOrderPartLine.total_amount, WorkOrderPartLine.amount)
                    )
                )
                .select_from(WorkOrderPartLine)
                .join(WorkOrder, WorkOrder.id == WorkOrderPartLine.work_order_id)
                .where(*main_filters)
            ).scalar_one() or Decimal(0)
            main_paid = db.execute(
                select(func.coalesce(func.sum(effective_paid()), 0)).where(*main_filters)
            ).scalar_one()
            main_unpaid_orders = classify_unpaid_orders(db, main_filters, now)
            unpaid += sum((debt for _, debt, _ in main_unpaid_orders), Decimal(0))
            overdue += sum((debt for _, debt, late in main_unpaid_orders if late), Decimal(0))

            fact_revenue = fact_insurance + fact_main
            revenue_paid = Decimal(main_paid) + internal_paid_sum
            payments = internal_paid_sum + _payments_without_insurance(
                db,
                source_departments=source_departments,
                period_start=period_start,
                period_end=period_end,
                insurance_type=insurance_type,
            )
            entry = entries.get((workshop.id, month))
            plan_revenue = (entry.plan_revenue if entry else None) or Decimal("0")
            expenses = expense_totals.get((workshop.id, month), Decimal("0"))
            months.append(
                BudgetMonth(
                    month=month,
                    plan_revenue=plan_revenue,
                    fact_revenue_insurance=fact_insurance,
                    fact_revenue_insurance_labor=insurance_labor,
                    fact_revenue_insurance_parts=insurance_parts,
                    fact_revenue_main=fact_main,
                    fact_revenue_main_labor=main_labor,
                    fact_revenue_main_parts=main_parts,
                    fact_revenue=fact_revenue,
                    expenses=expenses,
                    profit=fact_revenue - expenses,
                    cash_profit=fact_revenue - expenses - unpaid,
                    revenue_paid=revenue_paid,
                    revenue_unpaid=unpaid,
                    revenue_overdue=overdue,
                    revenue_not_due=unpaid - overdue,
                    payments=payments,
                    money=payments - expenses,
                )
            )
        rows.append(
            BudgetWorkshopRow(
                workshop_id=workshop.id,
                workshop_label=f"{department_name} — {workshop.workshop_type}",
                months=months,
            )
        )
    return rows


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


def fact_order_filters(
    db: Session,
    *,
    year: int,
    month: int,
    kind: str,
    workshop_id: uuid.UUID | None = None,
    now: datetime | None = None,
    year_to: int | None = None,
    month_to: int | None = None,
    workshop_ids: list[uuid.UUID] | None = None,
) -> list:
    """The orders behind a cell of the Бонусный фонд table (what a click on the value opens) -
    the same sets as get_bonus_fund_year: «страховые» are the internal orders, «основные»,
    «Без оплат», «Просрочено», «Ожидание» are built from both kinds."""
    if kind not in ("insurance", "main", "all", "paid", "unpaid", "overdue", "not_due"):
        raise ValueError(f"Unknown kind: {kind}")
    now = now or datetime.now(UTC)
    today = now.astimezone(MSK).date()
    app_settings = get_app_settings(db)
    scope_ids = [workshop_id] if workshop_id is not None else (workshop_ids or None)
    if scope_ids is not None:
        source_departments = sorted(
            {d for w in scope_ids for d in _mapped_source_departments(db, workshop_id=w)}
        )
    else:
        source_departments = []
        for workshop_ in db.scalars(select(Workshop)):
            source_departments.extend(_mapped_source_departments(db, workshop_id=workshop_.id))
        source_departments = sorted(set(source_departments))
    period_start, period_end = period_bounds(now, year=year, month=month)
    if year_to is not None and month_to is not None:
        period_end = period_bounds(now, year=year_to, month=month_to)[1]
    revenue_statuses = get_settings().revenue_statuses_list
    exclusion = order_exclusion(app_settings)
    excluded_types = revenue_excluded_repair_types(app_settings)

    internal = _internal_revenue_orders(
        db,
        source_departments=source_departments,
        period_start=period_start,
        period_end=period_end,
        revenue_statuses=revenue_statuses,
        excluded_repair_types=excluded_types,
        insurance_type=app_settings.insurance_repair_type,
    )
    main_filters = _main_filters(
        source_departments=source_departments,
        period_start=period_start,
        period_end=period_end,
        revenue_statuses=revenue_statuses,
        exclusion=exclusion,
        excluded_repair_types=excluded_types,
    )
    internal_all = [o.id for o in internal]
    internal_unpaid = [o for o in internal if not o.paid]
    if kind == "insurance":
        return [WorkOrder.id.in_(internal_all)]
    if kind == "main":
        return main_filters
    if kind == "all":
        return [or_(WorkOrder.id.in_(internal_all), and_(*main_filters))]
    if kind == "paid":
        # Оплачено: paid internal orders + main orders with any payment (the row's sum).
        return [
            or_(
                WorkOrder.id.in_([o.id for o in internal if o.paid_amount > 0]),
                and_(*main_filters, func.coalesce(effective_paid(), 0) > 0),
            )
        ]
    main_unpaid_filters = [*main_filters, func.coalesce(effective_paid(), 0) < WorkOrder.amount]
    if kind == "unpaid":
        return [
            or_(
                WorkOrder.id.in_([o.id for o in internal_unpaid]),
                and_(*main_unpaid_filters),
            )
        ]
    wanted = kind == "overdue"
    classified = classify_unpaid_orders(db, main_filters, now)
    return [
        or_(
            WorkOrder.id.in_([o.id for o in internal_unpaid if _overdue(o, today) == wanted]),
            WorkOrder.id.in_([i for i, _, late in classified if late == wanted]),
        )
    ]
