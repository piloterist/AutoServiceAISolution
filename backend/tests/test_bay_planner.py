"""Видеоконтроль <-> планировщик: перевод записи в «В работе», автосоздание, продление,
«Готова» после выезда, наложение записей и лист «Ошибки»."""

import base64
import uuid
from datetime import UTC, date, datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.bay import Bay, BayEvent, BayIssue, BayOccupancy, CameraStatus
from app.models.department import Department
from app.models.schedule_audit_log import ScheduleAuditLog
from app.models.slesarka_status import SlesarkaStatus
from app.models.work_order import WorkOrder
from app.models.workshop import Workshop
from app.models.workshop_job import WorkshopJob
from app.models.workshop_source_department import WorkshopSourceDepartment
from app.services import bay_planner
from app.services.settings_service import get_app_settings

DAY = date(2026, 11, 2)  # понедельник
# Москва = UTC+3: 10:00 по цеху = 07:00 UTC
PLAN_URL = "/api/v1/planner"


JPEG = base64.b64encode(b"\xff\xd8fake-jpeg\xff\xd9").decode()


def moment(hour: int, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, 11, 2, hour - 3, minute, second, tzinfo=UTC)


@pytest.fixture()
def workshop(db_session: Session) -> Workshop:
    department = Department(name="Каховка")
    db_session.add(department)
    db_session.flush()
    ws = Workshop(
        department_id=department.id,
        workshop_type="Слесарный",
        posts_count=3,
        start_time=time(8, 0),
        end_time=time(20, 0),
        working_days=[0, 1, 2, 3, 4],
    )
    db_session.add(ws)
    db_session.commit()
    return ws


@pytest.fixture()
def statuses(db_session: Session) -> dict[str, SlesarkaStatus]:
    rows = {
        name: SlesarkaStatus(name=name, color="#123456")
        for name in ("Запись", "В работе", "Готова", "Отмена")
    }
    db_session.add_all(rows.values())
    db_session.commit()
    return rows


@pytest.fixture()
def bay_id(client: TestClient, auth_headers: dict, workshop: Workshop) -> str:
    client.post(f"/api/v1/bays/defaults?workshop_id={workshop.id}", headers=auth_headers)
    response = client.get(f"/api/v1/bays?workshop_id={workshop.id}", headers=auth_headers)
    bays = response.json()["bays"]
    return bays[1]["id"]  # «Бокс 2» = пост 2


def _event(client, headers, bay, kind, plate=None, at=None):
    body = {"event_type": kind, "plate": plate}
    if at:
        body["occurred_at"] = at.isoformat()
    response = client.post(f"/api/v1/bays/{bay}/events", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _job(db, workshop, status, start, end, plate=None, post=2, order=None) -> WorkshopJob:
    job = WorkshopJob(
        workshop_id=workshop.id,
        job_date=DAY,
        post_number=post,
        start_time=start,
        end_time=end,
        plate=plate,
        status_id=status.id,
        work_order_id=order.id if order else None,
    )
    db.add(job)
    db.commit()
    return job


def _order(db, number="ЗН-1", car="Skoda № А612СМ777 VIN X") -> WorkOrder:
    order = WorkOrder(
        external_number=number,
        document_date=datetime(2026, 11, 1, tzinfo=UTC),
        amount=0,
        vehicle_description=car,
        customer_name="Иванов",
    )
    db.add(order)
    db.commit()
    return order


def _jobs(db: Session, workshop: Workshop) -> list[WorkshopJob]:
    db.expire_all()
    return list(
        db.scalars(
            select(WorkshopJob)
            .where(WorkshopJob.workshop_id == workshop.id)
            .order_by(WorkshopJob.start_time)
        )
    )


def test_entry_moves_the_planned_job_to_work_by_the_first_six_characters(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    order = _order(db_session)
    # в плане номер без региона
    job = _job(db_session, workshop, statuses["Запись"], time(10), time(11), "А612СМ", order=order)

    event = _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))

    db_session.expire_all()
    job = db_session.get(WorkshopJob, job.id)
    assert job.status_id == statuses["В работе"].id
    assert len(_jobs(db_session, workshop)) == 1  # новую не создавали
    assert event["plate"] == "А612СМ777"
    assert db_session.scalars(select(BayIssue)).all() == []  # заказ-наряд есть


def test_a_car_that_came_early_still_finds_a_later_plan_of_the_day(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    order = _order(db_session)
    job = _job(db_session, workshop, statuses["Запись"], time(15), time(16), "А612СМ", order=order)

    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 0))

    db_session.expire_all()
    assert db_session.get(WorkshopJob, job.id).status_id == statuses["В работе"].id
    assert len(_jobs(db_session, workshop)) == 1


def test_a_plan_with_a_work_order_number_in_the_plate_field_is_found_by_its_work_order(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    # 2026-11-24: мастер вписал в «Гос.номер» номер ЗН (СЦН0003190); госномер - только в ЗН.
    order = _order(db_session)
    job = _job(
        db_session, workshop, statuses["Запись"], time(10), time(11), "СЦН0003190", order=order
    )

    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))

    db_session.expire_all()
    assert db_session.get(WorkshopJob, job.id).status_id == statuses["В работе"].id
    assert len(_jobs(db_session, workshop)) == 1  # дубль не создали


def _control_posts(db, enabled: bool) -> None:
    settings = get_app_settings(db)
    settings.control_posts_enabled = enabled
    db.commit()


def test_with_posts_not_controlled_the_plan_is_found_on_any_post_and_started_there(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    order = _order(db_session)
    other_post = _job(
        db_session, workshop, statuses["Запись"], time(10), time(11), "А612СМ", post=1, order=order
    )

    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))

    db_session.expire_all()
    job = db_session.get(WorkshopJob, other_post.id)
    assert (job.post_number, job.status_id) == (1, statuses["В работе"].id)  # осталась на посту 1
    assert len(_jobs(db_session, workshop)) == 1  # на посту камеры ничего не создано


def test_with_posts_controlled_the_plan_found_on_another_post_moves_to_the_camera_post(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _control_posts(db_session, True)
    order = _order(db_session)
    other_post = _job(
        db_session, workshop, statuses["Запись"], time(10), time(11), "А612СМ", post=1, order=order
    )

    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))

    db_session.expire_all()
    job = db_session.get(WorkshopJob, other_post.id)
    assert (job.post_number, job.status_id) == (2, statuses["В работе"].id)  # переехала на пост 2
    assert len(_jobs(db_session, workshop)) == 1  # новую не создавали


def test_with_posts_controlled_other_plate_is_not_matched_and_a_job_is_created_on_the_camera_post(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _control_posts(db_session, True)
    _order(db_session)
    other_plate = _job(
        db_session, workshop, statuses["Запись"], time(10), time(11), "В999ВВ", post=1
    )

    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))

    db_session.expire_all()
    other = db_session.get(WorkshopJob, other_plate.id)
    assert (other.post_number, other.status_id) == (1, statuses["Запись"].id)
    created = [
        j for j in _jobs(db_session, workshop) if j.post_number == 2 and j.plate == "А612СМ777"
    ]
    assert len(created) == 1


def test_no_plan_creates_a_thirty_minute_job_linked_to_the_work_order(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    order = _order(db_session)

    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 12))

    [job] = _jobs(db_session, workshop)
    assert (job.post_number, job.start_time, job.end_time) == (2, time(10, 12), time(10, 42))
    assert job.status_id == statuses["В работе"].id
    assert job.work_order_id == order.id
    assert job.client_name == "Иванов"
    assert db_session.scalars(select(BayIssue)).all() == []


def test_a_job_made_by_video_control_shows_it_as_the_creator(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _order(db_session)
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 12))

    listed = client.get(
        f"{PLAN_URL}/workshops/{workshop.id}/jobs"
        f"?date_from={moment(10, 12).date()}&date_to={moment(10, 12).date()}",
        headers=auth_headers,
    ).json()

    assert [job["created_by_name"] for job in listed] == ["Видеоконтроль"]
    assert [job["auto_created"] for job in listed] == [True]
    # Текст «создано автоматически» больше не пишется: запись отмечена рамкой на плашке.
    assert [job["work_description"] for job in listed] == [None]


def test_a_job_linked_to_a_video_stay_has_photos_and_its_history_is_found_by_the_job(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    order = _order(db_session)
    planned = _job(
        db_session, workshop, statuses["Запись"], time(10), time(11), "А612СМ", order=order
    )
    manual = _job(
        db_session, workshop, statuses["Запись"], time(12), time(13), "О111ОО", order=None
    )
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))

    listed = {
        job["id"]: job
        for job in client.get(
            f"{PLAN_URL}/workshops/{workshop.id}/jobs"
            f"?date_from={moment(10).date()}&date_to={moment(10).date()}",
            headers=auth_headers,
        ).json()
    }
    # Привязалась к заезду - кнопка «Фото»; ручная запись без заезда - нет.
    assert listed[str(planned.id)]["has_video"] is True
    assert listed[str(manual.id)]["has_video"] is False

    history = client.get(f"/api/v1/bays/history?job_id={planned.id}", headers=auth_headers)
    assert history.status_code == 200
    [stay] = history.json()["items"]
    assert stay["plate"] == "А612СМ777" and stay["entry"]["event_type"] == "entry_confirmed"
    none = client.get(f"/api/v1/bays/history?job_id={manual.id}", headers=auth_headers)
    assert none.json()["items"] == []
    no_dates = client.get("/api/v1/bays/history", headers=auth_headers)
    assert no_dates.status_code == 422


def test_the_job_is_extended_while_the_car_stays_and_done_after_exit(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _order(db_session)
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 0))
    [job] = _jobs(db_session, workshop)
    assert job.end_time == time(10, 30)

    bay_planner.tick(db_session, moment(10, 20))  # ещё в пределах записи
    assert _jobs(db_session, workshop)[0].end_time == time(10, 30)

    bay_planner.tick(db_session, moment(10, 31))  # вышла за конец записи
    assert _jobs(db_session, workshop)[0].end_time == time(11, 0)

    bay_planner.tick(db_session, moment(11, 45, 10))
    assert _jobs(db_session, workshop)[0].end_time == time(12, 0)

    _event(client, auth_headers, bay_id, "exit_confirmed", at=moment(11, 50))
    [job] = _jobs(db_session, workshop)
    assert job.status_id == statuses["Готова"].id

    assert job.end_time == time(11, 50)  # запись закончилась в момент выезда, а не в 12:00

    bay_planner.tick(db_session, moment(13, 0))  # машины нет - не продлеваем
    assert _jobs(db_session, workshop)[0].end_time == time(11, 50)


def _planned_job(db_session, workshop, statuses, start: time, end: time) -> WorkshopJob:
    job = WorkshopJob(
        workshop_id=workshop.id,
        post_number=2,
        job_date=date(2026, 11, 2),
        start_time=start,
        end_time=end,
        plate="А612СМ777",
        status_id=statuses["Запись"].id,
    )
    db_session.add(job)
    db_session.commit()
    return job


def test_the_planned_end_of_a_job_is_cut_to_the_exit_time(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    """2026-11-20: Peugeot уехала в 10:33, а запись на доске тянулась до 12:30."""
    _order(db_session)
    planned = _planned_job(db_session, workshop, statuses, time(10, 0), time(12, 30))
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 2))
    _event(client, auth_headers, bay_id, "exit_confirmed", at=moment(10, 33))
    db_session.expire_all()
    job = db_session.get(WorkshopJob, planned.id)
    assert job.status_id == statuses["Готова"].id
    assert (job.start_time, job.end_time) == (time(10, 2), time(10, 33))  # заезд 10:02, выезд 10:33
    log = db_session.scalars(
        select(ScheduleAuditLog).where(ScheduleAuditLog.entity_id == planned.id)
    ).all()
    assert any(
        entry.changes.get("end_time", {}).get("old") == "12:30:00"
        and entry.changes.get("end_time", {}).get("new") == "10:33:00"
        for entry in log
    )  # прежнее значение осталось в истории


