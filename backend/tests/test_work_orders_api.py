from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.models.body_car import BodyCar
from app.models.body_car_stage import BodyCarStage
from app.models.department import Department
from app.models.work_order import WorkOrder
from app.models.work_order_line import WorkOrderLaborLine, WorkOrderPartLine
from app.models.work_order_payment_event import WorkOrderPaymentEvent
from app.models.workshop import Workshop
from app.models.workshop_job import WorkshopJob
from app.models.workshop_source_department import WorkshopSourceDepartment

LIST_URL = "/api/v1/work-orders"
SUMMARY_URL = "/api/v1/work-orders/summary/monthly"
PAYMENT_TREND_URL = "/api/v1/work-orders/summary/payment-trend"


def _make_work_order(**overrides) -> WorkOrder:
    defaults = dict(
        external_number="WO-0001",
        source_system="alpha-auto",
        document_date=datetime(2026, 6, 15, 10, 0, 0),
        customer_name="Customer A",
        payer_name="Insurance Co",
        vehicle_description="VW TIGUAN",
        amount=Decimal("1000.00"),
    )
    defaults.update(overrides)
    return WorkOrder(**defaults)


def test_list_work_orders_requires_auth(client) -> None:
    response = client.get(LIST_URL)
    assert response.status_code == 401


def test_list_work_orders_returns_items(client, db_session, auth_headers) -> None:
    db_session.add(_make_work_order(external_number="WO-0001"))
    db_session.add(
        _make_work_order(
            external_number="WO-0002",
            document_date=datetime(2026, 7, 1, 9, 0, 0),
            payer_name=None,
        )
    )
    db_session.commit()

    response = client.get(LIST_URL, headers=auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    numbers = {item["external_number"] for item in body["items"]}
    assert numbers == {"WO-0001", "WO-0002"}
    wo2 = next(item for item in body["items"] if item["external_number"] == "WO-0002")
    assert wo2["payer_name"] is None


def test_list_work_orders_filters_by_date_range(client, db_session, auth_headers) -> None:
    db_session.add(_make_work_order(external_number="WO-JUNE", document_date=datetime(2026, 6, 10)))
    db_session.add(_make_work_order(external_number="WO-JULY", document_date=datetime(2026, 7, 10)))
    db_session.commit()

    response = client.get(
        LIST_URL,
        headers=auth_headers,
        params={"date_from": "2026-07-01T00:00:00", "date_to": "2026-08-01T00:00:00"},
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["external_number"] for item in body["items"]] == ["WO-JULY"]


def test_list_work_orders_filters_by_paid_range(client, db_session, auth_headers) -> None:
    """paid_from/paid_to restricts to work orders with a real payment event
    in that range - what the dashboard's "Оплаты за период" tile links to."""
    paid = _make_work_order(external_number="WO-PAID", document_date=datetime(2026, 1, 1))
    unpaid = _make_work_order(external_number="WO-UNPAID", document_date=datetime(2026, 1, 1))
    db_session.add_all([paid, unpaid])
    db_session.commit()
    db_session.add(
        WorkOrderPaymentEvent(
            work_order_id=paid.id,
            paid_at=datetime(2026, 6, 5, 10, 0, 0),
            amount=Decimal("1000.00"),
            source_document_id="77777777-7777-7777-7777-777777777777",
        )
    )
    db_session.commit()

    response = client.get(
        LIST_URL,
        headers=auth_headers,
        params={"paid_from": "2026-06-01T00:00:00", "paid_to": "2026-07-01T00:00:00"},
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["external_number"] for item in body["items"]] == ["WO-PAID"]


def test_only_receivables_includes_closed_orders_with_positive_debt(
    client, db_session, auth_headers
) -> None:
    """ДЗ is read straight from WorkOrder.debt_amount (1C's own settlement
    balance) - see work_order_query_service.list_work_orders's
    only_receivables and cockpit_service._receivables. Dropped the old
    invoice/payment-event-based rule 2026-10-04: a real example (ЗН
    СЦН0002701, "Оплачено 100%, Остаток долга 0" on its own detail page) had
    no work_order_payment_events row at all, so that rule wrongly flagged a
    fully-settled order as outstanding."""
    owed = _make_work_order(
        external_number="WO-OWED",
        closed_date=datetime(2026, 7, 1),
        amount=Decimal("500"),
        debt_amount=Decimal("500"),
    )
    settled = _make_work_order(
        external_number="WO-SETTLED",
        closed_date=datetime(2026, 7, 1),
        amount=Decimal("500"),
        debt_amount=Decimal("0"),
    )
    unknown_debt = _make_work_order(
        external_number="WO-UNKNOWN-DEBT",
        closed_date=datetime(2026, 7, 1),
        amount=Decimal("500"),
        debt_amount=None,
    )
    still_open = _make_work_order(
        external_number="WO-OPEN", closed_date=None, amount=Decimal("500")
    )
    db_session.add_all([owed, settled, unknown_debt, still_open])
    db_session.flush()
    db_session.add(  # «оплачен» - только строкой оплаты; поле «долг» 1С не учитывается (2026-12-26)
        WorkOrderPaymentEvent(
            work_order_id=settled.id,
            paid_at=datetime(2026, 7, 2),
            amount=Decimal("500"),
            source_document_id="pay-settled",
        )
    )
    db_session.commit()

    response = client.get(LIST_URL, headers=auth_headers, params={"only_receivables": "true"})

    assert response.status_code == 200
    numbers = {item["external_number"] for item in response.json()["items"]}
    # без строк оплат долг - вся сумма ЗН, даже если 1С прислала долг 0 или ничего не прислала
    assert numbers == {"WO-OWED", "WO-UNKNOWN-DEBT"}


def test_only_receivables_scoped_to_workshop_via_workshop_id(
    client, db_session, auth_headers
) -> None:
    department = Department(name="Каховка")
    db_session.add(department)
    db_session.commit()
    workshop = Workshop(
        department_id=department.id,
        workshop_type="Слесарный",
        posts_count=2,
        start_time="08:00:00",
        end_time="20:00:00",
        working_days=[0, 1, 2, 3, 4],
    )
    db_session.add(workshop)
    db_session.flush()
    db_session.add(
        WorkshopSourceDepartment(
            workshop_id=workshop.id, source_department="Слесарный цех_(ИП Пан)"
        )
    )
    db_session.commit()

    in_scope = _make_work_order(
        external_number="WO-IN-SCOPE",
        department="Слесарный цех_(ИП Пан)",
        closed_date=datetime(2026, 7, 1),
        debt_amount=Decimal("500"),
    )
    out_of_scope = _make_work_order(
        external_number="WO-OUT-OF-SCOPE",
        department="Кузовной цех_Солнцево",
        closed_date=datetime(2026, 7, 1),
        debt_amount=Decimal("500"),
    )
    db_session.add_all([in_scope, out_of_scope])
    db_session.commit()

    response = client.get(
        LIST_URL,
        headers=auth_headers,
        params={"only_receivables": "true", "workshop_id": str(workshop.id)},
    )

    assert response.status_code == 200
    numbers = {item["external_number"] for item in response.json()["items"]}
    assert numbers == {"WO-IN-SCOPE"}


def test_monthly_summary_groups_and_sums_by_month(client, db_session, auth_headers) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-1",
            document_date=datetime(2026, 6, 5),
            closed_date=datetime(2026, 6, 5),
            amount=Decimal("100.00"),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-2",
            document_date=datetime(2026, 6, 20),
            closed_date=datetime(2026, 6, 20),
            amount=Decimal("50.00"),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-3",
            document_date=datetime(2026, 7, 1),
            closed_date=datetime(2026, 7, 1),
            amount=Decimal("200.00"),
        )
    )
    db_session.commit()

    response = client.get(SUMMARY_URL, headers=auth_headers)

    assert response.status_code == 200
    items = {item["month"]: item for item in response.json()["items"]}
    assert items["2026-06"]["work_order_count"] == 2
    assert items["2026-06"]["total_amount"] == "150.00"
    assert items["2026-07"]["work_order_count"] == 1
    assert items["2026-07"]["total_amount"] == "200.00"


