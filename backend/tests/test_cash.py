"""Tests for the Касса (cash book) - services/cash_service.py and its API."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from urllib.parse import quote

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.cash_entry import KIND_CARD_IN, KIND_CASH_IN, KIND_CASH_OUT, CashEntry
from app.models.department import Department
from app.models.role_tab_visibility import RoleTabVisibility
from app.models.schedule_audit_log import ScheduleAuditLog
from app.models.user import User
from app.models.work_order import WorkOrder
from app.models.workshop import Workshop
from app.models.workshop_source_department import WorkshopSourceDepartment
from app.services import cash_service
from app.services.cash_service import (
    CashAccess,
    CashForbidden,
    CashInvalid,
    CashLocked,
    CashNotFound,
)

DAY = date(2026, 10, 10)


def _workshop(db: Session, dept: Department, workshop_type: str) -> Workshop:
    workshop = Workshop(
        department_id=dept.id,
        workshop_type=workshop_type,
        posts_count=1,
        start_time="08:00:00",
        end_time="20:00:00",
        working_days=[0],
    )
    db.add(workshop)
    db.flush()
    return workshop


def _user(db: Session, role: str = "Сотрудник", **kw) -> User:
    user = User(
        full_name=kw.pop("full_name", "Кассир Кассиров"),
        login=f"u-{uuid.uuid4().hex[:8]}",
        password_hash="x",
        role=role,
        **kw,
    )
    db.add(user)
    db.flush()
    return user


@pytest.fixture()
def world(db_session: Session) -> dict:
    kahovka = Department(name="Каховка")
    solntsevo = Department(name="Солнцево")
    db_session.add_all([kahovka, solntsevo])
    db_session.flush()
    body = _workshop(db_session, kahovka, "Кузовной")
    mech = _workshop(db_session, kahovka, "Слесарный")
    other = _workshop(db_session, solntsevo, "Кузовной")
    # The test cashier may correct any day (cash_correction); the today-only
    # rule has its own tests below.
    db_session.add(RoleTabVisibility(role="Кассир", visible_tabs=["/cash"], cash_correction=True))
    cashier = _user(db_session, role="Кассир", workshop_id=body.id, department_id=kahovka.id)
    db_session.commit()
    return {
        "kahovka": kahovka,
        "body": body,
        "mech": mech,
        "other": other,
        "cashier": cashier,
    }


def _access(db: Session, user: User) -> CashAccess:
    return cash_service.get_access(db, user.id)


def _ensure_order(db: Session, number: str | None) -> None:
    """В «Заказ-наряд» можно указать только существующий заказ-наряд: создаём его для теста."""
    number = (number or "").strip()
    if (
        number
        and db.scalars(select(WorkOrder).where(WorkOrder.external_number == number)).first() is None
    ):
        db.add(
            WorkOrder(
                external_number=number,
                source_system="alpha-auto",
                document_date=datetime(2026, 10, 9, tzinfo=UTC),
                amount=Decimal("1"),
            )
        )
        db.flush()


def _add(
    db: Session,
    world: dict,
    kind: str,
    amount: str,
    day: date = DAY,
    *,
    workshop: str = "body",
    comment: str | None = None,
    work_order_number: str | None = None,
):
    _ensure_order(db, work_order_number)
    return cash_service.create_entry(
        db,
        _access(db, world["cashier"]),
        workshop_id=world[workshop].id,
        entry_date=day,
        kind=kind,
        amount=Decimal(amount),
        comment=comment,
        work_order_id=None,
        work_order_number=work_order_number,
        actor_user_id=world["cashier"].id,
        actor_name="Кассир Кассиров",
    )


# ---- access ------------------------------------------------------------------


def test_user_sees_only_their_own_workshop(db_session: Session, world: dict) -> None:
    access = _access(db_session, world["cashier"])

    assert access.all_departments is False
    assert access.workshop_ids == {world["body"].id}
    context = cash_service.get_context(db_session, world["cashier"].id)
    assert [w["id"] for w in context["workshops"]] == [world["body"].id]
    assert context["default_workshop_id"] == world["body"].id


def test_user_with_only_a_department_sees_its_workshops(db_session: Session, world: dict) -> None:
    user = _user(db_session, department_id=world["kahovka"].id)
    db_session.commit()

    assert _access(db_session, user).workshop_ids == {world["body"].id, world["mech"].id}


def test_user_without_workshop_or_department_sees_nothing(db_session: Session) -> None:
    user = _user(db_session)
    db_session.commit()

    access = _access(db_session, user)
    assert access.workshop_ids == set()
    assert cash_service.get_context(db_session, user.id)["workshops"] == []
    assert cash_service.get_context(db_session, None)["workshops"] == []


def test_role_with_all_departments_sees_every_cash_desk(db_session: Session, world: dict) -> None:
    db_session.add(
        RoleTabVisibility(role="Бухгалтер", visible_tabs=["/cash"], all_departments=True)
    )
    accountant = _user(db_session, role="Бухгалтер")
    db_session.commit()

    access = _access(db_session, accountant)

    assert access.all_departments is True
    assert access.workshop_ids == {world["body"].id, world["mech"].id, world["other"].id}


def test_other_workshops_are_never_readable_or_writable(db_session: Session, world: dict) -> None:
    access = _access(db_session, world["cashier"])

    with pytest.raises(CashForbidden):
        cash_service.get_book(db_session, access, world["other"].id, DAY, DAY)
    with pytest.raises(CashForbidden):
        _add(db_session, world, KIND_CASH_IN, "100", workshop="other")
    assert cash_service.search_work_orders(db_session, access, world["body"].id, "") == []


# ---- balances ----------------------------------------------------------------


def test_book_computes_balances_and_card_does_not_touch_cash(
    db_session: Session, world: dict
) -> None:
    _add(
        db_session,
        world,
        KIND_CASH_IN,
        "138409.55",
        DAY - timedelta(days=1),
        comment="Начальный остаток",
    )
    _add(db_session, world, KIND_CASH_IN, "2500")
    _add(db_session, world, KIND_CASH_IN, "5000")
    _add(db_session, world, KIND_CARD_IN, "8000")
    _add(db_session, world, KIND_CARD_IN, "30500")
    _add(db_session, world, KIND_CASH_OUT, "37500")
    _add(db_session, world, KIND_CASH_OUT, "14000")
    access = _access(db_session, world["cashier"])

    day = cash_service.get_book(db_session, access, world["body"].id, DAY, DAY)

    assert day["opening"] == Decimal("138409.55")
    assert day["totals"] == {
        "cash_in": Decimal("7500.00"),
        "card_in": Decimal("38500.00"),
        "cash_out": Decimal("51500.00"),
    }
    # cash only: 138 409,55 + 7 500 - 51 500 (the 38 500 by card is not cash)
    assert day["closing"] == Decimal("94409.55")
    assert [e["amount"] for e in day["entries"]][:2] == [Decimal("2500.00"), Decimal("5000.00")]

    # The next day opens with that closing balance.
    next_day = cash_service.get_book(
        db_session, access, world["body"].id, DAY + timedelta(days=1), DAY + timedelta(days=1)
    )
    assert next_day["opening"] == day["closing"]
    assert next_day["closing"] == day["closing"]


def test_first_day_starts_at_zero_and_a_period_spans_days(db_session: Session, world: dict) -> None:
    _add(db_session, world, KIND_CASH_IN, "1000", DAY)
    _add(db_session, world, KIND_CASH_OUT, "300", DAY + timedelta(days=1))
    _add(db_session, world, KIND_CASH_IN, "50", DAY + timedelta(days=2))
    access = _access(db_session, world["cashier"])

    period = cash_service.get_book(
        db_session, access, world["body"].id, DAY, DAY + timedelta(days=2)
    )

    assert period["opening"] == Decimal("0")
    assert period["closing"] == Decimal("750.00")
    assert len(period["entries"]) == 3


def test_correcting_an_old_entry_reflows_later_balances(db_session: Session, world: dict) -> None:
    old = _add(db_session, world, KIND_CASH_IN, "1000", DAY - timedelta(days=5))
    access = _access(db_session, world["cashier"])
    assert cash_service.get_book(db_session, access, world["body"].id, DAY, DAY)[
        "opening"
    ] == Decimal("1000.00")

    cash_service.update_entry(
        db_session,
        access,
        old.id,
        entry_date=old.entry_date,
        kind=KIND_CASH_IN,
        amount=Decimal("1200"),
        comment=None,
        work_order_id=None,
        work_order_number=None,
        actor_user_id=world["cashier"].id,
        actor_name="Кассир Кассиров",
    )

    assert cash_service.get_book(db_session, access, world["body"].id, DAY, DAY)[
        "opening"
    ] == Decimal("1200.00")


def test_another_workshops_entries_are_separate(db_session: Session, world: dict) -> None:
    db_session.add(RoleTabVisibility(role="Админ", visible_tabs=["/cash"], all_departments=True))
    admin = _user(db_session, role="Админ")
    db_session.commit()
    _add(db_session, world, KIND_CASH_IN, "100")
    access = _access(db_session, admin)

    mech = cash_service.get_book(db_session, access, world["mech"].id, DAY, DAY)

    assert mech["closing"] == Decimal("0")
    assert mech["entries"] == []


# ---- create / edit / delete / audit -------------------------------------------


def test_create_records_who_when_and_writes_the_log(db_session: Session, world: dict) -> None:
    entry = _add(
        db_session,
        world,
        KIND_CASH_OUT,
        "26000.50",
        comment=" Ремонт компрессора ",
        work_order_number=" ПС00010483 ",
    )

    assert entry.amount == Decimal("26000.50")
    assert entry.comment == "Ремонт компрессора"
    assert entry.work_order_number == "ПС00010483"
    assert entry.created_by_name == "Кассир Кассиров"
    assert entry.created_at is not None
    assert entry.updated_at is None and entry.updated_by_name is None
    log = db_session.scalars(select(ScheduleAuditLog)).all()
    assert [(row.entity_type, row.entity_id, row.action) for row in log] == [
        ("cash_entry", entry.id, "create")
    ]
    assert log[0].changes["kind"]["new"] == "Расход НАЛ"
    assert log[0].changes["amount"]["new"] == "26000.50"


def test_amount_must_be_positive_and_kind_known(db_session: Session, world: dict) -> None:
    with pytest.raises(CashInvalid):
        _add(db_session, world, KIND_CASH_IN, "0")
    with pytest.raises(CashInvalid):
        _add(db_session, world, "bogus", "10")


def test_picking_a_work_order_copies_its_number(db_session: Session, world: dict) -> None:
    wo = WorkOrder(
        external_number="ПС00010505",
        source_system="alpha-auto",
        document_date=datetime(2026, 10, 9, tzinfo=UTC),
        amount=Decimal("1"),
    )
    db_session.add(wo)
    db_session.commit()

    entry = cash_service.create_entry(
        db_session,
        _access(db_session, world["cashier"]),
        workshop_id=world["body"].id,
        entry_date=DAY,
        kind=KIND_CASH_OUT,
        amount=Decimal("14000"),
        comment="генератор",
        work_order_id=wo.id,
        work_order_number="ignored typed text",
        actor_user_id=world["cashier"].id,
        actor_name="К",
    )

    assert entry.work_order_id == wo.id
    assert entry.work_order_number == "ПС00010505"


def test_update_changes_any_field_and_logs_only_the_diff(db_session: Session, world: dict) -> None:
    entry = _add(db_session, world, KIND_CASH_IN, "100", comment="было")
    access = _access(db_session, world["cashier"])
    editor = _user(db_session, full_name="Другой Кассир", workshop_id=world["body"].id)
    db_session.commit()

    _ensure_order(db_session, "ПС1")
    updated = cash_service.update_entry(
        db_session,
        access,
        entry.id,
        entry_date=DAY + timedelta(days=1),
        kind=KIND_CARD_IN,
        amount=Decimal("250.5"),
        comment="стало",
        work_order_id=None,
        work_order_number="ПС1",
        actor_user_id=editor.id,
        actor_name="Другой Кассир",
    )

    assert updated is not None
    assert (updated.kind, updated.amount, updated.comment, updated.work_order_number) == (
        KIND_CARD_IN,
        Decimal("250.50"),
        "стало",
        "ПС1",
    )
    assert updated.created_by_name == "Кассир Кассиров"
    assert updated.updated_by_name == "Другой Кассир" and updated.updated_at is not None
    rows = db_session.scalars(
        select(ScheduleAuditLog).where(ScheduleAuditLog.action == "update")
    ).all()
    assert len(rows) == 1
    assert rows[0].actor_name == "Другой Кассир"
    assert set(rows[0].changes) == {"kind", "entry_date", "amount", "comment", "work_order_number"}
    assert rows[0].changes["amount"] == {"old": "100.00", "new": "250.50"}


def test_an_unchanged_save_writes_no_log_row(db_session: Session, world: dict) -> None:
    entry = _add(db_session, world, KIND_CASH_IN, "100")
    access = _access(db_session, world["cashier"])

    cash_service.update_entry(
        db_session,
        access,
        entry.id,
        entry_date=entry.entry_date,
        kind=entry.kind,
        amount=entry.amount,
        comment=entry.comment,
        work_order_id=None,
        work_order_number=None,
        actor_user_id=None,
        actor_name="x",
    )

    assert (
        db_session.scalars(
            select(ScheduleAuditLog).where(ScheduleAuditLog.action == "update")
        ).all()
        == []
    )


def test_zeroing_the_amount_deletes_the_entry_and_logs_it(db_session: Session, world: dict) -> None:
    entry = _add(db_session, world, KIND_CASH_IN, "100")
    access = _access(db_session, world["cashier"])

    result = cash_service.update_entry(
        db_session,
        access,
        entry.id,
        entry_date=DAY,
        kind=KIND_CASH_IN,
        amount=Decimal("0"),
        comment=None,
        work_order_id=None,
        work_order_number=None,
        actor_user_id=world["cashier"].id,
        actor_name="Кассир Кассиров",
    )

    assert result is None
    assert db_session.get(CashEntry, entry.id) is None
    actions = [
        r.action
        for r in db_session.scalars(select(ScheduleAuditLog).order_by(ScheduleAuditLog.created_at))
    ]
    assert actions == ["create", "delete"]


def test_unknown_entry_is_not_found(db_session: Session, world: dict) -> None:
    with pytest.raises(CashNotFound):
        cash_service.delete_entry(
            db_session,
            _access(db_session, world["cashier"]),
            uuid.uuid4(),
            actor_user_id=None,
            actor_name="x",
        )


# ---- locked period ------------------------------------------------------------


def _lock(db: Session, start: date, end: date) -> None:
    settings = cash_service.get_app_settings(db)
    settings.cash_lock_from = start
    settings.cash_lock_to = end
    db.commit()


def test_nothing_can_be_added_inside_the_locked_period(db_session: Session, world: dict) -> None:
    _lock(db_session, date(2026, 10, 1), date(2026, 10, 10))

    with pytest.raises(CashLocked):
        _add(db_session, world, KIND_CASH_IN, "10", date(2026, 10, 1))
    with pytest.raises(CashLocked):
        _add(
            db_session, world, KIND_CASH_IN, "10", date(2026, 10, 10)
        )  # the last day is locked too
    _add(db_session, world, KIND_CASH_IN, "10", date(2026, 10, 11))  # first day after
    _add(db_session, world, KIND_CASH_IN, "10", date(2026, 9, 30))  # last day before


def test_locked_entries_cannot_be_changed_deleted_or_moved(
    db_session: Session, world: dict
) -> None:
    inside = _add(db_session, world, KIND_CASH_IN, "100", date(2026, 10, 5))
    outside = _add(db_session, world, KIND_CASH_IN, "100", date(2026, 10, 20))
    access = _access(db_session, world["cashier"])
    _lock(db_session, date(2026, 10, 1), date(2026, 10, 10))
    common = dict(
        kind=KIND_CASH_IN,
        comment=None,
        work_order_id=None,
        work_order_number=None,
        actor_user_id=None,
        actor_name="x",
    )

    with pytest.raises(CashLocked):
        cash_service.update_entry(
            db_session,
            access,
            inside.id,
            entry_date=date(2026, 10, 5),
            amount=Decimal("1"),
            **common,
        )
    with pytest.raises(CashLocked):  # zeroing = deleting
        cash_service.update_entry(
            db_session,
            access,
            inside.id,
            entry_date=date(2026, 10, 5),
            amount=Decimal("0"),
            **common,
        )
    with pytest.raises(CashLocked):
        cash_service.delete_entry(db_session, access, inside.id, actor_user_id=None, actor_name="x")
    with pytest.raises(CashLocked):  # moving an open entry INTO the locked days
        cash_service.update_entry(
            db_session,
            access,
            outside.id,
            entry_date=date(2026, 10, 7),
            amount=Decimal("100"),
            **common,
        )
    assert db_session.get(CashEntry, inside.id) is not None
    assert db_session.get(CashEntry, outside.id).entry_date == date(2026, 10, 20)


def test_book_marks_locked_entries_and_reports_the_period(db_session: Session, world: dict) -> None:
    _add(db_session, world, KIND_CASH_IN, "100", date(2026, 10, 5))
    _add(db_session, world, KIND_CASH_IN, "100", date(2026, 10, 12))
    _lock(db_session, date(2026, 10, 1), date(2026, 10, 10))

    book = cash_service.get_book(
        db_session,
        _access(db_session, world["cashier"]),
        world["body"].id,
        date(2026, 10, 1),
        date(2026, 10, 31),
    )

    assert [e["locked"] for e in book["entries"]] == [True, False]
    assert (book["lock_from"], book["lock_to"]) == (date(2026, 10, 1), date(2026, 10, 10))


# ---- work-order drop-down ------------------------------------------------------


def _wo(number: str, dept: str, days_ago: int, **kw) -> WorkOrder:
    moment = datetime.now(UTC) + timedelta(hours=3) - timedelta(days=days_ago)
    return WorkOrder(
        external_number=number,
        source_system="alpha-auto",
        document_date=moment,
        created_date=moment,
        amount=Decimal("1"),
        department=dept,
        **kw,
    )


def test_work_order_list_is_the_workshops_last_100_days(db_session: Session, world: dict) -> None:
    db_session.add(
        WorkshopSourceDepartment(
            workshop_id=world["body"].id, source_department="Кузовной цех (Каховка)"
        )
    )
    db_session.add_all(
        [
            _wo(
                "МОЙ-1",
                "Кузовной цех (Каховка)",
                5,
                vehicle_description="Kia Optima",
                customer_name="Иванов",
            ),
            _wo("МОЙ-2", "Кузовной цех (Каховка)", 99),
            _wo("СТАРЫЙ", "Кузовной цех (Каховка)", 101),
            _wo("ЧУЖОЙ", "Слесарный цех", 5),
        ]
    )
    db_session.commit()
    access = _access(db_session, world["cashier"])

    everything = cash_service.search_work_orders(db_session, access, world["body"].id, "")
    by_text = cash_service.search_work_orders(db_session, access, world["body"].id, "optima")

    assert [w.external_number for w in everything] == ["МОЙ-1", "МОЙ-2"]  # newest first
    assert [w.external_number for w in by_text] == ["МОЙ-1"]


# ---- API ----------------------------------------------------------------------


def _headers(auth_headers: dict, user: User) -> dict:
    return {**auth_headers, "X-Actor-User-Id": str(user.id), "X-Actor-Name": quote(user.full_name)}


def test_api_full_cycle(client, db_session: Session, auth_headers, world: dict) -> None:
    headers = _headers(auth_headers, world["cashier"])
    body_id = str(world["body"].id)

    context = client.get("/api/v1/cash/context", headers=headers).json()
    assert [w["id"] for w in context["workshops"]] == [body_id]

    created = client.post(
        "/api/v1/cash/entries",
        headers=headers,
        json={
            "workshop_id": body_id,
            "entry_date": "2026-10-10",
            "kind": "cash_in",
            "amount": "1500.50",
            "comment": "Начальный остаток",
        },
    )
    assert created.status_code == 201
    entry_id = created.json()["id"]

    book = client.get(
        "/api/v1/cash/book",
        params={"workshop_id": body_id, "date_from": "2026-10-10"},
        headers=headers,
    ).json()
    assert (book["opening"], book["closing"]) == ("0.00", "1500.50")
    assert book["entries"][0]["created_by_name"] == "Кассир Кассиров"

    edited = client.put(
        f"/api/v1/cash/entries/{entry_id}",
        headers=headers,
        json={"workshop_id": body_id, "entry_date": "2026-10-10", "kind": "cash_in", "amount": "0"},
    )
    assert edited.status_code == 200 and edited.json() == {"deleted": True, "entry": None}
    assert (
        client.get(
            "/api/v1/cash/book",
            params={"workshop_id": body_id, "date_from": "2026-10-10"},
            headers=headers,
        ).json()["entries"]
        == []
    )


def test_api_errors_map_to_http_codes(
    client, db_session: Session, auth_headers, world: dict
) -> None:
    headers = _headers(auth_headers, world["cashier"])
    other_id = str(world["other"].id)

    forbidden = client.get(
        "/api/v1/cash/book",
        params={"workshop_id": other_id, "date_from": "2026-10-10"},
        headers=headers,
    )
    assert forbidden.status_code == 403

    settings = cash_service.get_app_settings(db_session)
    settings.cash_lock_from, settings.cash_lock_to = date(2026, 10, 1), date(2026, 10, 31)
    db_session.commit()
    locked = client.post(
        "/api/v1/cash/entries",
        headers=headers,
        json={
            "workshop_id": str(world["body"].id),
            "entry_date": "2026-10-10",
            "kind": "cash_in",
            "amount": "10",
        },
    )
    assert locked.status_code == 423

    no_actor = client.get("/api/v1/cash/context", headers=auth_headers).json()
    assert no_actor["workshops"] == []


def test_audit_log_endpoint_filters_to_one_entry(
    client, db_session: Session, auth_headers, world: dict
) -> None:
    first = _add(db_session, world, KIND_CASH_IN, "100")
    _add(db_session, world, KIND_CASH_IN, "200")

    everything = client.get("/api/v1/settings/audit-log", headers=auth_headers).json()
    one = client.get(
        "/api/v1/settings/audit-log",
        params={"entity_type": "cash_entry", "entity_id": str(first.id)},
        headers=auth_headers,
    ).json()

    assert len(everything) == 2
    assert [row["entity_id"] for row in one] == [str(first.id)]


def test_lock_period_setting_needs_both_dates(client, auth_headers) -> None:
    base = {"daily_logout_time": "23:30"}

    only_from = client.put(
        "/api/v1/settings", headers=auth_headers, json={**base, "cash_lock_from": "2026-10-01"}
    )
    reversed_dates = client.put(
        "/api/v1/settings",
        headers=auth_headers,
        json={**base, "cash_lock_from": "2026-10-10", "cash_lock_to": "2026-10-01"},
    )
    ok = client.put(
        "/api/v1/settings",
        headers=auth_headers,
        json={**base, "cash_lock_from": "2026-10-01", "cash_lock_to": "2026-10-10"},
    )

    assert only_from.status_code == 422
    assert reversed_dates.status_code == 422
    assert ok.status_code == 200
    assert (ok.json()["cash_lock_from"], ok.json()["cash_lock_to"]) == ("2026-10-01", "2026-10-10")


def test_role_flag_roundtrips_through_admin_api(client, auth_headers) -> None:
    created = client.post(
        "/api/v1/settings/role-tab-visibility",
        headers=auth_headers,
        json={
            "role": "Бухгалтер",
            "visible_tabs": ["/cash", "/work-orders"],
            "all_departments": True,
        },
    )
    assert created.status_code == 201
    assert created.json()["all_departments"] is True
    row_id = created.json()["id"]

    updated = client.put(
        f"/api/v1/settings/role-tab-visibility/{row_id}",
        headers=auth_headers,
        json={"role": "Бухгалтер", "visible_tabs": ["/cash"], "all_departments": False},
    )
    assert updated.json()["all_departments"] is False


# ---- Корректировка кассы: today only without the right -------------------------


def _plain_cashier(db: Session, world: dict) -> User:
    user = _user(db, role="Сотрудник", workshop_id=world["body"].id)
    db.commit()
    return user


def test_without_the_right_only_today_can_be_written(db_session: Session, world: dict) -> None:
    user = _plain_cashier(db_session, world)
    access = _access(db_session, user)
    assert access.can_correct is False
    today = cash_service.today_msk()
    kwargs = dict(
        workshop_id=world["body"].id,
        kind=KIND_CASH_IN,
        amount=Decimal("10"),
        comment=None,
        work_order_id=None,
        work_order_number=None,
        actor_user_id=user.id,
        actor_name="Сотрудник",
    )

    entry = cash_service.create_entry(db_session, access, entry_date=today, **kwargs)
    with pytest.raises(CashForbidden):
        cash_service.create_entry(
            db_session, access, entry_date=today - timedelta(days=1), **kwargs
        )
    with pytest.raises(CashForbidden):
        cash_service.create_entry(
            db_session, access, entry_date=today + timedelta(days=1), **kwargs
        )
    # moving today's entry to another day is refused too, and so is deleting
    # an old one
    with pytest.raises(CashForbidden):
        cash_service.update_entry(
            db_session,
            access,
            entry.id,
            entry_date=today - timedelta(days=2),
            **{k: v for k, v in kwargs.items() if k != "workshop_id"},
        )
    old = _add(db_session, world, KIND_CASH_IN, "5", today - timedelta(days=3))
    old.created_by_id = user.id  # своя старая запись: удаление отклоняется из-за даты
    db_session.commit()
    with pytest.raises(CashForbidden):
        cash_service.delete_entry(
            db_session, access, old.id, actor_user_id=user.id, actor_name="Сотрудник"
        )


def test_with_the_right_any_day_can_be_written_and_context_says_so(
    db_session: Session, world: dict
) -> None:
    access = _access(db_session, world["cashier"])
    assert access.can_correct is True
    context = cash_service.get_context(db_session, world["cashier"].id)
    assert context["can_correct"] is True
    assert context["today"] == cash_service.today_msk()
    _add(db_session, world, KIND_CASH_IN, "5", DAY)


# ---- search by work-order number ----------------------------------------------


def test_search_finds_entries_earliest_first_and_stays_in_the_desk(
    db_session: Session, world: dict
) -> None:
    late = _add(
        db_session,
        world,
        KIND_CASH_IN,
        "1",
        DAY + timedelta(days=5),
        work_order_number="ПС00010503",
    )
    early = _add(db_session, world, KIND_CARD_IN, "2", DAY, work_order_number="ПС00010503")
    _add(db_session, world, KIND_CASH_IN, "3", DAY, work_order_number="ПС00010999")
    db_session.add(
        CashEntry(
            workshop_id=world["mech"].id,
            entry_date=DAY,
            kind=KIND_CASH_IN,
            amount=Decimal("4"),
            work_order_number="ПС00010503",
            created_by_name="x",
        )
    )
    db_session.commit()
    access = _access(db_session, world["cashier"])

    found = cash_service.search_entries(db_session, access, world["body"].id, "10503")

    assert [e.id for e in found] == [early.id, late.id]

    # the same field also finds entries by comment text (any case)
    commented = _add(
        db_session,
        world,
        KIND_CASH_OUT,
        "9",
        DAY + timedelta(days=1),
        comment="Уборщица за октябрь",
    )
    by_comment = cash_service.search_entries(db_session, access, world["body"].id, "убОРщ")
    assert [e.id for e in by_comment] == [commented.id]
    assert cash_service.search_entries(db_session, access, world["body"].id, "  ") == []
    with pytest.raises(CashForbidden):
        cash_service.search_entries(db_session, access, world["other"].id, "10503")


# ---- В Excel -----------------------------------------------------------------------


def test_excel_rows_have_two_balance_rows_for_every_day_and_carry_the_balance(
    db_session: Session, world: dict
) -> None:
    from app.services import cash_export_service

    _add(db_session, world, KIND_CASH_IN, "1000", date(2026, 10, 9))  # before the period
    _add(db_session, world, KIND_CASH_IN, "500", DAY, work_order_number="ПС00000001")
    _add(db_session, world, KIND_CASH_IN, "200", DAY, comment="сдача")
    _add(db_session, world, KIND_CARD_IN, "300", DAY, work_order_number="ПС00000002")
    _add(db_session, world, KIND_CASH_OUT, "150", DAY, comment="хоз. расходы")
    # DAY + 1 has no operations at all; DAY + 2 only a card payment
    _add(db_session, world, KIND_CARD_IN, "50", DAY + timedelta(days=2))

    rows = cash_export_service.export_rows(
        db_session,
        _access(db_session, world["cashier"]),
        world["body"].id,
        DAY,
        DAY + timedelta(days=2),
    )

    assert [(d.day, op, wo, comment, str(a)) for d, op, wo, comment, a, *_rest in rows] == [
        (10, "Остаток на начало", None, None, "1000.00"),
        (10, "Приход НАЛ", "ПС00000001", None, "500.00"),  # one row per entry
        (10, "Приход НАЛ", None, "сдача", "200.00"),
        (10, "Приход КАРТА", "ПС00000002", None, "300.00"),
        (10, "Расход НАЛ", None, "хоз. расходы", "-150.00"),  # an expense is negative
        (10, "Остаток на конец", None, None, "1550.00"),  # card does not touch the cash balance
        (11, "Остаток на начало", None, None, "1550.00"),
        (11, "Остаток на конец", None, None, "1550.00"),  # an empty day still has both rows
        (12, "Остаток на начало", None, None, "1550.00"),
        (12, "Приход КАРТА", None, None, "50.00"),
        (12, "Остаток на конец", None, None, "1550.00"),
    ]


def test_excel_file_is_a_filtered_table_with_the_requested_columns(
    client, db_session: Session, world: dict, auth_headers: dict
) -> None:
    import io

    from openpyxl import load_workbook

    _add(
        db_session, world, KIND_CASH_IN, "500", DAY, work_order_number="ПС00000001", comment="аванс"
    )
    _add(db_session, world, KIND_CASH_OUT, "120", DAY)
    headers = {**auth_headers, "X-Actor-User-Id": str(world["cashier"].id)}

    response = client.get(
        "/api/v1/cash/export",
        params={
            "workshop_id": str(world["body"].id),
            "date_from": "2026-10-10",
            "date_to": "2026-10-11",
        },
        headers=headers,
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "attachment" in response.headers["content-disposition"]
    sheet = load_workbook(io.BytesIO(response.content)).active
    assert [c.value for c in sheet[1]] == [
        "Год",
        "Месяц",
        "День",
        "Цех",
        "Операция",
        "Заказ-наряд",
        "Запчасти",
        "Зарплата",
        "Сотрудник",
        "Комментарий",
        "Сумма",
    ]
    assert [c.value for c in sheet[2]][:2] == [2026, "Октябрь"]
    assert sheet[2][2].value.date() == DAY and sheet[2][2].number_format == "DD.MM.YYYY"
    assert sheet[2][3].value == sheet[3][3].value and "—" in sheet[2][3].value  # «Цех»
    assert [c.value for c in sheet[3]][4:] == [
        "Приход НАЛ",
        "ПС00000001",
        None,
        None,
        None,
        "аванс",
        500,
    ]
    assert [c.value for c in sheet[4]][4:] == [
        "Расход НАЛ",
        None,
        "Нет",
        "Нет",
        None,
        None,
        -120,
    ]
    table = next(iter(sheet.tables.values()))
    assert table.ref == "A1:K7" and table.autoFilter is not None  # filter on every column
    # header + opening, 2 entries, closing + the empty day's 2 rows
    assert sheet.max_row == 7


def test_excel_export_without_a_workshop_covers_every_desk_the_caller_may_see(
    client, db_session: Session, world: dict, auth_headers: dict
) -> None:
    """«Цех: Все»: столы по очереди, у каждой строки свой цех; пустой стол пропускается."""
    import io

    from openpyxl import load_workbook

    _add(db_session, world, KIND_CASH_IN, "500", DAY)
    headers = {**auth_headers, "X-Actor-User-Id": str(world["cashier"].id)}

    response = client.get(
        "/api/v1/cash/export",
        params={"date_from": "2026-10-10", "date_to": "2026-10-10"},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    sheet = load_workbook(io.BytesIO(response.content)).active
    desks = {row[3].value for row in sheet.iter_rows(min_row=2)}
    assert len(desks) == 1  # доступен один стол, второй - чужой - в файл не попадает
    assert sheet.max_row == 4  # остаток на начало, операция, остаток на конец


def test_excel_export_of_a_foreign_desk_is_forbidden(
    client, db_session: Session, world: dict, auth_headers: dict
) -> None:
    headers = {**auth_headers, "X-Actor-User-Id": str(world["cashier"].id)}

    response = client.get(
        "/api/v1/cash/export",
        params={
            "workshop_id": str(world["other"].id),
            "date_from": "2026-10-10",
            "date_to": "2026-10-10",
        },
        headers=headers,
    )

    assert response.status_code == 403


# ---- personal card ------------------------------------------------------------


from app.models.employee import Employee  # noqa: E402


def _employee(db: Session, name: str, specialty: str = "Мастер приёмщик") -> Employee:
    employee = Employee(full_name=name, specialty=specialty)
    db.add(employee)
    db.flush()
    return employee


@pytest.fixture()
def cards(db_session: Session, world: dict) -> dict:
    """Two master-advisor employees, a master user linked to the first (no
    "Корректировка кассы"), and the cashier (with it) linked to nobody."""
    ivanov = _employee(db_session, "Иванов Иван")
    petrov = _employee(db_session, "Петров Пётр")
    clerk = _employee(db_session, "Кладовщик Кирилл", specialty="Механик")
    master = _user(
        db_session,
        role="Мастер приёмщик",
        full_name="Иванов Иван",
        workshop_id=world["body"].id,
        department_id=world["kahovka"].id,
        employee_id=ivanov.id,
    )
    db_session.commit()
    return {"ivanov": ivanov, "petrov": petrov, "clerk": clerk, "master": master}


def _add_card(db, world, user, kind, amount, *, holder=None, day=DAY, card=True):
    return cash_service.create_entry(
        db,
        _access(db, user),
        workshop_id=world["body"].id,
        entry_date=day,
        kind=kind,
        amount=Decimal(amount),
        comment=None,
        work_order_id=None,
        work_order_number=None,
        actor_user_id=user.id,
        actor_name=user.full_name,
        personal_card=card,
        card_holder_id=holder.id if holder else None,
    )


def test_personal_card_defaults_to_the_employee_linked_to_the_user(
    db_session: Session, world: dict, cards: dict
) -> None:
    today = cash_service.today_msk()

    entry = _add_card(db_session, world, cards["master"], KIND_CASH_IN, "500", day=today)

    assert entry.personal_card is True
    assert entry.card_holder_id == cards["ivanov"].id
    assert entry.card_holder_name == "Иванов Иван"


def test_anyone_can_name_another_employee_as_the_holder(
    db_session: Session, world: dict, cards: dict
) -> None:
    entry = _add_card(
        db_session,
        world,
        cards["master"],  # no "Корректировка кассы"
        KIND_CASH_OUT,
        "100",
        holder=cards["petrov"],
        day=cash_service.today_msk(),
    )
    assert entry.card_holder_id == cards["petrov"].id


def test_a_role_with_correction_can_pick_another_master(
    db_session: Session, world: dict, cards: dict
) -> None:
    entry = _add_card(
        db_session, world, world["cashier"], KIND_CASH_OUT, "100", holder=cards["petrov"]
    )

    assert entry.card_holder_id == cards["petrov"].id


def test_any_employee_can_hold_a_card(db_session: Session, world: dict, cards: dict) -> None:
    entry = _add_card(
        db_session, world, world["cashier"], KIND_CASH_IN, "100", holder=cards["clerk"]
    )
    assert entry.card_holder_id == cards["clerk"].id


def test_personal_card_is_not_for_the_card_payment_section(
    db_session: Session, world: dict, cards: dict
) -> None:
    with pytest.raises(CashInvalid):
        _add_card(db_session, world, world["cashier"], KIND_CARD_IN, "100", holder=cards["ivanov"])


def test_a_user_not_linked_to_an_employee_must_pick_one(
    db_session: Session, world: dict, cards: dict
) -> None:
    with pytest.raises(CashInvalid):
        _add_card(db_session, world, world["cashier"], KIND_CASH_IN, "100")  # cashier: no employee


def test_anyone_can_change_the_holder(db_session: Session, world: dict, cards: dict) -> None:
    today = cash_service.today_msk()
    entry = _add_card(db_session, world, cards["master"], KIND_CASH_IN, "500", day=today)

    def update(user, holder):
        return cash_service.update_entry(
            db_session,
            _access(db_session, user),
            entry.id,
            entry_date=today,
            kind=KIND_CASH_IN,
            amount=Decimal("500"),
            comment=None,
            work_order_id=None,
            work_order_number=None,
            actor_user_id=user.id,
            actor_name=user.full_name,
            personal_card=True,
            card_holder_id=holder.id if holder else None,
        )

    assert update(cards["master"], None).card_holder_id == cards["ivanov"].id  # unchanged
    assert update(cards["master"], cards["petrov"]).card_holder_id == cards["petrov"].id
    assert update(world["cashier"], cards["ivanov"]).card_holder_id == cards["ivanov"].id


def test_turning_the_card_flag_off_clears_the_holder(
    db_session: Session, world: dict, cards: dict
) -> None:
    entry = _add_card(
        db_session, world, world["cashier"], KIND_CASH_IN, "500", holder=cards["ivanov"]
    )

    updated = cash_service.update_entry(
        db_session,
        _access(db_session, world["cashier"]),
        entry.id,
        entry_date=DAY,
        kind=KIND_CASH_IN,
        amount=Decimal("500"),
        comment=None,
        work_order_id=None,
        work_order_number=None,
        actor_user_id=world["cashier"].id,
        actor_name="Кассир Кассиров",
        personal_card=False,
    )

    assert (updated.personal_card, updated.card_holder_id, updated.card_holder_name) == (
        False,
        None,
        None,
    )


def _card_world(db_session: Session, world: dict, cards: dict) -> None:
    # cash: +1000 / -100; Иванов's card: +500 / -200; Петров's card: +50
    _add(db_session, world, KIND_CASH_IN, "1000")
    _add(db_session, world, KIND_CASH_OUT, "100")
    _add_card(db_session, world, world["cashier"], KIND_CASH_IN, "500", holder=cards["ivanov"])
    _add_card(db_session, world, world["cashier"], KIND_CASH_OUT, "200", holder=cards["ivanov"])
    _add_card(db_session, world, world["cashier"], KIND_CASH_IN, "50", holder=cards["petrov"])
    # a day before: Иванов +70 on the card, +30 in the drawer
    _add_card(
        db_session,
        world,
        world["cashier"],
        KIND_CASH_IN,
        "70",
        holder=cards["ivanov"],
        day=DAY - timedelta(days=1),
    )
    _add(db_session, world, KIND_CASH_IN, "30", DAY - timedelta(days=1))


def test_book_scopes_split_the_cash_from_the_personal_cards(
    db_session: Session, world: dict, cards: dict
) -> None:
    _card_world(db_session, world, cards)
    access = _access(db_session, world["cashier"])

    def book(**kw):
        return cash_service.get_book(db_session, access, world["body"].id, DAY, DAY, **kw)

    everything = book()
    assert (everything["opening"], everything["closing"]) == (Decimal("100.00"), Decimal("1350.00"))

    cash = book(scope="cash")  # without personal cards
    assert (cash["opening"], cash["closing"]) == (Decimal("30.00"), Decimal("930.00"))
    assert all(not e["personal_card"] for e in cash["entries"])

    personal = book(scope="personal")
    assert (personal["opening"], personal["closing"]) == (Decimal("70.00"), Decimal("420.00"))
    assert len(personal["entries"]) == 3


def test_book_of_one_persons_card_and_the_balance_today(
    db_session: Session, world: dict, cards: dict
) -> None:
    _card_world(db_session, world, cards)
    # a future entry is not part of "today"
    _add_card(
        db_session,
        world,
        world["cashier"],
        KIND_CASH_IN,
        "9999",
        holder=cards["ivanov"],
        day=cash_service.today_msk() + timedelta(days=1),
    )
    access = _access(db_session, world["cashier"])

    book = cash_service.get_book(
        db_session, access, world["body"].id, DAY, DAY, "all", cards["ivanov"].id
    )

    assert [e["card_holder_name"] for e in book["entries"]] == ["Иванов Иван", "Иванов Иван"]
    assert (book["opening"], book["closing"]) == (Decimal("70.00"), Decimal("370.00"))
    assert book["card_balance_today"] == Decimal("370.00")  # 70 + 500 - 200, no future entry


def test_unknown_scope_is_rejected(db_session: Session, world: dict) -> None:
    with pytest.raises(CashInvalid):
        cash_service.get_book(
            db_session, _access(db_session, world["cashier"]), world["body"].id, DAY, DAY, "x"
        )


def test_context_lists_the_master_employees_and_the_linked_one(
    db_session: Session, world: dict, cards: dict
) -> None:
    context = cash_service.get_context(db_session, cards["master"].id)

    assert [h["name"] for h in context["card_holders"]] == [
        "Иванов Иван",
        "Кладовщик Кирилл",
        "Петров Пётр",
    ]
    assert context["current_employee_id"] == cards["ivanov"].id
    assert cash_service.get_context(db_session, world["cashier"].id)["current_employee_id"] is None


def test_book_and_search_without_a_desk_cover_every_visible_desk(
    db_session: Session, world: dict
) -> None:
    db_session.add(
        RoleTabVisibility(
            role="Админ", visible_tabs=["/cash"], all_departments=True, cash_correction=True
        )
    )
    admin = _user(db_session, role="Админ")
    db_session.commit()
    _add(db_session, world, KIND_CASH_IN, "100", DAY - timedelta(days=1), work_order_number="ПС1")
    _add(db_session, world, KIND_CASH_IN, "10", workshop="body", work_order_number="ПС1")
    db_session.add(
        CashEntry(
            workshop_id=world["mech"].id,
            entry_date=DAY,
            kind=KIND_CASH_IN,
            amount=Decimal("20"),
            work_order_number="ПС1",
            created_by_name="x",
        )
    )
    db_session.add(
        CashEntry(
            workshop_id=world["other"].id,
            entry_date=DAY,
            kind=KIND_CASH_OUT,
            amount=Decimal("5"),
            created_by_name="x",
        )
    )
    db_session.commit()
    access = _access(db_session, admin)

    book = cash_service.get_book(db_session, access, None, DAY, DAY)

    assert book["workshop_id"] is None
    assert book["opening"] == Decimal("100")
    assert book["totals"]["cash_in"] == Decimal("30")
    assert book["totals"]["cash_out"] == Decimal("5")
    assert book["closing"] == Decimal("125")
    assert len(book["entries"]) == 3
    assert len(cash_service.search_entries(db_session, access, None, "ПС1")) == 3

    # A cashier sees only their own desk, even without naming it.
    own = cash_service.get_book(db_session, _access(db_session, world["cashier"]), None, DAY, DAY)
    assert own["totals"]["cash_in"] == Decimal("10")
    assert own["totals"]["cash_out"] == Decimal("0")


# ---- «Запчасти» / «Зарплата» в Расходе НАЛ (2026-12-18) ---------------------------


def _out(db, world, **extra):
    return cash_service.create_entry(
        db,
        _access(db, world["cashier"]),
        workshop_id=world["body"].id,
        entry_date=DAY,
        kind=KIND_CASH_OUT,
        amount=Decimal("100"),
        comment=None,
        work_order_id=None,
        work_order_number=None,
        actor_user_id=world["cashier"].id,
        actor_name="Кассир Кассиров",
        **extra,
    )


def test_parts_and_salary_belong_to_cash_out_and_salary_needs_an_employee(
    db_session: Session, world: dict
) -> None:
    employee = Employee(full_name="Иванов Иван", specialty="Слесарь")
    db_session.add(employee)
    db_session.commit()

    parts = _out(db_session, world, is_parts=True)
    assert (parts.is_parts, parts.is_salary, parts.salary_employee_id) == (True, False, None)

    salary = _out(db_session, world, is_salary=True, salary_employee_id=employee.id)
    assert (salary.is_salary, salary.salary_employee_name) == (True, "Иванов Иван")

    with pytest.raises(CashInvalid):  # «Зарплата» без сотрудника
        _out(db_session, world, is_salary=True)

    # сотрудник без галки «Зарплата» отбрасывается
    ignored = _out(db_session, world, salary_employee_id=employee.id)
    assert (ignored.is_salary, ignored.salary_employee_id) == (False, None)

    # у прихода этих полей нет вовсе
    cash_in = _add(db_session, world, KIND_CASH_IN, "10")
    assert (cash_in.is_parts, cash_in.is_salary) == (False, False)


def test_excel_shows_parts_salary_and_employee_of_an_expense(
    client, db_session: Session, world: dict, auth_headers: dict
) -> None:
    import io

    from openpyxl import load_workbook

    employee = Employee(full_name="Петров Пётр", specialty="Слесарь")
    db_session.add(employee)
    db_session.commit()
    _out(db_session, world, is_salary=True, salary_employee_id=employee.id)
    _out(db_session, world, is_parts=True)
    headers = {**auth_headers, "X-Actor-User-Id": str(world["cashier"].id)}

    response = client.get(
        "/api/v1/cash/export",
        params={
            "workshop_id": str(world["body"].id),
            "date_from": "2026-10-10",
            "date_to": "2026-10-10",
        },
        headers=headers,
    )

    assert response.status_code == 200, response.text
    sheet = load_workbook(io.BytesIO(response.content)).active
    assert [c.value for c in sheet[3]][6:9] == ["Нет", "Да", "Петров Пётр"]
    assert [c.value for c in sheet[4]][6:9] == ["Да", "Нет", None]


def test_the_work_order_field_takes_only_an_existing_order(
    db_session: Session, world: dict
) -> None:
    """2026-12-18: «Заказ-наряд» - не свободный текст. Номер существующего ЗН привязывается к
    записи, несуществующий отклоняется; старая запись с текстом сохраняется с тем же текстом."""
    order = WorkOrder(
        external_number="ПС00012345",
        source_system="alpha-auto",
        document_date=datetime(2026, 10, 9, tzinfo=UTC),
        amount=Decimal("1"),
    )
    db_session.add(order)
    db_session.commit()

    entry = _add(db_session, world, KIND_CASH_OUT, "5", work_order_number=" пс00012345 ")
    assert (entry.work_order_id, entry.work_order_number) == (order.id, "ПС00012345")

    with pytest.raises(CashInvalid, match="не найден"):
        cash_service.create_entry(
            db_session,
            _access(db_session, world["cashier"]),
            workshop_id=world["body"].id,
            entry_date=DAY,
            kind=KIND_CASH_OUT,
            amount=Decimal("5"),
            comment=None,
            work_order_id=None,
            work_order_number="Запчасти",
            actor_user_id=world["cashier"].id,
            actor_name="Кассир Кассиров",
        )

    # Старая запись со свободным текстом (создана до запрета): тот же текст при правке остаётся.
    legacy = CashEntry(
        workshop_id=world["body"].id,
        entry_date=DAY,
        kind=KIND_CASH_OUT,
        amount=Decimal("7"),
        work_order_number="Запчасти",
        created_by_name="x",
    )
    db_session.add(legacy)
    db_session.commit()
    kept = cash_service.update_entry(
        db_session,
        _access(db_session, world["cashier"]),
        legacy.id,
        entry_date=DAY,
        kind=KIND_CASH_OUT,
        amount=Decimal("8"),
        comment=None,
        work_order_id=None,
        work_order_number="Запчасти",
        actor_user_id=world["cashier"].id,
        actor_name="Кассир Кассиров",
    )
    assert kept is not None and kept.work_order_number == "Запчасти"


# ---- без «Корректировки кассы» видны только свои записи (2026-12-18) -------------------


def test_without_the_view_flag_only_own_entries_are_visible(
    db_session: Session, world: dict
) -> None:
    db_session.add(RoleTabVisibility(role="Сотрудник", visible_tabs=["/cash"], cash_view=False))
    db_session.commit()
    other = _plain_cashier(db_session, world)  # тот же цех, без галки «Видеть кассу»
    mine = _add(db_session, world, KIND_CASH_IN, "100", DAY - timedelta(days=1), comment="моя")
    _add(db_session, world, KIND_CASH_IN, "10", DAY, comment="моя")
    foreign = CashEntry(
        workshop_id=world["body"].id,
        entry_date=DAY,
        kind=KIND_CASH_IN,
        amount=Decimal("7"),
        comment="чужая",
        created_by_id=other.id,
        created_by_name="Другой",
    )
    db_session.add(foreign)
    db_session.commit()
    del mine

    # у «чужого» пользователя - только его запись, суммы и остаток тоже по ней
    other_access = _access(db_session, other)
    assert other_access.can_correct is False
    book = cash_service.get_book(db_session, other_access, world["body"].id, DAY, DAY)
    assert [e["comment"] for e in book["entries"]] == ["чужая"]
    assert book["totals"]["cash_in"] == Decimal("7")
    # остатки на начало и на конец - по ВСЕМ записям кассы, у всех ролей одинаковые
    assert (book["opening"], book["closing"]) == (Decimal("100"), Decimal("117"))
    assert [
        e.comment for e in cash_service.search_entries(db_session, other_access, None, "моя")
    ] == []
    with pytest.raises(CashNotFound):  # чужую запись не открыть и не изменить
        cash_service.delete_entry(
            db_session,
            other_access,
            db_session.scalars(select(CashEntry).where(CashEntry.comment == "моя")).first().id,
            actor_user_id=other.id,
            actor_name="Другой",
        )

    # у роли с галкой «Видеть кассу» - всё, как раньше
    db_session.add(RoleTabVisibility(role="Старший", visible_tabs=["/cash"], cash_view=True))
    boss = _user(db_session, role="Старший", workshop_id=world["body"].id)
    db_session.commit()
    boss_access = _access(db_session, boss)
    assert boss_access.own_only is False
    full = cash_service.get_book(db_session, boss_access, world["body"].id, DAY, DAY)
    assert sorted(e["comment"] for e in full["entries"]) == ["моя", "чужая"]
    assert (full["opening"], full["closing"]) == (Decimal("100"), Decimal("117"))

    # то же в выгрузке Excel: строки операций свои, остатки по всей кассе
    from app.services import cash_export_service

    rows = cash_export_service.export_rows(db_session, other_access, world["body"].id, DAY, DAY)
    assert [(r[1], str(r[4])) for r in rows] == [
        ("Остаток на начало", "100.00"),
        ("Приход НАЛ", "7.00"),
        ("Остаток на конец", "117.00"),
    ]


def test_a_role_without_the_view_flag_still_works_with_the_cash_but_sees_only_its_own_entries(
    db_session: Session, world: dict
) -> None:
    """2026-12-18: галка «Видеть кассу» - про видимость чужих записей, а не про доступ к кассе."""
    db_session.add(
        RoleTabVisibility(
            role="Мастер приёмщик", visible_tabs=["/cash", "/planner"], cash_view=False
        )
    )
    master = _user(db_session, role="Мастер приёмщик", workshop_id=world["body"].id)
    db_session.commit()
    access = _access(db_session, master)
    assert access.workshop_ids == {world["body"].id}  # доступ к кассе есть
    assert cash_service.get_context(db_session, master.id)["own_entries_only"] is True

    _add(db_session, world, KIND_CASH_IN, "50", DAY, comment="чужая")  # запись кассира
    today = cash_service.today_msk()
    cash_service.create_entry(
        db_session,
        access,
        workshop_id=world["body"].id,
        entry_date=today,
        kind=KIND_CASH_IN,
        amount=Decimal("5"),
        comment="моя",
        work_order_id=None,
        work_order_number=None,
        actor_user_id=master.id,
        actor_name="Мастер",
    )
    book = cash_service.get_book(db_session, access, world["body"].id, today, today)
    assert [e["comment"] for e in book["entries"]] == ["моя"]

    # включили галку - видна вся касса
    row = db_session.scalars(
        select(RoleTabVisibility).where(RoleTabVisibility.role == "Мастер приёмщик")
    ).one()
    row.cash_view = True
    db_session.commit()
    full = _access(db_session, master)
    assert cash_service.get_context(db_session, master.id)["own_entries_only"] is False
    assert (
        len(cash_service.get_book(db_session, full, world["body"].id, DAY, today)["entries"]) == 2
    )


def test_search_filters_by_parts_and_salary_flags_together_with_text(
    db_session: Session, world: dict
) -> None:
    employee = Employee(full_name="Петров Пётр", specialty="Слесарь")
    db_session.add(employee)
    db_session.commit()
    parts = _out(db_session, world, is_parts=True)
    salary = _out(db_session, world, is_salary=True, salary_employee_id=employee.id)
    plain = _out(db_session, world)
    parts.comment, salary.comment, plain.comment = "Масло", "Аванс", "Масло прочее"
    db_session.commit()
    access = _access(db_session, world["cashier"])
    wid = world["body"].id

    def ids(text, **flags):
        return {e.id for e in cash_service.search_entries(db_session, access, wid, text, **flags)}

    assert ids("", parts=True) == {parts.id}
    assert ids("", salary=True) == {salary.id}
    assert ids("", parts=True, salary=True) == {parts.id, salary.id}
    assert ids("масл", parts=True) == {parts.id}  # флаг работает вместе с текстом
    assert ids("масл") == {parts.id, plain.id}
    assert ids("") == set()
