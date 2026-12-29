"""Исполнители строк работ ЗН и рекомендации по автомобилю (импорт из 1С, «лампочка», окно)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from app.models.car_recommendation import CarRecommendation
from app.services import recommendation_service

VIN = "WVWZZZ3CZFE802697"


def _order(number: str, vin: str | None = VIN, executors: list[dict] | None = None) -> dict:
    record = {
        "number": number,
        "date": "2026-12-28T16:28:24",
        "customer": "Клиент",
        "car": "VW",
        "vin": vin,
        "amount": 5000,
        "status": "Выполнен",
        "repair_type": "Текущий",
        "labor": [
            {"operation": "Диагностика", "total": 2500, "line_key": "L1"},
            {"operation": "Опрессовка", "total": 2500, "line_key": "L2"},
        ],
    }
    if executors is not None:
        record["executors"] = executors
    return record


def _import(client: TestClient, headers: dict, records: list[dict], batch: str = "b1") -> None:
    body = {
        "source": "alpha-auto",
        "entity": "work_orders",
        "exported_at": "2026-12-29T10:00:00",
        "batch_id": batch,
        "records": records,
    }
    response = client.post("/api/v1/import/work-orders", json=body, headers=headers)
    assert response.status_code == 200, response.text


def _detail(client: TestClient, headers: dict, number: str) -> dict:
    items = client.get("/api/v1/work-orders", headers=headers, params={"limit": 100}).json()[
        "items"
    ]
    item = next(i for i in items if i["external_number"] == number)
    return client.get(f"/api/v1/work-orders/{item['id']}", headers=headers).json()


def test_executors_are_stored_per_labor_line_and_replaced_on_reimport(
    client: TestClient, auth_headers: dict
) -> None:
    executors = [
        {"line_key": "L1", "employee": "Иванов И.", "workshop": "Слесарный", "percent": 60},
        {"line_key": "L1", "employee": "Петров П.", "workshop": "Слесарный", "percent": 40},
        {"line_key": "L2", "employee": "Сидоров С.", "workshop": "Слесарный", "percent": 100},
    ]
    _import(client, auth_headers, [_order("ЗН-1", executors=executors)])

    detail = _detail(client, auth_headers, "ЗН-1")
    assert [line["line_key"] for line in detail["labor"]] == ["L1", "L2"]
    pairs = sorted(
        (e["line_key"], e["employee_name"], Decimal(e["percent"])) for e in detail["executors"]
    )
    assert pairs == [
        ("L1", "Иванов И.", Decimal("60")),
        ("L1", "Петров П.", Decimal("40")),
        ("L2", "Сидоров С.", Decimal("100")),
    ]

    # повторная выгрузка без поля executors исполнителей не трогает
    _import(client, auth_headers, [_order("ЗН-1")], batch="b2")
    assert len(_detail(client, auth_headers, "ЗН-1")["executors"]) == 3
    # с полем - заменяет (в 1С исполнителя убрали)
    only = [{"line_key": "L2", "employee": "Сидоров С.", "workshop": "Слесарный", "percent": 100}]
    _import(client, auth_headers, [_order("ЗН-1", executors=only)], batch="b3")
    assert [e["employee_name"] for e in _detail(client, auth_headers, "ЗН-1")["executors"]] == [
        "Сидоров С."
    ]


def _recs_payload(records: list[dict], vin: str = VIN) -> dict:
    return {
        "source": "alpha-auto",
        "entity": "car_recommendations",
        "exported_at": "2026-12-29T10:00:00",
        "batch_id": "r1",
        "cars": [{"vin": vin, "vehicle": "VW Polo", "records": records}],
    }


def _rec(item: str, period: str, **extra) -> dict:
    return {"period": f"{period}T00:00:00", "item": item, "quantity": 1, "amount": 1000, **extra}


def test_recommendations_lamp_states_and_window(client: TestClient, auth_headers: dict) -> None:
    today = datetime.now(UTC).date()
    future = (today + timedelta(days=20)).isoformat() + "T00:00:00"
    past = (today - timedelta(days=5)).isoformat() + "T00:00:00"
    _import(client, auth_headers, [_order("ЗН-А"), _order("ЗН-Б", vin=None)])

    # нет рекомендаций - серая
    assert _detail(client, auth_headers, "ЗН-А")["recommendation_state"] == "none"

    # есть только устаревшая и выполненная - жёлтая
    stale = [
        _rec("Старая", "2026-11-01", actual_until=past),
        _rec("Сделана", "2026-12-01", actual_until=future, done=True),
        _rec("Отклонена", "2026-12-02", actual_until=future, refusal_reason="Другое"),
        _rec("До 2025", "2024-12-31", actual_until=future),  # старше 01.01.2025 - не грузим
    ]
    response = client.post(
        "/api/v1/import/car-recommendations", json=_recs_payload(stale), headers=auth_headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["inserted"] == 3
    assert _detail(client, auth_headers, "ЗН-А")["recommendation_state"] == "stale"

    # плюс актуальная - зелёная; повторная выгрузка заменяет прежние записи автомобиля
    fresh = stale[:3] + [
        _rec("Свежая", "2026-12-29", actual_until=future, amount=2500, item_kind="work")
    ]
    client.post(
        "/api/v1/import/car-recommendations", json=_recs_payload(fresh), headers=auth_headers
    )
    detail = _detail(client, auth_headers, "ЗН-А")
    assert detail["recommendation_state"] == "actual"

    window = client.get(
        f"/api/v1/work-orders/{detail['id']}/recommendations", headers=auth_headers
    ).json()
    assert window["state"] == "actual"
    statuses = {item["item_name"]: item["status"] for item in window["items"]}
    assert statuses == {
        "Старая": "stale",
        "Сделана": "done",
        "Отклонена": "refused",
        "Свежая": "actual",
    }
    assert Decimal(window["totals"]["total"]) == Decimal("2500") and Decimal(
        window["totals"]["work"]
    ) == Decimal("2500")

    # у ЗН без VIN лампочка серая и окно пустое
    nolamp = _detail(client, auth_headers, "ЗН-Б")
    assert nolamp["recommendation_state"] == "none"
    empty = client.get(
        f"/api/v1/work-orders/{nolamp['id']}/recommendations", headers=auth_headers
    ).json()
    assert empty["state"] == "none" and empty["items"] == []

    # лампочка есть и в списке ЗН
    items = client.get("/api/v1/work-orders", headers=auth_headers, params={"limit": 100}).json()[
        "items"
    ]
    assert {i["external_number"]: i["recommendation_state"] for i in items} == {
        "ЗН-А": "actual",
        "ЗН-Б": "none",
    }


def test_status_priority_and_staleness() -> None:
    today = date(2026, 12, 29)

    def rec(**kw) -> CarRecommendation:
        return CarRecommendation(car_key=VIN, period=today, **{"done": False, **kw})

    assert recommendation_service.status_of(rec(actual_until=today), today) == "actual"
    assert (
        recommendation_service.status_of(rec(actual_until=today - timedelta(days=1)), today)
        == "stale"
    )
    assert recommendation_service.status_of(rec(actual_until=None), today) == "actual"
    assert (
        recommendation_service.status_of(rec(done=True, refusal_reason="Другое"), today)
        == "refused"
    )