def test_an_early_arrival_moves_the_job_start_to_the_actual_entry(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    """2026-11-20: Peugeot заехала в 09:48, а запись стояла с 10:00."""
    _order(db_session)
    planned = _planned_job(db_session, workshop, statuses, time(10, 0), time(12, 30))
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(9, 48))
    db_session.expire_all()
    job = db_session.get(WorkshopJob, planned.id)
    assert job.status_id == statuses["В работе"].id
    assert (job.start_time, job.end_time) == (time(9, 48), time(12, 30))
    log = db_session.scalars(
        select(ScheduleAuditLog).where(ScheduleAuditLog.entity_id == planned.id)
    ).all()
    assert any(
        entry.changes.get("start_time", {}).get("old") == "10:00:00"
        and entry.changes.get("start_time", {}).get("new") == "09:48:00"
        for entry in log
    )


def test_an_early_arrival_may_overlap_the_previous_job_of_the_post(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _order(db_session)
    before = _planned_job(db_session, workshop, statuses, time(9, 0), time(9, 30))
    before.plate = "К279КО777"
    planned = _planned_job(db_session, workshop, statuses, time(10, 0), time(11, 0))
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(9, 10))
    db_session.expire_all()
    assert db_session.get(WorkshopJob, planned.id).start_time == time(9, 10)  # наложение допустимо


def test_a_late_arrival_moves_the_job_start_to_the_actual_entry(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    """2026-11-20: Audi ждали в 10:30, а заехала в 10:35."""
    _order(db_session)
    planned = _planned_job(db_session, workshop, statuses, time(10, 0), time(12, 30))
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 20))
    db_session.expire_all()
    job = db_session.get(WorkshopJob, planned.id)
    assert (job.start_time, job.end_time) == (time(10, 20), time(12, 30))


def test_an_arrival_after_the_planned_end_gets_a_slot_from_the_entry(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _order(db_session)
    planned = _planned_job(db_session, workshop, statuses, time(10, 0), time(10, 30))
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(11, 7))
    db_session.expire_all()
    job = db_session.get(WorkshopJob, planned.id)
    assert (job.start_time, job.end_time) == (time(11, 7), time(11, 37))
    assert job.status_id == statuses["В работе"].id


def test_a_short_stay_gives_a_short_job(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _order(db_session)
    planned = _planned_job(db_session, workshop, statuses, time(10, 0), time(12, 30))
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 2))
    _event(client, auth_headers, bay_id, "exit_confirmed", at=moment(10, 8))
    db_session.expire_all()
    assert db_session.get(WorkshopJob, planned.id).end_time == time(10, 8)  # 8 минут - так и есть


def test_a_job_that_ended_by_the_plan_is_not_extended_on_exit(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _order(db_session)
    planned = _planned_job(db_session, workshop, statuses, time(10, 0), time(10, 30))
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 2))
    _event(client, auth_headers, bay_id, "exit_confirmed", at=moment(10, 50))  # позже плана
    db_session.expire_all()
    assert db_session.get(WorkshopJob, planned.id).end_time == time(10, 30)  # не удлиняем


def test_extension_stops_at_the_end_of_the_working_day(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _order(db_session)
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(19, 40))
    bay_planner.tick(db_session, moment(20, 5))
    [job] = _jobs(db_session, workshop)
    assert job.end_time == time(20, 0)


def test_two_jobs_may_overlap_on_one_post(
    client, auth_headers, db_session, workshop, statuses
) -> None:
    payload = {
        "job_date": DAY.isoformat(),
        "post_number": 1,
        "start_time": "10:00:00",
        "end_time": "11:00:00",
    }
    for _ in range(2):
        response = client.post(
            f"{PLAN_URL}/workshops/{workshop.id}/jobs", json=payload, headers=auth_headers
        )
        assert response.status_code == 201


def test_a_planned_car_that_did_not_come_does_not_block_the_one_that_did(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    order = _order(db_session)
    planned = _job(db_session, workshop, statuses["Запись"], time(10), time(11), "В999ВВ")

    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))

    jobs = _jobs(db_session, workshop)
    assert len(jobs) == 2  # плановая осталась, для приехавшей создана своя
    db_session.expire_all()
    assert db_session.get(WorkshopJob, planned.id).status_id == statuses["Запись"].id
    assert any(j.work_order_id == order.id for j in jobs)


