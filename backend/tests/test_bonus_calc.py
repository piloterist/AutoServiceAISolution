"""Финансы -> Расчет бонусов: версии расчёта, слепок, «Утвердить» (Выплачено)."""

from urllib.parse import quote

URL = "/api/v1/bonus-calc"


def _calc(client, headers, group, year, month, actor="Иван"):
    return client.post(
        f"{URL}/groups/{group}/calculate",
        json={"year": year, "month": month},
        headers={**headers, "X-Actor-Name": quote(actor)},
    )


def test_calculation_creates_versions_per_month(client, auth_headers) -> None:
    first = _calc(client, auth_headers, "insurance", 2026, 11)
    assert first.status_code == 201, first.text
    assert (first.json()["year"], first.json()["month"], first.json()["version"]) == (2026, 11, 1)
    assert first.json()["calculated_by"] == "Иван"

    second = _calc(client, auth_headers, "insurance", 2026, 11)
    other_month = _calc(client, auth_headers, "insurance", 2026, 10)
    other_group = _calc(client, auth_headers, "manager", 2026, 11)
    assert second.json()["version"] == 2
    assert other_month.json()["version"] == 1
    assert other_group.json()["version"] == 1  # у каждой закладки свои версии

    rows = client.get(f"{URL}/groups/insurance", headers=auth_headers).json()["rows"]
    assert [(r["year"], r["month"], r["version"]) for r in rows] == [
        (2026, 11, 2),
        (2026, 11, 1),
        (2026, 10, 1),
    ]  # свежий месяц первым, внутри месяца старшая версия первой


def test_item_detail_has_snapshot_and_formulas(client, auth_headers) -> None:
    created = _calc(client, auth_headers, "receptionist", 2026, 12).json()
    detail = client.get(f"{URL}/items/{created['id']}", headers=auth_headers).json()
    assert detail["snapshot"] and detail["formulas"]
    assert detail["paid"] is False


def test_approve_marks_the_version_as_paid(client, auth_headers) -> None:
    created = _calc(client, auth_headers, "manager", 2026, 11).json()
    approved = client.post(
        f"{URL}/items/{created['id']}/approve",
        headers={**auth_headers, "X-Actor-Name": "%D0%9F%D0%B5%D1%82%D1%80"},  # «Петр»
    )
    assert approved.status_code == 200
    assert approved.json()["paid"] is True
    assert approved.json()["paid_by"] == "Петр"
    assert approved.json()["paid_at"]


def test_invalid_period_and_group_are_rejected(client, auth_headers) -> None:
    assert _calc(client, auth_headers, "insurance", 2026, 13).status_code == 422
    assert _calc(client, auth_headers, "unknown", 2026, 11).status_code == 422
    assert client.get(f"{URL}/groups/unknown", headers=auth_headers).status_code == 404