def test_monthly_summary_attributes_revenue_to_closed_month_not_created_month(
    client, db_session, auth_headers
) -> None:
    """Opened in June, closed in September -> counts as September revenue,
    not June's - the exact scenario the user described."""
    db_session.add(
        _make_work_order(
            external_number="WO-CROSS-MONTH",
            document_date=datetime(2026, 6, 15),
            closed_date=datetime(2026, 9, 10),
            amount=Decimal("1000.00"),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-NOT-CLOSED-YET",
            document_date=datetime(2026, 6, 16),
            closed_date=None,
            amount=Decimal("9999.00"),
        )
    )
    db_session.commit()

    response = client.get(SUMMARY_URL, headers=auth_headers)

    assert response.status_code == 200
    items = {item["month"]: item for item in response.json()["items"]}
    assert "2026-06" not in items
    assert items["2026-09"]["work_order_count"] == 1
    assert items["2026-09"]["total_amount"] == "1000.00"


def test_monthly_summary_date_range_filters_by_closed_date(
    client, db_session, auth_headers
) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-CLOSED-JUNE",
            document_date=datetime(2026, 6, 1),
            closed_date=datetime(2026, 6, 5),
            amount=Decimal("100.00"),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-CREATED-JUNE-CLOSED-SEPT",
            document_date=datetime(2026, 6, 1),
            closed_date=datetime(2026, 9, 5),
            amount=Decimal("200.00"),
        )
    )
    db_session.commit()

    response = client.get(
        SUMMARY_URL,
        headers=auth_headers,
        params={"date_from": "2026-09-01T00:00:00", "date_to": "2026-10-01T00:00:00"},
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["month"] for item in body["items"]] == ["2026-09"]
    assert body["items"][0]["total_amount"] == "200.00"


def test_delete_work_order_requires_auth(client, db_session) -> None:
    work_order = _make_work_order(external_number="WO-DELETE-1")
    db_session.add(work_order)
    db_session.commit()

    response = client.delete(f"{LIST_URL}/{work_order.id}")

    assert response.status_code == 401


def test_delete_work_order_removes_it(client, db_session, auth_headers) -> None:
    work_order = _make_work_order(external_number="WO-DELETE-2")
    db_session.add(work_order)
    db_session.commit()
    work_order_id = work_order.id

    response = client.delete(f"{LIST_URL}/{work_order_id}", headers=auth_headers)
    assert response.status_code == 204

    list_response = client.get(LIST_URL, headers=auth_headers)
    numbers = {item["external_number"] for item in list_response.json()["items"]}
    assert "WO-DELETE-2" not in numbers


def test_delete_work_order_missing_returns_404(client, auth_headers) -> None:
    response = client.delete(
        f"{LIST_URL}/00000000-0000-0000-0000-000000000000", headers=auth_headers
    )

    assert response.status_code == 404


def test_update_work_order_comment_requires_auth(client, db_session) -> None:
    work_order = _make_work_order(external_number="WO-COMMENT-AUTH")
    db_session.add(work_order)
    db_session.commit()

    response = client.patch(f"{LIST_URL}/{work_order.id}/comment", json={"comment": "Заметка"})

    assert response.status_code == 401


def test_update_work_order_comment_saves_and_is_returned_on_detail(
    client, db_session, auth_headers
) -> None:
    work_order = _make_work_order(external_number="WO-COMMENT-1")
    db_session.add(work_order)
    db_session.commit()
    work_order_id = work_order.id

    response = client.patch(
        f"{LIST_URL}/{work_order_id}/comment",
        headers=auth_headers,
        json={"comment": "Клиент просил перезвонить после обеда"},
    )

    assert response.status_code == 200
    assert response.json() == {"comment": "Клиент просил перезвонить после обеда"}

    detail = client.get(f"{LIST_URL}/{work_order_id}", headers=auth_headers)
    assert detail.json()["comment"] == "Клиент просил перезвонить после обеда"


def test_update_work_order_comment_can_clear_it(client, db_session, auth_headers) -> None:
    work_order = _make_work_order(external_number="WO-COMMENT-2")
    db_session.add(work_order)
    db_session.commit()
    work_order_id = work_order.id

    client.patch(
        f"{LIST_URL}/{work_order_id}/comment", headers=auth_headers, json={"comment": "Черновик"}
    )
    response = client.patch(
        f"{LIST_URL}/{work_order_id}/comment", headers=auth_headers, json={"comment": None}
    )

    assert response.status_code == 200
    assert response.json() == {"comment": None}


def test_update_work_order_comment_missing_returns_404(client, auth_headers) -> None:
    response = client.patch(
        f"{LIST_URL}/00000000-0000-0000-0000-000000000000/comment",
        headers=auth_headers,
        json={"comment": "Заметка"},
    )

    assert response.status_code == 404


def test_list_work_orders_has_comment_flag(client, db_session, auth_headers) -> None:
    """has_comment drives the small "note" icon next to Номер on the list
    (see WorkOrdersTable.tsx) - product ask, 2026-10-06. Just a boolean,
    not the comment text itself (see WorkOrderDetail.comment for that)."""
    db_session.add(
        _make_work_order(external_number="WO-WITH-COMMENT", comment="Перезвонить клиенту")
    )
    db_session.add(_make_work_order(external_number="WO-NO-COMMENT"))
    db_session.commit()

    response = client.get(LIST_URL, headers=auth_headers)

    assert response.status_code == 200
    items = {item["external_number"]: item for item in response.json()["items"]}
    assert items["WO-WITH-COMMENT"]["has_comment"] is True
    assert "comment" not in items["WO-WITH-COMMENT"]
    assert items["WO-NO-COMMENT"]["has_comment"] is False


def test_list_work_orders_is_individual_customer_flag(client, db_session, auth_headers) -> None:
    """is_individual_customer drives the "Физ.лицо" list filter and the
    closed-unpaid-individual row highlight (see WorkOrdersTable.tsx) -
    product ask, 2026-10-17. Computed from customer_name via
    internal_order_rules.is_physical_person, not a real column."""
    db_session.add(
        _make_work_order(external_number="WO-PERSON", customer_name="Иванов Иван Иванович")
    )
    db_session.add(_make_work_order(external_number="WO-ORG", customer_name='ООО "Ромашка"'))
    db_session.commit()

    response = client.get(LIST_URL, headers=auth_headers)

    assert response.status_code == 200
    items = {item["external_number"]: item for item in response.json()["items"]}
    assert items["WO-PERSON"]["is_individual_customer"] is True
    assert items["WO-ORG"]["is_individual_customer"] is False


def test_update_work_order_closed_without_payment_requires_auth(client, db_session) -> None:
    work_order = _make_work_order(external_number="WO-CWP-AUTH")
    db_session.add(work_order)
    db_session.commit()

    response = client.patch(
        f"{LIST_URL}/{work_order.id}/closed-without-payment",
        json={"closed_without_payment": True},
    )

    assert response.status_code == 401


def test_update_work_order_closed_without_payment_saves_and_is_returned_on_detail(
    client, db_session, auth_headers
) -> None:
    work_order = _make_work_order(external_number="WO-CWP-1")
    db_session.add(work_order)
    db_session.commit()
    work_order_id = work_order.id

    response = client.patch(
        f"{LIST_URL}/{work_order_id}/closed-without-payment",
        headers=auth_headers,
        json={"closed_without_payment": True},
    )

    assert response.status_code == 200
    assert response.json() == {"closed_without_payment": True}

    detail = client.get(f"{LIST_URL}/{work_order_id}", headers=auth_headers)
    assert detail.json()["closed_without_payment"] is True


