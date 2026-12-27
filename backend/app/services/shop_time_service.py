"""Время машины в цеху по видеоконтролю и окупаемость заказ-наряда (product ask, 2026-12-27).

Время в цеху - сумма интервалов, пока машина с этим заказ-нарядом стояла в боксе (BayOccupancy;
заезд привязан к ЗН через BayEvent.work_order_id; без ЗН он в «Ошибках» и не считается),
только в рабочее время цеха бокса (часы и дни
недели из карточки цеха): ночь и выходные не считаются.

Окупаемость, % = оплаченные нормочасы / время в цеху x 100, где нормочасы = стоимость работ ЗН
(строки «Работы», со скидкой) / стоимость нормочаса (Настройки). Меньше 100 - время в цеху больше
оплаченного: у закрытого ЗН это «минусовая машина» (список подсвечивает её жёлтым).

Считается только для ЗН цехов, у которых есть боксы под видеоконтролем (сейчас Каховка - Слесарный);
у остальных значений нет (список показывает прочерки).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.bay import BAY_KIND_BAY, Bay, BayEvent, BayOccupancy
from app.models.work_order import DOC_TYPE_WORK_ORDER, WorkOrder
from app.models.work_order_line import WorkOrderLaborLine
from app.models.workshop import WORKSHOP_TYPE_MECHANICAL, Workshop
from app.models.workshop_source_department import WorkshopSourceDepartment
from app.services.settings_service import get_app_settings

_MSK = timezone(timedelta(hours=3))
# Окупаемость проверяется только у закрытых заказ-нарядов (статус 1С).
CLOSED_STATUS = "Закрыт"
_TWO_PLACES = Decimal("0.01")
# Не дольше этого времени в цеху ЗН с нулевой строкой работ (бесплатная диагностика) не жёлтый.
FREE_DIAGNOSTIC_MAX = timedelta(minutes=30)


@dataclass(frozen=True)
class ShopTime:
    shop_hours: Decimal  # часов в цеху в рабочее время
    norm_hours: Decimal  # оплаченные нормочасы
    payback_percent: Decimal | None  # None, когда в цеху не было ни минуты
    is_losing: bool  # закрыт и окупаемость меньше 100%


def clip_to_working_hours(
    start: datetime,
    end: datetime,
    work_start: time,
    work_end: time,
    working_days: Sequence[int],
) -> timedelta:
    """Часть интервала [start, end), попадающая в рабочие часы цеха (по московскому времени)."""
    start_msk, end_msk = start.astimezone(_MSK), end.astimezone(_MSK)
    if end_msk <= start_msk:
        return timedelta(0)
    total = timedelta(0)
    day = start_msk.date()
    while day <= end_msk.date():
        if day.weekday() in working_days:
            window_start = datetime.combine(day, work_start, tzinfo=_MSK)
            window_end = datetime.combine(day, work_end, tzinfo=_MSK)
            low, high = max(start_msk, window_start), min(end_msk, window_end)
            if high > low:
                total += high - low
        day += timedelta(days=1)
    return total


def _controlled_workshops(db: Session) -> tuple[dict[str, uuid.UUID], dict[uuid.UUID, Workshop]]:
    """({исходное подразделение ЗН: цех}, {id цеха: цех}) для слесарных цехов с боксами."""
    workshops = {
        workshop.id: workshop
        for workshop in db.scalars(
            select(Workshop)
            .join(Bay, Bay.workshop_id == Workshop.id)
            .where(
                Workshop.workshop_type == WORKSHOP_TYPE_MECHANICAL,
                Bay.enabled.is_(True),
                Bay.kind == BAY_KIND_BAY,
            )
            .distinct()
        )
    }
    if not workshops:
        return {}, {}
    department_to_workshop: dict[str, uuid.UUID] = {}
    for workshop_id, department in db.execute(
        select(
            WorkshopSourceDepartment.workshop_id, WorkshopSourceDepartment.source_department
        ).where(WorkshopSourceDepartment.workshop_id.in_(list(workshops)))
    ):
        department_to_workshop.setdefault(department, workshop_id)
    return department_to_workshop, workshops


def shop_times(db: Session, orders: Sequence[WorkOrder]) -> dict[uuid.UUID, ShopTime]:
    """Время в цеху и окупаемость для заказ-нарядов контролируемых цехов. Остальных (и ЗН без
    единого заезда в бокс) в результате нет - показывать у них нечего."""
    department_to_workshop, workshops = _controlled_workshops(db)
    if not department_to_workshop:
        return {}
    wanted = {
        order.id
        for order in orders
        if order.department in department_to_workshop and order.doc_type == DOC_TYPE_WORK_ORDER
    }
    if not wanted:
        return {}
    bay_workshop = dict(
        db.execute(
            select(Bay.id, Bay.workshop_id).where(Bay.workshop_id.in_(list(workshops)))
        ).all()
    )
    now = datetime.now(UTC)
    rows = db.execute(
        select(
            BayOccupancy.bay_id,
            BayOccupancy.started_at,
            BayOccupancy.ended_at,
            BayEvent.work_order_id,
        )
        .join(BayEvent, BayEvent.id == BayOccupancy.entry_event_id)
        .where(BayOccupancy.bay_id.in_(list(bay_workshop)), BayEvent.work_order_id.is_not(None))
    ).all()
    seconds: dict[uuid.UUID, float] = {}
    for bay_id, started_at, ended_at, order_id in rows:
        # Заезд либо привязан к ЗН (узлом, при импорте ЗН или человеком), либо стоит в «Ошибках»,
        # пока ЗН не привяжут: время считается только у привязанных.
        if order_id not in wanted:
            continue
        workshop = workshops[bay_workshop[bay_id]]
        spent = clip_to_working_hours(
            started_at,
            ended_at or now,
            workshop.start_time,
            workshop.end_time,
            workshop.working_days,
        )
        seconds[order_id] = seconds.get(order_id, 0.0) + spent.total_seconds()
    if not seconds:
        return {}

    line_cost = func.coalesce(WorkOrderLaborLine.total_amount, WorkOrderLaborLine.amount)
    labor = {
        order_id: (Decimal(total), bool(has_free_line))
        for order_id, total, has_free_line in db.execute(
            select(
                WorkOrderLaborLine.work_order_id,
                func.coalesce(func.sum(line_cost), 0),
                func.coalesce(func.bool_or(line_cost == 0), False),
            )
            .where(WorkOrderLaborLine.work_order_id.in_(list(seconds)))
            .group_by(WorkOrderLaborLine.work_order_id)
        )
    }
    norm_hour_cost = get_app_settings(db).norm_hour_cost
    status_by_id = {order.id: order.status for order in orders}
    result: dict[uuid.UUID, ShopTime] = {}
    for work_order_id, spent_seconds in seconds.items():
        hours = (Decimal(str(spent_seconds)) / Decimal(3600)).quantize(_TWO_PLACES)
        total, has_free_line = labor.get(work_order_id, (Decimal(0), False))
        norm_hours = (total / norm_hour_cost).quantize(_TWO_PLACES)
        payback = (norm_hours / hours * 100).quantize(_TWO_PLACES) if hours > 0 else None
        # Бесплатная диагностика (строка работ с нулевой стоимостью), уложившаяся в 30 минут, -
        # считается, но не подсвечивается.
        free_diagnostic = has_free_line and spent_seconds < FREE_DIAGNOSTIC_MAX.total_seconds()
        result[work_order_id] = ShopTime(
            shop_hours=hours,
            norm_hours=norm_hours,
            payback_percent=payback,
            is_losing=(
                status_by_id.get(work_order_id) == CLOSED_STATUS
                and payback is not None
                and payback < 100
                and not free_diagnostic
            ),
        )
    return {key: value for key, value in result.items() if key in wanted}


def attach_shop_times(db: Session, orders: Sequence[WorkOrder]) -> None:
    """Вешает на ЗН временные атрибуты, которые читает WorkOrderListItem (как is_scheduled)."""
    found = shop_times(db, orders)
    for order in orders:
        info = found.get(order.id)
        order.shop_hours = info.shop_hours if info else None
        order.norm_hours = info.norm_hours if info else None
        order.payback_percent = info.payback_percent if info else None
        order.is_losing = info.is_losing if info else False
