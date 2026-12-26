"""Бонусный фонд (Финансы, 2026-12-23): a copy of the Бюджеты page with its own plan. The grid is
budget_service's (tested in test_budget_service.py); these tests cover what is new: the plan is
stored separately from the budget's, and the API round-trips it.
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.models.department import Department
from app.models.workshop import Workshop
from app.models.workshop_source_department import WorkshopSourceDepartment
from app.services import bonus_fund_service, budget_service, cockpit_service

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
        workshop_type="Слесарный",
        posts_count=2,
        start_time="08:00:00",
        end_time="20:00:00",
        working_days=[0, 1, 2, 3, 4],
    )
    db_session.add(ws)
    db_session.flush()
    db_session.add(
        WorkshopSourceDepartment(workshop_id=ws.id, source_department="Слесарный цех_(ИП Пан)")
    )
    db_session.commit()
    db_session.refresh(ws)
    return ws


def test_bonus_fund_year_has_the_same_grid_as_the_budget(
    db_session: Session, workshop: Workshop
) -> None:
    rows = bonus_fund_service.get_bonus_fund_year(db_session, 2026, now=NOW)
    assert len(rows) == 1
    assert [m.month for m in rows[0].months] == list(range(1, 13))


def test_bonus_fund_plan_is_stored_separately_from_the_budget_plan(
    db_session: Session, workshop: Workshop
) -> None:
    bonus_fund_service.set_bonus_fund_value(
        db_session,
        workshop_id=workshop.id,
        year=2026,
        month=9,
        field="plan_revenue",
        value=Decimal("1500000"),
    )

    bonus = bonus_fund_service.get_bonus_fund_year(db_session, 2026, now=NOW)
    budget = budget_service.get_budget_year(db_session, 2026, now=NOW)

    assert bonus[0].months[8].plan_revenue == Decimal("1500000")
    assert budget[0].months[8].plan_revenue == Decimal("0")  # у «Бюджетов» план не тронут

    budget_service.set_budget_value(
        db_session,
        workshop_id=workshop.id,
        year=2026,
        month=9,
        field="plan_revenue",
        value=Decimal("700000"),
    )
    bonus_again = bonus_fund_service.get_bonus_fund_year(db_session, 2026, now=NOW)
    assert bonus_again[0].months[8].plan_revenue == Decimal("1500000")  # и наоборот


def test_bonus_fund_rejects_non_editable_fields(db_session: Session, workshop: Workshop) -> None:
    with pytest.raises(ValueError):
        bonus_fund_service.set_bonus_fund_value(
            db_session,
            workshop_id=workshop.id,
            year=2026,
            month=9,
            field="expenses",
            value=Decimal("1"),
        )


def test_bonus_fund_api_round_trips_the_plan(client, db_session, auth_headers, workshop) -> None:
    body = {
        "workshop_id": str(workshop.id),
        "year": 2026,
        "month": 3,
        "field": "plan_revenue",
        "value": "250000",
    }
    assert client.put("/api/v1/bonus-fund", json=body, headers=auth_headers).status_code == 204

    bonus = client.get("/api/v1/bonus-fund", params={"year": 2026}, headers=auth_headers).json()
    budget = client.get("/api/v1/budget", params={"year": 2026}, headers=auth_headers).json()

    assert bonus["workshops"][0]["months"][2]["plan_revenue"] in ("250000", "250000.00")
    assert Decimal(budget["workshops"][0]["months"][2]["plan_revenue"]) == 0

    bad = {**body, "field": "expenses"}
    assert client.put("/api/v1/bonus-fund", json=bad, headers=auth_headers).status_code == 422
    assert client.get("/api/v1/bonus-fund", params={"year": 2026}).status_code in (401, 403)


# ---- Бонусный фонд: привязка внутренних ЗН к внешним и расчёт (2026-12-23) -----------------

import uuid  # noqa: E402
from datetime import timedelta  # noqa: E402

from app.models.work_order import WorkOrder  # noqa: E402
from app.models.work_order_payment_event import WorkOrderPaymentEvent  # noqa: E402
from app.services.bonus_fund_service import (  # noqa: E402
    LinkRow,
    internal_paid,
    link_internal_orders,
    unpaid_by_internal_order,
)

D0 = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)


def _row(number: str, created_days: int, closed_days: int | None = None, *, paid: bool = False):
    created = D0 + timedelta(days=created_days)
    closed = None if closed_days is None else D0 + timedelta(days=closed_days)
    amount = Decimal("1000")
    return LinkRow(uuid.uuid4(), number, created, closed, amount, amount if paid else Decimal(0))


def _linked(links: dict, internal: LinkRow) -> list[str]:
    return [e.number for e in links[internal.id]]


def test_mazda_internal_orders_follow_the_closing_of_the_closed_external_orders() -> None:
    """MAZDA CX-5: ПМ125 закрыт 05.08 -> к нему СЛ158 (март) и СЛ313 (28.07), к ПМ199 - СЛ398."""
    pm125 = _row("ПМ00000125", 0, 157, paid=True)
    pm199 = _row("ПМ00000199", 254, 268, paid=True)
    sl158, sl313, sl398 = _row("СЛ158", 1), _row("СЛ313", 149), _row("СЛ398", 237)
    links = link_internal_orders([sl398, sl158, sl313], [pm199, pm125])
    assert _linked(links, sl158) == ["ПМ00000125"]
    assert _linked(links, sl313) == ["ПМ00000125"]
    assert _linked(links, sl398) == ["ПМ00000199"]


def test_open_external_orders_are_paired_with_internal_ones_in_order() -> None:
    """FORD EXPLORER: два внутренних, два незакрытых внешних - каждый внутренний к своему."""
    first, second = _row("ПМ195", 2, paid=True), _row("ПМ196", 2, paid=False)
    internal_a, internal_b = _row("ЭПЭП3208", 2), _row("ЭПЭП3264", 29)
    links = link_internal_orders([internal_b, internal_a], [second, first])
    assert _linked(links, internal_a) == ["ПМ195"]
    assert _linked(links, internal_b) == ["ПМ196"]
    assert internal_paid(links[internal_a.id]) is True
    assert internal_paid(links[internal_b.id]) is False


def test_one_internal_order_waits_for_all_open_external_orders() -> None:
    """INFINITI QX60: один внутренний и два внешних - внутренний оплачен, когда оплачены ОБА."""
    paid, unpaid = _row("КХ898", 8, paid=True), _row("ПМ198", 8, paid=False)
    internal = _row("ЭПЭП3223", 8)
    links = link_internal_orders([internal], [unpaid, paid])
    assert sorted(_linked(links, internal)) == ["КХ898", "ПМ198"]
    assert internal_paid(links[internal.id]) is False
    object.__setattr__(unpaid, "paid", unpaid.amount)
    assert internal_paid(links[internal.id]) is True


def test_external_payment_that_covers_the_internal_orders_makes_them_paid() -> None:
    """Внутренние на 150 тыс., внешний на 200 тыс. оплачен на 180 тыс. - внутренние оплачены."""
    day = datetime(2026, 9, 1, tzinfo=UTC)

    def row(number, amount, paid=0, closed=None):
        return LinkRow(uuid.uuid4(), number, day, closed, Decimal(amount), Decimal(paid))

    a, b = row("СЛ1", 100000), row("СЛ2", 50000)
    external = row("ПМ1", 200000, 180000, day)
    unpaid = unpaid_by_internal_order([a, b], link_internal_orders([a, b], [external]))
    assert unpaid[a.id] == 0 and unpaid[b.id] == 0
    # оплата меньше суммы внутренних - недостающее делится пропорционально суммам
    short = row("ПМ2", 200000, 90000, day)
    unpaid = unpaid_by_internal_order([a, b], link_internal_orders([a, b], [short]))
    assert unpaid[a.id] + unpaid[b.id] == Decimal("60000")
    assert unpaid[a.id] == Decimal("40000") and unpaid[b.id] == Decimal("20000")
    # нет внешнего - не оплачен целиком; отказной внешний денег не даёт
    assert unpaid_by_internal_order([a], link_internal_orders([a], []))[a.id] == Decimal("100000")
    refused = LinkRow(uuid.uuid4(), "ПМ3", day, day, Decimal(0), Decimal(0), refused=True)
    assert unpaid_by_internal_order([a], link_internal_orders([a], [refused]))[a.id] == Decimal(
        "100000"
    )


def test_internal_order_without_an_external_one_has_nothing_to_wait_for() -> None:
    internal = _row("СЛ289", 5)
    links = link_internal_orders([internal], [])
    assert links[internal.id] == [] and internal_paid(links[internal.id]) is None


def test_internal_order_created_after_the_last_external_one_closed_takes_the_last_one() -> None:
    """ПС00008937: позже внешних нет - привязываем к последнему из бывших."""
    late = _row("ПС8937", 100)
    first, last = _row("ПМ41", 0, 20, paid=True), _row("ПМ42", 5, 50, paid=True)
    links = link_internal_orders([late], [first, last])
    assert _linked(links, late) == ["ПМ42"]


def test_a_refused_external_order_is_waited_for_only_when_it_is_the_only_one() -> None:
    """ЭПЭП002624: единственный внешний в «Отказе» - внутренний в выручке, оплаты не будет."""
    internal = _row("ЭПЭП2624", 10)
    refused = LinkRow(uuid.uuid4(), "ПМ112", D0, None, Decimal("0"), Decimal("0"), refused=True)
    links = link_internal_orders([internal], [refused])
    assert _linked(links, internal) == ["ПМ112"]
    assert internal_paid(links[internal.id]) is False  # у отказного сумма 0, но он НЕ «оплачен»
    real = _row("ПМ300", 5, paid=True)
    assert _linked(link_internal_orders([internal], [refused, real]), internal) == ["ПМ300"]


def _bonus_workshop(db_session: Session) -> Workshop:
    dept = Department(name="Кузовной")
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


def _order(**kw) -> WorkOrder:
    defaults = dict(
        external_number=f"WO-{uuid.uuid4().hex[:8]}",
        source_system="alpha-auto",
        document_date=datetime(2026, 9, 1, 10, tzinfo=UTC),
        created_date=datetime(2026, 9, 1, 10, tzinfo=UTC),
        department="Кузов",
        amount=Decimal("1000"),
        car_key="VIN1",
        status="Закрыт",
    )
    defaults.update(kw)
    return WorkOrder(**defaults)


def test_bonus_fund_counts_internal_orders_as_insurance_revenue(db_session: Session) -> None:
    """Страховые = внутренние закрытые за месяц; внешние нигде не учитываются; оплата и долг - по
    связанному внешнему; «Оплаты» - в месяц закрытия внутреннего."""
    from app.services.settings_service import get_app_settings

    _bonus_workshop(db_session)
    get_app_settings(db_session).insurance_repair_type = "Страховой"
    closed = datetime(2026, 9, 15, 12, tzinfo=UTC)
    external_paid = _order(
        repair_type="Страховой",
        amount=Decimal("50000"),
        paid_amount=Decimal("50000"),
        car_key="VIN-PAID",
        closed_date=closed,
    )
    external_unpaid = _order(
        repair_type="Страховой", amount=Decimal("30000"), car_key="VIN-DEBT", closed_date=closed
    )
    paid_internal = _order(
        repair_type="Текущий", is_internal=True, amount=Decimal("4000"),
        car_key="VIN-PAID", closed_date=closed + timedelta(days=1),
    )  # fmt: skip
    debt_internal = _order(
        repair_type="Текущий", is_internal=True, amount=Decimal("2500"),
        car_key="VIN-DEBT", closed_date=closed + timedelta(days=1),
    )  # fmt: skip
    db_session.add_all([external_paid, external_unpaid, paid_internal, debt_internal])
    db_session.flush()
    db_session.add(
        WorkOrderPaymentEvent(
            work_order_id=external_paid.id,
            amount=Decimal("50000"),
            paid_at=datetime(2026, 9, 20, tzinfo=UTC),
            source_document_id="pay-ext",
        )
    )
    db_session.commit()
    now = datetime(2026, 9, 28, 12, tzinfo=UTC)

    september = bonus_fund_service.get_bonus_fund_year(db_session, 2026, now=now)[0].months[8]

    assert september.fact_revenue_insurance == Decimal("6500")  # 4000 + 2500, а не 80000
    assert september.fact_revenue == Decimal("6500")
    assert september.revenue_paid == Decimal("4000")  # внешний оплачен -> внутренний оплачен
    assert september.revenue_unpaid == Decimal("2500")  # внешний не оплачен -> «Без оплат»
    assert september.payments == Decimal("4000")  # деньги внешнего (50000) в «Оплаты» не идут
    assert september.money == Decimal("4000")
    # клик по цифре: те же заказ-наряды, из которых сложилась сумма
    from sqlalchemy import select

    def listed(kind: str) -> set[str]:
        filters = bonus_fund_service.fact_order_filters(
            db_session, year=2026, month=9, kind=kind, now=now
        )
        return set(db_session.scalars(select(WorkOrder.external_number).where(*filters)))

    assert listed("insurance") == {paid_internal.external_number, debt_internal.external_number}
    assert listed("unpaid") == {debt_internal.external_number}
    assert listed("paid") == {paid_internal.external_number}  # клик по «Оплачено»
    assert listed("all") == listed("insurance")
    assert listed("main") == set()
    # Бюджеты считают по-старому: страховые - это внешние ЗН (80000), у Бонусного фонда - внутренние
    budget = budget_service.get_budget_year(db_session, 2026, now=now)[0].months[8]
    assert budget.fact_revenue_insurance == Decimal("80000")


def test_warranty_internal_orders_are_neither_revenue_nor_part_of_the_payment_group(
    db_session: Session,
) -> None:
    """Внутренние гарантийные ЗН не оплачивают никогда (чистый расход): в выручку Бонусного фонда
    не входят и в группу оплаты внешними ЗН не попадают - обычный внутренний ЗН оплачен полностью,
    если внешний его покрыл, сколько бы ни стоил гарантийный (2026-12-26)."""
    from app.services.settings_service import get_app_settings

    _bonus_workshop(db_session)
    settings = get_app_settings(db_session)
    settings.insurance_repair_type = "Страховой"
    settings.warranty_repair_types = ["Гарантийный"]
    closed = datetime(2026, 9, 15, 12, tzinfo=UTC)
    external = _order(
        repair_type="Страховой", amount=Decimal("10000"), car_key="VIN-W", closed_date=closed
    )
    regular_internal = _order(
        repair_type="Текущий", is_internal=True, amount=Decimal("10000"),
        car_key="VIN-W", closed_date=closed + timedelta(days=1),
    )  # fmt: skip
    warranty_internal = _order(
        repair_type="Гарантийный", is_internal=True, amount=Decimal("5000"),
        car_key="VIN-W", closed_date=closed + timedelta(days=1),
    )  # fmt: skip
    db_session.add_all([external, regular_internal, warranty_internal])
    db_session.flush()
    db_session.add(
        WorkOrderPaymentEvent(
            work_order_id=external.id,
            amount=Decimal("10000"),
            paid_at=datetime(2026, 9, 20, tzinfo=UTC),
            source_document_id="pay-ext-w",
        )
    )
    db_session.commit()
    now = datetime(2026, 9, 28, 12, tzinfo=UTC)

    september = bonus_fund_service.get_bonus_fund_year(db_session, 2026, now=now)[0].months[8]

    assert september.fact_revenue_insurance == Decimal("10000")  # гарантийный - не выручка
    assert september.revenue_paid == Decimal("10000")  # внешний покрыл обычный внутренний
    assert september.revenue_unpaid == Decimal("0")
