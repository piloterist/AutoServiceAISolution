"""Комментарии механика из ESP Mobile: запись с привязкой к ЗН / записи планировщика / заезду."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.bay import BayOccupancy
from app.models.mechanic_comment import MechanicComment
from app.models.user import User
from app.models.work_order import WorkOrder
from app.models.workshop_job import WorkshopJob
from app.services import bay_service
from app.services.bay_service import SHOP_TZ

STAY_LOOKBACK = timedelta(days=2)  # заезд ищем среди недавних: механик пишет, пока машина в цехе


def _find_stay(db: Session, plate: str, now: datetime) -> BayOccupancy | None:
    """Заезд этой машины: открытый (ещё в боксе), иначе самый свежий за последние дни."""
    rows = db.scalars(
        select(BayOccupancy)
        .where(BayOccupancy.plate.is_not(None))
        .where(BayOccupancy.started_at >= now - STAY_LOOKBACK)
        .order_by(BayOccupancy.started_at.desc())
    ).all()
    matches = [row for row in rows if bay_service.plates_compatible(plate, row.plate)]
    if not matches:
        return None
    for row in matches:
        if row.ended_at is None:
            return row
    return matches[0]


def _find_job(
    db: Session, plate: str, work_order_id: uuid.UUID | None, now: datetime
) -> WorkshopJob | None:
    """Запись планировщика на сегодня: по ЗН, иначе по номеру; из нескольких - ближайшая."""
    local = now.astimezone(SHOP_TZ)
    jobs = db.scalars(select(WorkshopJob).where(WorkshopJob.job_date == local.date())).all()
    candidates = [
        job
        for job in jobs
        if (work_order_id is not None and job.work_order_id == work_order_id)
        or bay_service.plates_compatible(plate, job.plate)
    ]
    if not candidates:
        return None
    now_minutes = local.hour * 60 + local.minute

    def distance(job: WorkshopJob) -> int:
        start = job.start_time.hour * 60 + job.start_time.minute
        end = job.end_time.hour * 60 + job.end_time.minute
        if start <= now_minutes <= end:
            return 0
        return min(abs(now_minutes - start), abs(now_minutes - end))

    return min(candidates, key=distance)


@dataclass(frozen=True)
class Links:
    """К чему привязывается запись механика (комментарий, видео) по номеру машины."""

    plate: str
    work_order_id: uuid.UUID | None
    work_order_number: str | None
    workshop_job_id: uuid.UUID | None
    occupancy_id: uuid.UUID | None


def _known_user(db: Session, user_id: uuid.UUID | None) -> uuid.UUID | None:
    """Пользователя уже нет - сохраняем только имя автора."""
    return user_id if user_id is not None and db.get(User, user_id) is not None else None


def resolve_links(db: Session, plate: str) -> Links:
    now = datetime.now(UTC)
    normalized = bay_service.normalize_plate(plate) or plate.strip().upper()
    order = bay_service.open_work_order_for_plate(db, normalized)
    work_order_id = order["work_order_id"] if order else None
    stay = _find_stay(db, normalized, now)
    job_id = stay.workshop_job_id if stay is not None else None
    if job_id is None:
        job = _find_job(db, normalized, work_order_id, now)
        job_id = job.id if job else None
    if work_order_id is None and job_id is not None:
        work_order_id = db.scalar(select(WorkshopJob.work_order_id).where(WorkshopJob.id == job_id))
    number = None
    if work_order_id is not None:
        number = db.scalar(select(WorkOrder.external_number).where(WorkOrder.id == work_order_id))
    return Links(
        plate=normalized,
        work_order_id=work_order_id,
        work_order_number=number,
        workshop_job_id=job_id,
        occupancy_id=stay.id if stay is not None else None,
    )


def add_comment(
    db: Session,
    *,
    plate: str,
    text: str,
    author_id: uuid.UUID | None,
    author_name: str,
) -> tuple[MechanicComment, str | None, bool, bool]:
    """Сохраняет комментарий: (комментарий, номер ЗН, есть запись планировщика, есть заезд)."""
    author_id = _known_user(db, author_id)
    links = resolve_links(db, plate)
    comment = MechanicComment(
        plate=links.plate,
        text=text.strip(),
        work_order_id=links.work_order_id,
        workshop_job_id=links.workshop_job_id,
        occupancy_id=links.occupancy_id,
        author_id=author_id,
        author_name=author_name,
    )
    db.add(comment)
    db.commit()
    db.refresh(comment)
    return (
        comment,
        links.work_order_number,
        links.workshop_job_id is not None,
        (links.occupancy_id is not None),
    )


def list_comments(
    db: Session,
    *,
    work_order_id: uuid.UUID | None = None,
    workshop_job_id: uuid.UUID | None = None,
    occupancy_id: uuid.UUID | None = None,
) -> list[MechanicComment]:
    query = select(MechanicComment).order_by(MechanicComment.created_at.desc())
    if work_order_id is not None:
        query = query.where(MechanicComment.work_order_id == work_order_id)
    elif workshop_job_id is not None:
        query = query.where(MechanicComment.workshop_job_id == workshop_job_id)
    elif occupancy_id is not None:
        query = query.where(MechanicComment.occupancy_id == occupancy_id)
    else:
        return []
    return list(db.scalars(query).all())
