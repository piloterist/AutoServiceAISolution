"""Время машины в цеху по видеоконтролю и окупаемость ЗН (services/shop_time_service.py)."""

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

from app.models.bay import Bay, BayEvent, BayOccupancy
from app.models.department import Department
from app.models.work_order import WorkOrder
from app.models.work_order_line import WorkOrderLaborLine
from app.models.workshop import Workshop
from app.models.workshop_source_department import WorkshopSourceDepartment
from app.services.shop_time_service import clip_to_working_hours

LIST_URL = "/api/v1/work-orders"
MSK = timedelta(hours=3)


def _msk(year, month, day, hour=0, minute=0) -> datetime:
    """Московское время -> момент UTC (в базе всё в UTC)."""
    return (datetime(year, month, day, hour, minute) - MSK).replace(tzinfo=UTC)


def test_clip_counts_only_working_hours_and_days() -> None:
    # Пн-Пт 09:00-21:00; заезд в пятницу 20:00 - выезд в понедельник 10:00.
    spent = clip_to_working_hours(
        _msk(2026, 12, 25, 20),  # пятница
        _msk(2026, 12, 28, 10),  # понедельник
        time(9),
        time(21),
        [0, 1, 2, 3, 4],
    )
    assert spent == timedelta(hours=1 + 1)  # пятница 20-21 и понедельник 09-10


def test_clip_within_one_day_and_empty_interval() -> None:
    args = (time(9), time(21), [0, 1, 2, 3, 4, 5, 6])
    assert clip_to_working_hours(_msk(2026, 12, 23, 10), _msk(2026, 12, 23, 13), *args) == (
        timedelta(hours=3)
    )
    assert clip_to_working_hours(_msk(2026, 12, 23, 22), _msk(2026, 12, 23, 23), *args) == (
        timedelta(0)
    )
    assert clip_to_working_hours(_msk(2026, 12, 23, 13), _msk(2026, 12, 23, 10), *args) == (
        timedelta(0)
    )


def _world(db_session, *, department="Каховка слесарный", with_bay=True):
    dept = Department(name="Каховка")
    db_session.add(dept)
    db_session.flush()
    workshop = Workshop(
        department_id=dept.id,
        workshop_type="Слесарный",
        posts_count=1,
        start_time=time(9),
        end_time=time(21),
        working_days=[0, 1, 2, 3, 4, 5, 6],
    )
    db_session.add(workshop)
    db_session.flush()
    db_session.add(WorkshopSourceDepartment(workshop_id=workshop.id, source_department=department))
    bay = None
    if with_bay:
        bay = Bay(workshop_id=workshop.id, name="Бокс 1", camera_code="cam1")
        db_session.add(bay)
    db_session.flush()
    return workshop, bay


def _order(
    db_session,
    number,
    *,
    status="Закрыт",
    department="Каховка слесарный",
    labor=0,
):
    order = WorkOrder(
        external_number=number,
        source_system="alpha-auto",
        document_date=datetime(2026, 12, 20, tzinfo=UTC),
        amount=Decimal(labor),
        status=status,
        department=department,
    )
    db_session.add(order)
    db_session.flush()
    if labor:
        db_session.add(
            WorkOrderLaborLine(
                work_order_id=order.id,
                operation_name="Ремонт",
                amount=Decimal(labor),
                total_amount=Decimal(labor),
            )
        )
    return order


def _stay(db_session, bay, order, start, end, plate="А111АА77"):
    entry = BayEvent(
        bay_id=bay.id,
        event_type="entry_confirmed",
        occurred_at=start,
        plate=plate,
        work_order_id=order.id if order is not None else None,
    )
    db_session.add(entry)
    db_session.flush()
    db_session.add(
        BayOccupancy(
            bay_id=bay.id, plate=plate, started_at=start, ended_at=end, entry_event_id=entry.id
        )
    )


def _item(client, auth_headers, number):
    body = client.get(LIST_URL, headers=auth_headers, params={"limit": 100}).json()
    return next(item for item in body["items"] if item["external_number"] == number)


