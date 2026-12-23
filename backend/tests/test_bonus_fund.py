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
