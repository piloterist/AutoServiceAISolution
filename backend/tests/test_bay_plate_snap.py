# ruff: noqa: F811, F401
"""Номер заезда уточняется по заказ-наряду, если камера прочитала его не полностью
(2026-12-25: «О130ОН97» вместо «О130ОН977», ЗН ПС00011101)."""

from datetime import UTC, datetime

from sqlalchemy import select

from app.models.bay import BayEvent, BayOccupancy
from app.models.work_order import WorkOrder
from app.services.bay_service import plates_compatible

# фикстуры и помощники видеоконтроля - из соседнего модуля тестов
from tests.test_bay_planner import (  # noqa: F401
    _event,
    _jobs,
    bay_id,
    live_lookup,
    moment,
    statuses,
    workshop,
)


def test_plates_compatible_allows_one_missing_character_only() -> None:
    assert plates_compatible("О130ОН97", "О130ОН977")  # не хватает цифры региона
    assert plates_compatible("О10ОН977", "О130ОН977")  # не хватает знака в середине
    assert plates_compatible("O130OH977", "О130ОН977")  # латиница = кириллица
    assert not plates_compatible("О130ОН99", "О130ОН977")  # другой регион
    assert not plates_compatible("К679ОО197", "К279КО197")  # разные машины
    assert not plates_compatible(None, "О130ОН977")


def test_live_lookup_corrects_the_plate_of_the_stay_to_the_work_order_plate(
    client,
    auth_headers,
    db_session,
    workshop,
    statuses,
    bay_id,
    live_lookup,  # noqa: F811
) -> None:
    # 5Systems отвечает по неполному номеру и отдаёт полный номер из карточки машины
    live_lookup.add("О130ОН97", "ПС00011101")
    live_lookup_result = live_lookup  # noqa: F841
    from app.services import bay_planner

    original = bay_planner.lookup_work_order_by_plate

    def with_full_plate(plate):
        result = original(plate)
        if result is not None:
            result.plate = "О130ОН977"
        return result

    bay_planner.lookup_work_order_by_plate = with_full_plate
    try:
        _event(client, auth_headers, bay_id, "entry_confirmed", "О130ОН97", moment(10, 0))
    finally:
        bay_planner.lookup_work_order_by_plate = original

    db_session.expire_all()
    interval = db_session.scalars(select(BayOccupancy)).one()
    entry = db_session.get(BayEvent, interval.entry_event_id)
    order = db_session.scalars(
        select(WorkOrder).where(WorkOrder.external_number == "ПС00011101")
    ).one()
    assert interval.plate == "О130ОН977"
    assert entry.plate == "О130ОН977"
    assert entry.work_order_id == order.id
    assert "номер уточнён по заказ-наряду ПС00011101" in (entry.note or "")
    assert "камера прочитала О130ОН97" in (entry.note or "")
    [job] = _jobs(db_session, workshop)
    assert job.plate == "О130ОН977"


def test_entry_with_a_missing_character_matches_the_known_work_order_locally(
    client,
    auth_headers,
    db_session,
    workshop,
    statuses,
    bay_id,
    live_lookup,  # noqa: F811
) -> None:
    order = WorkOrder(
        external_number="ПС00011102",
        source_system="alpha-auto",
        document_date=datetime(2026, 12, 20, 9, tzinfo=UTC),
        amount=1000,
        vehicle_description="Kia № А123ВС777 VIN Q",
        status="В работе",
    )
    db_session.add(order)
    db_session.commit()

    _event(client, auth_headers, bay_id, "entry_confirmed", "А123ВС77", moment(10, 0))

    db_session.expire_all()
    interval = db_session.scalars(select(BayOccupancy)).one()
    entry = db_session.get(BayEvent, interval.entry_event_id)
    assert entry.work_order_id == order.id
    assert entry.plate == "А123ВС777"
    assert interval.plate == "А123ВС777"
    assert live_lookup == []  # ЗН нашёлся в нашей базе, в 5Systems ходить не пришлось