def test_a_car_without_a_work_order_creates_an_issue_that_can_be_resolved(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _event(client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", moment(10, 0))

    summary = client.get("/api/v1/bays/issues/summary", headers=auth_headers).json()
    assert summary == {"open_count": 1}
    [issue] = client.get("/api/v1/bays/issues?status=open", headers=auth_headers).json()["issues"]
    assert issue["plate"] == "К555ММ77"
    assert issue["bay_name"] == "Бокс 2"
    assert "заказ-наряда" in issue["message"]

    done = client.post(
        f"/api/v1/bays/issues/{issue['id']}/resolve",
        json={"note": "оформили"},
        headers={**auth_headers, "X-Actor-Name": "%D0%98%D0%B2%D0%B0%D0%BD"},
    )
    assert done.status_code == 200
    assert client.get("/api/v1/bays/issues/summary", headers=auth_headers).json() == {
        "open_count": 0
    }
    [closed] = client.get("/api/v1/bays/issues?status=resolved", headers=auth_headers).json()[
        "issues"
    ]
    assert (closed["resolution"], closed["resolved_by"], closed["resolution_note"]) == (
        "manual",
        "Иван",
        "оформили",
    )


def test_issue_message_shows_the_stay_in_the_bay(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _event(client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", moment(10, 0))
    [issue] = client.get("/api/v1/bays/issues?status=open", headers=auth_headers).json()["issues"]
    assert issue["message"].endswith("Машина в боксе.")

    _event(client, auth_headers, bay_id, "exit_confirmed", at=moment(12, 15))
    [issue] = client.get("/api/v1/bays/issues?status=open", headers=auth_headers).json()["issues"]
    assert "Машина в боксе" not in issue["message"]
    assert "стояла в боксе" in issue["message"]
    assert issue["message"].endswith("Провела в ремонте: 2 ч 15 мин.")


def test_the_issue_closes_itself_when_the_work_order_appears(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 0))
    assert client.get("/api/v1/bays/issues/summary", headers=auth_headers).json()["open_count"] == 1

    order = _order(db_session)  # заказ-наряд оформили позже
    extended, resolved = bay_planner.tick(db_session, moment(10, 10))

    assert resolved == 1
    assert client.get("/api/v1/bays/issues/summary", headers=auth_headers).json()["open_count"] == 0
    [issue] = client.get("/api/v1/bays/issues", headers=auth_headers).json()["issues"]
    assert issue["resolution"] == "auto"
    [job] = _jobs(db_session, workshop)
    assert job.work_order_id == order.id  # заказ-наряд подтянулся и в запись плана


def test_work_order_linked_in_the_planner_closes_the_issue(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _event(client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", moment(10, 0))
    [job] = _jobs(db_session, workshop)
    other = _order(db_session, "ЗН-9", "Audi VIN Y")  # номер в заказе другой

    job.work_order_id = other.id  # управляющий привязал заказ-наряд к записи вручную
    db_session.commit()
    _, resolved = bay_planner.tick(db_session, moment(10, 5))

    assert resolved == 1
    assert db_session.scalars(select(BayIssue).where(BayIssue.resolved_at.is_(None))).all() == []


def test_an_issue_is_not_duplicated_and_unknown_issue_is_404(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _event(client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", moment(10, 0))
    bay_planner.tick(db_session, moment(10, 5))
    assert len(db_session.scalars(select(BayIssue)).all()) == 1
    missing = client.post(
        f"/api/v1/bays/issues/{uuid.uuid4()}/resolve", json={}, headers=auth_headers
    )
    assert missing.status_code == 404


def test_body_workshop_gets_issues_but_no_planner_records(
    client, auth_headers, db_session, statuses
) -> None:
    department = Department(name="Солнцево")
    db_session.add(department)
    db_session.flush()
    body = Workshop(
        department_id=department.id,
        workshop_type="Кузовной",
        posts_count=2,
        start_time=time(8),
        end_time=time(20),
        working_days=[0, 1, 2, 3, 4],
    )
    db_session.add(body)
    db_session.commit()
    client.post(f"/api/v1/bays/defaults?workshop_id={body.id}", headers=auth_headers)
    bays = client.get(f"/api/v1/bays?workshop_id={body.id}", headers=auth_headers).json()["bays"]

    _event(client, auth_headers, bays[0]["id"], "entry_confirmed", "К555ММ77", moment(10, 0))

    assert db_session.scalars(select(WorkshopJob)).all() == []
    assert len(db_session.scalars(select(BayIssue)).all()) == 1
    assert db_session.scalars(select(BayOccupancy)).first().workshop_job_id is None


def _event_with_confidence(client, headers, bay, kind, plate, confidence, at):
    body = {
        "event_type": kind,
        "plate": plate,
        "ocr_confidence": confidence,
        "occurred_at": at.isoformat(),
    }
    response = client.post(f"/api/v1/bays/{bay}/events", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_a_low_confidence_entry_still_creates_a_planner_record(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Е479АР77", 0.25, moment(15, 46)
    )
    [unsure] = db_session.scalars(select(WorkshopJob)).all()  # запись есть, номер как прочитан
    assert unsure.plate == "Е479АР77"

    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "Е479АР77", 0.25, moment(16, 30)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Е747АО997", 0.93, moment(17, 0)
    )
    jobs = db_session.scalars(select(WorkshopJob).order_by(WorkshopJob.created_at)).all()
    assert [j.plate for j in jobs] == ["Е479АР77", "Е747АО997"]


def test_a_car_without_a_plate_still_gets_a_planner_record_that_shows_the_error(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-12, Бокс 4: у въезда без номера уверенность 0, и правило «ниже 70 % - записи не
    создавать» срабатывало на него. Машина в боксе настоящая: запись без госномера нужна, а пока
    по заезду есть неисправленная ошибка, запись помечена has_error."""
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(10, 7))
    [job] = db_session.scalars(select(WorkshopJob)).all()
    assert job.plate is None

    def listed() -> dict:
        response = client.get(
            f"{PLAN_URL}/workshops/{workshop.id}/jobs"
            f"?date_from={moment(10).date()}&date_to={moment(10).date()}",
            headers=auth_headers,
        )
        return {item["id"]: item for item in response.json()}

    assert listed()[str(job.id)]["has_error"] is True  # нет заказ-наряда - ошибка на листе
    [issue] = client.get("/api/v1/bays/issues?status=open", headers=auth_headers).json()["issues"]
    resolved = client.post(
        f"/api/v1/bays/issues/{issue['id']}/resolve",
        json={"note": "без номера"},
        headers=auth_headers,
    )
    assert resolved.status_code == 200, resolved.text
    assert listed()[str(job.id)]["has_error"] is False


def test_a_re_entry_within_two_minutes_cancels_the_false_exit(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Т652АК977", 0.93, moment(12, 0)
    )
    job = db_session.scalars(select(WorkshopJob)).one()
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "Т652АК977", 0.93, moment(15, 46, 7)
    )
    db_session.expire_all()
    assert db_session.get(WorkshopJob, job.id).status_id == statuses["Готова"].id

    # Через 14 секунд «въезд» другого (кривого) номера: это та же машина, выезд был ложным.
    quick = _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "А697ТТ77", 0.9, moment(15, 46, 21)
    )
    assert "не учтён" in quick["note"]
    db_session.expire_all()
    intervals = db_session.scalars(select(BayOccupancy)).all()
    assert len(intervals) == 1 and intervals[0].ended_at is None  # бокс снова занят
    assert db_session.get(WorkshopJob, job.id).status_id == statuses["В работе"].id
    assert len(db_session.scalars(select(WorkshopJob)).all()) == 1

    # Настоящий выезд закрывает тот же заезд; следующий въезд через три минуты считается.
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "Т652АК977", 0.93, moment(15, 47, 15)
    )
    db_session.expire_all()
    assert db_session.scalars(select(BayOccupancy)).one().ended_at is not None
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Х123ХХ77", 0.9, moment(15, 51)
    )
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 2


def test_an_entry_while_the_bay_is_occupied_is_ignored_unless_it_is_a_confident_new_car(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Т652АК977", 0.93, moment(12, 0)
    )
    # Кривое чтение (ниже 70 %) и тот же номер при занятом боксе - не новая машина.
    low = _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "А697ТТ77", 0.45, moment(12, 5)
    )
    same = _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Т652АК977", 0.95, moment(12, 6)
    )
    assert "без выезда" in low["note"] and "без выезда" in same["note"]
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 1

    # Уверенный другой номер: выезд, видимо, пропущен - считаем, но на проверку.
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Х123ХХ77", 0.95, moment(12, 10)
    )
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 2


def _node_seen(db, code, at):
    db.add(CameraStatus(camera_code=code, seen_at=at, camera_ok=True, camera_ok_since=at))
    db.commit()


def test_an_occupancy_is_closed_when_the_node_has_been_offline_for_over_three_hours(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    db_session.get(Bay, uuid.UUID(bay_id)).camera_code = "cam2"
    db_session.commit()
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Т652АК977", 0.93, moment(18, 19)
    )
    _node_seen(db_session, "cam2", moment(18, 52))

    # Через два с половиной часа узла нет, но это ещё не повод закрывать.
    bay_planner.tick(db_session, now=moment(21, 20))
    assert db_session.scalars(select(BayOccupancy)).one().ended_at is None

    # Утром узел так и не отвечал: заезд закрывается временем последнего сигнала узла.
    bay_planner.tick(db_session, now=moment(21, 0).replace(day=3, hour=6))
    interval = db_session.scalars(select(BayOccupancy)).one()
    assert interval.ended_at is not None
    assert interval.ended_at.replace(tzinfo=UTC) == moment(18, 52)
    job = db_session.scalars(select(WorkshopJob)).one()
    assert job.status_id == statuses["Готова"].id


def test_a_fresh_node_or_a_manual_occupancy_is_never_closed_automatically(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    db_session.get(Bay, uuid.UUID(bay_id)).camera_code = "cam2"
    db_session.commit()
    _node_seen(db_session, "cam2", moment(18, 52))
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Т652АК977", 0.93, moment(18, 19)
    )
    bay_planner.tick(db_session, now=moment(20, 30))  # узел был 1 ч 38 мин назад: ждём
    assert db_session.scalars(select(BayOccupancy)).one().ended_at is None

    # Заезд, введённый оператором, при выключенном узле остаётся.
    response = client.post(
        f"/api/v1/bays/{bay_id}/events",
        json={
            "event_type": "exit_confirmed",
            "plate": "Т652АК977",
            "source": "manual",
            "occurred_at": moment(19, 31).isoformat(),
        },
        headers=auth_headers,
    )
    assert response.status_code == 201
    client.post(
        f"/api/v1/bays/{bay_id}/events",
        json={
            "event_type": "entry_confirmed",
            "plate": "О805КТ977",
            "source": "manual",
            "occurred_at": moment(20, 0).isoformat(),
        },
        headers=auth_headers,
    )
    bay_planner.tick(db_session, now=moment(23, 0))
    manual = db_session.scalars(select(BayOccupancy).where(BayOccupancy.plate == "О805КТ977")).one()
    assert manual.ended_at is None


def test_a_quick_entry_of_a_different_known_car_is_a_new_car_not_a_return(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-11-18: Audi уехала, через минуту заехал Ford с другим заказ-нарядом. Выезд Audi
    нельзя отменять, а Ford - это новый заезд."""
    _order(db_session, "ЗН-AUDI", "Audi № К279КО777 VIN A")
    _order(db_session, "ЗН-FORD", "Ford № К679ОО777 VIN B")
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "К279КО777", 0.97, moment(13, 5)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "К279КО777", 0.97, moment(14, 20, 57)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "К679ОО777", 0.76, moment(14, 21, 53)
    )
    db_session.expire_all()
    intervals = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert len(intervals) == 2
    assert intervals[0].ended_at is not None  # выезд Audi остался в силе
    assert intervals[1].ended_at is None and intervals[1].plate.startswith("К679ОО")


def test_a_plateless_entry_marked_by_the_node_as_another_car_is_not_a_quick_return(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-20, Бокс 2: Audi уехала, встал Hyundai без читаемого номера. Узел сам увидел смену
    (бокс освобождался, вид другой): выезд Audi остаётся, въезд без номера - новый заезд, а не
    «возврат уехавшей» (въезд без номера ближе 90 с к выезду иначе отменил бы выезд)."""
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "К279КО777", 0.97, moment(13, 5)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "К279КО777", 0.97, moment(14, 20, 0)
    )
    body = {
        "event_type": "entry_confirmed",
        "plate": None,
        "ocr_confidence": 0.0,
        "occurred_at": moment(14, 20, 40).isoformat(),
        "note": "номер не виден, в боксе другая машина (бокс освобождался, вид машины другой, "
        "сходство 0.10)",
        "needs_review": True,
    }
    assert (
        client.post(f"/api/v1/bays/{bay_id}/events", json=body, headers=auth_headers).status_code
        == 201
    )
    db_session.expire_all()
    intervals = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert len(intervals) == 2
    assert intervals[0].ended_at is not None  # выезд Audi остался в силе
    assert intervals[1].ended_at is None and intervals[1].plate is None


def test_a_confidently_read_different_plate_is_a_new_car_even_without_a_work_order(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "К279КО777", 0.97, moment(13, 5)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "К279КО777", 0.97, moment(14, 20)
    )
    body = {
        "event_type": "entry_confirmed",
        "plate": "М111ММ77",
        "ocr_confidence": 0.9,
        "occurred_at": moment(14, 21).isoformat(),
        "note": "прочитано: М111ММ77 (первые 6 символов: 100%, кадров: 10)",
    }
    assert (
        client.post(f"/api/v1/bays/{bay_id}/events", json=body, headers=auth_headers).status_code
        == 201
    )
    db_session.expire_all()
    intervals = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert len(intervals) == 2 and intervals[0].ended_at is not None


def test_the_bay_card_does_not_show_a_cancelled_exit(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Т652АК977", 0.93, moment(12, 0)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "Т652АК977", 0.93, moment(15, 46, 7)
    )
    # Через 14 секунд «въезд» кривого номера: выезд ложный и отменяется.
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "А697ТТ77", 0.9, moment(15, 46, 21)
    )
    bays = client.get(f"/api/v1/bays?workshop_id={workshop.id}", headers=auth_headers).json()
    card = next(b for b in bays["bays"] if b["id"] == bay_id)
    assert card["last_exit"] is None  # единственный выезд отменён
    assert card["last_entry"]["plate"] == "Т652АК977"


def test_a_quick_reentry_is_compared_with_the_car_the_exit_closed_not_the_exit_plate(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-11-18: выезд записан с криво прочитанным номером, а потом хорошо считанный номер той же
    машины принимали за новую машину и плодили второй заезд."""
    _order(db_session, "ЗН-С151", "Skoda № С151СА99 VIN C")
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "С151СА99", 0.98, moment(16, 47)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "С151АА11", 0.29, moment(17, 26, 30)
    )
    body = {
        "event_type": "entry_confirmed",
        "plate": "С151СА99",
        "ocr_confidence": 0.86,
        "occurred_at": moment(17, 28, 4).isoformat(),
        "note": "прочитано: С151СА11 (первые 6 символов: 99%, кадров: 9)",
    }
    response = client.post(f"/api/v1/bays/{bay_id}/events", json=body, headers=auth_headers)
    assert response.status_code == 201
    db_session.expire_all()
    intervals = db_session.scalars(select(BayOccupancy)).all()
    assert len(intervals) == 1 and intervals[0].ended_at is None  # тот же заезд, выезд отменён
    assert len(db_session.scalars(select(WorkshopJob)).all()) == 1


def test_a_quick_entry_of_a_clearly_different_plate_read_at_87_percent_is_a_new_car(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-12, Бокс 2: С057АМ797 уехала, через 83 с заехала С056ЕР55 (чтение 87%, не в базе).
    Порог 90% принимал её за возврат уехавшей, и выезд первой отменялся."""
    _order(db_session, "ЗН-С057", "Toyota № С057АМ797 VIN C")
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "С057АМ797", 0.92, moment(10, 0)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "С057АМ797", 0.92, moment(10, 43, 21)
    )
    body = {
        "event_type": "entry_confirmed",
        "plate": "С056ЕР55",
        "ocr_confidence": 0.87,
        "occurred_at": moment(10, 44, 44).isoformat(),
        "note": "прочитано: С056ЕР55 (первые 6 символов: 87%, кадров: 11)",
    }
    response = client.post(f"/api/v1/bays/{bay_id}/events", json=body, headers=auth_headers)
    assert response.status_code == 201
    assert "не учтён" not in response.json()["note"]
    db_session.expire_all()
    first = db_session.scalars(select(BayOccupancy).where(BayOccupancy.plate == "С057АМ797")).one()
    assert first.ended_at is not None  # выезд первой машины остался
    assert db_session.scalars(select(BayOccupancy).where(BayOccupancy.plate == "С056ЕР55")).one()


def test_the_same_car_returning_the_same_day_continues_its_stay_however_long_the_gap(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _order(db_session, "ЗН-С151", "Skoda № С151СА99 VIN C")
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "С151СА99", 0.98, moment(10, 0)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "С151СА99", 0.98, moment(11, 0)
    )
    # Слабое чтение другой машины (мусор) между ними машиной не считается.
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "М511АА99", 0.47, moment(12, 0)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "М511АА99", 0.47, moment(12, 1)
    )
    event = _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "С151СА99", 0.98, moment(15, 0)
    )
    assert "не учтён" in event["note"]
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).where(BayOccupancy.plate == "С151СА99")).all()
    assert len(stays) == 1 and stays[0].ended_at is None and stays[0].started_at.hour == 7
    jobs = db_session.scalars(select(WorkshopJob).where(WorkshopJob.plate == "С151СА99")).all()
    assert len(jobs) == 1 and jobs[0].status_id == statuses["В работе"].id


def test_the_same_plate_with_a_second_work_order_the_same_day_is_still_the_same_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    # 2026-12-07: в 11:02 номер нашёл один ЗН, к 12:53 завели второй, и заезды не склеились.
    _order(db_session, "ЗН-А", "Skoda № О942ТВ777 VIN A")
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "О942ТВ777", 0.83, moment(11, 0)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "О942ТВ777", 0.83, moment(11, 9)
    )
    _order(db_session, "ЗН-Б", "Skoda № О942ТВ777 VIN A")
    event = _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "О942ТВ777", 0.85, moment(12, 53)
    )
    assert "не учтён" in event["note"]
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).where(BayOccupancy.plate == "О942ТВ777")).all()
    assert len(stays) == 1 and stays[0].ended_at is None


def test_a_confident_other_car_between_two_entries_makes_the_second_a_new_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    for kind, plate, at in (
        ("entry_confirmed", "С151СА99", moment(10, 0)),
        ("exit_confirmed", "С151СА99", moment(11, 0)),
        ("entry_confirmed", "К279КО777", moment(12, 0)),
        ("exit_confirmed", "К279КО777", moment(13, 0)),
        ("entry_confirmed", "С151СА99", moment(15, 0)),
    ):
        _event_with_confidence(client, auth_headers, bay_id, kind, plate, 0.95, at)
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).where(BayOccupancy.plate == "С151СА99")).all()
    assert len(stays) == 2


def test_a_misread_of_the_same_plate_with_a_matching_series_is_the_same_car(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-11-18: «С151СС41» (уверенно, 96 %) вместо «С151СА99» через 6 секунд после ложного
    выезда открывал новый заезд: номера различались одним знаком из шести."""
    _order(db_session, "ЗН-С151", "Skoda № С151СА99 VIN C")
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "С151СА99", 0.98, moment(16, 47)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "С151СА99", 0.98, moment(18, 7, 43)
    )
    body = {
        "event_type": "entry_confirmed",
        "plate": "С151СС41",
        "ocr_confidence": 0.96,
        "occurred_at": moment(18, 7, 49).isoformat(),
        "note": "прочитано: С151СС41 (первые 6 символов: 96%, кадров: 9)",
    }
    response = client.post(f"/api/v1/bays/{bay_id}/events", json=body, headers=auth_headers)
    assert response.status_code == 201
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy)).all()
    assert len(stays) == 1 and stays[0].ended_at is None  # выезд отменён, заезд продолжается
    assert len(db_session.scalars(select(WorkshopJob)).all()) == 1


def test_a_one_minute_stay_of_another_car_between_two_entries_is_not_a_car(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    for kind, plate, at in (
        ("entry_confirmed", "С151СА99", moment(10, 0)),
        ("exit_confirmed", "С151СА99", moment(11, 0)),
        ("entry_confirmed", "К279КО777", moment(12, 0)),
        ("exit_confirmed", "К279КО777", moment(12, 1)),  # минута: ложное срабатывание
        ("entry_confirmed", "С151СА99", moment(15, 0)),
    ):
        _event_with_confidence(client, auth_headers, bay_id, kind, plate, 0.95, at)
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).where(BayOccupancy.plate == "С151СА99")).all()
    assert len(stays) == 1 and stays[0].ended_at is None


def _entry_with_note(client, headers, bay, kind, plate, confidence, at, note):
    body = {
        "event_type": kind,
        "plate": plate,
        "ocr_confidence": confidence,
        "occurred_at": at.isoformat(),
        "note": note,
    }
    assert client.post(f"/api/v1/bays/{bay}/events", json=body, headers=headers).status_code == 201


def _toyota_mercedes_toyota(client, headers, bay, entry_note):
    """2026-12-10, Бокс 5: Тойота, потом Мерседес на 8 минут (номер на выезде прочитан мусором),
    потом Тойота снова."""
    _event_with_confidence(
        client, headers, bay, "entry_confirmed", "Р442АК125", 0.99, moment(10, 0)
    )
    _event_with_confidence(client, headers, bay, "exit_confirmed", "Р442АК125", 0.99, moment(11, 0))
    _entry_with_note(
        client, headers, bay, "entry_confirmed", "У585КА31", 0.96, moment(12, 0), entry_note
    )
    _entry_with_note(
        client,
        headers,
        bay,
        "exit_confirmed",
        "У855КА11",
        0.33,
        moment(12, 8),
        "прочитано: У855КА11 (первые 6 символов: 33%, кадров: 19)",
    )
    _event_with_confidence(
        client, headers, bay, "entry_confirmed", "Р442АК125", 0.99, moment(12, 20)
    )


def test_a_solidly_read_car_with_a_badly_read_exit_still_separates_the_two_stays(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _toyota_mercedes_toyota(
        client,
        auth_headers,
        bay_id,
        "прочитано: У585КА31 (первые 6 символов: 97%, кадров: 12)",
    )
    db_session.expire_all()
    stays = db_session.scalars(
        select(BayOccupancy)
        .where(BayOccupancy.plate == "Р442АК125")
        .order_by(BayOccupancy.started_at)
    ).all()
    assert len(stays) == 2  # у Тойоты два заезда, Мерседес между ними - отдельная машина
    assert stays[0].ended_at is not None and stays[1].ended_at is None


def test_a_weakly_read_stay_between_with_the_box_empty_around_separates_the_stays(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _toyota_mercedes_toyota(
        client, auth_headers, bay_id, "прочитано: У585КА31 (первые 6 символов: 60%, кадров: 3)"
    )
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).where(BayOccupancy.plate == "Р442АК125")).all()
    # 8 минут при пустом боксе с обеих сторон (оба выезда по треку номера) - это машина, какой бы
    # слабой ни была запись: заезды не склеиваются
    assert len(stays) == 2


def _plateless(client, headers, bay, kind, at):
    return _event_with_confidence(client, headers, bay, kind, None, 0.0, at)


def test_a_car_without_a_plate_that_comes_back_is_the_same_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-11, Бокс 3: машина без номера то пропадала (подняли), то появлялась, и каждые
    3 минуты создавались «въезд» и «выезд». Это один заезд."""
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(10, 0))
    _plateless(client, auth_headers, bay_id, "exit_confirmed", moment(10, 3))
    again = _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(10, 10))
    assert "продолжение прежнего заезда" in again["note"]
    _plateless(client, auth_headers, bay_id, "exit_confirmed", moment(10, 13))
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert len(stays) == 1
    assert stays[0].started_at.minute == 0 and stays[0].ended_at.minute == 13


def test_a_car_with_a_plate_in_between_ends_the_plateless_stay_for_good(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(10, 0))
    _plateless(client, auth_headers, bay_id, "exit_confirmed", moment(10, 3))
    for kind, plate, at in (
        ("entry_confirmed", "К279КО777", moment(10, 10)),
        ("exit_confirmed", "К279КО777", moment(11, 0)),
    ):
        _event_with_confidence(client, auth_headers, bay_id, kind, plate, 0.95, at)
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(11, 20))  # новая машина
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert [s.plate for s in stays] == [None, "К279КО777", None]


def test_a_plateless_stay_closed_by_another_car_shows_that_cars_entry_as_its_exit(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-12, Бокс 5: гелик без номера закрылся въездом Tiguan. В истории выезда нет, и
    кадром «выезда» служит кадр этого въезда; отменять такой «выезд» нельзя."""
    from app.services import bay_service

    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(10, 0))
    car = _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "У718СЕ799", 0.95, moment(11, 20)
    )
    items = bay_service.list_history(
        db_session, date_from=moment(10, 0).date(), date_to=moment(10, 0).date()
    )
    old, new = items[1], items[0]
    assert old["plate"] is None and new["plate"] == "У718СЕ799"
    assert old["exit_inferred"] is True
    assert str(old["exit"]["id"]) == car["id"]
    assert old["ended_at"] == new["started_at"]
    assert new["exit"] is None and new["exit_inferred"] is False


def _bay_ids(client, headers, workshop) -> list[str]:
    bays = client.get(f"/api/v1/bays?workshop_id={workshop.id}", headers=headers).json()["bays"]
    return [b["id"] for b in bays]


def _confident(client, headers, bay, kind, plate, at):
    return _event_with_confidence(client, headers, bay, kind, plate, 0.95, at)


def test_a_car_that_moved_to_another_bay_and_came_back_gets_new_stays_and_jobs(
    client, auth_headers, workshop, statuses, db_session, bay_id
) -> None:
    """2026-12-12, Tiguan: Бокс 5 -> Бокс 1 -> Бокс 5. Возвращение в Бокс 5 - не ложный выезд:
    заезд и запись плана создаются заново, а не цепляются к прежним."""
    bay1, bay2, _ = _bay_ids(client, auth_headers, workshop)
    car = "У718СЕ799"
    _confident(client, auth_headers, bay2, "entry_confirmed", car, moment(10, 0))
    _confident(client, auth_headers, bay2, "exit_confirmed", car, moment(11, 0))
    _confident(client, auth_headers, bay1, "entry_confirmed", car, moment(11, 1))
    _confident(client, auth_headers, bay1, "exit_confirmed", car, moment(11, 20))
    back = _confident(client, auth_headers, bay2, "entry_confirmed", car, moment(11, 21))
    assert "не учтён" not in (back["note"] or "")
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert [str(s.bay_id) for s in stays] == [bay2, bay1, bay2]
    assert len({s.workshop_job_id for s in stays}) == 3  # у каждого заезда своя запись
    assert stays[0].ended_at is not None and stays[2].ended_at is None


def test_a_car_seen_in_another_bay_while_its_job_is_open_elsewhere_gets_its_own_job(
    client, auth_headers, workshop, statuses, db_session, bay_id
) -> None:
    """Выезд из первого бокса не пришёл, а машина уже в другом: запись первого заезда не
    растягивается на оба бокса, у второго заезда своя."""
    bay1, bay2, _ = _bay_ids(client, auth_headers, workshop)
    car = "У718СЕ799"
    _confident(client, auth_headers, bay1, "entry_confirmed", car, moment(10, 0))
    _confident(client, auth_headers, bay2, "entry_confirmed", car, moment(12, 0))
    db_session.expire_all()
    jobs = _jobs(db_session, workshop)
    assert len(jobs) == 2
    assert {j.post_number for j in jobs} == {1, 2}


def test_a_car_that_falsely_left_in_the_evening_and_is_back_in_the_morning_is_one_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-13, Бокс 4: вечером ложный выезд (подняли на подъёмник), утром та же - один заезд."""
    car = "В464ВА799"
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", car, 0.95, moment(19, 22)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", car, 0.95, moment(19, 26)
    )
    morning = moment(9, 34).replace(day=3)
    back = _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", car, 0.99, morning
    )
    assert "повторный въезд той же машины" in back["note"]
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy)).all()
    assert len(stays) == 1 and stays[0].ended_at is None  # выезд отменён, заезд продолжается


def test_an_overnight_return_does_not_continue_the_stay_after_another_car(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    car, other = "В464ВА799", "К279КО777"
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", car, 0.95, moment(18, 0)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", car, 0.95, moment(18, 40)
    )
    for kind, at in (("entry_confirmed", moment(19, 0)), ("exit_confirmed", moment(21, 0))):
        _event_with_confidence(client, auth_headers, bay_id, kind, other, 0.95, at)
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", car, 0.99, moment(9, 34).replace(day=3)
    )
    db_session.expire_all()
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 3  # другая машина между ними


def test_a_short_unsure_stay_with_a_manually_corrected_plate_still_separates_a_return(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-11, Бокс 1: Mazda уехала, другая машина простояла 4 минуты (чтение 31 %), номер ей
    исправили вручную, Mazda вернулась - три заезда, а не один поверх другого."""

    def event(kind: str, plate: str, confidence: float, at):
        return _event_with_confidence(client, auth_headers, bay_id, kind, plate, confidence, at)

    car = "Т933ХМ799"
    event("entry_confirmed", car, 0.95, moment(9))
    event("exit_confirmed", car, 0.95, moment(9, 30))
    event("entry_confirmed", "С122АО17", 0.31, moment(9, 40))
    event("exit_confirmed", "С122АО17", 0.31, moment(9, 44))
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert _patch_plate(client, auth_headers, stays[1].id, plate="О102АО197").status_code == 200

    event("entry_confirmed", car, 0.95, moment(9, 50))

    db_session.expire_all()
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 3


def _short_unsure_stay_between(
    client, headers, bay, *, exit_note=None, gap_before=600, gap_after=360
):
    """Машина А (9:00-9:30), между её въездами - слабая короткая Б, затем возврат А."""

    def post(kind, plate, confidence, at, note=None):
        body = {
            "event_type": kind,
            "plate": plate,
            "ocr_confidence": confidence,
            "occurred_at": at.isoformat(),
        }
        if note:
            body["note"] = note
        response = client.post(f"/api/v1/bays/{bay}/events", json=body, headers=headers)
        assert response.status_code == 201, response.text

    car = "Т933ХМ799"
    exit_a = moment(9, 30)
    entry_b = exit_a + timedelta(seconds=gap_before)
    exit_b = entry_b + timedelta(minutes=4)
    post("entry_confirmed", car, 0.95, moment(9))
    post("exit_confirmed", car, 0.95, exit_a)
    post("entry_confirmed", "С122АО17", 0.31, entry_b)
    post("exit_confirmed", "С122АО17", 0.31, exit_b, exit_note)
    post("entry_confirmed", car, 0.95, exit_b + timedelta(seconds=gap_after))


def test_a_short_unsure_stay_with_the_box_empty_on_both_sides_separates_a_return(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-11, Бокс 1: между выездом Mazda и въездом другой машины бокс был пуст, и после
    её выезда тоже (оба выезда по треку номера) - другая машина, хоть она и стояла 4 минуты."""
    _short_unsure_stay_between(client, auth_headers, bay_id)

    db_session.expire_all()
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 3


def test_a_short_stay_that_left_by_a_frame_check_does_not_separate_a_return(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """Выезд «номер не виден, машины в боксе нет (проверка кадром)» ошибается (машина на
    подъёмнике): такой выезд не доказывает пустой бокс."""
    note = "номер не виден, машины в боксе нет (проверка кадром)"
    _short_unsure_stay_between(client, auth_headers, bay_id, exit_note=note)

    db_session.expire_all()
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 2


def test_a_short_stay_with_less_than_30_seconds_of_empty_box_does_not_separate_a_return(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _short_unsure_stay_between(client, auth_headers, bay_id, gap_before=100, gap_after=20)

    db_session.expire_all()
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 2


def test_an_overnight_return_after_more_than_16_hours_is_a_new_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    car = "В464ВА799"
    _event_with_confidence(client, auth_headers, bay_id, "entry_confirmed", car, 0.95, moment(8, 0))
    _event_with_confidence(client, auth_headers, bay_id, "exit_confirmed", car, 0.95, moment(8, 30))
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", car, 0.99, moment(9, 0).replace(day=3)
    )  # через 24,5 часа
    db_session.expire_all()
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 2


def test_a_plateless_car_after_a_long_gap_still_continues_the_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(7, 0))
    _plateless(client, auth_headers, bay_id, "exit_confirmed", moment(7, 3))
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(21, 0))  # через 14 часов
    db_session.expire_all()
    # 2026-12-11, Бокс 3: перерыв 14,5 ч, номерной машины не было - заезд всё равно один
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 1


def test_plates_match_allows_one_wrong_character_of_six() -> None:
    from app.services.bay_service import plates_match

    assert plates_match("С151СА99", "С151СС41")  # 5 из 6
    assert plates_match("С151СА99", "С151СА11")  # регион не считается
    assert not plates_match("С151СА99", "С151ТТ77")  # 4 из 6 - уже другая машина
    assert plates_match("С151СА99", "С151ТТ77", 4)  # а при поиске заезда за день достаточно
    assert not plates_match("К279КО777", "К679ОО777")  # Audi и Ford 18.11: ровно 4 из 6
    assert not plates_match("С151СА99", "М149РА11")  # 2 из 6
    assert not plates_match("С151СА99", "К279КО777")
    assert not plates_match("С151", "С151СА99")  # короткое чтение: только точное совпадение
    assert not plates_match(None, "С151СА99")


def _day3(hour: int, minute: int = 0, second: int = 0) -> datetime:
    return moment(hour, minute, second).replace(day=3)


def test_a_stay_closed_by_a_lost_node_continues_when_the_same_car_is_seen_next_morning(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """Машина стоит в боксе с вечера, ночью узел был выключен (заезд закрылся автоматически),
    утром узел снова видит ту же машину: заезд продолжается, а запись плана - на новый день с
    начала рабочего дня."""
    _order(db_session, "ЗН-Т652", "Škoda № Т652АК977 VIN T")
    db_session.get(Bay, uuid.UUID(bay_id)).camera_code = "cam2"
    db_session.commit()
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Т652АК977", 0.93, moment(18, 19)
    )
    _node_seen(db_session, "cam2", moment(18, 52))
    bay_planner.tick(db_session, now=_day3(6))  # утром узла всё ещё нет: заезд закрыт

    event = _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Т652АК977", 0.95, _day3(8, 41)
    )
    assert "не учтён" in event["note"]
    db_session.expire_all()
    interval = db_session.scalars(select(BayOccupancy)).one()
    assert interval.ended_at is None  # тот же заезд продолжается
    assert interval.started_at.replace(tzinfo=UTC) == moment(18, 19)

    status = db_session.get(CameraStatus, "cam2")
    status.seen_at = _day3(8, 44)  # узел снова шлёт сигналы
    db_session.commit()
    bay_planner.tick(db_session, now=_day3(8, 45))
    db_session.expire_all()
    jobs = db_session.scalars(select(WorkshopJob).order_by(WorkshopJob.job_date)).all()
    assert [job.job_date.day for job in jobs] == [2, 3]
    yesterday, today = jobs
    assert yesterday.status_id == statuses["Готова"].id
    assert today.status_id == statuses["В работе"].id
    assert today.start_time == time(8, 0) and today.end_time == time(9, 0)
    assert today.work_order_id == yesterday.work_order_id
    assert db_session.scalars(select(BayOccupancy)).one().workshop_job_id == today.id


def test_a_multi_day_stay_closed_by_a_false_exit_today_continues_when_the_car_is_seen_again(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-11-19: машина стояла с 18.11, сегодня выезд ложно подтвердился (номер закрыли), а
    через 2,5 минуты та же машина снова в кадре: это тот же заезд, а не новый."""
    _order(db_session, "ЗН-Т652", "Škoda № Т652АК977 VIN T")
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Т652АК977", 0.93, moment(18, 19)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "Т652АК977", 0.9, _day3(10, 10)
    )
    event = _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Т652АК977", 0.95, _day3(10, 12, 30)
    )
    assert "не учтён" in event["note"]
    db_session.expire_all()
    interval = db_session.scalars(select(BayOccupancy)).one()
    assert interval.ended_at is None and interval.exit_event_id is None
    assert interval.started_at.replace(tzinfo=UTC) == moment(18, 19)


def test_a_stay_over_midnight_takes_the_planned_job_of_the_new_day_instead_of_a_duplicate(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _order(db_session, "ЗН-Т652", "Škoda № Т652АК977 VIN T")
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Т652АК977", 0.93, moment(18, 19)
    )
    planned = WorkshopJob(
        workshop_id=workshop.id,
        post_number=3,
        job_date=date(2026, 11, 3),
        start_time=time(14, 0),
        end_time=time(16, 0),
        plate="Т652АК977",
        status_id=statuses["Запись"].id,
    )
    db_session.add(planned)
    db_session.commit()

    bay_planner.tick(db_session, now=_day3(7, 0))  # цех ещё закрыт: ничего не создаём
    assert len(db_session.scalars(select(WorkshopJob)).all()) == 2
    bay_planner.tick(db_session, now=_day3(8, 30))
    db_session.expire_all()
    jobs = db_session.scalars(select(WorkshopJob)).all()
    assert len(jobs) == 2  # дубля нет: взята запись мастера
    db_session.refresh(planned)
    assert planned.status_id == statuses["В работе"].id
    # машина стоит с вечера, а записана на 14:00: запись начинается с начала рабочего дня
    assert planned.start_time == time(8, 0) and planned.end_time == time(16, 0)
    assert db_session.scalars(select(BayOccupancy)).one().workshop_job_id == planned.id
    bay_planner.tick(db_session, now=_day3(8, 31))  # повторный проход ничего не меняет
    assert len(db_session.scalars(select(WorkshopJob)).all()) == 2


# ---- исправление номера заезда (2026-11-24: камера прочитала номер у машины без номеров) ----


def _patch_plate(client, headers, occupancy_id, **body):
    return client.patch(
        f"/api/v1/bays/stays/{occupancy_id}/plate",
        json=body,
        headers={**headers, "X-Actor-Name": "%D0%98%D0%B2%D0%B0%D0%BD"},  # «Иван»
    )


def test_a_car_without_plates_drops_the_false_plate_and_its_work_order(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    order = _order(db_session)  # номер А612СМ777 в заказ-наряде другой машины
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))
    interval = db_session.scalars(select(BayOccupancy)).one()
    job = _jobs(db_session, workshop)[0]
    assert (job.plate, job.work_order_id) == ("А612СМ777", order.id)

    response = _patch_plate(client, auth_headers, interval.id, no_plate=True)

    assert response.status_code == 200, response.text
    item = response.json()
    assert (item["plate"], item["no_plate"], item["review_status"]) == (None, True, "confirmed")
    assert item["work_order_id"] is None
    assert "А612СМ777" in item["entry"]["note"]  # что прочитала камера - в примечании
    db_session.expire_all()
    job = db_session.get(WorkshopJob, job.id)
    assert (job.plate, job.work_order_id, job.car_description) == (None, None, None)
    issue = db_session.scalars(select(BayIssue).where(BayIssue.resolved_at.is_(None))).one()
    assert issue.plate is None and "без номера" in issue.message

    # «Без номера» не снимает ошибку с карточки бокса, пока в плане не привязан заказ-наряд.
    url = f"/api/v1/bays?workshop_id={workshop.id}"
    bays = client.get(url, headers=auth_headers).json()["bays"]
    [card] = [b for b in bays if b["id"] == str(bay_id)]
    assert (card["no_plate"], card["state"]) == (True, "review")
    log = db_session.scalars(
        select(ScheduleAuditLog).order_by(ScheduleAuditLog.created_at.desc())
    ).first()
    assert log.actor_name == "Иван"

    # Заказ-наряд привязывают в записи планировщика: ошибка закрывается сама.
    job.work_order_id = order.id
    db_session.commit()
    bay_planner.tick(db_session, now=moment(10, 20))
    db_session.expire_all()
    assert db_session.scalars(select(BayIssue).where(BayIssue.resolved_at.is_(None))).all() == []
    # Выезд (его пришлёт узел с ложным номером) закрывает заезд по боксу, а не по номеру.
    _event(client, auth_headers, bay_id, "exit_confirmed", "А612СМ777", moment(11, 0))
    db_session.expire_all()
    assert db_session.get(BayOccupancy, interval.id).ended_at is not None


