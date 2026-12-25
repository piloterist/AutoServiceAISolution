"""Финансы -> Страховые: отчёт по страховым ЗН по данным ESP (services/insurance_report_service)."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.work_order import WorkOrder
from app.models.work_order_invoice import WorkOrderInvoice
from app.models.work_order_payment_event import WorkOrderPaymentEvent
from app.services import insurance_report_service as svc


def _order(**kw) -> WorkOrder:
    defaults = dict(
        external_number=f"WO-{uuid.uuid4().hex[:8]}",
        source_system="alpha-auto",
        document_date=datetime(2026, 9, 1, 10, tzinfo=UTC),
        amount=Decimal("1000"),
        car_key="VIN1",
        status="Закрыт",
    )
    defaults.update(kw)
    return WorkOrder(**defaults)


def _pay(order: WorkOrder, amount: str, day: datetime, doc: str) -> WorkOrderPaymentEvent:
    return WorkOrderPaymentEvent(
        work_order_id=order.id, amount=Decimal(amount), paid_at=day, source_document_id=doc
    )


def _sheets(db: Session) -> dict:
    return {s["key"]: s for s in svc.build_sheets(db)}


def _cars_world(db: Session):
    """Одна страховая машина: внешний ЗН 100 000, внутренний 40 000 (закрыт), по внешнему счёт
    (с повторным счётом на ту же сумму) и платёж 100 000 в октябре; плюс машина без внутренних."""
    external = _order(
        external_number="ПМ1",
        repair_type="Страховой",
        vin="XTA00000000000001",
        car_key="XTA00000000000001",
        vehicle_description="LADA № А001АА77 VIN XTA00000000000001",
        payer_name='СПАО "Ингосстрах"',
        amount=Decimal("100000"),
        closed_date=datetime(2026, 9, 20, 9, tzinfo=UTC),
    )
    internal = _order(
        external_number="ЭП1",
        is_internal=True,
        repair_type="Текущий",
        car_key="XTA00000000000001",
        vin="XTA00000000000001",
        vehicle_description="LADA № А001АА77 VIN XTA00000000000001",
        amount=Decimal("40000"),
        document_date=datetime(2026, 8, 25, 10, tzinfo=UTC),
        closed_date=datetime(2026, 9, 30, 9, tzinfo=UTC),
    )
    lonely = _order(
        external_number="ПМ2",
        repair_type="Страховой",
        car_key="NOKEY-LONELY",
        vehicle_description="Одинокая машина",
        payer_name="АО «Страховая»",
        amount=Decimal("5000"),
    )
    other_car_internal = _order(  # внутренний, но машина без страхового случая: в отчёт не идёт
        external_number="ЭП2", is_internal=True, car_key="OTHER", amount=Decimal("700")
    )
    db.add_all([external, internal, lonely, other_car_internal])
    db.flush()
    for number in ("ПМ1-СЧ1", "ПМ1-СЧ2"):
        db.add(
            WorkOrderInvoice(
                work_order_id=external.id,
                source_document_id=number,
                external_number=number,
                document_date=datetime(2026, 9, 21, tzinfo=UTC),
                amount=Decimal("100000"),
            )
        )
    db.add(_pay(external, "100000", datetime(2026, 10, 10, 9, tzinfo=UTC), "pay-1"))
    db.commit()
    return external, internal


def test_external_is_by_repair_type_internal_by_flag_and_totals(db_session: Session) -> None:
    _cars_world(db_session)
    sheets = _sheets(db_session)

    svod = sheets["svod"]
    h = svod["headers"]
    rows = svod["rows"]
    numbers = [(r[h.index("Заказ-наряд")], r[h.index("Тип заказ-наряда")]) for r in rows]
    assert ("ПМ1", "Внешний") in numbers and ("ЭП1", "Внутренний") in numbers
    assert ("ПМ2", "Внешний") in numbers  # внешний без внутренних тоже в своде
    assert all(n != "ЭП2" for n, _ in numbers)  # внутренний чужой машины не берём
    # столбцы «Комментарий» и «Оплачено клиентом» не переносятся
    assert "Комментарий" not in h and "Франшиза" not in h

    first = rows[0]
    assert first[h.index("Заказ-наряд")] == "ПМ1"
    assert first[h.index("Сумма счета")] == 100000  # повторный счёт на ту же сумму - один раз
    assert first[h.index("Поступление")] == 100000
    assert first[h.index("Недоплата")] == 0  # счёт 100 000 - поступления 100 000
    assert first[h.index("Воздух")] == 60000  # 100 000 внешний - 40 000 внутренний
    assert first[h.index("Направление")] == 1
    internal_row = rows[1]
    assert (
        internal_row[h.index("Дата заказ-наряда")] == "2026-09-01"
    )  # дата самого раннего внешнего


def test_plus_cars_errors_and_profitability_block(db_session: Session) -> None:
    _cars_world(db_session)
    sheets = _sheets(db_session)

    plus = sheets["plus_cars"]
    assert len(plus["rows"]) == 2  # внешний + внутренний ЗН машины
    assert plus["rows"][0][-2:] == [100000, 60000]  # поступления, плюс

    errors = sheets["errors"]["rows"]
    assert [row[1] for row in errors] == ["ПМ2"]  # внешний без внутренних
    assert errors[0][-1] == "Внешний заказ-наряд без внутренних"

    profit = sheets["profitability"]
    assert profit["rows"], "поступление в октябре даёт блок"
    first = profit["rows"][0]
    h = profit["headers"]
    assert first[h.index("Месяц")] == "Октябрь"
    assert first[h.index("Сумма поступления")] == 100000
    assert first[h.index("Прибыль/Убыток")] == 60000  # 100 000 - 40 000
    assert first[h.index("Бонусный фонд")] == 60000  # внутренний закрыт: период зелёный
    assert set(profit["row_colors"]) == {"green"}


def test_open_internal_order_makes_the_period_red(db_session: Session) -> None:
    _, internal = _cars_world(db_session)
    internal.status = "В работе"
    internal.closed_date = None
    db_session.commit()

    profit = _sheets(db_session)["profitability"]
    h = profit["headers"]
    assert set(profit["row_colors"]) == {"red"}
    assert profit["rows"][0][h.index("Бонусный фонд")] is None


def test_second_case_of_the_same_car_gets_its_own_direction(db_session: Session) -> None:
    external, _ = _cars_world(db_session)
    again = _order(
        external_number="ПМ3",
        repair_type="Страховой",
        vin=external.vin,
        car_key=external.car_key,
        vehicle_description=external.vehicle_description,
        document_date=datetime(2026, 12, 1, 10, tzinfo=UTC),  # через ~2 мес. после первого дела
        amount=Decimal("8000"),
    )
    db_session.add(again)
    db_session.commit()

    svod = _sheets(db_session)["svod"]
    h = svod["headers"]
    directions = {r[h.index("Заказ-наряд")]: r[h.index("Направление")] for r in svod["rows"]}
    assert directions["ПМ1"] == 1 and directions["ПМ3"] == 2


def test_api_report_and_excel_download(client, db_session: Session, auth_headers) -> None:
    _cars_world(db_session)
    svc._cache.update(at=0.0, sheets=None)

    response = client.get("/api/v1/insurance/report", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert [s["key"] for s in body["sheets"]][:2] == ["svod", "invoiced_not_paid"]
    assert "Содержание" not in [s["title"] for s in body["sheets"]]

    download = client.get("/api/v1/insurance/report.xlsx", headers=auth_headers)
    assert download.status_code == 200
    assert download.content[:2] == b"PK"  # xlsx - zip

    assert client.get("/api/v1/insurance/report").status_code in (401, 403)


def test_dates_are_shown_in_moscow_time(db_session: Session) -> None:
    order = _order(
        external_number="ПМ9",
        repair_type="Страховой",
        car_key="K9",
        vehicle_description="Car 9",
        document_date=datetime(2026, 9, 1, 22, 30, tzinfo=UTC),  # 02.09 01:30 по Москве
    )
    db_session.add(order)
    db_session.commit()
    svod = _sheets(db_session)["svod"]
    h = svod["headers"]
    assert svod["rows"][0][h.index("Дата заказ-наряда")] == date(2026, 9, 2).isoformat()


def test_bonus_fund_does_not_subtract_unpaid_negative_bonus(db_session: Session) -> None:
    """ПМ00000023 (24.12.2026): первое поступление в июле не покрывает внутренний ЗН (прибыль <0,
    бонус не выплачивается), в октябре приходит остальное. Бонус октября = прибыль октября, а не
    прибыль минус (отрицательная) прибыль июля."""
    external = _order(
        external_number="ПМ9",
        repair_type="Страховой",
        car_key="CAR9",
        vehicle_description="AUDI № А009АА77 VIN CAR9",
        payer_name="АО «Страховая»",
        amount=Decimal("100000"),
        closed_date=datetime(2026, 6, 20, 9, tzinfo=UTC),
    )
    internal = _order(
        external_number="ЭП9",
        is_internal=True,
        repair_type="Текущий",
        car_key="CAR9",
        vehicle_description="AUDI № А009АА77 VIN CAR9",
        amount=Decimal("40000"),
        document_date=datetime(2026, 5, 25, 10, tzinfo=UTC),
        closed_date=datetime(2026, 6, 30, 9, tzinfo=UTC),
    )
    db_session.add_all([external, internal])
    db_session.flush()
    db_session.add_all(
        [
            _pay(external, "10000", datetime(2026, 7, 5, 9, tzinfo=UTC), "d1"),
            _pay(external, "90000", datetime(2026, 10, 22, 9, tzinfo=UTC), "d2"),
        ]
    )
    db_session.commit()

    profit = _sheets(db_session)["profitability"]
    h = profit["headers"]
    by_month = {
        row[h.index("Месяц")]: row
        for row in profit["rows"]
        if row[h.index("Тип заказ наряда")] == "Внешний"
    }
    assert by_month["Июль"][h.index("Бонусный фонд")] == -30000  # 10 000 - 40 000
    assert by_month["Октябрь"][h.index("Прибыль/Убыток")] == 60000
    assert by_month["Октябрь"][h.index("Бонусный фонд")] == 60000  # а не 90 000


def test_bonus_fund_late_internal_orders_follow_cumulative_receipts_minus_all_internals(
    db_session: Session,
) -> None:
    """Mazda М690ХХ790 (25.12.2026): в январе пришло 1 161,46, в сентябре и октябре закрылись
    «поздние» внутренние ЗН (240 400 и 15 000), в ноябре пришли остальные деньги. Бонус месяца =
    накопленные оплаты минус внутренние ЗН к концу месяца (минус выплаченный плюсовой бонус)."""
    car = "AUDI № А010АА77 VIN CAR10"
    external = _order(
        external_number="ПМ10",
        repair_type="Страховой",
        car_key="CAR10",
        vehicle_description=car,
        payer_name="АО «Страховая»",
        amount=Decimal("881785"),
        document_date=datetime(2026, 9, 18, 10, tzinfo=UTC),
        closed_date=datetime(2026, 12, 24, 9, tzinfo=UTC),
    )
    internal_a = _order(
        external_number="ЭП10А",
        is_internal=True,
        repair_type="Текущий",
        car_key="CAR10",
        vehicle_description=car,
        amount=Decimal("240400"),
        document_date=datetime(2026, 9, 16, 10, tzinfo=UTC),
        closed_date=datetime(2026, 9, 30, 9, tzinfo=UTC),
    )
    internal_b = _order(
        external_number="ЭП10Б",
        is_internal=True,
        repair_type="Текущий",
        car_key="CAR10",
        vehicle_description=car,
        amount=Decimal("15000"),
        document_date=datetime(2026, 9, 15, 10, tzinfo=UTC),
        closed_date=datetime(2026, 10, 15, 9, tzinfo=UTC),
    )
    db_session.add_all([external, internal_a, internal_b])
    db_session.flush()
    db_session.add_all(
        [
            _pay(external, "1161.46", datetime(2026, 1, 15, 9, tzinfo=UTC), "m1"),
            _pay(external, "880623.54", datetime(2026, 11, 24, 9, tzinfo=UTC), "m2"),
        ]
    )
    db_session.commit()

    profit = _sheets(db_session)["profitability"]
    h = profit["headers"]
    bonus = {
        row[h.index("Месяц")]: row[h.index("Бонусный фонд")]
        for row in profit["rows"]
        if row[h.index("Бонусный фонд")] is not None
    }
    assert bonus["Январь"] == 1161.46
    assert bonus["Сентябрь"] == -240400  # (1 161,46 - 240 400) - выплаченные 1 161,46
    assert bonus["Октябрь"] == -254238.54  # 1 161,46 - 255 400, отрицательное не вычитается
    assert bonus["Ноябрь"] == 626385  # 881 785 - 255 400


def test_refused_external_orders_are_not_shown_on_profitability(db_session: Session) -> None:
    """Отказной внешний ЗН не выводится на лист «Прибыльность» и не даёт ни сумм, ни поступлений."""
    car = "MAZDA № А011АА77 VIN CAR11"
    refused = _order(
        external_number="ПМ11-ОТК",
        repair_type="Страховой",
        car_key="CAR11",
        vehicle_description=car,
        payer_name="АО «Страховая»",
        amount=Decimal("0"),
        status="Отказ",
    )
    real = _order(
        external_number="ПМ11",
        repair_type="Страховой",
        car_key="CAR11",
        vehicle_description=car,
        payer_name="АО «Страховая»",
        amount=Decimal("50000"),
        closed_date=datetime(2026, 9, 20, 9, tzinfo=UTC),
    )
    db_session.add_all([refused, real])
    db_session.flush()
    db_session.add_all(
        [
            _pay(refused, "1000", datetime(2026, 1, 15, 9, tzinfo=UTC), "r1"),
            _pay(real, "50000", datetime(2026, 10, 22, 9, tzinfo=UTC), "r2"),
        ]
    )
    db_session.commit()

    profit = _sheets(db_session)["profitability"]
    h = profit["headers"]
    numbers = {row[h.index("Номер заказ наряда")] for row in profit["rows"]}
    assert "ПМ11-ОТК" not in numbers
    assert numbers == {"ПМ11"}
    assert [row[h.index("Месяц")] for row in profit["rows"]] == [
        "Октябрь"
    ]  # январь отказного не виден
    assert profit["rows"][0][h.index("Сумма поступления")] == 50000


def test_report_gives_card_ids_for_order_number_columns(db_session: Session) -> None:
    """Номера ЗН в колонках отчёта становятся ссылками на карточку: отчёт отдаёт номер -> id."""
    external, internal = _cars_world(db_session)
    report = svc.get_report(db_session, fresh=True)
    ids = report["order_ids"]
    assert ids["ПМ1"] == str(external.id)
    assert ids["ЭП1"] == str(internal.id)
    assert "ЭП2" not in ids  # внутренний ЗН чужой машины в отчёт не попал
