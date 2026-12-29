import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.bay import Bay, BayEvent, BayOccupancy
from app.models.department import Department
from app.models.slesarka_status import SlesarkaStatus
from app.models.work_order import WorkOrder
from app.models.workshop import Workshop
from app.models.workshop_job import WorkshopJob
from app.services import bay_service
from app.services.bay_service import SHOP_TZ

ACTOR = {"X-Actor-User-Id": str(uuid.uuid4()), "X-Actor-Name": "%D0%98%D0%B2%D0%B0%D0%BD"}


@pytest.fixture(autouse=True)
def _reset_cache() -> None:
    bay_service._known_cache = None


@pytest.fixture
def shop(db_session: Session) -> dict:
    department = Department(name="Каховка")
    db_session.add(department)
    db_session.flush()
    workshop = Workshop(
        department_id=department.id,
        workshop_type="Слесарный",
        posts_count=2,
        start_time="08:00:00",
        end_time="20:00:00",
        working_days=[0, 1, 2, 3, 4, 5, 6],
    )
    status = SlesarkaStatus(name="Запись", color="#112233")
    db_session.add_all([workshop, status])
    db_session.flush()
    bay = Bay(workshop_id=workshop.id, name="Бокс 1", sort_order=1)
    order = WorkOrder(
        external_number="ПС00099999",
        document_date=datetime.now(UTC),
        amount=0,
        vehicle_description="LEXUS № А787РА199 VIN X",
        status="В работе",
        department="Каховка",
    )
    db_session.add_all([bay, order])
    db_session.commit()
    return {"workshop": workshop, "status": status, "bay": bay, "order": order}


def _stay(db: Session, bay: Bay, plate: str, job: WorkshopJob | None) -> BayOccupancy:
    started = datetime.now(UTC) - timedelta(minutes=20)
    event = BayEvent(bay_id=bay.id, event_type="entry", occurred_at=started, plate=plate)
    db.add(event)
    db.flush()
    stay = BayOccupancy(
        bay_id=bay.id,
        plate=plate,
        started_at=started,
        entry_event_id=event.id,
        workshop_job_id=job.id if job else None,
    )
    db.add(stay)
    db.commit()
    return stay


def _job(db: Session, shop: dict, plate: str) -> WorkshopJob:
    now = datetime.now(UTC).astimezone(SHOP_TZ)
    job = WorkshopJob(
        workshop_id=shop["workshop"].id,
        job_date=now.date(),
        post_number=1,
        start_time=(now - timedelta(minutes=30)).time().replace(second=0, microsecond=0),
        end_time=(now + timedelta(minutes=30)).time().replace(second=0, microsecond=0),
        plate=plate,
        status_id=shop["status"].id,
    )
    db.add(job)
    db.commit()
    return job


def test_comment_is_linked_to_work_order_job_and_stay(
    client: TestClient, auth_headers: dict, db_session: Session, shop: dict
) -> None:
    job = _job(db_session, shop, "А787РА199")
    stay = _stay(db_session, shop["bay"], "А787РА199", job)

    saved = client.post(
        "/api/v1/mobile/comment",
        json={"plate": "а787ра199", "text": "  течь масла  "},
        headers={**auth_headers, **ACTOR},
    )
    assert saved.status_code == 201
    body = saved.json()
    assert body["text"] == "течь масла" and body["author_name"] == "Иван"
    assert body["linked_work_order"] and body["linked_job"] and body["linked_stay"]
    assert body["work_order_number"] == "ПС00099999"

    for params in (
        {"work_order_id": str(shop["order"].id)},
        {"workshop_job_id": str(job.id)},
        {"occupancy_id": str(stay.id)},
    ):
        rows = client.get("/api/v1/mechanic-comments", params=params, headers=auth_headers).json()
        assert [r["text"] for r in rows] == ["течь масла"], params


def test_comment_without_work_order_stays_on_job_and_stay(
    client: TestClient, auth_headers: dict, db_session: Session, shop: dict
) -> None:
    job = _job(db_session, shop, "К279КО777")
    stay = _stay(db_session, shop["bay"], "К279КО777", None)
    saved = client.post(
        "/api/v1/mobile/comment",
        json={"plate": "К279КО777", "text": "хруст в подвеске"},
        headers=auth_headers,
    )
    body = saved.json()
    assert not body["linked_work_order"] and body["linked_job"] and body["linked_stay"]
    by_job = client.get(
        "/api/v1/mechanic-comments", params={"workshop_job_id": str(job.id)}, headers=auth_headers
    ).json()
    by_stay = client.get(
        "/api/v1/mechanic-comments", params={"occupancy_id": str(stay.id)}, headers=auth_headers
    ).json()
    assert len(by_job) == 1 and len(by_stay) == 1


def test_comment_is_saved_even_when_nothing_is_found(
    client: TestClient, auth_headers: dict
) -> None:
    saved = client.post(
        "/api/v1/mobile/comment",
        json={"plate": "М111ММ777", "text": "нет ни ЗН, ни записи"},
        headers=auth_headers,
    )
    assert saved.status_code == 201
    body = saved.json()
    assert not (body["linked_work_order"] or body["linked_job"] or body["linked_stay"])
    assert (
        client.post(
            "/api/v1/mobile/comment",
            json={"plate": "М111ММ777", "text": "   "},
            headers=auth_headers,
        ).status_code
        == 400
    )
    assert client.get("/api/v1/mechanic-comments", headers=auth_headers).json() == []