def test_payback_below_100_marks_a_closed_order_as_losing(client, db_session, auth_headers):
    _, bay = _world(db_session)
    # 5000 руб работ при 2500 за нормочас = 2 нормочаса; в цеху 4 часа -> 50%.
    order = _order(db_session, "ЗН-1", labor=5000)
    _stay(db_session, bay, order, _msk(2026, 12, 23, 10), _msk(2026, 12, 23, 14))
    db_session.commit()

    item = _item(client, auth_headers, "ЗН-1")

    assert Decimal(item["shop_hours"]) == Decimal("4.00")
    assert Decimal(item["norm_hours"]) == Decimal("2.00")
    assert Decimal(item["payback_percent"]) == Decimal("50.00")
    assert item["is_losing"] is True


def test_payback_over_100_is_not_losing(client, db_session, auth_headers):
    _, bay = _world(db_session)
    order = _order(db_session, "ЗН-2", labor=10000)  # 4 нормочаса
    _stay(db_session, bay, order, _msk(2026, 12, 23, 10), _msk(2026, 12, 23, 12))  # 2 часа
    db_session.commit()

    item = _item(client, auth_headers, "ЗН-2")

    assert Decimal(item["payback_percent"]) == Decimal("200.00")
    assert item["is_losing"] is False


def test_only_closed_orders_are_flagged_losing(client, db_session, auth_headers):
    _, bay = _world(db_session)
    order = _order(db_session, "ЗН-3", status="В работе", labor=2500)
    _stay(db_session, bay, order, _msk(2026, 12, 23, 10), _msk(2026, 12, 23, 14))
    db_session.commit()

    item = _item(client, auth_headers, "ЗН-3")

    assert Decimal(item["payback_percent"]) == Decimal("25.00")  # показатель есть
    assert item["is_losing"] is False  # но подсвечиваются только закрытые


def test_night_time_in_the_workshop_is_not_counted(client, db_session, auth_headers):
    _, bay = _world(db_session)
    order = _order(db_session, "ЗН-4", labor=2500)  # 1 нормочас
    # С 19:00 до 09:00 следующего дня: рабочих часов 19-21 и 09-09 = 2.
    _stay(db_session, bay, order, _msk(2026, 12, 23, 19), _msk(2026, 12, 24, 9))
    db_session.commit()

    item = _item(client, auth_headers, "ЗН-4")

    assert Decimal(item["shop_hours"]) == Decimal("2.00")


def test_several_stays_add_up(client, db_session, auth_headers):
    _, bay = _world(db_session)
    order = _order(db_session, "ЗН-5", labor=2500)
    _stay(db_session, bay, order, _msk(2026, 12, 22, 10), _msk(2026, 12, 22, 11))
    _stay(db_session, bay, order, _msk(2026, 12, 23, 10), _msk(2026, 12, 23, 12))
    db_session.commit()

    assert Decimal(_item(client, auth_headers, "ЗН-5")["shop_hours"]) == Decimal("3.00")


def test_other_departments_and_orders_without_stays_show_nothing(client, db_session, auth_headers):
    _, bay = _world(db_session)
    other = _order(db_session, "ЗН-ЧУЖОЙ", department="Другой цех", labor=2500)
    _stay(db_session, bay, other, _msk(2026, 12, 23, 10), _msk(2026, 12, 23, 14))
    _order(db_session, "ЗН-БЕЗ-ЗАЕЗДА", labor=2500)
    db_session.commit()

    for number in ("ЗН-ЧУЖОЙ", "ЗН-БЕЗ-ЗАЕЗДА"):
        item = _item(client, auth_headers, number)
        assert item["shop_hours"] is None
        assert item["payback_percent"] is None
        assert item["is_losing"] is False


def test_workshop_without_video_bays_shows_nothing(client, db_session, auth_headers):
    _world(db_session, with_bay=False)
    _order(db_session, "ЗН-6", labor=2500)
    db_session.commit()

    assert _item(client, auth_headers, "ЗН-6")["shop_hours"] is None


def test_detail_card_carries_the_same_figures(client, db_session, auth_headers):
    _, bay = _world(db_session)
    order = _order(db_session, "ЗН-7", labor=5000)
    _stay(db_session, bay, order, _msk(2026, 12, 23, 10), _msk(2026, 12, 23, 14))
    db_session.commit()

    body = client.get(f"{LIST_URL}/{order.id}", headers=auth_headers).json()

    assert Decimal(body["payback_percent"]) == Decimal("50.00")
    assert body["is_losing"] is True


