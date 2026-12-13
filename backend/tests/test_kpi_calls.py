"""KPI по звонкам: источники для списка, отчёт «Был перезвон» / «Остался без ответа»."""

import uuid
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.call_record import CallRecord
from app.models.employee import Employee
from app.models.phone_source import PhoneSource

DAY = (2026, 12, 7)  # понедельник
URL = "/api/v1/telephony/kpi/report"


def _msk(hour: int, minute: int = 0) -> datetime:
    return datetime(*DAY, hour - 3, minute, tzinfo=UTC)  # время Москвы -> UTC


def _call(
    db: Session, when: datetime, client: str, *, call_type="IN", line="pan", talk=0, operator=None
) -> CallRecord:
    call = CallRecord(
        id=uuid.uuid4(),
        provider="zeon",
        external_id=str(uuid.uuid4()),
        call_date=when.date(),
        occurred_at=when,
        call_type=call_type,
        client=client,
        line=line if call_type == "IN" else None,
        operator=operator,
        wait_sec=7,
        talk_sec=talk,
        answered=talk > 0,
    )
    db.add(call)
    db.commit()
    return call


def _report(client: TestClient, headers: dict, lines: str = "pan", minutes: int = 120) -> dict:
    response = client.get(
        URL,
        params={
            "start_date": "2026-12-07",
            "end_date": "2026-12-07",
            "lines": lines,
            "callback_minutes": minutes,
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_report_marks_callbacks_late_and_unanswered(
    client: TestClient, auth_headers: dict, db_session: Session
) -> None:
    db_session.add(PhoneSource(line_code="pan", name="Яндекс Карты", group_name="Прочие"))
    db_session.commit()
    _call(db_session, _msk(9, 0), "9000000001", talk=40, operator="302")  # принят
    _call(db_session, _msk(10, 0), "9000000002")  # пропущен, перезвонили через 30 мин
    _call(db_session, _msk(10, 30), "9000000002", call_type="OUT", talk=20, operator="302")
    _call(db_session, _msk(11, 0), "9000000003")  # пропущен, перезвонили через 180 мин
    _call(db_session, _msk(14, 0), "9000000003", call_type="OUT", talk=0, operator="302")
    _call(db_session, _msk(12, 0), "9000000004")  # пропущен, без перезвона
    _call(db_session, _msk(13, 0), "9000000005")  # пропущен, клиент дозвонился сам через 20 мин
    _call(db_session, _msk(13, 20), "9000000005", talk=15, operator="303")
    _call(db_session, _msk(12, 30), "9000000006", line="pan2")  # другой источник - не берём
    _call(db_session, _msk(12, 40), "9000000007", call_type="OUT", talk=10)  # исходящий - не берём

    body = _report(client, auth_headers)
    rows = {r["client"]: r for r in body["rows"]}
    assert set(rows) == {"9000000001", "9000000002", "9000000003", "9000000004", "9000000005"}
    # 9000000005 позвонил второй раз (принят) - это тоже входящий по источнику
    assert body["total"] == 6
    assert rows["9000000001"]["callback_status"] is None and not rows["9000000001"]["violation"]
    assert rows["9000000001"]["source_name"] == "Яндекс Карты"
    ok = rows["9000000002"]
    assert (ok["callback_status"], ok["callback_minutes"], ok["callback_by"]) == (
        "called_back", 30.0, "us",
    )  # fmt: skip
    assert ok["violation"] is False
    late = rows["9000000003"]
    assert late["callback_status"] == "called_back" and late["callback_minutes"] == 180.0
    assert late["violation"] is True
    gone = rows["9000000004"]
    assert gone["callback_status"] == "no_reply" and gone["violation"] is True
    self_recall = [r for r in body["rows"] if r["client"] == "9000000005"][0]
    assert self_recall["callback_by"] == "client" and self_recall["callback_minutes"] == 20.0
    # итоги: пропущено 5 (02,03,04,05 и ... ) - считаем по факту
    assert body["missed"] == 4 and body["answered"] == 2
    assert body["called_back"] == 3 and body["no_reply"] == 1 and body["late"] == 1


def test_a_tighter_limit_makes_more_rows_red(
    client: TestClient, auth_headers: dict, db_session: Session
) -> None:
    _call(db_session, _msk(10, 0), "9000000002")
    _call(db_session, _msk(10, 30), "9000000002", call_type="OUT", talk=20)
    assert _report(client, auth_headers, minutes=120)["late"] == 0
    assert _report(client, auth_headers, minutes=20)["late"] == 1


def test_calls_of_employees_are_not_counted(
    client: TestClient, auth_headers: dict, db_session: Session
) -> None:
    db_session.add(Employee(full_name="Свой", specialty="Мастер", phone="8 900 000-00-09"))
    db_session.commit()
    _call(db_session, _msk(10, 0), "9000000009")
    assert _report(client, auth_headers)["total"] == 0


def test_report_validates_the_request(client: TestClient, auth_headers: dict) -> None:
    def get(**params):
        base = {"start_date": "2026-12-07", "end_date": "2026-12-07", "lines": "pan"}
        return client.get(URL, params={**base, **params}, headers=auth_headers)

    assert get(lines=" , ").status_code == 422
    assert get(end_date="2026-12-01").status_code == 422
    assert get(end_date="2027-06-01").status_code == 422
    assert get(callback_minutes=0).status_code == 422
    assert client.get(URL).status_code == 401


def test_sources_list_has_directory_and_unknown_lines(
    client: TestClient, auth_headers: dict, db_session: Session
) -> None:
    db_session.add(PhoneSource(line_code="pan", name="Яндекс Карты", group_name="Прочие"))
    db_session.commit()
    _call(db_session, _msk(9, 0), "9000000001", line="zzz")
    names = {
        s["line_code"]: s["name"]
        for s in client.get("/api/v1/telephony/kpi/sources", headers=auth_headers).json()["sources"]
    }
    assert names == {"pan": "Яндекс Карты", "zzz": "Неизвестная линия zzz"}


def test_user_kpi_fields_roundtrip(client: TestClient, auth_headers: dict) -> None:
    payload = {
        "full_name": "Оператор",
        "login": "kpi_user",
        "password": "secret1",
        "role": "Сотрудник",
        "theme": "light",
        "kpi_source_lines": ["pan", " pan ", "", "pan2"],
        "kpi_callback_minutes": 90,
        "kpi_control_calls": True,
    }
    created = client.post("/api/v1/settings/users", json=payload, headers=auth_headers)
    assert created.status_code == 201, created.text
    user = created.json()
    assert user["kpi_source_lines"] == ["pan", "pan2"]  # без пустых и повторов
    assert user["kpi_callback_minutes"] == 90 and user["kpi_control_calls"] is True
    update = {k: v for k, v in payload.items() if k != "password"}
    update.update(kpi_source_lines=["pan2"], kpi_control_calls=False)
    updated = client.put(f"/api/v1/settings/users/{user['id']}", json=update, headers=auth_headers)
    assert updated.status_code == 200, updated.text
    assert updated.json()["kpi_source_lines"] == ["pan2"]
    assert updated.json()["kpi_control_calls"] is False
    bad = {**update, "kpi_callback_minutes": 0}
    assert (
        client.put(
            f"/api/v1/settings/users/{user['id']}", json=bad, headers=auth_headers
        ).status_code
        == 422
    )


def test_a_client_recall_later_than_the_limit_is_red_too(
    client: TestClient, auth_headers: dict, db_session: Session
) -> None:
    _call(db_session, _msk(10, 0), "9000000005")  # пропущен
    _call(db_session, _msk(12, 30), "9000000005", talk=15, operator="303")  # сам, через 150 мин
    rows = [r for r in _report(client, auth_headers)["rows"] if r["callback_status"]]
    assert len(rows) == 1
    assert (rows[0]["callback_by"], rows[0]["callback_minutes"]) == ("client", 150.0)
    assert rows[0]["violation"] is True
    in_time = [
        r for r in _report(client, auth_headers, minutes=180)["rows"] if r["callback_status"]
    ]
    assert in_time[0]["violation"] is False