def test_update_work_order_closed_without_payment_missing_returns_404(client, auth_headers) -> None:
    response = client.patch(
        f"{LIST_URL}/00000000-0000-0000-0000-000000000000/closed-without-payment",
        headers=auth_headers,
        json={"closed_without_payment": True},
    )

    assert response.status_code == 404


def test_only_receivables_excludes_closed_without_payment(client, db_session, auth_headers) -> None:
    """A work order closed by an off-system arrangement (product ask,
    2026-10-07) must drop out of ДЗ entirely, even with positive debt_amount
    - see work_order_query_service.list_work_orders's only_receivables."""
    owed = _make_work_order(
        external_number="WO-OWED-2", closed_date=datetime(2026, 7, 1), debt_amount=Decimal("500")
    )
    closed_without_payment = _make_work_order(
        external_number="WO-CLOSED-NO-PAY",
        closed_date=datetime(2026, 7, 1),
        debt_amount=Decimal("500"),
        closed_without_payment=True,
    )
    db_session.add_all([owed, closed_without_payment])
    db_session.commit()

    response = client.get(LIST_URL, headers=auth_headers, params={"only_receivables": "true"})

    assert response.status_code == 200
    numbers = {item["external_number"] for item in response.json()["items"]}
    assert numbers == {"WO-OWED-2"}


def test_list_work_orders_filters_by_department(client, db_session, auth_headers) -> None:
    db_session.add(_make_work_order(external_number="WO-BODY", department="Кузовной цех"))
    db_session.add(_make_work_order(external_number="WO-PAINT", department="Малярный цех"))
    db_session.commit()

    response = client.get(LIST_URL, headers=auth_headers, params={"departments": "Кузовной цех"})

    assert response.status_code == 200
    numbers = {item["external_number"] for item in response.json()["items"]}
    assert numbers == {"WO-BODY"}


def test_get_departments_returns_distinct_values(client, db_session, auth_headers) -> None:
    db_session.add(_make_work_order(external_number="WO-A", department="Кузовной цех"))
    db_session.add(_make_work_order(external_number="WO-B", department="Кузовной цех"))
    db_session.add(_make_work_order(external_number="WO-C", department="Малярный цех"))
    db_session.add(_make_work_order(external_number="WO-D", department=None))
    db_session.commit()

    response = client.get(f"{LIST_URL}/departments", headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["departments"] == ["Кузовной цех", "Малярный цех"]


def test_get_repair_types_returns_distinct_values(client, db_session, auth_headers) -> None:
    db_session.add(_make_work_order(external_number="WO-A", repair_type="Аварийный ремонт"))
    db_session.add(_make_work_order(external_number="WO-B", repair_type="Аварийный ремонт"))
    db_session.add(_make_work_order(external_number="WO-C", repair_type="Гарантийный ремонт"))
    db_session.add(_make_work_order(external_number="WO-D", repair_type=None))
    db_session.commit()

    response = client.get(f"{LIST_URL}/repair-types", headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["repair_types"] == ["Аварийный ремонт", "Гарантийный ремонт"]


def test_department_summary_groups_and_sums(client, db_session, auth_headers) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-A",
            department="Кузовной цех",
            amount=Decimal("300.00"),
            closed_date=datetime(2026, 6, 5),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-B",
            department="Кузовной цех",
            amount=Decimal("200.00"),
            closed_date=datetime(2026, 6, 6),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-C",
            department="Малярный цех",
            amount=Decimal("100.00"),
            closed_date=datetime(2026, 6, 7),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-NO-DEPT", department=None, closed_date=datetime(2026, 6, 8)
        )
    )
    db_session.commit()

    response = client.get(f"{LIST_URL}/summary/by-department", headers=auth_headers)

    assert response.status_code == 200
    items = {item["department"]: item for item in response.json()["items"]}
    assert set(items) == {"Кузовной цех", "Малярный цех"}
    assert items["Кузовной цех"]["total_amount"] == "500.00"
    assert items["Кузовной цех"]["work_order_count"] == 2
    assert items["Малярный цех"]["total_amount"] == "100.00"


def test_department_summary_lists_departments_without_revenue_as_zero(
    client, auth_headers, db_session
) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-IN",
            department="Кузовной цех",
            amount=Decimal("300.00"),
            closed_date=datetime(2026, 6, 5),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-OLD",
            department="Солнцево",
            amount=Decimal("50.00"),
            closed_date=datetime.now() - timedelta(days=40),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-ANCIENT",
            department="Старый цех",
            amount=Decimal("50.00"),
            closed_date=datetime.now() - timedelta(days=400),
        )
    )
    db_session.commit()
    params = {"date_from": "2026-06-01T00:00:00", "date_to": "2026-06-30T23:59:59"}

    response = client.get(f"{LIST_URL}/summary/by-department", params=params, headers=auth_headers)

    items = {item["department"]: item for item in response.json()["items"]}
    assert items["Солнцево"]["total_amount"] == "0"
    assert items["Солнцево"]["work_order_count"] == 0
    assert items["Кузовной цех"]["total_amount"] == "300.00"
    assert "Старый цех" not in items  # выручки не было больше 3 месяцев

    # с выбранным фильтром нулевые строки других подразделений не добавляются
    filtered = client.get(
        f"{LIST_URL}/summary/by-department",
        params={**params, "departments": "Кузовной цех"},
        headers=auth_headers,
    )
    assert [i["department"] for i in filtered.json()["items"]] == ["Кузовной цех"]


def test_get_work_order_detail_requires_auth(client, db_session) -> None:
    work_order = _make_work_order(external_number="WO-DETAIL-AUTH")
    db_session.add(work_order)
    db_session.commit()

    response = client.get(f"{LIST_URL}/{work_order.id}")

    assert response.status_code == 401


