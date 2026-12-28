"""Бонус управляющего (Финансы -> Расчет бонусов -> Управляющий): денежная прибыль месяца и
доначисление поздних оплат прошлых месяцев по лестнице 100/75/50/25/0."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.models.cost_expense import CostExpense
from app.models.cost_item import CostItem
from app.models.department import Department
from app.models.work_order import WorkOrder
from app.models.work_order_payment_event import WorkOrderPaymentEvent
from app.models.workshop import Workshop
from app.models.workshop_source_department import WorkshopSourceDepartment
from app.services import cockpit_service, manager_bonus_service

NOW = datetime(2026, 9, 28, 12, 0, 0, tzinfo=UTC)


class _FakeSettings:
    revenue_statuses_list: list[str] = []


@pytest.fixture(autouse=True)
def _patch_settings(monkeypatch) -> None:
    monkeypatch.setattr(cockpit_service, "get_settings", lambda: _FakeSettings())


@pytest.fixture()
def workshop(db_session: Session) -> Workshop:
    dept = Department(name="Каховка")
    db_session.add(dept)
    db_session.commit()
    ws = Workshop(
        department_id=dept.id,
        workshop_type="Кузовной",
        posts_count=2,
        start_time="08:00:00",
        end_time="20:00:00",
        working_days=[0, 1, 2, 3, 4],
    )
    db_session.add(ws)
    db_session.flush()
    db_session.add(WorkshopSourceDepartment(workshop_id=ws.id, source_department="Кузов"))
    db_session.commit()
    return ws


def _order(db: Session, closed: datetime, amount: str = "100000") -> WorkOrder:
    order = WorkOrder(
        external_number=f"ЗН-{uuid.uuid4().hex[:6]}",
        source_system="alpha-auto",
        document_date=closed,
        created_date=closed,
        closed_date=closed,
        department="Кузов",
        amount=Decimal(amount),
        status="Закрыт",
        repair_type="Текущий",
        customer_name="Иванов И.",
        car_key="VIN-M",
    )
    db.add(order)
    db.commit()
    return order


def _pay(db: Session, order: WorkOrder, when: datetime, amount: str) -> None:
    db.add(
        WorkOrderPaymentEvent(
            work_order_id=order.id,
            amount=Decimal(amount),
            paid_at=when,
            source_document_id=uuid.uuid4().hex,
        )
    )
    db.commit()


def _calc(db: Session, month: int) -> dict:
    return manager_bonus_service.calculate_month(
        db, 2026, month, manager_bonus_service.default_config(), now=NOW
    )


def test_unpaid_order_lowers_the_cash_profit_of_its_month(db_session, workshop) -> None:
    _order(db_session, datetime(2026, 1, 15, 12, tzinfo=UTC))
    january = _calc(db_session, 1)
    assert (january["revenue"], january["unpaid"], january["cash_profit"]) == (
        100000.0,
        100000.0,
        0.0,
    )
    assert january["bonus"] == 0.0 and january["total"] == 120000.0  # только оклад


def test_late_payment_is_credited_by_a_ladder_100_75_50_25_0(db_session, workshop) -> None:
    order = _order(db_session, datetime(2026, 1, 15, 12, tzinfo=UTC))
    _pay(db_session, order, datetime(2026, 2, 10, 12, tzinfo=UTC), "10000")  # февраль: 100%
    _pay(db_session, order, datetime(2026, 3, 10, 12, tzinfo=UTC), "20000")  # март: 75%
    _pay(db_session, order, datetime(2026, 4, 10, 12, tzinfo=UTC), "20000")  # апрель: 50%
    _pay(db_session, order, datetime(2026, 5, 10, 12, tzinfo=UTC), "40000")  # май: 25%
    _pay(db_session, order, datetime(2026, 6, 10, 12, tzinfo=UTC), "10000")  # июнь: 0

    credited = {m: _calc(db_session, m)["late_credited"] for m in (2, 3, 4, 5, 6)}
    assert credited == {2: 10000.0, 3: 15000.0, 4: 10000.0, 5: 10000.0, 6: 0.0}

    march = _calc(db_session, 3)
    assert march["late_received"] == 20000.0
    assert march["base"] == march["cash_profit"] + 15000.0
    assert [r["lag"] for r in march["late_orders"]] == [2]
    assert march["late_orders"][0]["payments"] == 1


def test_payment_inside_the_month_of_closing_is_not_unpaid_and_not_credited(
    db_session, workshop
) -> None:
    order = _order(db_session, datetime(2026, 1, 15, 12, tzinfo=UTC))
    _pay(db_session, order, datetime(2026, 1, 20, 12, tzinfo=UTC), "100000")
    january = _calc(db_session, 1)
    assert january["unpaid"] == 0.0 and january["paid"] == 100000.0
    assert _calc(db_session, 2)["late_credited"] == 0.0


def test_bonus_is_ten_percent_of_a_positive_base_and_zero_for_a_negative_one(
    db_session, workshop
) -> None:
    order = _order(db_session, datetime(2026, 1, 15, 12, tzinfo=UTC), "1000000")
    _pay(db_session, order, datetime(2026, 1, 20, 12, tzinfo=UTC), "1000000")
    january = _calc(db_session, 1)
    assert january["base"] == 1000000.0
    assert (january["bonus"], january["total"]) == (100000.0, 220000.0)
    february = _calc(db_session, 2)  # ни выручки, ни расходов
    assert (february["base"], february["bonus"]) == (0.0, 0.0)


def test_calculator_defaults_average_the_months_and_take_debt_up_to_the_month_before(
    db_session, workshop
) -> None:
    """«Калькулятор»: выручка и расходы - среднее за месяц с 01.01.2026 по последний целый месяц,
    процент дебиторки - неоплаченная доля выручки за период без последнего месяца."""
    now = datetime(2026, 3, 28, 12, tzinfo=UTC)  # последний целый месяц - февраль
    paid_january = _order(db_session, datetime(2026, 1, 15, 12, tzinfo=UTC), "1000000")
    _pay(db_session, paid_january, datetime(2026, 1, 20, 12, tzinfo=UTC), "1000000")
    _order(db_session, datetime(2026, 1, 16, 12, tzinfo=UTC), "100000")  # долг 100 000
    _order(db_session, datetime(2026, 2, 10, 12, tzinfo=UTC), "900000")  # февраль не в окне долга

    parts, rent = CostItem(name="Себестоимость"), CostItem(name="Аренда")
    db_session.add_all([parts, rent])
    db_session.flush()
    for item, amount in ((parts, "600000"), (rent, "200000")):
        db_session.add(
            CostExpense(
                cost_item_id=item.id,
                workshop_id=workshop.id,
                year=2026,
                month=1,
                amount=Decimal(amount),
            )
        )
    db_session.commit()

    result = manager_bonus_service.calculator_defaults(
        db_session, manager_bonus_service.default_config(), now=now
    )

    assert (result["salary"], result["rate"]) == (120000.0, 10.0)
    assert (result["period_to"], result["debt_period_to"], result["months"]) == (
        "Февраль 2026",
        "Январь 2026",
        2,
    )
    [shop] = result["workshops"]
    assert shop["revenue"] == 1000000.0  # (1 100 000 + 900 000) / 2
    assert shop["debt_percent"] == 9.09  # 100 000 / 1 100 000
    # за два месяца: 600 000 (себестоимость растёт с выручкой) + 200 000 (аренда постоянная)
    assert shop["expenses"] == 400000.0
    assert (shop["variable_expenses"], shop["fixed_expenses"]) == (300000.0, 100000.0)
