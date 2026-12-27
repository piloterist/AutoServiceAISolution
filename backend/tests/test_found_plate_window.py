# ruff: noqa: F811
"""Заезд без номера / со слабым чтением и найденный повторным чтением номер (2026-12-27, Бокс 2):
в течение 15 минут это та же машина (номер и кадр заезда обновляются), позже - уверенный номер
(от 80 %) означает другую машину."""

import base64

from sqlalchemy import select

from app.models.bay import BayEvent, BayOccupancy
from app.services import bay_service
from tests.test_bay_planner import (  # noqa: F401
    _entry_read,
    _found,
    _plateless,
    bay_id,
    moment,
    statuses,
    workshop,
)

JPEG = base64.b64encode(b"\xff\xd8new-frame\xff\xd9").decode()


def _stays(db_session):
    db_session.expire_all()
    return db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()


def test_a_sure_plate_within_15_minutes_is_the_same_plateless_car(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(10, 40))
    _found(client, auth_headers, bay_id, "Н192ОР977", 0.95, moment(10, 54))
    stays = _stays(db_session)
    assert [s.plate for s in stays] == ["Н192ОР977"] and stays[0].ended_at is None


def test_a_sure_plate_after_15_minutes_is_another_car(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """Так и было: без номера с 10:40, номер Н192ОР977 прочитан в 11:12 - это новая машина."""
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(10, 40))
    found = _found(client, auth_headers, bay_id, "Н192ОР977", 0.95, moment(11, 12))
    stays = _stays(db_session)
    assert [s.plate for s in stays] == [None, "Н192ОР977"]
    assert stays[0].ended_at is not None and stays[0].ended_at <= stays[1].started_at
    assert stays[1].ended_at is None
    assert stays[1].started_at == moment(11, 12)
    assert found["plate"] == "Н192ОР977"


def test_a_weaker_plate_after_15_minutes_still_only_corrects_the_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(10, 40))
    _found(client, auth_headers, bay_id, "Н192ОР977", 0.7, moment(11, 12))
    stays = _stays(db_session)
    assert [s.plate for s in stays] == ["Н192ОР977"]


def test_a_weak_read_stay_follows_the_same_window(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _entry_read(client, auth_headers, bay_id, "С339СС33", moment(10, 40), percent=16, frames=28)
    _found(client, auth_headers, bay_id, "Н192ОР977", 0.95, moment(10, 50))  # в окне: та же
    assert [s.plate for s in _stays(db_session)] == ["Н192ОР977"]


def test_a_weak_read_stay_after_the_window_is_replaced_by_a_sure_other_plate(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _entry_read(client, auth_headers, bay_id, "С339СС33", moment(10, 40), percent=16, frames=28)
    _found(client, auth_headers, bay_id, "Н192ОР977", 0.95, moment(11, 12))
    assert [s.plate for s in _stays(db_session)] == ["С339СС33", "Н192ОР977"]


def test_the_entry_frame_is_replaced_by_the_frame_where_the_plate_was_read(
    client, auth_headers, bay_id, workshop, statuses, db_session, monkeypatch
) -> None:
    stored: dict[str, bytes] = {}

    def fake_upload(db, bay, path, data, overwrite):
        stored[path] = data
        return True

    monkeypatch.setattr(bay_service, "_upload", fake_upload)
    monkeypatch.setattr("app.services.bay_planner._upload", fake_upload)
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(10, 40))
    response = client.post(
        f"/api/v1/bays/{bay_id}/events",
        json={
            "event_type": "plate_found",
            "plate": "Н192ОР977",
            "ocr_confidence": 0.95,
            "occurred_at": moment(10, 50).isoformat(),
            "snapshot_base64": JPEG,
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    db_session.expire_all()
    entry = db_session.scalars(
        select(BayEvent).where(BayEvent.event_type == "entry_confirmed")
    ).one()
    assert entry.snapshot_path in stored
    assert stored[entry.snapshot_path] == base64.b64decode(JPEG)