def test_get_work_order_detail_returns_header_and_lines(client, db_session, auth_headers) -> None:
    work_order = _make_work_order(external_number="WO-DETAIL-1", department="Кузовной цех")
    db_session.add(work_order)
    db_session.commit()
    db_session.add(
        WorkOrderLaborLine(
            work_order_id=work_order.id,
            operation_name="Окраска бампера",
            price=Decimal("1500.00"),
            amount=Decimal("1500.00"),
        )
    )
    db_session.add(
        WorkOrderPartLine(
            work_order_id=work_order.id,
            item_name="Бампер передний",
            quantity=Decimal("1.000"),
            price=Decimal("8000.00"),
            amount=Decimal("8000.00"),
        )
    )
    db_session.commit()

    response = client.get(f"{LIST_URL}/{work_order.id}", headers=auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["external_number"] == "WO-DETAIL-1"
    assert body["department"] == "Кузовной цех"
    assert len(body["labor"]) == 1
    assert body["labor"][0]["operation_name"] == "Окраска бампера"
    assert body["labor"][0]["amount"] == "1500.00"
    assert len(body["parts"]) == 1
    assert body["parts"][0]["item_name"] == "Бампер передний"
    assert body["parts"][0]["quantity"] == "1.000"
    # No status/payment history for a work order that was never run through
    # the import pipeline (see test_import.py for the tracking itself).
    assert body["status_history"] == []
    assert body["payment_history"] == []
    assert body["deal_amount"] is None
    assert body["payment_percent"] == "0.00"  # платежей нет - оплачено 0


def test_get_work_order_detail_includes_status_history(client, db_session, auth_headers) -> None:
    import_payload = {
        "source": "alpha-auto",
        "branch": "kahovka",
        "entity": "work_orders",
        "exported_at": "2026-09-18T06:00:00",
        "batch_id": "detail-hist-1",
        "records": [
            {
                "number": "WO-DETAIL-HIST",
                "date": "2026-09-10T06:00:00",
                "customer": "Test Customer",
                "car": "VW TIGUAN",
                "amount": 1000,
                "status": "Ожидание запчастей",
                "status_history": [
                    {
                        "version_number": 1,
                        "changed_at": "2026-09-16T15:17:03",
                        "author": "Ледяев Дмитрий Юрьевич",
                        "status": "В работе",
                        "status_uuid": "57da537c-ad25-11e9-80d5-de6a32a93df3",
                    },
                    {
                        "version_number": 2,
                        "changed_at": "2026-09-17T12:59:06",
                        "author": "Ледяев Дмитрий Юрьевич",
                        "status": "Ожидание запчастей",
                        "status_uuid": "57da537d-ad25-11e9-80d5-de6a32a93df3",
                    },
                ],
            }
        ],
    }
    assert (
        client.post(
            "/api/v1/import/work-orders", json=import_payload, headers=auth_headers
        ).status_code
        == 200
    )

    work_order = db_session.execute(
        select(WorkOrder).where(WorkOrder.external_number == "WO-DETAIL-HIST")
    ).scalar_one()

    response = client.get(f"{LIST_URL}/{work_order.id}", headers=auth_headers)

    assert response.status_code == 200
    history = response.json()["status_history"]
    assert len(history) == 2
    assert history[0]["status"] == "В работе"
    assert history[0]["author"] == "Ледяев Дмитрий Юрьевич"
    # The real 1C version date, not the request's exported_at (2026-09-18).
    # 1C sends these as naive MSK (UTC+3), not UTC - see
    # import_service._naive_msk_to_utc.
    assert history[0]["changed_at"] == "2026-09-16T12:17:03Z"
    assert history[1]["status"] == "Ожидание запчастей"
    assert history[1]["changed_at"] == "2026-09-17T09:59:06Z"


def test_get_work_order_detail_includes_payment_history(client, db_session, auth_headers) -> None:
    import_payload = {
        "source": "alpha-auto",
        "branch": "kahovka",
        "entity": "work_orders",
        "exported_at": "2026-09-16T10:00:00",
        "batch_id": "detail-payment-1",
        "records": [
            {
                "number": "WO-DETAIL-PAYMENT",
                "date": "2026-09-16T09:00:00",
                "customer": "Test Customer",
                "car": "VW TIGUAN",
                "amount": 231710.80,
                "deal_amount": 231710.80,
                "debt_amount": 181710.80,
                "paid_amount": 50000.00,
                "payment_percent": 21.58,
            }
        ],
    }
    assert (
        client.post(
            "/api/v1/import/work-orders", json=import_payload, headers=auth_headers
        ).status_code
        == 200
    )

    work_order = db_session.execute(
        select(WorkOrder).where(WorkOrder.external_number == "WO-DETAIL-PAYMENT")
    ).scalar_one()

    response = client.get(f"{LIST_URL}/{work_order.id}", headers=auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["deal_amount"] == "231710.80"
    # строк оплат нет: оплачено 0, долг вся сумма (поле 1С не верим, 2026-12-26); история
    # изменений «оплачено» из 1С ниже остаётся как есть
    assert body["debt_amount"] == "231710.80"
    assert body["paid_amount"] == "0"
    assert body["payment_percent"] == "0.00"
    assert len(body["payment_history"]) == 1
    assert body["payment_history"][0]["deal_amount"] == "231710.80"
    assert body["payment_history"][0]["payment_percent"] == "21.58"


def test_get_work_order_detail_includes_invoices(client, db_session, auth_headers) -> None:
    import_payload = {
        "source": "alpha-auto",
        "branch": "kahovka",
        "entity": "work_orders",
        "exported_at": "2026-09-16T10:00:00",
        "batch_id": "detail-invoice-1",
        "records": [
            {
                "number": "WO-DETAIL-INVOICE",
                "date": "2026-09-16T09:00:00",
                "customer": "Test Customer",
                "car": "VW TIGUAN",
                "amount": 585355.00,
                "invoices": [
                    {
                        "source_document_id": "c1d2e3f4-0000-0000-0000-000000000001",
                        "number": "КХ00000040",
                        "date": "2026-09-02T00:00:00",
                        "amount": 103090.00,
                        "paid_amount": 103090.00,
                        "debt_amount": 0,
                        "posted": True,
                    },
                    {
                        "source_document_id": "c1d2e3f4-0000-0000-0000-000000000002",
                        "number": "КХ00000041",
                        "date": "2026-09-03T00:00:00",
                        "amount": 485265.00,
                        "paid_amount": 0,
                        "debt_amount": 485265.00,
                        "posted": True,
                    },
                ],
            }
        ],
    }
    assert (
        client.post(
            "/api/v1/import/work-orders", json=import_payload, headers=auth_headers
        ).status_code
        == 200
    )

    work_order = db_session.execute(
        select(WorkOrder).where(WorkOrder.external_number == "WO-DETAIL-INVOICE")
    ).scalar_one()

    response = client.get(f"{LIST_URL}/{work_order.id}", headers=auth_headers)

    assert response.status_code == 200
    invoices = response.json()["invoices"]
    assert len(invoices) == 2
    by_number = {inv["external_number"]: inv for inv in invoices}
    assert by_number["КХ00000040"]["status"] == "Оплачен"
    assert by_number["КХ00000041"]["status"] == "Не оплачен"


def test_get_work_order_detail_missing_returns_404(client, auth_headers) -> None:
    response = client.get(f"{LIST_URL}/00000000-0000-0000-0000-000000000000", headers=auth_headers)

    assert response.status_code == 404


def _make_workshop(db_session, *, workshop_type: str) -> Workshop:
    department = Department(name=f"Деп-{workshop_type}")
    db_session.add(department)
    db_session.flush()
    workshop = Workshop(
        department_id=department.id,
        workshop_type=workshop_type,
        posts_count=1,
        start_time="07:00:00",
        end_time="22:00:00",
        working_days=[0, 1, 2, 3, 4, 5],
    )
    db_session.add(workshop)
    db_session.flush()
    return workshop


# ---- "Запланирован" (is_scheduled) + "Перейти к записи" (planner_record) --
# per product ask, 2026-10-01.


def test_list_work_orders_reports_is_scheduled(client, db_session, auth_headers) -> None:
    scheduled = _make_work_order(external_number="WO-SCHEDULED")
    unscheduled = _make_work_order(external_number="WO-UNSCHEDULED")
    db_session.add_all([scheduled, unscheduled])
    db_session.commit()

    workshop = _make_workshop(db_session, workshop_type="Слесарный")
    db_session.add(
        WorkshopJob(
            workshop_id=workshop.id,
            work_order_id=scheduled.id,
            job_date=date(2026, 10, 1),
            post_number=1,
            start_time="09:00:00",
            end_time="10:00:00",
        )
    )
    db_session.commit()

    response = client.get(LIST_URL, headers=auth_headers)

    assert response.status_code == 200
    by_number = {item["external_number"]: item for item in response.json()["items"]}
    assert by_number["WO-SCHEDULED"]["is_scheduled"] is True
    assert by_number["WO-UNSCHEDULED"]["is_scheduled"] is False


def test_work_order_detail_planner_record_none_when_unscheduled(
    client, db_session, auth_headers
) -> None:
    work_order = _make_work_order(external_number="WO-NONE")
    db_session.add(work_order)
    db_session.commit()

    response = client.get(f"{LIST_URL}/{work_order.id}", headers=auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["is_scheduled"] is False
    assert body["planner_record"] is None


def test_work_order_detail_planner_record_mechanical_only(client, db_session, auth_headers) -> None:
    work_order = _make_work_order(external_number="WO-MECH")
    db_session.add(work_order)
    db_session.commit()

    workshop = _make_workshop(db_session, workshop_type="Слесарный")
    db_session.add(
        WorkshopJob(
            workshop_id=workshop.id,
            work_order_id=work_order.id,
            job_date=date(2026, 10, 5),
            post_number=1,
            start_time="09:00:00",
            end_time="10:00:00",
        )
    )
    db_session.commit()

    response = client.get(f"{LIST_URL}/{work_order.id}", headers=auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["is_scheduled"] is True
    assert body["planner_record"] == {
        "kind": "mechanical",
        "workshop_id": str(workshop.id),
        "date": "2026-10-05",
    }


def test_work_order_detail_planner_record_prefers_body_over_mechanical(
    client, db_session, auth_headers
) -> None:
    """Product ask, 2026-10-01: "если есть и в слесарке и в кузове, то
    всегда выбирать кузов"."""
    work_order = _make_work_order(external_number="WO-BOTH")
    db_session.add(work_order)
    db_session.commit()

    mechanical_workshop = _make_workshop(db_session, workshop_type="Слесарный")
    db_session.add(
        WorkshopJob(
            workshop_id=mechanical_workshop.id,
            work_order_id=work_order.id,
            job_date=date(2026, 10, 5),
            post_number=1,
            start_time="09:00:00",
            end_time="10:00:00",
        )
    )

    body_workshop = _make_workshop(db_session, workshop_type="Кузовной")
    body_car = BodyCar(workshop_id=body_workshop.id, work_order_id=work_order.id, color="#1f77b4")
    db_session.add(body_car)
    db_session.flush()
    db_session.add(
        BodyCarStage(
            body_car_id=body_car.id,
            stage_name="Приёмка",
            start_date=date(2026, 10, 3),
            end_date=date(2026, 10, 4),
            sort_order=0,
        )
    )
    db_session.commit()

    response = client.get(f"{LIST_URL}/{work_order.id}", headers=auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["planner_record"] == {
        "kind": "body",
        "workshop_id": str(body_workshop.id),
        "date": "2026-10-03",
    }


class _FakeSettingsWithRevenueStatuses:
    """Minimal stand-in for Settings - only the one attribute the endpoints
    actually read off it, so tests don't have to fight Settings' required
    fields or its @lru_cache."""

    revenue_statuses_list = ["Закрыт"]


def test_monthly_summary_only_counts_configured_revenue_status(
    client, db_session, auth_headers, monkeypatch
) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-CLOSED",
            document_date=datetime(2026, 6, 5),
            closed_date=datetime(2026, 6, 5),
            amount=Decimal("100.00"),
            status="Закрыт",
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-OPEN",
            document_date=datetime(2026, 6, 10),
            closed_date=None,
            amount=Decimal("500.00"),
            status="Заявка",
        )
    )
    db_session.commit()

    monkeypatch.setattr(
        "app.api.v1.endpoints.work_orders.get_settings",
        lambda: _FakeSettingsWithRevenueStatuses(),
    )

    response = client.get(SUMMARY_URL, headers=auth_headers)

    assert response.status_code == 200
    items = {item["month"]: item for item in response.json()["items"]}
    assert items["2026-06"]["work_order_count"] == 1
    assert items["2026-06"]["total_amount"] == "100.00"


def test_department_summary_only_counts_configured_revenue_status(
    client, db_session, auth_headers, monkeypatch
) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-CLOSED",
            department="Кузовной цех",
            amount=Decimal("300.00"),
            status="Закрыт",
            closed_date=datetime(2026, 6, 5),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-OPEN",
            department="Кузовной цех",
            amount=Decimal("700.00"),
            status="Заявка",
            closed_date=None,
        )
    )
    db_session.commit()

    monkeypatch.setattr(
        "app.api.v1.endpoints.work_orders.get_settings",
        lambda: _FakeSettingsWithRevenueStatuses(),
    )

    response = client.get(f"{LIST_URL}/summary/by-department", headers=auth_headers)

    assert response.status_code == 200
    items = {item["department"]: item for item in response.json()["items"]}
    assert items["Кузовной цех"]["total_amount"] == "300.00"
    assert items["Кузовной цех"]["work_order_count"] == 1


def test_status_summary_groups_and_sums_and_ignores_revenue_status_restriction(
    client, db_session, auth_headers, monkeypatch
) -> None:
    """Unlike monthly/by-department, this must NOT collapse to only the
    configured revenue status - it exists to show the full distribution."""
    db_session.add(
        _make_work_order(
            external_number="WO-CLOSED",
            status="Закрыт",
            amount=Decimal("300.00"),
            document_date=datetime(2026, 6, 5),
            closed_date=datetime(2026, 6, 5),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-DECLINED-1",
            status="Отказ",
            amount=Decimal("500.00"),
            document_date=datetime(2026, 6, 6),
            closed_date=None,
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-DECLINED-2",
            status="Отказ",
            amount=Decimal("200.00"),
            document_date=datetime(2026, 6, 7),
            closed_date=None,
        )
    )
    db_session.add(_make_work_order(external_number="WO-NO-STATUS", status=None))
    db_session.commit()

    monkeypatch.setattr(
        "app.api.v1.endpoints.work_orders.get_settings",
        lambda: _FakeSettingsWithRevenueStatuses(),
    )

    response = client.get(f"{LIST_URL}/summary/by-status", headers=auth_headers)

    assert response.status_code == 200
    items = {item["status"]: item for item in response.json()["items"]}
    assert set(items) == {"Закрыт", "Отказ"}
    assert items["Закрыт"]["work_order_count"] == 1
    assert items["Отказ"]["work_order_count"] == 2
    assert items["Отказ"]["total_amount"] == "700.00"


def test_trend_summary_daily_granularity_for_a_one_month_span(
    client, db_session, auth_headers
) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-DAY-1",
            amount=Decimal("100.00"),
            closed_date=datetime(2026, 6, 5, 9, 0, 0),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-DAY-2",
            amount=Decimal("50.00"),
            closed_date=datetime(2026, 6, 5, 15, 0, 0),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-DAY-3",
            amount=Decimal("200.00"),
            closed_date=datetime(2026, 6, 6, 9, 0, 0),
        )
    )
    db_session.commit()

    response = client.get(
        f"{LIST_URL}/summary/trend",
        headers=auth_headers,
        params={"date_from": "2026-06-01T00:00:00", "date_to": "2026-07-01T00:00:00"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["granularity"] == "day"
    items = {item["period"]: item for item in body["items"]}
    assert items["2026-06-05"]["work_order_count"] == 2
    assert items["2026-06-05"]["total_amount"] == "150.00"
    assert items["2026-06-06"]["total_amount"] == "200.00"


def test_trend_summary_monthly_granularity_for_a_long_span(
    client, db_session, auth_headers
) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-JAN", amount=Decimal("100.00"), closed_date=datetime(2026, 1, 5)
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-JUN", amount=Decimal("200.00"), closed_date=datetime(2026, 6, 5)
        )
    )
    db_session.commit()

    response = client.get(
        f"{LIST_URL}/summary/trend",
        headers=auth_headers,
        params={"date_from": "2026-01-01T00:00:00", "date_to": "2026-07-01T00:00:00"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["granularity"] == "month"
    # Zero-filled: Jan and Jun have work orders, Feb-May don't but still
    # appear as 0-count buckets so the series stays gap-free.
    items = {item["period"]: item for item in body["items"]}
    assert set(items) == {
        "2026-01-01",
        "2026-02-01",
        "2026-03-01",
        "2026-04-01",
        "2026-05-01",
        "2026-06-01",
    }
    assert items["2026-01-01"]["total_amount"] == "100.00"
    assert items["2026-06-01"]["total_amount"] == "200.00"
    assert items["2026-03-01"]["work_order_count"] == 0
    assert items["2026-03-01"]["total_amount"] == "0"


def test_trend_summary_granularity_can_be_overridden(client, db_session, auth_headers) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-OVERRIDE",
            amount=Decimal("100.00"),
            closed_date=datetime(2026, 6, 5),
        )
    )
    db_session.commit()

    response = client.get(
        f"{LIST_URL}/summary/trend",
        headers=auth_headers,
        params={
            "date_from": "2026-06-01T00:00:00",
            "date_to": "2026-07-01T00:00:00",
            "granularity": "week",
        },
    )

    assert response.status_code == 200
    assert response.json()["granularity"] == "week"


