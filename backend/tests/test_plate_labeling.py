import uuid
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.bay import Bay, BayEvent
from app.models.department import Department
from app.models.plate_label import PlateLabelFrame
from app.models.workshop import Workshop

URL = "/api/v1/plate-labeling"


def _frame(db: Session) -> PlateLabelFrame:
    department = Department(name=f"Подр-{uuid.uuid4().hex[:6]}")
    db.add(department)
    db.flush()
    workshop = Workshop(
        department_id=department.id,
        workshop_type="Слесарный",
        posts_count=2,
        start_time="08:00:00",
        end_time="20:00:00",
        working_days=[0, 1, 2, 3, 4],
    )
    db.add(workshop)
    db.flush()
    bay = Bay(workshop_id=workshop.id, name="Бокс 1", camera_code="cam1")
    db.add(bay)
    db.flush()
    event = BayEvent(
        bay_id=bay.id, event_type="entry_confirmed", occurred_at=datetime.now(UTC), source="auto"
    )
    db.add(event)
    db.flush()
    frame = PlateLabelFrame(
        event_id=event.id,
        bay_name=bay.name,
        camera_code="cam1",
        captured_at=event.occurred_at,
        reason="hard",
        auto_box=[0.1, 0.1, 0.3, 0.2],
        auto_conf=0.5,
    )
    db.add(frame)
    db.commit()
    return frame


def test_requires_auth(client: TestClient) -> None:
    assert client.get(f"{URL}/frames").status_code == 401


def test_label_a_frame_and_counters(
    client: TestClient, auth_headers: dict, db_session: Session
) -> None:
    frame = _frame(db_session)
    listed = client.get(f"{URL}/frames", headers=auth_headers).json()
    assert (listed["pending"], listed["labeled"], len(listed["frames"])) == (1, 0, 1)

    saved = client.put(
        f"{URL}/frames/{frame.id}",
        headers={**auth_headers, "X-Actor-Name": "%D0%9F%D0%B0%D0%BD"},
        json={"status": "labeled", "box": [0.4, 0.05, 0.6, 0.1]},
    )
    assert saved.status_code == 200
    body = saved.json()
    assert (body["status"], body["label_box"], body["labeled_by"]) == (
        "labeled",
        [0.4, 0.05, 0.6, 0.1],
        "Пан",
    )

    again = client.get(f"{URL}/frames", headers=auth_headers).json()
    assert (again["pending"], again["labeled"]) == (0, 1)

    # «нет номера» стирает рамку
    cleared = client.put(
        f"{URL}/frames/{frame.id}", headers=auth_headers, json={"status": "no_plate"}
    ).json()
    assert (cleared["status"], cleared["label_box"]) == ("no_plate", None)


def test_a_bad_box_is_rejected(client: TestClient, auth_headers: dict, db_session: Session) -> None:
    frame = _frame(db_session)
    for payload in (
        {"status": "labeled"},
        {"status": "labeled", "box": [0.6, 0.1, 0.4, 0.2]},
        {"status": "labeled", "box": [0.1, 0.1, 1.5, 0.2]},
        {"status": "weird"},
    ):
        response = client.put(f"{URL}/frames/{frame.id}", headers=auth_headers, json=payload)
        assert response.status_code == 422, payload
    missing = client.put(
        f"{URL}/frames/{uuid.uuid4()}", headers=auth_headers, json={"status": "skipped"}
    )
    assert missing.status_code == 404
