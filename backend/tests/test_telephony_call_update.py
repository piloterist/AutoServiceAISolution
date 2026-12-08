"""Ручная правка звонка: цех из справочника и галка «Целевой» (product ask, 2026-12-08) -
журнал изменений, устойчивость к пересчёту/импорту и влияние на конверсию по цеху."""

import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.call_record import (
    WORKSHOP_SOURCE_LINE,
    WORKSHOP_SOURCE_MANUAL,
    CallRecord,
)
from app.models.department import Department
from app.models.schedule_audit_log import ScheduleAuditLog
from app.models.workshop import Workshop
from app.services import call_workshop_service, conversion_service

PHONE = "9990000001"


def _workshop(db: Session, department: Department, workshop_type: str) -> Workshop:
    workshop = Workshop(
        department_id=department.id,
        workshop_type=workshop_type,
        posts_count=2,
        start_time="08:00:00",
        end_time="20:00:00",
        working_days=[0, 1, 2, 3, 4],
    )
    db.add(workshop)
    db.commit()
    return workshop


def _call(db: Session, **kw) -> CallRecord:
    values = dict(
        id=uuid.uuid4(),
        provider="zeon",
        external_id=str(uuid.uuid4()),
        call_date=date(2026, 10, 10),
        occurred_at=datetime(2026, 10, 10, 9, 0, tzinfo=UTC),
        call_type="IN",
        client=PHONE,
        line="pan",
        operator="302",
        wait_sec=5,
        talk_sec=40,
        answered=True,
    )
    values.update(kw)
    call = CallRecord(**values)
    db.add(call)
    db.commit()
    return call


@pytest.fixture()
def shops(db_session: Session):
    department = Department(name="Каховка")
    db_session.add(department)
    db_session.commit()
    return _workshop(db_session, department, "Слесарный"), _workshop(
        db_session, department, "Кузовной"
    )


def test_patch_changes_workshop_and_logs_it(client, auth_headers, db_session, shops) -> None:
    mech, body = shops
    call = _call(db_session, workshop_id=mech.id, workshop_source=WORKSHOP_SOURCE_LINE)

    headers = {**auth_headers, "X-Actor-Name": "%D0%98%D0%B2%D0%B0%D0%BD"}  # «Иван»
    res = client.patch(
        f"/api/v1/telephony/calls/{call.id}", json={"workshop_id": str(body.id)}, headers=headers
    )
    assert res.status_code == 200
    out = res.json()
    assert out["workshop_id"] == str(body.id)
    assert out["workshop_label"] == "Каховка — Кузовной"
    assert out["workshop_manual"] is True

    db_session.refresh(call)
    assert (call.workshop_id, call.workshop_source) == (body.id, WORKSHOP_SOURCE_MANUAL)
    [entry] = db_session.scalars(
        select(ScheduleAuditLog).where(ScheduleAuditLog.entity_id == call.id)
    ).all()
    assert (entry.entity_type, entry.action, entry.actor_name) == (
        "telephony_call",
        "update",
        "Иван",
    )
    assert entry.changes["workshop_label"] == {
        "old": "Каховка — Слесарный",
        "new": "Каховка — Кузовной",
    }


def test_manual_workshop_survives_recompute_and_unknown_ids_are_rejected(
    client, auth_headers, db_session, shops
) -> None:
    mech, body = shops
    call = _call(db_session, workshop_id=mech.id, workshop_source=WORKSHOP_SOURCE_LINE)
    client.patch(
        f"/api/v1/telephony/calls/{call.id}",
        json={"workshop_id": str(body.id)},
        headers=auth_headers,
    )

    call_workshop_service.recompute_all(db_session)
    db_session.refresh(call)
    assert (call.workshop_id, call.workshop_source) == (body.id, WORKSHOP_SOURCE_MANUAL)

    bad = client.patch(
        f"/api/v1/telephony/calls/{call.id}",
        json={"workshop_id": str(uuid.uuid4())},
        headers=auth_headers,
    )
    assert bad.status_code == 422
    missing = client.patch(
        f"/api/v1/telephony/calls/{uuid.uuid4()}", json={"is_target": True}, headers=auth_headers
    )
    assert missing.status_code == 404


def test_target_flag_toggle_is_logged_and_noop_is_not(
    client, auth_headers, db_session, shops
) -> None:
    call = _call(db_session)

    on = client.patch(
        f"/api/v1/telephony/calls/{call.id}", json={"is_target": True}, headers=auth_headers
    )
    assert on.json()["is_target"] is True
    again = client.patch(
        f"/api/v1/telephony/calls/{call.id}", json={"is_target": True}, headers=auth_headers
    )
    assert again.status_code == 200

    entries = db_session.scalars(
        select(ScheduleAuditLog).where(ScheduleAuditLog.entity_id == call.id)
    ).all()
    assert len(entries) == 1  # повторное «поставить» ничего не меняет - в журнал не пишется
    assert entries[0].changes["is_target"] == {"old": False, "new": True}
    db_session.refresh(call)
    assert call.is_target_manual is True


def test_conversion_counts_only_flagged_calls_and_follows_the_workshop(
    client, auth_headers, db_session, shops
) -> None:
    from app.models.workshop_source_department import WorkshopSourceDepartment

    mech, body = shops
    db_session.add(WorkshopSourceDepartment(workshop_id=mech.id, source_department="Слесарный"))
    db_session.add(WorkshopSourceDepartment(workshop_id=body.id, source_department="Кузовной"))
    db_session.commit()

    day = date(2026, 10, 10)
    # С галкой, но без темы - учитывается; с темой, но без галки - нет.
    flagged = _call(db_session, workshop_id=mech.id, is_target=True, topic_tag=None)
    _call(db_session, client="9990000002", workshop_id=mech.id, is_target=False, topic_tag="Шины")

    def targets(department: str | None) -> int:
        departments = [department] if department else None
        return conversion_service.get_conversion_summary(
            db_session, day, day, departments
        ).target_phones

    assert targets(None) == 1
    assert (targets("Слесарный"), targets("Кузовной")) == (1, 0)

    # Цех звонка поправили вручную - он переехал в конверсию кузовного цеха.
    client.patch(
        f"/api/v1/telephony/calls/{flagged.id}",
        json={"workshop_id": str(body.id)},
        headers=auth_headers,
    )
    assert (targets("Слесарный"), targets("Кузовной")) == (0, 1)

    # Галку поставили на звонок с темой - он тоже учитывается, галку сняли - нет.
    other = db_session.scalars(select(CallRecord).where(CallRecord.client == "9990000002")).one()
    client.patch(
        f"/api/v1/telephony/calls/{other.id}", json={"is_target": True}, headers=auth_headers
    )
    assert targets(None) == 2
    client.patch(
        f"/api/v1/telephony/calls/{flagged.id}", json={"is_target": False}, headers=auth_headers
    )
    assert targets(None) == 1