def test_payment_trend_sums_real_payment_events_by_date(client, db_session, auth_headers) -> None:
    """Sourced from work_order_payment_events (real, dated payment
    movements - see models/work_order_payment_event.py), not a diff of
    periodic balance snapshots."""
    work_order = _make_work_order(external_number="WO-PAY-EVENT")
    db_session.add(work_order)
    db_session.commit()
    db_session.add(
        WorkOrderPaymentEvent(
            work_order_id=work_order.id,
            paid_at=datetime(2026, 6, 5, 14, 5, 21),
            amount=Decimal("6000.00"),
            source_document_id="11111111-1111-1111-1111-111111111111",
            source_document_type="Чек на оплату",
            source_document_number="ЭП00000251",
        )
    )
    db_session.commit()

    response = client.get(
        PAYMENT_TREND_URL,
        headers=auth_headers,
        params={"date_from": "2026-06-01T00:00:00", "date_to": "2026-06-10T00:00:00"},
    )

    assert response.status_code == 200
    items = {item["period"]: item for item in response.json()["items"]}
    assert items["2026-06-05"]["total_amount"] == "6000.00"


def test_payment_trend_sums_multiple_events_in_the_same_bucket(
    client, db_session, auth_headers
) -> None:
    work_order = _make_work_order(external_number="WO-PAY-MULTI")
    db_session.add(work_order)
    db_session.commit()
    db_session.add_all(
        [
            WorkOrderPaymentEvent(
                work_order_id=work_order.id,
                paid_at=datetime(2026, 6, 5, 10, 0, 0),
                amount=Decimal("4000.00"),
                source_document_id="22222222-2222-2222-2222-222222222222",
            ),
            WorkOrderPaymentEvent(
                work_order_id=work_order.id,
                paid_at=datetime(2026, 6, 5, 16, 0, 0),
                amount=Decimal("2000.00"),
                source_document_id="33333333-3333-3333-3333-333333333333",
            ),
            WorkOrderPaymentEvent(
                work_order_id=work_order.id,
                paid_at=datetime(2026, 6, 7, 9, 0, 0),
                amount=Decimal("1000.00"),
                source_document_id="44444444-4444-4444-4444-444444444444",
            ),
        ]
    )
    db_session.commit()

    response = client.get(
        PAYMENT_TREND_URL,
        headers=auth_headers,
        params={"date_from": "2026-06-01T00:00:00", "date_to": "2026-06-10T00:00:00"},
    )

    assert response.status_code == 200
    items = {item["period"]: item for item in response.json()["items"]}
    assert items["2026-06-05"]["total_amount"] == "6000.00"
    assert items["2026-06-07"]["total_amount"] == "1000.00"


