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


# ---- Страховщик: прогрессивная шкала от базы «Бонусный фонд» листа «Прибыльность» ---------


def _fake_profit_sheet(rows):
    headers = ["Год", "Месяц", "Автомобиль", "Прибыль/Убыток", "Бонусный фонд"]
    rows = [[*row[:3], row[3], row[3]] for row in rows]  # прибыль = бонус, пустая у строк без цифр
    return {
        "built_at": "2026-12-25T10:00:00+00:00",
        "sheets": [
            {
                "key": "profitability",
                "title": "Прибыльность",
                "headers": headers,
                "formats": [None, None, None, "money", "money"],
                "rows": rows,
                "row_colors": ["green"] * len(rows),
            }
        ],
    }


def test_progressive_bonus_matches_the_slide_example() -> None:
    from decimal import Decimal

    from app.services.bonus_calc_service import progressive_bonus

    tiers = progressive_bonus(Decimal("1031000"))
    assert [t["part"] for t in tiers] == [1031000, 0, 0]
    assert sum(t["amount"] for t in tiers) == 87635  # слайд: 1 031 000 x 8,5% = 87 635

    tiers = progressive_bonus(Decimal("2500000"))  # значение по умолчанию в макросе презентации
    assert [t["amount"] for t in tiers] == [127500, 25000, 12500]

    assert [t["amount"] for t in progressive_bonus(Decimal("-5000"))] == [0, 0, 0]


def test_insurance_calculation_takes_the_base_from_the_profitability_sheet(
    client, auth_headers, monkeypatch
) -> None:
    from app.services import insurance_report_service

    rows = [
        [2026, "Ноябрь", "A", 1500000.0],
        [2026, "Ноябрь", "A (внутренний)", None],  # значения только в первой строке блока
        [2026, "Ноябрь", "B", 31000.0],
        [2026, "Октябрь", "C", 999999.0],  # другой месяц - не в базе
    ]
    monkeypatch.setattr(
        insurance_report_service,
        "get_report",
        lambda db, fresh=False: _fake_profit_sheet(rows),
    )

    created = _calc(client, auth_headers, "insurance", 2026, 11)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["bonus_fund"] == 1531000  # база = Бонусный фонд за ноябрь
    assert body["bonus"] == 127500 + 1000 * 0.05 * 31  # 1 500 000 x 8,5% + 31 000 x 5% = 129 050
    details = body["details"]
    assert details["salary"] == 120000
    assert details["total"] == body["bonus"] + 120000
    assert len(details["sheet"]["rows"]) == 4  # лист «Прибыльность» сохранён целиком

    # лист заморожен в версии: позже в отчёте строки меняются, а версия остаётся прежней
    rows.append([2026, "Ноябрь", "D", 500000.0])
    again = client.get(f"{URL}/items/{body['id']}", headers=auth_headers).json()
    assert len(again["details"]["sheet"]["rows"]) == 4


# ---- Настройки -> Расчеты бонусов: ступени и фиксированная часть «Страховщика» -------------------