def test_a_misread_plate_is_corrected_and_the_work_order_is_found_again(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    wrong = _order(db_session, "ЗН-1", "Skoda № А612СМ777 VIN X")
    right = _order(db_session, "ЗН-2", "Audi № Е560КС977 VIN Y")
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))
    interval = db_session.scalars(select(BayOccupancy)).one()

    response = _patch_plate(client, auth_headers, interval.id, plate="e560kc977")

    assert response.status_code == 200, response.text
    item = response.json()
    assert (item["plate"], item["no_plate"], item["work_order_id"]) == (
        "Е560КС977",
        False,
        str(right.id),
    )
    db_session.expire_all()
    job = _jobs(db_session, workshop)[0]
    assert (job.plate, job.work_order_id) == ("Е560КС977", right.id)
    assert job.work_order_id != wrong.id
    assert db_session.scalars(select(BayIssue).where(BayIssue.resolved_at.is_(None))).all() == []


def test_a_work_order_linked_by_hand_to_another_car_is_kept_when_the_plate_is_fixed(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    mine = _order(db_session, "ЗН-9", "Kia № Х111ХХ99 VIN K")
    job = _job(db_session, workshop, statuses["Запись"], time(10), time(11), "А612СМ", order=mine)
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))
    interval = db_session.scalars(select(BayOccupancy)).one()

    response = _patch_plate(client, auth_headers, interval.id, no_plate=True)

    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert db_session.get(WorkshopJob, job.id).work_order_id == mine.id  # привязан не по номеру