def test_payment_trend_filters_by_department(client, db_session, auth_headers) -> None:
    kuzovnoy = _make_work_order(external_number="WO-PAY-DEPT-1", department="Кузовной цех")
    malyarny = _make_work_order(external_number="WO-PAY-DEPT-2", department="Малярный цех")
    db_session.add_all([kuzovnoy, malyarny])
    db_session.commit()
    db_session.add_all(
        [
            WorkOrderPaymentEvent(
                work_order_id=kuzovnoy.id,
                paid_at=datetime(2026, 6, 6, 10, 0, 0),
                amount=Decimal("5000.00"),
                source_document_id="55555555-5555-5555-5555-555555555555",
            ),
            WorkOrderPaymentEvent(
                work_order_id=malyarny.id,
                paid_at=datetime(2026, 6, 6, 10, 0, 0),
                amount=Decimal("3000.00"),
                source_document_id="66666666-6666-6666-6666-666666666666",
            ),
        ]
    )
    db_session.commit()

    response = client.get(
        PAYMENT_TREND_URL,
        headers=auth_headers,
        params={
            "date_from": "2026-06-01T00:00:00",
            "date_to": "2026-06-10T00:00:00",
            "departments": "Кузовной цех",
        },
    )

    assert response.status_code == 200
    items = {item["period"]: item for item in response.json()["items"]}
    assert items["2026-06-06"]["total_amount"] == "5000.00"


def test_status_summary_filters_by_document_date(client, db_session, auth_headers) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-JUNE",
            status="Заявка",
            document_date=datetime(2026, 6, 10),
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-JULY",
            status="Заявка",
            document_date=datetime(2026, 7, 10),
        )
    )
    db_session.commit()

    response = client.get(
        f"{LIST_URL}/summary/by-status",
        headers=auth_headers,
        params={"date_from": "2026-07-01T00:00:00", "date_to": "2026-08-01T00:00:00"},
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["work_order_count"] == 1


SETTINGS_URL = "/api/v1/settings"


def _set_exclude_internal_orders(client, auth_headers, value: bool) -> None:
    _set_order_exclusion(client, auth_headers, "internal" if value else "none")


def _set_order_exclusion(
    client, auth_headers, mode: str, insurance_repair_type: str | None = None
) -> None:
    client.put(
        SETTINGS_URL,
        headers=auth_headers,
        json={
            "insurance_repair_type": insurance_repair_type,
            "exclude_internal_insurance": False,
            "order_exclusion_mode": mode,
        },
    )


def test_list_work_orders_includes_is_internal_field(client, db_session, auth_headers) -> None:
    db_session.add(_make_work_order(external_number="WO-INTERNAL", is_internal=True))
    db_session.add(_make_work_order(external_number="WO-EXTERNAL", is_internal=False))
    db_session.commit()

    response = client.get(LIST_URL, headers=auth_headers)

    assert response.status_code == 200
    by_number = {item["external_number"]: item for item in response.json()["items"]}
    assert by_number["WO-INTERNAL"]["is_internal"] is True
    assert by_number["WO-EXTERNAL"]["is_internal"] is False


def test_list_work_orders_is_not_affected_by_exclude_internal_orders_setting(
    client, db_session, auth_headers
) -> None:
    """The "Специфика PanMotors" exclusion is dashboard-only (per spec) -
    the work orders list always shows internal orders, with its own
    independent client-side filter instead."""
    db_session.add(_make_work_order(external_number="WO-INTERNAL", is_internal=True))
    db_session.commit()
    _set_exclude_internal_orders(client, auth_headers, True)

    response = client.get(LIST_URL, headers=auth_headers)

    assert response.status_code == 200
    numbers = {item["external_number"] for item in response.json()["items"]}
    assert "WO-INTERNAL" in numbers


def test_monthly_summary_excludes_internal_when_setting_is_on(
    client, db_session, auth_headers
) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-EXT",
            document_date=datetime(2026, 6, 5),
            closed_date=datetime(2026, 6, 5),
            amount=Decimal("100.00"),
            is_internal=False,
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-INT",
            document_date=datetime(2026, 6, 6),
            closed_date=datetime(2026, 6, 6),
            amount=Decimal("500.00"),
            is_internal=True,
        )
    )
    db_session.commit()
    _set_exclude_internal_orders(client, auth_headers, True)

    response = client.get(SUMMARY_URL, headers=auth_headers)

    assert response.status_code == 200
    items = {item["month"]: item for item in response.json()["items"]}
    assert items["2026-06"]["work_order_count"] == 1
    assert items["2026-06"]["total_amount"] == "100.00"