def test_settings_default_save_and_use_in_calculation(client, auth_headers, monkeypatch) -> None:
    from app.services import insurance_report_service

    defaults = client.get(f"{URL}/settings/insurance", headers=auth_headers).json()["config"]
    assert defaults["salary"] == 120000
    assert [(t["to"], t["rate"]) for t in defaults["tiers"]] == [
        (1500000, 8.5),
        (2000000, 5),
        (None, 2.5),
    ]

    saved = client.put(
        f"{URL}/settings/insurance",
        headers=auth_headers,
        json={
            "salary": 100000,
            "tiers": [{"to": 1000000, "rate": 10}, {"to": None, "rate": 4}],
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["config"]["tiers"][1]["to"] is None  # последняя ступень - без границы

    rows = [[2026, "Ноябрь", "A", 1500000.0]]
    monkeypatch.setattr(
        insurance_report_service, "get_report", lambda db, fresh=False: _fake_profit_sheet(rows)
    )
    body = _calc(client, auth_headers, "insurance", 2026, 11).json()
    assert body["bonus"] == 100000 + 500000 * 0.04  # 1 000 000 x 10% + 500 000 x 4% = 120 000
    assert body["details"]["salary"] == 100000
    assert body["details"]["total"] == 220000
    assert [t["rate"] for t in body["details"]["tiers"]] == [0.1, 0.04]
    # список закладки отдаёт текущие настройки (для формы расчёта до нажатия «Рассчитать»)
    listing = client.get(f"{URL}/groups/insurance", headers=auth_headers).json()
    assert listing["config"]["salary"] == 100000


def test_settings_validation(client, auth_headers) -> None:
    def put(payload):
        return client.put(f"{URL}/settings/insurance", headers=auth_headers, json=payload)

    ok_tiers = [{"to": 1000, "rate": 5}, {"to": None, "rate": 2}]
    assert put({"salary": -1, "tiers": ok_tiers}).status_code == 422
    assert put({"salary": 1, "tiers": []}).status_code == 422
    assert (
        put(
            {"salary": 1, "tiers": [{"to": 1000, "rate": 120}, {"to": None, "rate": 2}]}
        ).status_code
        == 422
    )
    assert (
        put(
            {
                "salary": 1,
                "tiers": [
                    {"to": 2000, "rate": 5},
                    {"to": 1000, "rate": 3},
                    {"to": None, "rate": 2},
                ],
            }
        ).status_code
        == 422
    )  # границы должны расти
    assert (
        client.put(
            f"{URL}/settings/manager", headers=auth_headers, json={"salary": 1, "tiers": ok_tiers}
        ).status_code
        == 422
    )


# ---- «Страховщик»: исключение блоков листа «Прибыльность», предпросмотр и сохранение -------------


def _fake_blocks_sheet():
    """Лист: ноябрь - два блока (A: 1 000 000, B: 600 000), у каждого вторая строка без цифр."""
    headers = ["Год", "Месяц", "Автомобиль", "Прибыль/Убыток", "Бонусный фонд"]
    rows = [
        [2026, "Октябрь", "X", 5.0, 5.0],  # другой месяц
        [2026, "Ноябрь", "A", 1000000.0, 1000000.0],
        [2026, "Ноябрь", "A (внутр.)", None, None],
        [2026, "Ноябрь", "B", 600000.0, 600000.0],
        [2026, "Ноябрь", "B (внутр.)", None, None],
    ]
    return {
        "built_at": "2026-12-25T10:00:00+00:00",
        "sheets": [
            {
                "key": "profitability",
                "title": "Прибыльность",
                "headers": headers,
                "formats": [None, None, None, "money", "money"],
                "rows": rows,
                "row_colors": ["green"] * len(rows),
            }
        ],
    }


def test_preview_does_not_save_and_exclusion_changes_the_base(
    client, auth_headers, monkeypatch
) -> None:
    from app.services import insurance_report_service

    monkeypatch.setattr(
        insurance_report_service, "get_report", lambda db, fresh=False: _fake_blocks_sheet()
    )

    def preview(excluded):
        response = client.post(
            f"{URL}/groups/insurance/preview",
            headers=auth_headers,
            json={"year": 2026, "month": 11, "excluded": excluded},
        )
        assert response.status_code == 200, response.text
        return response.json()

    full = preview([])
    assert full["base"] == 1600000 and full["blocks"] == 2
    assert len(full["sheet"]["rows"]) == 4  # только строки ноября
    assert full["sheet"]["block_ids"] == [0, 0, 1, 1]  # у каждой строки - номер её блока
    assert [t["amount"] for t in full["tiers"]] == [127500, 5000, 0]

    without_b = preview([1])
    assert without_b["base"] == 1000000 and without_b["excluded"] == [1]
    assert without_b["bonus"] == 85000

    # предпросмотр версию не создаёт
    assert client.get(f"{URL}/groups/insurance", headers=auth_headers).json()["rows"] == []


def test_save_keeps_exclusions_and_detects_changed_sheet(client, auth_headers, monkeypatch) -> None:
    from app.services import insurance_report_service

    sheet = {"current": _fake_blocks_sheet()}
    monkeypatch.setattr(
        insurance_report_service, "get_report", lambda db, fresh=False: sheet["current"]
    )
    shown = client.post(
        f"{URL}/groups/insurance/preview",
        headers=auth_headers,
        json={"year": 2026, "month": 11, "excluded": [1]},
    ).json()

    saved = client.post(
        f"{URL}/groups/insurance/calculate",
        headers={**auth_headers, "X-Actor-Name": "%D0%98%D0%B2%D0%B0%D0%BD"},
        json={"year": 2026, "month": 11, "excluded": [1], "signature": shown["signature"]},
    )
    assert saved.status_code == 201, saved.text
    body = saved.json()
    assert body["bonus_fund"] == 1000000  # блок B исключён
    assert body["details"]["excluded"] == [1]
    assert len(body["details"]["sheet"]["rows"]) == 5  # в версии лист хранится целиком

    # данные листа изменились после предпросмотра: сохранять расчёт по старым цифрам нельзя
    sheet["current"]["sheets"][0]["rows"][1][4] = 999.0
    stale = client.post(
        f"{URL}/groups/insurance/calculate",
        headers=auth_headers,
        json={"year": 2026, "month": 11, "excluded": [1], "signature": shown["signature"]},
    )
    assert stale.status_code == 409


def test_a_version_can_be_deleted_even_when_approved(client, auth_headers) -> None:
    first = _calc(client, auth_headers, "manager", 2026, 11).json()
    second = _calc(client, auth_headers, "manager", 2026, 11).json()
    client.post(f"{URL}/items/{first['id']}/approve", headers=auth_headers)

    deleted = client.delete(f"{URL}/items/{first['id']}", headers=auth_headers)

    assert deleted.status_code == 204
    assert client.get(f"{URL}/items/{first['id']}", headers=auth_headers).status_code == 404
    assert client.get(f"{URL}/items/{second['id']}", headers=auth_headers).status_code == 200
    assert client.delete(f"{URL}/items/{first['id']}", headers=auth_headers).status_code == 404
