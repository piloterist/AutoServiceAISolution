"""Ручная оплата ЗН («Внести оплату») и право «Ручная оплата ЗН» (product ask, 2026-12-03)."""

from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import quote

from sqlalchemy import select

from app.models.role_tab_visibility import RoleTabVisibility
from app.models.schedule_audit_log import ScheduleAuditLog
from app.models.user import ROLE_ADMIN, ROLE_EMPLOYEE, ROLE_MANAGER, User
from app.models.work_order import WorkOrder
from app.models.work_order_payment_event import WorkOrderPaymentEvent
from app.services import manual_payments
from app.services.payment_duplicates import mark_duplicate_payments


def _order(db, amount="10000") -> WorkOrder:
    order = WorkOrder(
        external_number="WO-MANUAL",
        source_system="alpha-auto",
        document_date=datetime(2026, 12, 1, tzinfo=UTC),
        amount=Decimal(amount),
        vehicle_description="Haval Jolion",
    )
    db.add(order)
    db.flush()
    return order


def _user(db, role: str) -> User:
    user = User(full_name=f"Тест {role}", login=f"u-{role}", password_hash="x", role=role)
    db.add(user)
    db.flush()
    return user


def _headers(auth_headers, user: User) -> dict[str, str]:
    return {
        **auth_headers,
        "X-Actor-User-Id": str(user.id),
        "X-Actor-Name": quote(user.full_name),
    }


def _url(order: WorkOrder, event_id=None) -> str:
    base = f"/api/v1/work-orders/{order.id}/payments"
    return base if event_id is None else f"{base}/{event_id}"


def test_admin_adds_edits_and_deletes_a_manual_payment_and_every_step_is_logged(
    client, auth_headers, db_session
) -> None:
    order = _order(db_session)
    admin = _user(db_session, ROLE_ADMIN)
    db_session.commit()
    headers = _headers(auth_headers, admin)

    created = client.post(
        _url(order), json={"amount": 2500.5, "comment": "Наличные в кассе"}, headers=headers
    )
    assert created.status_code == 200
    body = created.json()
    assert (body["is_manual"], body["comment"], body["created_by_name"]) == (
        True,
        "Наличные в кассе",
        admin.full_name,
    )
    assert Decimal(body["amount"]) == Decimal("2500.50")

    detail = client.get(f"/api/v1/work-orders/{order.id}", headers=auth_headers).json()
    assert [Decimal(e["amount"]) for e in detail["payment_events"]] == [Decimal("2500.50")]
    assert Decimal(detail["paid_amount"]) == Decimal("2500.50")  # сумма идёт в «Оплачено»

    updated = client.put(
        _url(order, body["id"]),
        json={"amount": 3000, "comment": "Исправили сумму"},
        headers=headers,
    )
    assert updated.status_code == 200
    assert Decimal(updated.json()["amount"]) == Decimal("3000.00")

    assert client.delete(_url(order, body["id"]), headers=headers).status_code == 204
    assert db_session.scalars(select(WorkOrderPaymentEvent)).all() == []

    actions = [
        row.action
        for row in db_session.scalars(
            select(ScheduleAuditLog)
            .where(ScheduleAuditLog.entity_type == manual_payments.ENTITY_TYPE)
            .order_by(ScheduleAuditLog.created_at)
        )
    ]
    assert sorted(actions) == ["create", "delete", "update"]


def test_comment_and_amount_are_required(client, auth_headers, db_session) -> None:
    order = _order(db_session)
    admin = _user(db_session, ROLE_ADMIN)
    db_session.commit()
    headers = _headers(auth_headers, admin)

    assert (
        client.post(_url(order), json={"amount": 100, "comment": "  "}, headers=headers).status_code
        == 422
    )
    assert (
        client.post(_url(order), json={"amount": None, "comment": "x"}, headers=headers).status_code
        == 422
    )
    assert (
        client.post(_url(order), json={"amount": 0, "comment": "x"}, headers=headers).status_code
        == 422
    )


def test_the_right_decides_who_may_add_a_payment(client, auth_headers, db_session) -> None:
    order = _order(db_session)
    manager = _user(db_session, ROLE_MANAGER)
    employee = _user(db_session, ROLE_EMPLOYEE)
    db_session.add(
        RoleTabVisibility(role=ROLE_MANAGER, visible_tabs=["/cockpit"], manual_payments=True)
    )
    db_session.add(RoleTabVisibility(role=ROLE_EMPLOYEE, visible_tabs=["/cockpit"]))
    db_session.commit()
    payload = {"amount": 100, "comment": "Оплата"}

    ok = client.post(_url(order), json=payload, headers=_headers(auth_headers, manager))
    denied = client.post(_url(order), json=payload, headers=_headers(auth_headers, employee))
    anonymous = client.post(_url(order), json=payload, headers=auth_headers)

    assert ok.status_code == 200
    assert denied.status_code == 403
    assert anonymous.status_code == 403


def test_payments_from_1c_cannot_be_edited_or_deleted_here(
    client, auth_headers, db_session
) -> None:
    order = _order(db_session)
    admin = _user(db_session, ROLE_ADMIN)
    imported = WorkOrderPaymentEvent(
        work_order_id=order.id,
        paid_at=datetime(2026, 12, 1, tzinfo=UTC),
        amount=Decimal("500"),
        source_document_id="doc-1c",
        line_number=1,
    )
    db_session.add(imported)
    db_session.commit()
    headers = _headers(auth_headers, admin)

    assert (
        client.put(
            _url(order, imported.id), json={"amount": 1, "comment": "x"}, headers=headers
        ).status_code
        == 409
    )
    assert client.delete(_url(order, imported.id), headers=headers).status_code == 409


def test_manual_payments_are_never_marked_as_duplicates(db_session) -> None:
    order = _order(db_session, amount="1000")
    admin = _user(db_session, ROLE_ADMIN)
    db_session.commit()
    for _ in range(2):  # две одинаковые ручные оплаты на всю сумму - не «дубли 1С»
        manual_payments.create_payment(
            db_session,
            order.id,
            amount=Decimal("1000"),
            comment="Оплата",
            actor_user_id=admin.id,
            actor_name=admin.full_name,
        )

    assert mark_duplicate_payments(db_session, [order.id]) == 0
    rows = db_session.scalars(select(WorkOrderPaymentEvent)).all()
    assert [row.is_fictitious for row in rows] == [False, False]


def test_the_checkbox_applies_to_admin_too(client, auth_headers, db_session) -> None:
    order = _order(db_session)
    admin = _user(db_session, ROLE_ADMIN)
    db_session.add(
        RoleTabVisibility(role=ROLE_ADMIN, visible_tabs=["/cockpit"], manual_payments=False)
    )
    db_session.commit()
    payload = {"amount": 100, "comment": "Оплата"}

    assert (
        client.post(_url(order), json=payload, headers=_headers(auth_headers, admin)).status_code
        == 403
    )

    row = db_session.scalars(select(RoleTabVisibility)).one()
    row.manual_payments = True
    db_session.commit()
    assert (
        client.post(_url(order), json=payload, headers=_headers(auth_headers, admin)).status_code
        == 200
    )