def _external_vs_insurance_vs_internal(db_session) -> None:
    """Three closed June orders: a normal one, an internal one, an insurance one."""
    for number, amount, extra in (
        ("WO-EXT", "100.00", dict(repair_type="Текущий", is_internal=False)),
        ("WO-INT", "500.00", dict(repair_type="Текущий", is_internal=True)),
        ("WO-INS", "7000.00", dict(repair_type="Страховой", is_internal=False)),
    ):
        db_session.add(
            _make_work_order(
                external_number=number,
                document_date=datetime(2026, 6, 5),
                closed_date=datetime(2026, 6, 5),
                amount=Decimal(amount),
                **extra,
            )
        )
    db_session.commit()


def _june(client, auth_headers) -> dict:
    items = {
        item["month"]: item
        for item in client.get(SUMMARY_URL, headers=auth_headers).json()["items"]
    }
    return items["2026-06"]


def test_monthly_summary_exclusion_modes(client, db_session, auth_headers) -> None:
    _external_vs_insurance_vs_internal(db_session)

    _set_order_exclusion(client, auth_headers, "none")
    assert _june(client, auth_headers)["total_amount"] == "7600.00"  # nothing excluded

    _set_order_exclusion(client, auth_headers, "internal")
    assert _june(client, auth_headers)["total_amount"] == "7100.00"  # without WO-INT

    # "Внешние": the insurance repair type is left out (internal ones stay).
    _set_order_exclusion(client, auth_headers, "external", insurance_repair_type="Страховой")
    june = _june(client, auth_headers)
    assert (june["work_order_count"], june["total_amount"]) == (2, "600.00")


def test_external_mode_excludes_nothing_until_the_insurance_type_is_set(
    client, db_session, auth_headers
) -> None:
    _external_vs_insurance_vs_internal(db_session)
    _set_order_exclusion(client, auth_headers, "external", insurance_repair_type=None)
    assert _june(client, auth_headers)["total_amount"] == "7600.00"


def test_monthly_summary_includes_internal_when_setting_is_off(
    client, db_session, auth_headers
) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-EXT",
            document_date=datetime(2026, 6, 5),
            closed_date=datetime(2026, 6, 5),
            amount=Decimal("100.00"),
            is_internal=False,
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-INT",
            document_date=datetime(2026, 6, 6),
            closed_date=datetime(2026, 6, 6),
            amount=Decimal("500.00"),
            is_internal=True,
        )
    )
    db_session.commit()
    _set_exclude_internal_orders(client, auth_headers, False)

    response = client.get(SUMMARY_URL, headers=auth_headers)

    assert response.status_code == 200
    items = {item["month"]: item for item in response.json()["items"]}
    assert items["2026-06"]["work_order_count"] == 2
    assert items["2026-06"]["total_amount"] == "600.00"


def test_revenue_paid_summary_excludes_internal_when_setting_is_on(
    client, db_session, auth_headers
) -> None:
    external = _make_work_order(
        external_number="WO-EXT",
        document_date=datetime(2026, 6, 5),
        closed_date=datetime(2026, 6, 5),
        amount=Decimal("100.00"),
        is_internal=False,
    )
    db_session.add(external)
    db_session.flush()
    db_session.add(
        WorkOrderPaymentEvent(
            work_order_id=external.id,
            paid_at=datetime(2026, 6, 6),
            amount=Decimal("100.00"),
            source_document_id="pay-ext",
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-INT",
            document_date=datetime(2026, 6, 6),
            closed_date=datetime(2026, 6, 6),
            amount=Decimal("500.00"),
            paid_amount=Decimal("500.00"),
            is_internal=True,
        )
    )
    db_session.commit()
    _set_exclude_internal_orders(client, auth_headers, True)

    response = client.get("/api/v1/work-orders/summary/revenue-paid", headers=auth_headers)

    assert response.status_code == 200
    assert response.json()["total_amount"] == "100.00"


def test_status_summary_excludes_internal_when_setting_is_on(
    client, db_session, auth_headers
) -> None:
    db_session.add(_make_work_order(external_number="WO-EXT", status="Заявка", is_internal=False))
    db_session.add(_make_work_order(external_number="WO-INT", status="Заявка", is_internal=True))
    db_session.commit()
    _set_exclude_internal_orders(client, auth_headers, True)

    response = client.get(f"{LIST_URL}/summary/by-status", headers=auth_headers)

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["work_order_count"] == 1


def test_department_summary_excludes_internal_when_setting_is_on(
    client, db_session, auth_headers
) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-EXT",
            department="Кузовной цех",
            closed_date=datetime(2026, 6, 5),
            amount=Decimal("100.00"),
            is_internal=False,
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-INT",
            department="Кузовной цех",
            closed_date=datetime(2026, 6, 6),
            amount=Decimal("900.00"),
            is_internal=True,
        )
    )
    db_session.commit()
    _set_exclude_internal_orders(client, auth_headers, True)

    response = client.get(f"{LIST_URL}/summary/by-department", headers=auth_headers)

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["total_amount"] == "100.00"


def test_payment_department_summary_excludes_internal_when_setting_is_on(
    client, db_session, auth_headers
) -> None:
    external = _make_work_order(
        external_number="WO-EXT", department="Кузовной цех", is_internal=False
    )
    internal = _make_work_order(
        external_number="WO-INT", department="Кузовной цех", is_internal=True
    )
    db_session.add_all([external, internal])
    db_session.commit()
    db_session.add_all(
        [
            WorkOrderPaymentEvent(
                work_order_id=external.id,
                paid_at=datetime(2026, 6, 5, 10, 0, 0),
                amount=Decimal("100.00"),
                source_document_id="11111111-1111-1111-1111-111111111111",
            ),
            WorkOrderPaymentEvent(
                work_order_id=internal.id,
                paid_at=datetime(2026, 6, 6, 10, 0, 0),
                amount=Decimal("900.00"),
                source_document_id="22222222-2222-2222-2222-222222222222",
            ),
        ]
    )
    db_session.commit()
    _set_exclude_internal_orders(client, auth_headers, True)

    response = client.get(f"{LIST_URL}/summary/payment-by-department", headers=auth_headers)

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["total_amount"] == "100.00"


def test_payment_trend_excludes_internal_when_setting_is_on(
    client, db_session, auth_headers
) -> None:
    external = _make_work_order(external_number="WO-EXT", is_internal=False)
    internal = _make_work_order(external_number="WO-INT", is_internal=True)
    db_session.add_all([external, internal])
    db_session.commit()
    db_session.add_all(
        [
            WorkOrderPaymentEvent(
                work_order_id=external.id,
                paid_at=datetime(2026, 6, 5, 10, 0, 0),
                amount=Decimal("100.00"),
                source_document_id="33333333-3333-3333-3333-333333333333",
            ),
            WorkOrderPaymentEvent(
                work_order_id=internal.id,
                paid_at=datetime(2026, 6, 5, 11, 0, 0),
                amount=Decimal("900.00"),
                source_document_id="44444444-4444-4444-4444-444444444444",
            ),
        ]
    )
    db_session.commit()
    _set_exclude_internal_orders(client, auth_headers, True)

    response = client.get(
        PAYMENT_TREND_URL,
        headers=auth_headers,
        params={"date_from": "2026-06-01T00:00:00", "date_to": "2026-06-08T00:00:00"},
    )

    assert response.status_code == 200
    total = sum(Decimal(item["total_amount"]) for item in response.json()["items"])
    assert total == Decimal("100.00")