def test_correcting_an_unsure_stay_updates_the_plan_record_to_attach_the_order_to(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "В960НО098", 0.5, moment(11, 18)
    )
    interval = db_session.scalars(select(BayOccupancy)).one()
    assert interval.workshop_job_id is not None  # запись плана есть и при неуверенном номере

    response = _patch_plate(client, auth_headers, interval.id, no_plate=True)

    assert response.status_code == 200, response.text
    db_session.expire_all()
    interval = db_session.get(BayOccupancy, interval.id)
    job = db_session.get(WorkshopJob, interval.workshop_job_id)
    assert (job.plate, job.post_number, job.status_id) == (None, 2, statuses["В работе"].id)


def test_the_plate_fix_validates_input_and_the_stay(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))
    interval = db_session.scalars(select(BayOccupancy)).one()

    assert _patch_plate(client, auth_headers, interval.id, plate="123").status_code == 422
    assert _patch_plate(client, auth_headers, interval.id).status_code == 422
    assert _patch_plate(client, auth_headers, uuid.uuid4(), no_plate=True).status_code == 404


def test_a_corrected_plate_without_a_work_order_is_an_error_even_after_the_car_left(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _order(db_session)
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 5))
    _event(client, auth_headers, bay_id, "exit_confirmed", "А612СМ777", moment(10, 40))
    interval = db_session.scalars(select(BayOccupancy)).one()

    response = _patch_plate(client, auth_headers, interval.id, plate="О777ОО777")  # в 1С такой нет

    assert response.status_code == 200, response.text
    db_session.expire_all()
    issue = db_session.scalars(select(BayIssue).where(BayIssue.resolved_at.is_(None))).one()
    assert issue.plate == "О777ОО777"
    assert issue.occupancy_id == interval.id