def test_norm_hour_cost_setting_defaults_to_2500_and_is_used(client, db_session, auth_headers):
    settings = client.get("/api/v1/settings", headers=auth_headers).json()
    assert Decimal(settings["norm_hour_cost"]) == Decimal("2500")

    _, bay = _world(db_session)
    order = _order(db_session, "ЗН-8", labor=5000)
    _stay(db_session, bay, order, _msk(2026, 12, 23, 10), _msk(2026, 12, 23, 12))  # 2 часа
    db_session.commit()
    assert Decimal(_item(client, auth_headers, "ЗН-8")["payback_percent"]) == Decimal("100.00")

    payload = {k: v for k, v in settings.items() if k != "updated_at"}
    payload["norm_hour_cost"] = "5000"
    saved = client.put("/api/v1/settings", headers=auth_headers, json=payload)
    assert saved.status_code == 200, saved.text

    assert Decimal(_item(client, auth_headers, "ЗН-8")["payback_percent"]) == Decimal("50.00")


def test_a_free_diagnostic_within_30_minutes_is_counted_but_not_highlighted(
    client, db_session, auth_headers
):
    _, bay = _world(db_session)
    order = _order(db_session, "ЗН-ДИАГ", labor=0)
    db_session.add(
        WorkOrderLaborLine(
            work_order_id=order.id,
            operation_name="Диагностика",
            amount=Decimal(0),
            total_amount=Decimal(0),
        )
    )
    _stay(db_session, bay, order, _msk(2026, 12, 23, 10), _msk(2026, 12, 23, 10, 20))
    db_session.commit()

    item = _item(client, auth_headers, "ЗН-ДИАГ")

    assert Decimal(item["shop_hours"]) == Decimal("0.33")
    assert Decimal(item["payback_percent"]) == Decimal("0.00")  # посчитано
    assert item["is_losing"] is False  # но не подсвечено


def test_a_free_diagnostic_over_30_minutes_is_highlighted(client, db_session, auth_headers):
    _, bay = _world(db_session)
    order = _order(db_session, "ЗН-ДИАГ-ДОЛГО", labor=0)
    db_session.add(
        WorkOrderLaborLine(
            work_order_id=order.id,
            operation_name="Диагностика",
            amount=Decimal(0),
            total_amount=Decimal(0),
        )
    )
    _stay(db_session, bay, order, _msk(2026, 12, 23, 10), _msk(2026, 12, 23, 10, 45))
    db_session.commit()

    assert _item(client, auth_headers, "ЗН-ДИАГ-ДОЛГО")["is_losing"] is True


def test_a_short_stay_without_a_free_line_is_still_highlighted(client, db_session, auth_headers):
    _, bay = _world(db_session)
    order = _order(db_session, "ЗН-КОРОТКО", labor=500)  # платная строка: 0,2 нормочаса за 0,33 ч
    _stay(db_session, bay, order, _msk(2026, 12, 23, 10), _msk(2026, 12, 23, 10, 20))
    db_session.commit()

    item = _item(client, auth_headers, "ЗН-КОРОТКО")

    assert Decimal(item["payback_percent"]) == Decimal("60.61")
    assert item["is_losing"] is True  # порог 30 минут касается только нулевой строки работ


def test_history_by_work_order_lists_exactly_the_stays_behind_its_shop_time(
    client, db_session, auth_headers
):
    """Кнопка «Фото» в карточке ЗН: заезды этого ЗН (без выбора дат), чужие не попадают."""
    _, bay = _world(db_session)
    order = _order(db_session, "ЗН-ФОТО", labor=5000)
    other = _order(db_session, "ЗН-ДРУГОЙ", labor=5000)
    _stay(db_session, bay, order, _msk(2026, 12, 20, 10), _msk(2026, 12, 20, 11))
    _stay(db_session, bay, order, _msk(2026, 12, 27, 10), _msk(2026, 12, 27, 10, 16))
    _stay(db_session, bay, other, _msk(2026, 12, 27, 12), _msk(2026, 12, 27, 13))
    db_session.commit()

    response = client.get(
        "/api/v1/bays/history", headers=auth_headers, params={"work_order_id": str(order.id)}
    )

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 2
    assert {item["work_order_number"] for item in items} == {"ЗН-ФОТО"}
    assert sorted(item["duration_seconds"] for item in items) == [960, 3600]
    assert Decimal(_item(client, auth_headers, "ЗН-ФОТО")["shop_hours"]) == Decimal("1.27")