def test_trend_summary_excludes_internal_when_setting_is_on(
    client, db_session, auth_headers
) -> None:
    db_session.add(
        _make_work_order(
            external_number="WO-EXT",
            document_date=datetime(2026, 6, 5),
            closed_date=datetime(2026, 6, 5),
            amount=Decimal("100.00"),
            is_internal=False,
        )
    )
    db_session.add(
        _make_work_order(
            external_number="WO-INT",
            document_date=datetime(2026, 6, 5),
            closed_date=datetime(2026, 6, 5),
            amount=Decimal("900.00"),
            is_internal=True,
        )
    )
    db_session.commit()
    _set_exclude_internal_orders(client, auth_headers, True)

    response = client.get(
        "/api/v1/work-orders/summary/trend",
        headers=auth_headers,
        params={"date_from": "2026-06-01T00:00:00", "date_to": "2026-06-08T00:00:00"},
    )

    assert response.status_code == 200
    total = sum(Decimal(item["total_amount"]) for item in response.json()["items"])
    assert total == Decimal("100.00")


def test_revenue_summaries_exclude_warranty_repair_types(client, db_session, auth_headers) -> None:
    """Гарантийные виды ремонта (Settings -> Общие) are not revenue: the
    monthly tile, the paid share, the by-department chart and the trend all
    skip them; an order with no repair type stays in."""
    client.put(
        SETTINGS_URL,
        headers=auth_headers,
        json={"warranty_repair_types": ["Гарантийный"]},
    )
    for number, repair_type, amount in (
        ("WO-CURRENT", "Текущий", "100.00"),
        ("WO-NONE", None, "10.00"),
        ("WO-WARRANTY", "Гарантийный", "5000.00"),
    ):
        order = _make_work_order(
            external_number=number,
            department="Кузовной цех",
            repair_type=repair_type,
            amount=Decimal(amount),
            paid_amount=Decimal(amount),
            status="Закрыт",
            closed_date=datetime(2026, 6, 5, 12),
        )
        db_session.add(order)
        db_session.flush()
        db_session.add(
            WorkOrderPaymentEvent(
                work_order_id=order.id,
                paid_at=datetime(2026, 6, 6),
                amount=Decimal(amount),
                source_document_id=f"pay-{number}",
            )
        )
    db_session.commit()
    period = {"date_from": "2026-06-01", "date_to": "2026-07-01"}

    monthly = client.get(SUMMARY_URL, headers=auth_headers, params=period).json()["items"]
    by_dept = client.get(
        "/api/v1/work-orders/summary/by-department", headers=auth_headers, params=period
    ).json()["items"]
    paid = client.get(
        "/api/v1/work-orders/summary/revenue-paid", headers=auth_headers, params=period
    ).json()
    trend = client.get(
        "/api/v1/work-orders/summary/trend", headers=auth_headers, params=period
    ).json()["items"]

    assert monthly[0]["total_amount"] == "110.00"
    assert monthly[0]["work_order_count"] == 2
    assert by_dept[0]["total_amount"] == "110.00"
    assert Decimal(paid["total_amount"]) == Decimal("110.00")
    assert sum(Decimal(item["total_amount"]) for item in trend) == Decimal("110.00")


def test_only_revenue_list_matches_the_revenue_figure(client, db_session, auth_headers) -> None:
    """The dashboard tile's link (only_revenue) lists exactly the orders that
    make up the figure: closed, not Гарантийный/Виртуальный."""
    client.put(
        SETTINGS_URL,
        headers=auth_headers,
        json={"warranty_repair_types": ["Гарантийный"], "virtual_repair_types": ["Виртуальный"]},
    )
    for number, repair_type, closed in (
        ("WO-CURRENT", "Текущий", datetime(2026, 6, 5, 12)),
        ("WO-NONE", None, datetime(2026, 6, 5, 12)),
        ("WO-WARRANTY", "Гарантийный", datetime(2026, 6, 5, 12)),
        ("WO-VIRTUAL", "Виртуальный", datetime(2026, 6, 5, 12)),
        ("WO-OPEN", "Текущий", None),
    ):
        db_session.add(
            _make_work_order(
                external_number=number,
                repair_type=repair_type,
                status="Закрыт" if closed else "В работе",
                closed_date=closed,
            )
        )
    db_session.commit()

    everything = client.get(LIST_URL, headers=auth_headers).json()["total"]
    revenue = client.get(LIST_URL, headers=auth_headers, params={"only_revenue": "true"}).json()

    assert everything == 5
    assert sorted(item["external_number"] for item in revenue["items"]) == [
        "WO-CURRENT",
        "WO-NONE",
    ]


def test_paid_amount_and_percent_come_from_linked_payments_else_from_1c(
    client, db_session, auth_headers
) -> None:
    """ПМ00000009-like: 1C sent paid 0 / 0%, but a payment is linked to the order - the list
    and the card show the payments' sum and percent. An order with no linked payments is unpaid
    whatever 1C sent (2026-12-26); only warranty orders keep the 1C figures, internal ones show
    nothing (they are paid through the external orders)."""
    paid_in_system = _make_work_order(
        external_number="WO-LINKED",
        amount=Decimal("100000.00"),
        paid_amount=Decimal("0"),
        debt_amount=Decimal("100000.00"),
        payment_percent=Decimal("0"),
    )
    only_1c = _make_work_order(
        external_number="WO-ONLY-1C",
        amount=Decimal("100000.00"),
        paid_amount=Decimal("30000.00"),
        debt_amount=Decimal("70000.00"),
        payment_percent=Decimal("30"),
    )
    warranty = _make_work_order(
        external_number="WO-WARRANTY",
        amount=Decimal("100000.00"),
        paid_amount=Decimal("100000.00"),
        debt_amount=Decimal("0"),
        payment_percent=Decimal("100"),
        repair_type="Гарантийный",
    )
    internal = _make_work_order(
        external_number="WO-INTERNAL",
        amount=Decimal("100000.00"),
        paid_amount=Decimal("100000.00"),
        debt_amount=Decimal("0"),
        payment_percent=Decimal("100"),
        is_internal=True,
    )
    db_session.add_all([paid_in_system, only_1c, warranty, internal])
    db_session.commit()
    db_session.add(
        WorkOrderPaymentEvent(
            work_order_id=paid_in_system.id,
            paid_at=datetime(2026, 3, 1, 20, 59, 59),
            amount=Decimal("80000.00"),
            source_document_id="22222222-2222-2222-2222-222222222222",
            source_document_type="Банковская выписка",
            source_document_number="ПМ00000038",
        )
    )
    db_session.commit()

    items = {
        item["external_number"]: item
        for item in client.get(LIST_URL, headers=auth_headers).json()["items"]
    }
    assert items["WO-LINKED"]["paid_amount"] == "80000.00"
    assert items["WO-LINKED"]["debt_amount"] == "20000.00"
    assert items["WO-LINKED"]["payment_percent"] == "80.00"
    assert items["WO-ONLY-1C"]["paid_amount"] == "0"
    assert items["WO-ONLY-1C"]["debt_amount"] == "100000.00"
    assert items["WO-ONLY-1C"]["payment_percent"] == "0.00"
    assert items["WO-WARRANTY"]["paid_amount"] == "100000.00"
    assert items["WO-WARRANTY"]["debt_amount"] == "0.00"
    assert items["WO-WARRANTY"]["payment_percent"] == "100.00"
    assert items["WO-INTERNAL"]["paid_amount"] is None
    assert items["WO-INTERNAL"]["debt_amount"] is None
    assert items["WO-INTERNAL"]["payment_percent"] is None

    detail = client.get(f"{LIST_URL}/{paid_in_system.id}", headers=auth_headers).json()
    assert detail["paid_amount"] == "80000.00"
    assert detail["debt_amount"] == "20000.00"
    assert detail["payment_percent"] == "80.00"
    assert "payments_total" not in detail