def test_the_corrected_plate_moves_the_stay_to_the_masters_planned_record(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    order = _order(db_session)
    planned = _job(
        db_session, workshop, statuses["Запись"], time(10), time(11), "А612СМ", order=order
    )
    _event(client, auth_headers, bay_id, "entry_confirmed", "Х111ХХ99", moment(10, 5))
    interval = db_session.scalars(select(BayOccupancy)).one()
    camera_job = db_session.get(WorkshopJob, interval.workshop_job_id)
    assert camera_job.id != planned.id  # ложный номер: камера завела свою запись

    response = _patch_plate(client, auth_headers, interval.id, plate="А612СМ777")

    assert response.status_code == 200, response.text
    db_session.expire_all()
    interval = db_session.get(BayOccupancy, interval.id)
    assert interval.workshop_job_id == planned.id
    assert db_session.get(WorkshopJob, planned.id).status_id == statuses["В работе"].id
    assert db_session.get(WorkshopJob, camera_job.id).status_id == statuses["Отмена"].id
    assert response.json()["work_order_id"] == str(order.id)
    assert db_session.scalars(select(BayIssue).where(BayIssue.resolved_at.is_(None))).all() == []


def test_a_car_without_plates_is_never_matched_to_a_record_without_a_plate(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    other = _job(db_session, workshop, statuses["Запись"], time(10), time(11), None)  # чужая
    _event(client, auth_headers, bay_id, "entry_confirmed", "Х111ХХ99", moment(10, 5))
    interval = db_session.scalars(select(BayOccupancy)).one()
    camera_job_id = interval.workshop_job_id
    assert camera_job_id != other.id

    response = _patch_plate(client, auth_headers, interval.id, no_plate=True)

    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert db_session.get(BayOccupancy, interval.id).workshop_job_id == camera_job_id
    assert db_session.get(WorkshopJob, other.id).status_id == statuses["Запись"].id
    assert db_session.get(WorkshopJob, camera_job_id).plate is None


# ---- поиск заказ-наряда в 5Systems («Получить ЗН») ---------------------------------


@pytest.fixture()
def live_lookup(monkeypatch, db_session):
    """5Systems включён; lookup подменён: номер -> результат или None. Возвращает список вызовов."""
    from app.services.fivesystems_client import WorkOrderLookupResult

    class Calls(list):
        def add(self, plate: str, number: str) -> None:
            found[plate] = WorkOrderLookupResult(
                external_number=number,
                document_date=datetime(2026, 11, 2, tzinfo=UTC),
                vehicle_description=f"Kia № {plate} VIN Q",
                vin="Q",
                plate=plate,
                customer_name="Петров",
                amount=None,
                phone="+79990000000",
            )

    calls = Calls()
    found: dict[str, WorkOrderLookupResult] = {}

    class _Settings:
        enable_fivesystems_lookup = True

    monkeypatch.setattr(bay_planner, "get_settings", lambda: _Settings())
    monkeypatch.setattr(
        bay_planner,
        "lookup_work_order_by_plate",
        lambda plate: calls.append(plate) or found.get(plate),
    )
    get_app_settings(db_session).fivesystems_api_enabled = True
    db_session.commit()

    return calls


def test_an_entry_without_a_work_order_looks_it_up_in_5systems(
    client, auth_headers, db_session, workshop, statuses, bay_id, live_lookup
) -> None:
    live_lookup.add("К555ММ77", "СЦН-777")

    event = _event(client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", moment(10, 0))

    assert live_lookup == ["К555ММ77"]
    db_session.expire_all()
    order = db_session.scalars(
        select(WorkOrder).where(WorkOrder.external_number == "СЦН-777")
    ).one()
    [job] = _jobs(db_session, workshop)
    assert (job.work_order_id, job.client_name, job.phone) == (order.id, "Петров", "+79990000000")
    assert db_session.scalars(select(BayIssue).where(BayIssue.resolved_at.is_(None))).all() == []
    assert event["id"]


def test_an_entry_not_found_in_5systems_keeps_the_issue_and_marks_the_bay(
    client, auth_headers, db_session, workshop, statuses, bay_id, live_lookup
) -> None:
    _event(client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", moment(10, 0))

    assert live_lookup == ["К555ММ77"]
    assert client.get("/api/v1/bays/issues/summary", headers=auth_headers).json()["open_count"] == 1
    bays = client.get(f"/api/v1/bays?workshop_id={workshop.id}", headers=auth_headers).json()[
        "bays"
    ]
    card = next(b for b in bays if b["id"] == bay_id)
    assert (card["state"], card["plate_check"]) == ("review", True)


def test_a_lookup_failure_does_not_break_the_entry(
    client, auth_headers, db_session, workshop, statuses, bay_id, live_lookup, monkeypatch
) -> None:
    def boom(plate):
        raise RuntimeError("5Systems недоступен")

    monkeypatch.setattr(bay_planner, "lookup_work_order_by_plate", boom)

    _event(client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", moment(10, 0))

    assert len(_jobs(db_session, workshop)) == 1
    assert client.get("/api/v1/bays/issues/summary", headers=auth_headers).json()["open_count"] == 1


def test_correcting_the_plate_looks_the_work_order_up_again(
    client, auth_headers, db_session, workshop, statuses, bay_id, live_lookup
) -> None:
    _event(client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", moment(10, 0))
    interval = db_session.scalars(select(BayOccupancy)).one()
    live_lookup.add("К556ММ77", "СЦН-778")

    response = _patch_plate(client, auth_headers, interval.id, plate="К556ММ77")

    assert response.status_code == 200, response.text
    assert live_lookup == ["К555ММ77", "К556ММ77"]
    db_session.expire_all()
    order = db_session.scalars(
        select(WorkOrder).where(WorkOrder.external_number == "СЦН-778")
    ).one()
    [job] = _jobs(db_session, workshop)
    assert job.work_order_id == order.id
    assert db_session.scalars(select(BayIssue).where(BayIssue.resolved_at.is_(None))).all() == []


# ---- заезд без номера закрывается въездом следующей машины (2026-12-07, бокс 1) ----------


def _manual_plateless_entry(client, headers, bay, at):
    body = {
        "event_type": "entry_confirmed",
        "plate": None,
        "source": "manual",
        "occurred_at": at.isoformat(),
        "note": "машина без номера (отмечено вручную)",
    }
    response = client.post(f"/api/v1/bays/{bay}/events", json=body, headers=headers)
    assert response.status_code == 201, response.text


def test_a_confident_entry_closes_the_open_stay_of_a_car_without_plates(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _manual_plateless_entry(client, auth_headers, bay_id, moment(10, 0))

    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", 0.95, moment(11, 30)
    )

    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert [s.plate for s in stays] == [None, "К555ММ77"]
    assert stays[0].ended_at == moment(11, 30) and stays[1].ended_at is None
    first, second = _jobs(db_session, workshop)
    assert first.status_id == statuses["Готова"].id
    assert second.status_id == statuses["В работе"].id


def test_an_unsure_read_does_not_close_the_stay_of_a_car_without_plates(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _manual_plateless_entry(client, auth_headers, bay_id, moment(10, 0))

    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", 0.5, moment(11, 30)
    )

    db_session.expire_all()
    [stay] = db_session.scalars(select(BayOccupancy)).all()
    assert stay.plate is None and stay.ended_at is None


def test_a_second_entry_over_a_stay_with_a_plate_still_goes_to_review(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", 0.95, moment(10, 0)
    )

    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", 0.95, moment(11, 30)
    )

    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy)).all()
    assert len(stays) == 2 and all(s.ended_at is None for s in stays)  # как раньше


# ---- объединение заездов одной машины после исправления номера (2026-12-09, Бокс 3) ----


def _two_overlapping_stays(client, headers, bay_id):
    """Машина заехала в 10:00; в 11:30 камера увидела «другой» номер, открыв второй заезд (11:30
    - 11:50), а в 12:30 первая машина уехала."""
    _event_with_confidence(
        client, headers, bay_id, "entry_confirmed", "А612СМ777", 0.95, moment(10)
    )
    _event_with_confidence(
        client, headers, bay_id, "entry_confirmed", "К555ММ77", 0.95, moment(11, 30)
    )
    _event_with_confidence(
        client, headers, bay_id, "exit_confirmed", "К555ММ77", 0.95, moment(11, 50)
    )
    _event_with_confidence(
        client, headers, bay_id, "exit_confirmed", "А612СМ777", 0.95, moment(12, 30)
    )


def test_fixing_a_plate_to_that_of_an_earlier_stay_merges_the_two_stays(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _two_overlapping_stays(client, auth_headers, bay_id)
    db_session.expire_all()
    first, second = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert first.plate == "А612СМ777" and second.plate == "К555ММ77"
    first_job, second_job = first.workshop_job_id, second.workshop_job_id
    assert first_job != second_job

    response = _patch_plate(client, auth_headers, second.id, plate="а612см777")

    assert response.status_code == 200, response.text
    item = response.json()
    assert item["id"] == str(first.id)  # остаётся более ранний заезд
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy)).all()
    assert [s.id for s in stays] == [first.id]
    kept = stays[0]
    assert kept.started_at == moment(10) and kept.ended_at == moment(12, 30)
    assert kept.workshop_job_id == first_job
    # Запись плана второго заезда (её завела камера) удалена, у первой конец - время выезда.
    assert db_session.get(WorkshopJob, second_job) is None
    assert db_session.get(WorkshopJob, first_job).end_time == time(12, 30)
    # Ошибка «нет заказ-наряда» осталась одна, у общего заезда.
    open_issues = db_session.scalars(select(BayIssue).where(BayIssue.resolved_at.is_(None))).all()
    assert [i.occupancy_id for i in open_issues] == [first.id]


def test_fixing_a_plate_to_that_of_a_still_open_later_stay_reopens_the_first(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", 0.95, moment(10)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "А612СМ777", 0.95, moment(10, 40)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", 0.95, moment(11, 30)
    )
    db_session.expire_all()
    first, second = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert first.ended_at is not None and second.ended_at is None

    response = _patch_plate(client, auth_headers, second.id, plate="А612СМ777")

    assert response.status_code == 200, response.text
    db_session.expire_all()
    (kept,) = db_session.scalars(select(BayOccupancy)).all()
    assert kept.id == first.id and kept.ended_at is None and kept.exit_event_id is None
    assert db_session.get(WorkshopJob, kept.workshop_job_id).status_id == statuses["В работе"].id


def test_stays_with_another_confident_car_between_them_are_not_merged(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", 0.95, moment(9)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "А612СМ777", 0.95, moment(9, 30)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Е560КС977", 0.95, moment(10)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "Е560КС977", 0.95, moment(11)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", 0.95, moment(12)
    )
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert len(stays) == 3

    response = _patch_plate(client, auth_headers, stays[2].id, plate="А612СМ777")

    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(stays[2].id)
    db_session.expire_all()
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 3  # между ними другая машина


def test_a_plate_fix_without_an_earlier_stay_of_that_car_merges_nothing(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", 0.95, moment(10)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "А612СМ777", 0.95, moment(10, 40)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", 0.95, moment(11, 30)
    )
    db_session.expire_all()
    second = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()[1]

    _patch_plate(client, auth_headers, second.id, plate="Е560КС977")

    db_session.expire_all()
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 2


def test_fixing_a_plate_merges_with_the_stay_left_open_overnight(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    """Машина осталась на ночь, узел оборвался (выезда нет), утром та же машина читается по-другому:
    предыдущий заезд - вчерашний, и объединяются именно они."""
    evening = datetime(2026, 10, 30, 15, 0, tzinfo=UTC)  # 18:00 по Москве
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", 0.95, evening
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "К555ММ77", 0.95, moment(9)
    )
    db_session.expire_all()
    first, second = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    yesterday_job, today_job = first.workshop_job_id, second.workshop_job_id
    assert yesterday_job != today_job

    response = _patch_plate(client, auth_headers, second.id, plate="А612СМ777")

    assert response.status_code == 200, response.text
    db_session.expire_all()
    (kept,) = db_session.scalars(select(BayOccupancy)).all()
    assert kept.id == first.id and kept.ended_at is None and kept.started_at == evening
    # Запись плана - сегодняшняя; вчерашняя остаётся как была.
    assert kept.workshop_job_id == today_job
    assert db_session.get(WorkshopJob, today_job).status_id != statuses["Отмена"].id
    assert db_session.get(WorkshopJob, yesterday_job).status_id != statuses["Отмена"].id


def test_it_is_merged_with_the_nearest_previous_stay_not_with_any_earlier_one_of_that_plate(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    for kind, plate, at in (
        ("entry_confirmed", "А612СМ777", moment(9)),
        ("exit_confirmed", "А612СМ777", moment(9, 30)),
        ("entry_confirmed", "Е560КС977", moment(10)),
        ("exit_confirmed", "Е560КС977", moment(11)),
        ("entry_confirmed", "А612СМ777", moment(11, 30)),
        ("exit_confirmed", "А612СМ777", moment(12)),
        ("entry_confirmed", "К555ММ77", moment(13)),
    ):
        _event_with_confidence(client, auth_headers, bay_id, kind, plate, 0.95, at)
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert [s.plate for s in stays] == ["А612СМ777", "Е560КС977", "А612СМ777", "К555ММ77"]

    response = _patch_plate(client, auth_headers, stays[3].id, plate="А612СМ777")

    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(stays[2].id)  # с ближайшим предыдущим, а не с первым
    db_session.expire_all()
    left = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert [s.id for s in left] == [stays[0].id, stays[1].id, stays[2].id]
    assert left[2].ended_at is None  # третья машина-то же авто, ещё стоит в боксе


def test_work_order_can_be_chosen_by_hand_from_the_workshops_orders_only(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """Машина без номера (или иностранная): в «Исправить» заказ-наряд выбирают из списка цеха."""
    db_session.add(WorkshopSourceDepartment(workshop_id=workshop.id, source_department="Слесарка"))
    mine = _order(db_session, "ЗН-М1", "Kia Rio")
    other = _order(db_session, "ЗН-К1", "Kia Rio")
    mine.department, other.department = "Слесарка", "Кузов"
    mine.created_date = other.created_date = datetime.now(UTC)
    db_session.commit()
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(10, 0))
    [issue] = client.get("/api/v1/bays/issues?status=open", headers=auth_headers).json()["issues"]
    base = f"/api/v1/bays/issues/{issue['id']}"

    found = client.get(f"{base}/work-orders?q=Kia", headers=auth_headers).json()
    assert [w["external_number"] for w in found] == ["ЗН-М1"]  # заказ-наряд кузова не виден

    refused = client.post(
        f"{base}/work-order", json={"work_order_id": str(other.id)}, headers=auth_headers
    )
    assert refused.status_code == 422

    done = client.post(
        f"{base}/work-order",
        json={"work_order_id": str(mine.id), "note": "по телефону"},
        headers={**auth_headers, "X-Actor-Name": "%D0%98%D0%B2%D0%B0%D0%BD"},
    )
    assert done.status_code == 200
    assert client.get("/api/v1/bays/issues/summary", headers=auth_headers).json() == {
        "open_count": 0
    }
    [closed] = [i for i in done.json()["issues"] if i["id"] == issue["id"]]
    assert closed["resolved_by"] == "Иван" and "ЗН-М1" in closed["resolution_note"]
    assert "по телефону" in closed["resolution_note"]
    db_session.expire_all()
    [job] = _jobs(db_session, workshop)
    assert job.work_order_id == mine.id


def test_the_last_exit_can_be_cancelled_and_the_car_stays_in_the_bay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-11, Бокс 1: выезд записался, а машина стоит; «Отменить выезд» открывает заезд."""
    _order(db_session, "ЗН-Т1", "Škoda № Т157КУ199 VIN T")
    _event(client, auth_headers, bay_id, "entry_confirmed", "Т157КУ199", moment(10, 0))
    exit_event = _event(client, auth_headers, bay_id, "exit_confirmed", "Т157КУ199", moment(11, 0))
    db_session.expire_all()
    stay = db_session.scalars(select(BayOccupancy)).one()
    assert stay.ended_at is not None
    url = f"/api/v1/bays/stays/{stay.id}/cancel-exit"

    done = client.post(url, headers=auth_headers)
    assert done.status_code == 200
    assert done.json()["ended_at"] is None and done.json()["exit"] is None
    db_session.expire_all()
    assert db_session.get(BayEvent, uuid.UUID(exit_event["id"])) is None
    assert db_session.scalars(select(BayOccupancy)).one().ended_at is None
    assert client.post(url, headers=auth_headers).status_code == 422  # выезда уже нет


def test_an_exit_cannot_be_cancelled_when_someone_entered_after_it(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _event(client, auth_headers, bay_id, "entry_confirmed", "Т157КУ199", moment(10, 0))
    _event(client, auth_headers, bay_id, "exit_confirmed", "Т157КУ199", moment(11, 0))
    _event(client, auth_headers, bay_id, "entry_confirmed", "О777ОО77", moment(12, 0))
    db_session.expire_all()
    first = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).first()
    response = client.post(f"/api/v1/bays/stays/{first.id}/cancel-exit", headers=auth_headers)
    assert response.status_code == 422


def test_a_false_stay_can_be_deleted_with_its_events_and_camera_job(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-21, Бокс: камера приняла человека за машину; админ удаляет заезд."""
    _event(client, auth_headers, bay_id, "entry_confirmed", "Е655ЕЕ65", moment(10, 0))
    _event(client, auth_headers, bay_id, "exit_confirmed", "Е655ЕЕ65", moment(10, 1))
    db_session.expire_all()
    stay = db_session.scalars(select(BayOccupancy)).one()
    url = f"/api/v1/bays/stays/{stay.id}"

    assert client.delete(url, headers=auth_headers).status_code == 204
    db_session.expire_all()
    assert db_session.scalars(select(BayOccupancy)).first() is None
    assert db_session.scalars(select(BayEvent)).first() is None
    assert client.delete(url, headers=auth_headers).status_code == 404


def test_plate_found_by_a_retry_gives_the_plateless_stay_its_plate_and_work_order(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """Машина въехала «без номера», узел повторно прочитал номер: заезд получает номер и ЗН."""
    order = _order(db_session, "ЗН-С812", "Porsche № С812ХР797 VIN P")
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(10, 0))
    found = client.post(
        f"/api/v1/bays/{bay_id}/events",
        json={"event_type": "plate_found", "plate": "С812ХР797", "ocr_confidence": 0.7},
        headers=auth_headers,
    )
    assert found.status_code == 201, found.text
    db_session.expire_all()
    stay = db_session.scalars(select(BayOccupancy)).one()
    assert stay.plate == "С812ХР797"
    assert stay.review_status == "needs_review"  # порог повторной попытки ниже обычного
    entry = db_session.get(BayEvent, stay.entry_event_id)
    assert entry.work_order_id == order.id
    assert "повторным распознаванием" in entry.note
    # Второе чтение того же номера ничего не меняет и не ломает очередь узла.
    again = client.post(
        f"/api/v1/bays/{bay_id}/events",
        json={"event_type": "plate_found", "plate": "С812ХР797", "ocr_confidence": 0.9},
        headers=auth_headers,
    )
    assert again.status_code == 201


def _entry_read(client, headers, bay, plate, at, percent=80, frames=49):
    body = {
        "event_type": "entry_confirmed",
        "plate": plate,
        "ocr_confidence": 0.8,
        "occurred_at": at.isoformat(),
        "note": f"прочитано: {plate} (первые 6 символов: {percent}%, кадров: {frames})",
    }
    response = client.post(f"/api/v1/bays/{bay}/events", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_plate_found_with_a_completely_different_plate_means_another_car_in_the_bay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-14, Бокс 1: Nissan Е774ТО799 уехал, встала BMW; узел принял её за ту же машину, и
    повторное чтение номера подменило номер. Это другая машина: выезд + новый заезд."""
    _entry_read(client, auth_headers, bay_id, "Е774ТО799", moment(10, 27))
    found = client.post(
        f"/api/v1/bays/{bay_id}/events",
        json={
            "event_type": "plate_found",
            "plate": "С363ВВ77",
            "ocr_confidence": 0.61,
            "occurred_at": moment(10, 48).isoformat(),
            "note": "прочитано: С363ВВ77 (первые 6 символов: 61%, кадров: 27)",
        },
        headers=auth_headers,
    )
    assert found.status_code == 201, found.text
    assert found.json()["plate"] == "С363ВВ77"
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert [s.plate for s in stays] == ["Е774ТО799", "С363ВВ77"]
    assert stays[0].ended_at is not None and stays[0].exit_event_id is not None
    assert stays[1].ended_at is None and stays[1].review_status == "needs_review"
    assert stays[0].ended_at <= stays[1].started_at


def _found(client, headers, bay, plate, confidence, at):
    response = client.post(
        f"/api/v1/bays/{bay}/events",
        json={
            "event_type": "plate_found",
            "plate": plate,
            "ocr_confidence": confidence,
            "occurred_at": at.isoformat(),
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_a_sure_plate_after_an_unreliable_read_of_another_plate_is_another_car(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-19, Бокс 2: у Nissan без номера ложное чтение «Р111РЕ11» на 20 %, потом в боксе
    встала Kia с чистым номером: старое чтение слабее 50 %, новое от 80 % и совсем другое."""
    _entry_read(client, auth_headers, bay_id, "Р111РЕ11", moment(11, 47), percent=20, frames=63)
    _found(client, auth_headers, bay_id, "Т436ОН197", 0.95, moment(13, 5))
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert [s.plate for s in stays] == ["Р111РЕ11", "Т436ОН197"]
    assert stays[0].ended_at is not None and stays[1].ended_at is None


def test_a_weaker_found_plate_after_an_unreliable_read_still_only_corrects_the_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _entry_read(client, auth_headers, bay_id, "Р111РЕ11", moment(11, 47), percent=20, frames=63)
    _found(client, auth_headers, bay_id, "Т436ОН197", 0.7, moment(13, 5))
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy)).all()
    assert len(stays) == 1 and stays[0].plate == "Т436ОН197"


def test_after_the_without_plate_button_a_sure_found_plate_is_another_car(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """Оператор нажал «Без номера»: автомат больше не «уточняет» этот заезд, любой другой
    номер - другая машина (слабое чтение даёт новый заезд с пометкой «проверить»)."""
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(11, 47))
    stay = db_session.scalars(select(BayOccupancy)).one()
    assert _patch_plate(client, auth_headers, stay.id, no_plate=True).status_code == 200
    _found(client, auth_headers, bay_id, "Т436ОН197", 0.7, moment(13, 5))
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert [s.plate for s in stays] == [None, "Т436ОН197"]
    assert stays[0].ended_at is not None and stays[1].ended_at is None
    assert stays[1].review_status == "needs_review"


def test_a_plate_typed_by_a_person_is_replaced_only_by_another_sure_different_plate(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(11, 47))
    stay = db_session.scalars(select(BayOccupancy)).one()
    assert _patch_plate(client, auth_headers, stay.id, plate="Е774ТО799").status_code == 200
    _found(client, auth_headers, bay_id, "Е774ТО07", 0.92, moment(13, 5))  # тот же номер, регион
    db_session.expire_all()
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 1
    _found(client, auth_headers, bay_id, "Т436ОН197", 0.92, moment(13, 6))
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert [s.plate for s in stays] == ["Е774ТО799", "Т436ОН197"]


def test_plate_found_with_a_similar_plate_still_just_corrects_the_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _entry_read(client, auth_headers, bay_id, "Е774ТО799", moment(10, 27))
    client.post(
        f"/api/v1/bays/{bay_id}/events",
        json={"event_type": "plate_found", "plate": "Е774ТО07", "ocr_confidence": 0.7},
        headers=auth_headers,
    )
    db_session.expire_all()
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 1  # тот же номер, другой регион


def test_plate_found_does_not_replace_a_stay_whose_plate_was_read_unreliably(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _entry_read(client, auth_headers, bay_id, "Е774ТО799", moment(10, 27), percent=55, frames=9)
    client.post(
        f"/api/v1/bays/{bay_id}/events",
        json={"event_type": "plate_found", "plate": "С363ВВ77", "ocr_confidence": 0.7},
        headers=auth_headers,
    )
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy)).all()
    assert len(stays) == 1 and stays[0].plate == "С363ВВ77"  # прежнее чтение слабое: исправляем


def test_correcting_a_plate_replaces_the_work_order_of_another_car_by_the_new_plates_own(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-14, Бокс 1: у заезда BMW остался заказ-наряд Nissan; исправили номер на верный - а
    заказ-наряд BMW в базе есть и должен привязаться."""
    nissan = _order(db_session, "ПС-NISSAN", "NISSAN X-TRAIL № е774то799 VIN N")
    bmw = _order(db_session, "ПС-BMW", "BMW X1 № С363ОВ777 VIN B")
    entry = _entry_read(client, auth_headers, bay_id, "С363ВВ77", moment(10, 48))
    stay = db_session.scalars(select(BayOccupancy)).one()
    event = db_session.get(BayEvent, stay.entry_event_id)
    event.work_order_id = nissan.id  # попал из соседнего заезда
    job = db_session.get(WorkshopJob, stay.workshop_job_id)
    job.work_order_id = nissan.id
    job.car_description = nissan.vehicle_description
    job.client_name = nissan.customer_name
    db_session.commit()
    response = client.patch(
        f"/api/v1/bays/stays/{stay.id}/plate", json={"plate": "С363ОВ777"}, headers=auth_headers
    )
    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert db_session.get(BayEvent, entry["id"]).work_order_id == bmw.id
    job = db_session.get(WorkshopJob, stay.workshop_job_id)
    assert job.work_order_id == bmw.id and "BMW" in (job.car_description or "")


def test_other_car_button_splits_a_plateless_stay_and_starts_a_new_one_with_the_current_frame(
    client, auth_headers, bay_id, workshop, statuses, db_session, monkeypatch
) -> None:
    """2026-12-14, Бокс 2: за машиной без номера заехала другая без номера, заезд продолжился.
    Оператор жмёт «Это другая машина»: выезд прежней и новый заезд с текущим кадром."""
    from app.services import bay_service

    uploads: dict[str, bytes] = {}
    monkeypatch.setattr(
        bay_service,
        "_upload",
        lambda db, bay, path, data, overwrite: uploads.update({path: data}) or True,
    )
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(11, 49))
    client.post(
        f"/api/v1/bays/{bay_id}/latest-frame",
        json={"snapshot_base64": JPEG},
        headers=auth_headers,
    )
    response = client.post(
        f"/api/v1/bays/{bay_id}/other-car",
        json={"occurred_at": moment(14, 17).isoformat()},
        headers={**auth_headers, "X-Actor-Name": "%D0%98%D0%B2%D0%B0%D0%BD"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["plate"] is None and response.json()["has_snapshot"] is True
    assert list(uploads.values()) == [base64.b64decode(JPEG)]  # кадр - последний кадр бокса
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert len(stays) == 2
    assert stays[0].ended_at is not None and stays[0].exit_event_id is not None
    assert stays[1].ended_at is None and stays[1].plate is None
    assert stays[1].workshop_job_id != stays[0].workshop_job_id  # своя запись плана
    assert "Иван" in db_session.get(BayEvent, stays[1].entry_event_id).note


def test_other_car_button_with_a_plate_and_validation(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _plateless(client, auth_headers, bay_id, "entry_confirmed", moment(11, 0))
    url = f"/api/v1/bays/{bay_id}/other-car"
    early = client.post(url, json={"occurred_at": moment(10, 0).isoformat()}, headers=auth_headers)
    assert early.status_code == 422  # раньше въезда прежней машины
    bad = client.post(url, json={"plate": "АВ1"}, headers=auth_headers)
    assert bad.status_code == 422
    ok = client.post(
        url,
        json={"plate": "С363ОВ777", "occurred_at": moment(12, 0).isoformat()},
        headers=auth_headers,
    )
    assert ok.status_code == 201 and ok.json()["plate"] == "С363ОВ777"
    db_session.expire_all()
    assert [
        s.plate for s in db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at))
    ] == [None, "С363ОВ777"]


def test_other_car_button_in_an_empty_bay_just_opens_a_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    response = client.post(
        f"/api/v1/bays/{bay_id}/other-car",
        json={"occurred_at": moment(9, 0).isoformat()},
        headers=auth_headers,
    )
    assert response.status_code == 201
    db_session.expire_all()
    assert len(db_session.scalars(select(BayOccupancy)).all()) == 1


DARK = [0.0] * 12 + [0.8, 0.15, 0.05]  # тёмная машина
WHITE = [0.0] * 12 + [0.05, 0.1, 0.85]  # белая машина
DARK_LIFTED = [0.0] * 12 + [0.7, 0.2, 0.1]  # та же тёмная, другой ракурс/свет


def _plateless_look(client, headers, bay, kind, at, look):
    body = {
        "event_type": kind,
        "plate": None,
        "ocr_confidence": 0.0,
        "occurred_at": at.isoformat(),
        "appearance": look,
    }
    response = client.post(f"/api/v1/bays/{bay}/events", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_a_plateless_entry_of_a_clearly_different_looking_car_is_a_new_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    """2026-12-14, Бокс 2: за тёмной машиной без номера заехала белая без номера. По внешнему
    виду это другая машина: заезд не продолжается, выезд первой остаётся."""
    _plateless_look(client, auth_headers, bay_id, "entry_confirmed", moment(11, 49), DARK)
    _plateless_look(client, auth_headers, bay_id, "exit_confirmed", moment(14, 10), DARK)
    second = _plateless_look(client, auth_headers, bay_id, "entry_confirmed", moment(14, 12), WHITE)
    assert "другая машина" in second["note"] and "продолжение" not in second["note"]
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert len(stays) == 2
    assert stays[0].ended_at is not None and stays[1].ended_at is None


def test_a_plateless_entry_of_a_similar_looking_car_still_continues_the_stay(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _plateless_look(client, auth_headers, bay_id, "entry_confirmed", moment(11, 49), DARK)
    _plateless_look(client, auth_headers, bay_id, "exit_confirmed", moment(14, 10), DARK)
    again = _plateless_look(
        client, auth_headers, bay_id, "entry_confirmed", moment(14, 12), DARK_LIFTED
    )
    assert "продолжение прежнего заезда" in again["note"] and "сходство" in again["note"]
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy)).all()
    assert len(stays) == 1 and stays[0].ended_at is None


def test_plate_found_without_an_open_stay_is_ignored_not_an_error(
    client, auth_headers, bay_id, workshop, statuses, db_session
) -> None:
    _event(client, auth_headers, bay_id, "entry_confirmed", "Т157КУ199", moment(10, 0))
    _event(client, auth_headers, bay_id, "exit_confirmed", "Т157КУ199", moment(11, 0))
    response = client.post(
        f"/api/v1/bays/{bay_id}/events",
        json={"event_type": "plate_found", "plate": "С812ХР797", "ocr_confidence": 0.9},
        headers=auth_headers,
    )
    assert response.status_code == 201
    db_session.expire_all()
    assert db_session.scalars(select(BayOccupancy)).one().plate == "Т157КУ199"


def test_fixing_a_plate_splits_the_stay_that_was_merged_around_it(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    """2026-12-16, Бокс 5: между двумя заездами А номер другой машины был прочитан неуверенно, и
    возврат А склеился с её первым заездом; когда оператор исправил номер чужой машины, заезд
    разделился обратно: А до, чужая, А после."""
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", 0.95, moment(10)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "А612СМ777", 0.95, moment(10, 40)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "Е777РС77", 0.25, moment(10, 42)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "Е777РС77", 0.25, moment(10, 55)
    )
    _event(client, auth_headers, bay_id, "entry_confirmed", None, moment(11, 5))
    db_session.expire_all()
    first, other, back = db_session.scalars(
        select(BayOccupancy).order_by(BayOccupancy.started_at)
    ).all()
    assert _patch_plate(client, auth_headers, back.id, plate="А612СМ777").status_code == 200
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert [s.plate for s in stays] == ["А612СМ777", "Е777РС77"]  # склеилось, чужая внутри
    assert stays[0].ended_at is None

    response = _patch_plate(client, auth_headers, other.id, plate="В838МВ797")

    assert response.status_code == 200, response.text
    db_session.expire_all()
    stays = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()
    assert [s.plate for s in stays] == ["А612СМ777", "В838МВ797", "А612СМ777"]
    assert stays[0].ended_at == moment(10, 40) and stays[1].ended_at == moment(10, 55)
    assert stays[2].started_at == moment(11, 5) and stays[2].ended_at is None
    events = {e.id: e for e in db_session.scalars(select(BayEvent))}
    assert "заезды объединены" not in (events[stays[0].exit_event_id].note or "")
    assert "не учтён" not in (events[stays[2].entry_event_id].note or "")


def test_an_unsure_return_gets_a_plan_record_deleted_when_the_plate_matches_earlier_stay(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    """2026-12-17, Бокс 1: машина «уехала» и вернулась, номер прочитан на 29%. Запись плана
    создаётся сразу; исправили номер на прежний - заезды склеились, лишняя запись удалена."""
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "У392СЕ43", 0.95, moment(10)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "exit_confirmed", "У922ЕЕ33", 0.33, moment(12, 0)
    )
    _event_with_confidence(
        client, auth_headers, bay_id, "entry_confirmed", "М399ТР99", 0.29, moment(12, 5)
    )
    db_session.expire_all()
    assert len(db_session.scalars(select(WorkshopJob)).all()) == 2
    second = db_session.scalars(select(BayOccupancy).order_by(BayOccupancy.started_at)).all()[-1]
    assert second.workshop_job_id is not None

    response = _patch_plate(client, auth_headers, second.id, plate="У392СЕ43")

    assert response.status_code == 200, response.text
    db_session.expire_all()
    (stay,) = db_session.scalars(select(BayOccupancy)).all()
    (job,) = db_session.scalars(select(WorkshopJob)).all()
    assert stay.ended_at is None and stay.workshop_job_id == job.id


# ---- записи видеоконтроля: удалять и менять пост/время - только по галке роли (2026-12-18) ----


def _actor_headers(auth_headers, db_session, role: str) -> dict[str, str]:
    from urllib.parse import quote

    from app.models.user import User

    user = User(full_name=f"Тест {role}", login=f"u-{role}", password_hash="x", role=role)
    db_session.add(user)
    db_session.commit()
    return {
        **auth_headers,
        "X-Actor-User-Id": str(user.id),
        "X-Actor-Name": quote(user.full_name),
    }


def _camera_job(client, auth_headers, db_session, bay_id, workshop) -> dict:
    _order(db_session)
    _event(client, auth_headers, bay_id, "entry_confirmed", "А612СМ777", moment(10, 12))
    [job] = client.get(
        f"{PLAN_URL}/workshops/{workshop.id}/jobs"
        f"?date_from={moment(10, 12).date()}&date_to={moment(10, 12).date()}",
        headers=auth_headers,
    ).json()
    assert job["auto_created"] is True
    return job


def _put_body(job: dict, **changes) -> dict:
    keys = (
        "work_order_id car_description vin plate client_name phone employee_id work_description "
        "job_date post_number start_time end_time norm_hours status_id"
    ).split()
    return {**{k: job.get(k) for k in keys}, **changes}


def test_a_master_may_edit_a_video_job_but_not_delete_it_or_move_it(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    job = _camera_job(client, auth_headers, db_session, bay_id, workshop)
    master = _actor_headers(auth_headers, db_session, "Мастер приёмщик")
    url = f"{PLAN_URL}/jobs/{job['id']}"

    edited = client.put(url, headers=master, json=_put_body(job, work_description="Замена масла"))
    assert edited.status_code == 200, edited.text
    assert edited.json()["work_description"] == "Замена масла"

    for change in ({"post_number": 3}, {"start_time": "09:00:00"}, {"end_time": "23:00:00"}):
        denied = client.put(url, headers=master, json=_put_body(job, **change))
        assert denied.status_code == 403, change
    assert client.delete(url, headers=master).status_code == 403
    assert client.delete(url, headers=auth_headers).status_code == 403  # без пользователя - тоже


def test_admin_and_manager_manage_video_jobs_and_the_flag_decides(
    client, auth_headers, db_session, workshop, statuses, bay_id
) -> None:
    from app.models.role_tab_visibility import RoleTabVisibility

    job = _camera_job(client, auth_headers, db_session, bay_id, workshop)
    url = f"{PLAN_URL}/jobs/{job['id']}"
    manager = _actor_headers(auth_headers, db_session, "Управляющий")
    moved = client.put(url, headers=manager, json=_put_body(job, post_number=2))
    assert moved.status_code == 200, moved.text  # роль без строки: право у Админа и Управляющего

    db_session.add(
        RoleTabVisibility(role="Мастер приёмщик", visible_tabs=[], video_jobs_manage=True)
    )
    db_session.commit()
    master = _actor_headers(auth_headers, db_session, "Мастер приёмщик")
    assert client.delete(url, headers=master).status_code == 204  # галка включена


def test_a_job_made_by_a_person_is_not_restricted(
    client, auth_headers, db_session, workshop, statuses
) -> None:
    master = _actor_headers(auth_headers, db_session, "Мастер приёмщик")
    body = {
        "job_date": str(moment(10, 12).date()),
        "post_number": 1,
        "start_time": "10:00:00",
        "end_time": "11:00:00",
        "plate": "К555ММ77",
    }
    created = client.post(f"{PLAN_URL}/workshops/{workshop.id}/jobs", headers=master, json=body)
    assert created.status_code == 201, created.text
    url = f"{PLAN_URL}/jobs/{created.json()['id']}"
    moved = client.put(url, headers=master, json={**body, "post_number": 2})
    assert moved.status_code == 200, moved.text
    assert client.delete(url, headers=master).status_code == 204
