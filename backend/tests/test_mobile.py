from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.role_tab_visibility import NAV_TAB_KEYS
from app.models.user import ROLE_MECHANIC, ROLES
from app.models.work_order import WorkOrder
from app.services import bay_service, plate_reader


@pytest.fixture(autouse=True)
def _reset_known_plates_cache() -> None:
    bay_service._known_cache = None


def _order(number: str, car: str, status: str | None = None) -> WorkOrder:
    return WorkOrder(
        external_number=number,
        document_date=datetime(2026, 12, 29, tzinfo=UTC),
        amount=0,
        vehicle_description=car,
        status=status,
    )


def test_mechanic_role_and_mobile_tab_exist() -> None:
    assert ROLE_MECHANIC == "Механик" and ROLE_MECHANIC in ROLES
    assert "/mobile" in NAV_TAB_KEYS


def test_manual_plate_finds_the_open_work_order(
    client: TestClient, auth_headers: dict, db_session: Session
) -> None:
    db_session.add_all(
        [
            _order("ПС00011000", "LEXUS № А787РА199 VIN X", "В работе"),
            _order("ПС00010999", "Kia № М111ММ777 VIN K", "Закрыт"),
        ]
    )
    db_session.commit()

    found = client.get(
        "/api/v1/mobile/work-order", params={"plate": "а787ра199"}, headers=auth_headers
    )
    assert found.status_code == 200
    body = found.json()
    assert body["plate"] == "А787РА199"
    assert body["work_order"]["work_order_number"] == "ПС00011000"

    # Регион можно не дописывать: тот же допуск, что при въезде в бокс.
    short = client.get(
        "/api/v1/mobile/work-order", params={"plate": "А787РА19"}, headers=auth_headers
    )
    assert short.json()["work_order"]["work_order_number"] == "ПС00011000"

    # Закрытый ЗН номер не «открывает».
    closed = client.get(
        "/api/v1/mobile/work-order", params={"plate": "М111ММ777"}, headers=auth_headers
    )
    assert closed.json()["work_order"] is None


def test_photo_is_read_and_matched(
    client: TestClient, auth_headers: dict, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session.add(_order("ПС00011001", "Skoda № Е560КС977 VIN S", "В работе"))
    db_session.commit()
    monkeypatch.setattr(
        plate_reader,
        "read_plate",
        lambda image, tight=False: plate_reader.PlateReading("Е560КС97", 0.95, True),
    )
    response = client.post(
        "/api/v1/mobile/plate-recognition",
        content=b"\xff\xd8fake",
        headers={**auth_headers, "Content-Type": "image/jpeg"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["plate"] == "Е560КС97" and body["reliable"] is True
    assert body["work_order"]["work_order_number"] == "ПС00011001"


def test_photo_without_plate_and_unavailable_reader(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = {**auth_headers, "Content-Type": "image/jpeg"}
    monkeypatch.setattr(
        plate_reader,
        "read_plate",
        lambda image, tight=False: plate_reader.PlateReading(None, 0.0, False),
    )
    empty = client.post("/api/v1/mobile/plate-recognition", content=b"x", headers=headers)
    assert empty.status_code == 200 and empty.json()["plate"] is None

    def unavailable(image: bytes, tight: bool = False):
        raise plate_reader.PlateReaderUnavailable("no onnx")

    monkeypatch.setattr(plate_reader, "read_plate", unavailable)
    assert (
        client.post("/api/v1/mobile/plate-recognition", content=b"x", headers=headers).status_code
        == 503
    )
    assert (
        client.post("/api/v1/mobile/plate-recognition", content=b"", headers=headers).status_code
        == 400
    )


def test_tight_crop_is_passed_to_the_reader(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = {}

    def fake(image: bytes, tight: bool = False):
        seen["tight"] = tight
        return plate_reader.PlateReading("Е560КС97", 0.99, True, "ocr", 12)

    monkeypatch.setattr(plate_reader, "read_plate", fake)
    response = client.post(
        "/api/v1/mobile/plate-recognition?tight=true",
        content=b"x",
        headers={**auth_headers, "Content-Type": "image/jpeg"},
    )
    assert response.status_code == 200
    assert seen["tight"] is True
    assert response.json()["method"] == "ocr" and response.json()["elapsed_ms"] == 12


def test_decode_reads_a_russian_plate_from_probabilities() -> None:
    import numpy as np

    probs = np.full((plate_reader.SLOTS, len(plate_reader.ALPHABET)), 0.001)
    for slot, char in enumerate("A787PA199_"):
        probs[slot, plate_reader.ALPHABET.index(char)] = 0.99
    plate, confidences = plate_reader.decode(probs)
    assert plate == "А787РА199"
    assert min(confidences[:6]) > 0.9
