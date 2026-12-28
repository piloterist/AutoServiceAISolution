"""Видеоконтроль боксов <-> планировщик слесарного цеха и лист «Ошибки».

Бокс N цеха - это пост N планировщика (бокс создаётся по числу постов, sort_order = номер).

Въезд (entry_confirmed):
  - ищем запись плана на этот пост на сегодня с этим номером; сверяем только первые 6 символов
    (в плане регион часто не указан). Запись может быть и позже по времени (машина приехала
    раньше), и раньше (опоздала); берём ближайшую к «сейчас». Найденную переводим в «В работе»;
  - нет записи - создаём на 30 минут, дальше `tick` продлевает её, пока машина в боксе;
  - после выезда запись становится «Готова».
Одновременно на посту может быть несколько записей (машину записали, а приехала другая) -
планировщик рисует их рядом.

Каждая машина в боксе должна быть с заказ-нарядом. Нет заказ-наряда ни по номеру, ни в плане -
заводим ошибку (лист «Ошибки»). Она закрывается сама, когда заказ-наряд появился (или его привязали
к записи плана), либо вручную кнопкой «Исправлено».
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

import structlog
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.bay import (
    EVENT_ENTRY_CONFIRMED,
    EVENT_EXIT_CONFIRMED,
    ISSUE_NO_WORK_ORDER,
    ISSUE_RESOLVED_AUTO,
    ISSUE_RESOLVED_MANUAL,
    REVIEW_CONFIRMED,
    REVIEW_NEEDS,
    Bay,
    BayEvent,
    BayIssue,
    BayOccupancy,
    CameraStatus,
)
from app.models.department import Department
from app.models.slesarka_status import SlesarkaStatus
from app.models.work_order import WorkOrder
from app.models.workshop import WORKSHOP_TYPE_MECHANICAL, Workshop
from app.models.workshop_job import WorkshopJob
from app.models.workshop_source_department import WorkshopSourceDepartment
from app.services import audit_log_service, gate_service, planner_service
from app.services.bay_service import (
    _CONSENSUS,
    CANCELLED_EXIT_MARK,
    IGNORED_MARK,
    MANUAL_PLATE_NOTE,
    NO_PLATE_NOTE,
    OFFLINE_NOTE,
    OTHER_CAR_MIN_STAY,
    REENTRY_NOTE,
    SAME_CAR_NOTE,
    SAME_PLATELESS_NOTE,
    SHOP_TZ,
    _confident,
    _decode_image,
    _event_path,
    _is_confident_read,
    _upload,
    clearly_different,
    employee_for_plate,
    known_plates,
    normalize_plate,
    plate_from_description,
    plateless_prior_interval,
    plates_compatible,
    plates_match,
    same_car_interval,
)
from app.services.fivesystems_client import lookup_work_order_by_plate
from app.services.planner_service import _JOB_LOGGED_FIELDS, ENTITY_WORKSHOP_JOB, _jsonable
from app.services.settings_service import get_app_settings

logger = structlog.get_logger(__name__)

ACTOR_NAME = "Видеоконтроль"
STATUS_IN_WORK = "В работе"
STATUS_DONE = "Готова"
STATUS_CANCELLED = "Отмена"
PLATE_PREFIX = 6  # регион в плане часто не указан - сверяем только основную часть номера
SLOT_MINUTES = 30
# Раньше у созданной видеоконтролем записи в «Работах» писали этот текст; теперь запись отмечена
# рамкой на плашке (auto_created), а старые записи с этим текстом на плашке его не показывают.
LEGACY_AUTO_WORK_DESCRIPTION = "Создано автоматически: машина заехала в бокс"
# Запись в плане автоматически не создаётся, если номер распознан с меньшей уверенностью.
MIN_CONFIDENCE_FOR_NEW_JOB = Decimal("0.70")
LOW_CONFIDENCE_NOTE = "номер распознан с уверенностью ниже 70 %: заказ-наряд по нему не ищем"


class IssueNotFound(Exception):
    pass


# ---- мелочи -----------------------------------------------------------------


def plate_prefix(plate: str | None) -> str | None:
    normalized = normalize_plate(plate)
    return normalized[:PLATE_PREFIX] if normalized and len(normalized) >= PLATE_PREFIX else None


def _minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def _at(minutes: int) -> time:
    return time(minutes // 60, minutes % 60)


def _ceil_slot(moment: datetime) -> int:
    """Минуты от полуночи, округлённые вверх до границы получаса (13:00:10 -> 13:30)."""
    total = moment.hour * 60 + moment.minute
    if moment.second or moment.microsecond or total % SLOT_MINUTES:
        total = (total // SLOT_MINUTES + 1) * SLOT_MINUTES
    return total


def _status(db: Session, name: str) -> SlesarkaStatus | None:
    return db.scalars(select(SlesarkaStatus).where(SlesarkaStatus.name == name)).first()


def _snapshot(job: WorkshopJob) -> dict:
    return {field: getattr(job, field) for field in _JOB_LOGGED_FIELDS}


def _log(db: Session, job: WorkshopJob, before: dict | None, actor: str = ACTOR_NAME) -> None:
    """Запись в журнал планировщика: что поменял видеоконтроль (или оператор, actor)."""
    if before is None:
        action = "create"
        changes = {f: {"old": None, "new": _jsonable(getattr(job, f))} for f in _JOB_LOGGED_FIELDS}
    else:
        action = "update"
        changes = {
            f: {"old": _jsonable(before[f]), "new": _jsonable(getattr(job, f))}
            for f in _JOB_LOGGED_FIELDS
            if before[f] != getattr(job, f)
        }
    if not changes:
        return
    audit_log_service.record_change(
        db,
        entity_type=ENTITY_WORKSHOP_JOB,
        entity_id=job.id,
        action=action,
        changes=changes,
        actor_user_id=None,
        actor_name=actor,
        work_order_id=job.work_order_id,
        car_description=job.car_description,
    )


def _job_prefixes(db: Session, job: WorkshopJob) -> set[str]:
    """Номера записи плана: введённый вручную И из привязанного заказ-наряда. В поле номера мастера
    нередко лежит не госномер (номер ЗН «СЦН0003190»): по нему машину не найти, поэтому госномер
    берём и из заказ-наряда (2026-11-24: запись мастера не нашлась, камера завела дубль)."""
    prefixes = {plate_prefix(job.plate)}
    if job.work_order_id is not None:
        work_order = db.get(WorkOrder, job.work_order_id)
        if work_order is not None:
            prefixes.add(plate_prefix(plate_from_description(work_order.vehicle_description)))
    prefixes.discard(None)
    return prefixes


def _fill_from_work_order(db: Session, job: WorkshopJob, work_order_id: uuid.UUID) -> None:
    job.work_order_id = work_order_id
    work_order = db.get(WorkOrder, work_order_id)
    if work_order is None:
        return
    job.car_description = job.car_description or work_order.vehicle_description
    job.client_name = job.client_name or work_order.customer_name
    job.vin = job.vin or work_order.vin


# ---- въезд ------------------------------------------------------------------


def _find_planned_job(
    db: Session,
    workshop: Workshop,
    post: int,
    moment: datetime,
    prefix: str | None,
    *,
    any_post: bool = False,
) -> WorkshopJob | None:
    """Запись плана на этот номер. any_post: искать на всех постах цеха, а не только на `post`;
    при совпадении записи на своём и чужом посту предпочитается своя."""
    if prefix is None:
        return None
    closed = {s.id for s in (_status(db, STATUS_DONE), _status(db, STATUS_CANCELLED)) if s}
    conditions = [
        WorkshopJob.workshop_id == workshop.id,
        WorkshopJob.job_date == moment.date(),
    ]
    if not any_post:
        conditions.append(WorkshopJob.post_number == post)
    jobs = db.scalars(select(WorkshopJob).where(*conditions)).all()
    candidates = [
        job for job in jobs if job.status_id not in closed and prefix in _job_prefixes(db, job)
    ]
    now = _minutes(moment.time())

    def distance(job: WorkshopJob) -> tuple[int, int, int]:
        start, end = _minutes(job.start_time), _minutes(job.end_time)
        other_post = 0 if job.post_number == post else 1
        if start <= now < end:
            return 0, other_post, 0  # идёт сейчас
        if start > now:
            return 1, other_post, start - now  # приехала раньше: ближайшая впереди
        return 2, other_post, now - end  # опоздала: последняя из прошедших

    return min(candidates, key=distance) if candidates else None


def _create_job(
    db: Session,
    workshop: Workshop,
    post: int,
    moment: datetime,
    event: BayEvent,
    *,
    from_day_start: bool = False,
    like: WorkshopJob | None = None,
) -> WorkshopJob | None:
    """like: запись той же машины - клиент, описание и заказ-наряд копируются в новую.
    from_day_start: запись на новый день для машины, что стоит в боксе с прошлых суток, -
    она начинается с начала рабочего дня, а не с момента, когда это заметили."""
    if moment.weekday() not in workshop.working_days or not 1 <= post <= workshop.posts_count:
        return None
    start = _minutes(workshop.start_time)
    if not from_day_start:
        start = max(_minutes(moment.time()), start)
    end = min(start + SLOT_MINUTES, _minutes(workshop.end_time))
    if end <= start:
        return None  # въезд после закрытия цеха: записи не создаём
    status = _status(db, STATUS_IN_WORK)
    job = WorkshopJob(
        workshop_id=workshop.id,
        post_number=post,
        job_date=moment.date(),
        start_time=_at(start),
        end_time=_at(end),
        plate=event.plate,
        status_id=status.id if status else None,
    )
    if like is not None:
        for field in (
            "work_order_id", "car_description", "vin", "client_name", "work_description",
            "phone", "employee_id", "norm_hours",
        ):  # fmt: skip
            setattr(job, field, getattr(like, field))
    if event.work_order_id:
        _fill_from_work_order(db, job, event.work_order_id)
    db.add(job)
    db.flush()
    _log(db, job, None)
    return job


def _job_used_by_another_stay(db: Session, job: WorkshopJob, interval: BayOccupancy) -> bool:
    """Запись плана уже привязана к другому заезду: в другом боксе, либо в этом же боксе, но между
    заездами стояла другая машина."""
    for other in db.scalars(
        select(BayOccupancy).where(
            BayOccupancy.workshop_job_id == job.id, BayOccupancy.id != interval.id
        )
    ):
        if other.bay_id != interval.bay_id:
            return True
        between = db.scalars(
            select(BayOccupancy).where(
                BayOccupancy.bay_id == interval.bay_id,
                BayOccupancy.id.not_in([other.id, interval.id]),
                BayOccupancy.started_at > other.started_at,
                BayOccupancy.started_at < interval.started_at,
            )
        ).all()
        if any(i.plate and not plates_match(i.plate, interval.plate) for i in between):
            return True
    return False


def _actual_start(db: Session, job: WorkshopJob, arrived: datetime) -> tuple[time, time] | None:
    """Запись начинается с фактического заезда (с минуты заезда, как и записи, что создаются при
    заезде), и когда машина приехала раньше плана, и когда позже. Не раньше начала рабочего дня
    (ручная правка записи вне часов цеха не принимается). Наложение на соседние записи
    допустимо: доска ставит пересекающиеся записи рядом. Если машина приехала после планового
    конца, запись получает слот в 30 минут от заезда (дальше её продлевает tick, пока машина
    стоит). Возвращает (начало, конец); None - сдвигать нечего."""
    if job.job_date != arrived.date():
        return None
    start = _minutes(arrived.time())
    workshop = db.get(Workshop, job.workshop_id)
    day_end = 24 * 60
    if workshop is not None:
        start = max(start, _minutes(workshop.start_time))
        day_end = _minutes(workshop.end_time)
    if start == _minutes(job.start_time) or start >= day_end:
        return None
    end = _minutes(job.end_time)
    if end <= start:
        end = min(start + SLOT_MINUTES, day_end)
    return _at(start), _at(end)


def _post_to_move_to(db: Session, workshop: Workshop, bay: Bay) -> int | None:
    """Видеоконтроль включён (галка «Контролировать посты»): найденная запись переносится на пост
    камеры. Выключен - запись остаётся на своём посту, и None."""
    if not get_app_settings(db).control_posts_enabled:
        return None
    return bay.sort_order if 1 <= bay.sort_order <= workshop.posts_count else None


def _start_job(
    db: Session,
    job: WorkshopJob,
    event: BayEvent,
    actor: str = ACTOR_NAME,
    *,
    move_to_post: int | None = None,
) -> None:
    before = _snapshot(job)
    status = _status(db, STATUS_IN_WORK)
    if status:
        job.status_id = status.id
    if move_to_post is not None and job.post_number != move_to_post:
        job.post_number = move_to_post  # машина у камеры этого поста - запись переезжает
    # Начало записи - фактический заезд (2026-11-20: заезд в 09:48, запись с 10:00; Audi ждали в
    # 10:30, приехала в 10:35).
    actual = _actual_start(db, job, event.occurred_at.astimezone(SHOP_TZ))
    if actual is not None:
        job.start_time, job.end_time = actual
    job.plate = job.plate or event.plate
    if event.work_order_id and job.work_order_id is None:
        _fill_from_work_order(db, job, event.work_order_id)
    _log(db, job, before, actor)


def _snap_plate_to_order(
    db: Session, entry: BayEvent, order_plate: str | None, order_number: str | None
) -> str | None:
    """Заказ-наряд найден по номеру, который камера прочитала не полностью («О130ОН97» вместо
    «О130ОН977»): номер заезда, его события и запись плана заменяются номером из заказ-наряда.
    Возвращает новый номер или None, если номера не расходятся или это явно другая машина."""
    new_plate = normalize_plate(order_plate)
    if (
        not new_plate
        or not entry.plate
        or new_plate == entry.plate
        or not 8 <= len(new_plate) <= 9
        or not plates_compatible(entry.plate, new_plate)
    ):
        return None
    mark = f"номер уточнён по заказ-наряду {order_number}: камера прочитала {entry.plate}"
    entry.note = f"{entry.note}; {mark}" if entry.note else mark
    entry.plate = new_plate
    interval = db.scalars(
        select(BayOccupancy).where(BayOccupancy.entry_event_id == entry.id)
    ).first()
    if interval is not None:
        interval.plate = new_plate
        exit_event = db.get(BayEvent, interval.exit_event_id) if interval.exit_event_id else None
        if exit_event is not None:
            exit_event.plate = new_plate
    return new_plate


def _live_lookup_into(
    db: Session, entry: BayEvent, job: WorkshopJob | None, actor: str = ACTOR_NAME
) -> bool:
    """Заказ-наряд по номеру заезда ищется в 5Systems - то же, что кнопка «Получить ЗН» в записи
    планировщика. Нашли: заказ-наряд привязывается к въезду и к записи плана (car/VIN/клиент/
    телефон). Выключено в настройках, не найден или сервис не ответил - False, ничего не ломаем."""
    if entry.work_order_id is not None or not entry.plate:
        return False
    if NO_PLATE_NOTE in (entry.note or "") or LOW_CONFIDENCE_NOTE in (entry.note or ""):
        return False
    if not get_settings().enable_fivesystems_lookup:
        return False
    if not get_app_settings(db).fivesystems_api_enabled:
        return False
    try:
        result = lookup_work_order_by_plate(entry.plate)
        if result is None:
            return False
        work_order, _ = planner_service.get_or_create_stub_work_order(db, result)
    except Exception as exc:  # noqa: BLE001 - чужой сервис не должен ломать видеоконтроль
        logger.warning("bay_live_lookup_failed", plate=entry.plate, error=str(exc))
        return False
    entry.work_order_id = work_order.id
    old_plate = entry.plate
    snapped = _snap_plate_to_order(db, entry, result.plate, result.external_number)
    if job is not None:
        before = _snapshot(job)
        if snapped and (job.plate is None or plate_prefix(job.plate) == plate_prefix(old_plate)):
            job.plate = snapped
        if job.work_order_id is None:
            _fill_from_work_order(db, job, work_order.id)
        job.phone = job.phone or result.phone
        _log(db, job, before, actor)
    return True


def fetch_missing_work_order(db: Session, entry_event_id: uuid.UUID) -> None:
    """Фоновый поиск заказ-наряда после въезда (чтобы не задерживать узел камеры): ищем в 5Systems,
    привязываем и закрываем ошибку «нет заказ-наряда»."""
    entry = db.get(BayEvent, entry_event_id)
    if entry is None or entry.work_order_id is not None:
        return
    interval = db.scalars(
        select(BayOccupancy).where(BayOccupancy.entry_event_id == entry.id)
    ).first()
    if interval is None:
        return
    job = db.get(WorkshopJob, interval.workshop_job_id) if interval.workshop_job_id else None
    if job is not None and job.work_order_id is not None:
        return  # заказ-наряд уже привязан в плане
    if not _live_lookup_into(db, entry, job):
        return
    for issue in db.scalars(
        select(BayIssue).where(
            BayIssue.occupancy_id == interval.id,
            BayIssue.resolved_at.is_(None),
            BayIssue.kind == ISSUE_NO_WORK_ORDER,
        )
    ):
        issue.resolved_at = datetime.now(UTC)
        issue.resolution = ISSUE_RESOLVED_AUTO
        issue.resolved_by = ACTOR_NAME
        issue.resolution_note = "Заказ-наряд найден в 5Systems"
    db.commit()


def _open_issue(db: Session, bay: Bay, event: BayEvent, interval: BayOccupancy) -> None:
    exists = db.scalars(
        select(BayIssue).where(BayIssue.occupancy_id == interval.id, BayIssue.resolved_at.is_(None))
    ).first()
    if exists:
        return
    if event.plate and employee_for_plate(db, event.plate) is not None:
        return  # машина сотрудника: отсутствие заказ-наряда не ошибка
    if NO_PLATE_NOTE in (event.note or ""):  # оператор отметил: машина без номера
        who = "Машина без номера"
        message = f"{who} стоит в боксе «{bay.name}»: привяжите заказ-наряд в записи планировщика."
    else:
        who = f"Машина {event.plate}" if event.plate else "Машина (номер не распознан)"
        message = f"{who} стоит в боксе «{bay.name}», а заказ-наряда по её номеру нет."
    db.add(
        BayIssue(
            bay_id=bay.id,
            occupancy_id=interval.id,
            entry_event_id=event.id,
            kind=ISSUE_NO_WORK_ORDER,
            plate=event.plate,
            message=message,
            occurred_at=event.occurred_at,
        )
    )
    logger.warning("bay_issue_no_work_order", bay=bay.name, plate=event.plate)


def on_entry(db: Session, event: BayEvent) -> None:
    """Вызывается после записи подтверждённого въезда (заказ-наряд по номеру уже определён)."""
    interval = db.scalars(
        select(BayOccupancy).where(BayOccupancy.entry_event_id == event.id)
    ).first()
    bay = db.get(Bay, event.bay_id)
    if interval is None:
        # Въезд не создал заезда. Если он - возвращение машины, «уехавшей» раньше времени
        # (REENTRY_NOTE), отменяем тот выезд: бокс снова занят прежней машиной.
        if event.note and (
            REENTRY_NOTE in event.note
            or SAME_CAR_NOTE in event.note
            or SAME_PLATELESS_NOTE in event.note
        ):
            _cancel_false_exit(db, event)
        return
    if bay is None:
        return
    workshop = db.get(Workshop, bay.workshop_id)
    if workshop is not None and workshop.workshop_type == WORKSHOP_TYPE_MECHANICAL:
        moment = event.occurred_at.astimezone(SHOP_TZ)
        # Запись ищется на любом посту цеха. Галка «Контролировать посты» выключена - она
        # начинается там, где создана; включена - переезжает на пост камеры.
        job = _find_planned_job(
            db, workshop, bay.sort_order, moment, plate_prefix(event.plate), any_post=True
        )
        if job is not None and _job_used_by_another_stay(db, job, interval):
            # Запись уже ведёт другой заезд этой машины (другой бокс или между ними стояла чужая
            # машина): у этого заезда своя запись (2026-12-12, Tiguan: Бокс 1 - Бокс 5 - Бокс 1).
            job = _create_job(db, workshop, bay.sort_order, moment, event, like=job)
        elif job is not None:
            _start_job(db, job, event, move_to_post=_post_to_move_to(db, workshop, bay))
        else:
            if (
                event.plate
                and event.ocr_confidence is not None
                and event.ocr_confidence < MIN_CONFIDENCE_FOR_NEW_JOB
            ):
                # Номер, скорее всего, прочитан неверно, но машина в боксе настоящая: запись плана
                # создаётся всегда (2026-12-17, Бокс 1: номер на 29%, записи не было). Если номер
                # поправят и он окажется номером прежнего заезда, заезды склеятся, а лишняя
                # запись удалится. Пометка нужна, чтобы не искать заказ-наряд по мусорному номеру.
                event.note = (
                    f"{event.note}; {LOW_CONFIDENCE_NOTE}" if event.note else LOW_CONFIDENCE_NOTE
                )
            job = _create_job(db, workshop, bay.sort_order, moment, event)
        if job is not None:
            interval.workshop_job_id = job.id
            if event.work_order_id is None:
                event.work_order_id = job.work_order_id  # заказ-наряд мог быть уже в плане
    if event.work_order_id is None:
        _open_issue(db, bay, event, interval)
    db.commit()


def _cancel_false_exit(db: Session, event: BayEvent) -> None:
    """Выезд, после которого машина тут же «заехала» обратно, был ложным (номер закрыли люди и
    т. п.): интервал занятости открывается снова, запись плана возвращается в «В работе»."""
    note = event.note or ""
    if SAME_CAR_NOTE in note:
        interval = same_car_interval(db, event)
    elif SAME_PLATELESS_NOTE in note:
        interval = plateless_prior_interval(db, event)
    else:
        interval = None
    if interval is not None:
        exit_event = db.get(BayEvent, interval.exit_event_id) if interval.exit_event_id else None
    else:
        exit_event = db.scalars(
            select(BayEvent)
            .where(
                BayEvent.bay_id == event.bay_id,
                BayEvent.event_type == EVENT_EXIT_CONFIRMED,
                BayEvent.occurred_at <= event.occurred_at,
            )
            .order_by(BayEvent.occurred_at.desc())
            .limit(1)
        ).first()
        if exit_event is None:
            return
        interval = db.scalars(
            select(BayOccupancy).where(BayOccupancy.exit_event_id == exit_event.id)
        ).first()
    if interval is None or exit_event is None:
        return
    interval.ended_at = None
    interval.exit_event_id = None
    after_offline = OFFLINE_NOTE in (exit_event.note or "")
    note = f"{CANCELLED_EXIT_MARK}: " + (
        "узел снова на связи, машина на месте" if after_offline else "машина вернулась в кадр"
    )
    exit_event.note = f"{exit_event.note}; {note}" if exit_event.note else note
    today = event.occurred_at.astimezone(SHOP_TZ).date()
    if interval.workshop_job_id is not None:
        job = db.get(WorkshopJob, interval.workshop_job_id)
        in_work = _status(db, STATUS_IN_WORK)
        # Запись прошлых суток остаётся закрытой: запись на сегодня создаст _roll_over_open_jobs.
        if (
            job is not None
            and in_work is not None
            and job.job_date >= today
            and job.status_id != in_work.id
        ):
            before = _snapshot(job)
            job.status_id = in_work.id
            _log(db, job, before)
    db.commit()


# ---- выезд ------------------------------------------------------------------


def _finish_job(db: Session, job: WorkshopJob, left_at: datetime) -> None:
    """Запись плана заканчивается, когда машина уехала: «Готова», конец - минута выезда."""
    done = _status(db, STATUS_DONE)
    if done is None or job.status_id == done.id:
        return
    before = _snapshot(job)
    job.status_id = done.id
    # Запись заканчивается, когда машина уехала (с точностью до минуты, как и начало при
    # раннем заезде), а не в запланированное время: иначе на доске блок тянется дальше выезда
    # (2026-11-20: выезд в 10:33, запись до 12:30). Короткий заезд (лампочку заменить) - тоже
    # запись, но не короче минуты. Старые значения остаются в журнале планировщика.
    left_at = left_at.astimezone(SHOP_TZ)
    if job.job_date == left_at.date():
        new_end = max(_minutes(left_at.time()), _minutes(job.start_time) + 1)
        if new_end < _minutes(job.end_time):
            job.end_time = _at(new_end)
    _log(db, job, before)


def on_exit(db: Session, event: BayEvent) -> None:
    interval = db.scalars(
        select(BayOccupancy).where(BayOccupancy.exit_event_id == event.id)
    ).first()
    if interval is None or interval.workshop_job_id is None:
        return
    job = db.get(WorkshopJob, interval.workshop_job_id)
    if job is not None:
        _finish_job(db, job, event.occurred_at)
    db.commit()


def close_plateless_stay(db: Session, bay_id: uuid.UUID, moment: datetime) -> bool:
    """В боксе открыт заезд машины БЕЗ номера (узел её не видит и выезда не пришлёт), а пришёл
    уверенный въезд другой машины: старая очевидно уехала. Закрываем её заезд временем нового
    въезда, запись плана - «Готова». Заезды с номером не трогаем: там выезд присылает узел, а
    второй въезд при открытом заезде - повод для проверки (bay_service._open_interval)."""
    interval = db.scalars(
        select(BayOccupancy)
        .where(BayOccupancy.bay_id == bay_id, BayOccupancy.ended_at.is_(None))
        .order_by(BayOccupancy.started_at.desc())
        .limit(1)
    ).first()
    if interval is None or interval.plate is not None:
        return False
    interval.ended_at = max(moment, interval.started_at)
    job = db.get(WorkshopJob, interval.workshop_job_id) if interval.workshop_job_id else None
    if job is not None:
        _finish_job(db, job, interval.ended_at)
    logger.info("bay_plateless_stay_closed_by_new_entry", bay_id=str(bay_id))
    db.commit()
    return True


# ---- периодическая работа (раз в минуту) -------------------------------------


def _extend_open_jobs(db: Session, now: datetime) -> int:
    local = now.astimezone(SHOP_TZ)
    extended = 0
    rows = db.execute(
        select(BayOccupancy, WorkshopJob)
        .join(WorkshopJob, WorkshopJob.id == BayOccupancy.workshop_job_id)
        .where(BayOccupancy.ended_at.is_(None), WorkshopJob.job_date == local.date())
    ).all()
    for _, job in rows:
        if _minutes(local.time()) < _minutes(job.end_time):
            continue
        workshop = db.get(Workshop, job.workshop_id)
        new_end = _ceil_slot(local)
        if workshop is not None:
            new_end = min(new_end, _minutes(workshop.end_time))
        if new_end > _minutes(job.end_time):
            before = _snapshot(job)
            job.end_time = _at(new_end)
            _log(db, job, before)
            extended += 1
    return extended


def _roll_over_open_jobs(db: Session, now: datetime) -> int:
    """Машина стоит в боксе дольше суток: на каждый новый рабочий день записи плана своя, с начала
    рабочего дня (вчерашняя закрывается «Готова»). Запись на сегодня берётся из плана мастера,
    если он её уже завёл, иначе создаётся."""
    local = now.astimezone(SHOP_TZ)
    rows = db.execute(
        select(BayOccupancy, WorkshopJob, Bay)
        .join(WorkshopJob, WorkshopJob.id == BayOccupancy.workshop_job_id)
        .join(Bay, Bay.id == BayOccupancy.bay_id)
        .where(BayOccupancy.ended_at.is_(None), WorkshopJob.job_date < local.date())
    ).all()
    done = _status(db, STATUS_DONE)
    cancelled = _status(db, STATUS_CANCELLED)
    rolled = 0
    for interval, old_job, bay in rows:
        workshop = db.get(Workshop, bay.workshop_id)
        if (
            workshop is None
            or workshop.workshop_type != WORKSHOP_TYPE_MECHANICAL
            or local.weekday() not in workshop.working_days
            or not workshop.start_time <= local.time() < workshop.end_time
        ):
            continue
        entry = db.get(BayEvent, interval.entry_event_id)
        if entry is None:
            continue
        job = _find_planned_job(
            db, workshop, bay.sort_order, local, plate_prefix(interval.plate), any_post=True
        )
        if job is not None:
            _start_job(db, job, entry, move_to_post=_post_to_move_to(db, workshop, bay))
            if job.job_date == local.date() and job.start_time > local.time():
                # Машина стоит с вечера, а мастер записал её на более позднее время (2026-12-11:
                # запись на 12:00, выезд в 10:31 - вышло «12:00-12:01»): запись начинается с
                # начала рабочего дня, машина уже в боксе.
                before = _snapshot(job)
                job.start_time = workshop.start_time
                if job.end_time <= job.start_time:
                    job.end_time = _at(_minutes(job.start_time) + SLOT_MINUTES)
                _log(db, job, before)
        else:
            job = _create_job(db, workshop, bay.sort_order, local, entry, from_day_start=True)
        if job is None:
            continue
        if old_job.status_id not in {s.id for s in (done, cancelled) if s} and done is not None:
            before = _snapshot(old_job)
            old_job.status_id = done.id
            _log(db, old_job, before)
        interval.workshop_job_id = job.id
        db.flush()
        rolled += 1
    return rolled


def _resolve_found_work_orders(db: Session) -> int:
    issues = db.scalars(
        select(BayIssue).where(BayIssue.resolved_at.is_(None), BayIssue.kind == ISSUE_NO_WORK_ORDER)
    ).all()
    if not issues:
        return 0
    known = {k["plate"]: k["work_order_id"] for k in known_plates(db)}
    resolved = 0
    for issue in issues:
        interval = db.get(BayOccupancy, issue.occupancy_id) if issue.occupancy_id else None
        job = (
            db.get(WorkshopJob, interval.workshop_job_id)
            if interval is not None and interval.workshop_job_id
            else None
        )
        work_order_id = known.get(issue.plate) or (job.work_order_id if job else None)
        if work_order_id is None:
            continue
        event = db.get(BayEvent, issue.entry_event_id) if issue.entry_event_id else None
        if event is not None:
            event.work_order_id = work_order_id
        if job is not None and job.work_order_id is None:
            before = _snapshot(job)
            _fill_from_work_order(db, job, work_order_id)
            _log(db, job, before)
        issue.resolved_at = datetime.now(UTC)
        issue.resolution = ISSUE_RESOLVED_AUTO
        issue.resolved_by = ACTOR_NAME
        issue.resolution_note = "Заказ-наряд появился"
        resolved += 1
    return resolved


# Если узел камеры не выходил на связь дольше этого срока, открытый заезд закрывается сам: пока
# узел выключен (ночью, сломался), он ничего не видит, а при запуске узел принимает «бокс занят»
# за правду и не замечает, что машина уехала или стоит уже другая. После закрытия узел стартует
# с «бокс свободен» и сам увидит то, что стоит в боксе.
NODE_OFFLINE_CLOSE = timedelta(hours=3)


def _close_orphaned(db: Session, now: datetime) -> int:
    rows = db.execute(
        select(BayOccupancy, Bay)
        .join(Bay, Bay.id == BayOccupancy.bay_id)
        .where(BayOccupancy.ended_at.is_(None), Bay.camera_code.is_not(None))
    ).all()
    closed = 0
    for interval, bay in rows:
        status = db.get(CameraStatus, bay.camera_code)
        if status is None or now - status.seen_at < NODE_OFFLINE_CLOSE:
            continue
        entry = db.get(BayEvent, interval.entry_event_id)
        if entry is not None and entry.source == "manual":
            continue  # заезд, введённый оператором руками, узел не касается
        ended = max(status.seen_at, interval.started_at)
        exit_event = BayEvent(
            bay_id=bay.id,
            event_type=EVENT_EXIT_CONFIRMED,
            occurred_at=ended,
            plate=interval.plate,
            review_status=REVIEW_NEEDS,
            source="auto",
            note=OFFLINE_NOTE,
        )
        db.add(exit_event)
        db.flush()
        interval.ended_at = ended
        interval.exit_event_id = exit_event.id
        db.flush()
        on_exit(db, exit_event)  # запись плана - «Готова»
        closed += 1
    return closed


# ---- исправление номера заезда (оператор) ----------------------------------------


class StayNotFound(Exception):
    pass


class InvalidPlate(Exception):
    pass


def _wo_plate_prefix(db: Session, work_order_id: uuid.UUID | None) -> str | None:
    work_order = db.get(WorkOrder, work_order_id) if work_order_id else None
    if work_order is None:
        return None
    return plate_prefix(plate_from_description(work_order.vehicle_description))


def _drop_false_order(db: Session, job: WorkshopJob, work_order_id: uuid.UUID) -> None:
    """Отвязать заказ-наряд, найденный по ложному номеру, и то, что из него подтянулось."""
    work_order = db.get(WorkOrder, work_order_id)
    job.work_order_id = None
    if work_order is None:
        return
    if job.car_description == work_order.vehicle_description:
        job.car_description = None
    if job.client_name == work_order.customer_name:
        job.client_name = None
    if job.vin == work_order.vin:
        job.vin = None


def correct_plate(
    db: Session,
    occupancy_id: uuid.UUID,
    *,
    plate: str | None,
    no_plate: bool,
    who: str,
    automatic: bool = False,
) -> tuple[BayOccupancy, Bay]:
    """Оператор исправил номер заезда или отметил «машина без номера».

    Камера иногда читает номер там, где его нет (перекупщики гоняют машины без номеров), или
    ошибается в знаках. Исправляем заезд, его события и запись планировщика; заказ-наряд, что
    прицепился по ложному номеру, отвязываем (привязанный руками, с другим номером, не трогаем),
    по новому номеру ищем заново. У машины без номера заказ-наряд привязывается в записи плана -
    если записи нет (номер был прочитан неуверенно), создаём её.
    """
    interval = db.get(BayOccupancy, occupancy_id)
    if interval is None:
        raise StayNotFound(str(occupancy_id))
    bay = db.get(Bay, interval.bay_id)
    entry = db.get(BayEvent, interval.entry_event_id)
    if bay is None or entry is None:
        raise StayNotFound(str(occupancy_id))
    new_plate = None if no_plate else normalize_plate(plate)
    if not no_plate and (new_plate is None or not 6 <= len(new_plate) <= 9):
        raise InvalidPlate("Введите номер (6-9 знаков) или отметьте «Без номера»")
    exit_event = db.get(BayEvent, interval.exit_event_id) if interval.exit_event_id else None
    old_plate = interval.plate
    old_prefix = plate_prefix(old_plate)
    read = f"камера прочитала: {old_plate}" if old_plate else "камера номер не прочитала"
    if no_plate:
        mark = NO_PLATE_NOTE
    elif automatic:
        mark = f"номер найден повторным распознаванием: {new_plate}"
    else:
        mark = f"{MANUAL_PLATE_NOTE} ({who}) на {new_plate}"
    entry.note = f"{entry.note}; {mark}; {read}" if entry.note else f"{mark}; {read}"

    # Заказ-наряд, найденный по ложному номеру, больше не верен.
    old_wo_id = entry.work_order_id
    if old_wo_id and old_prefix and _wo_plate_prefix(db, old_wo_id) == old_prefix:
        entry.work_order_id = None
    interval.plate = new_plate
    for event in (entry, exit_event):
        if event is not None:
            event.plate = new_plate
            event.review_status = REVIEW_CONFIRMED
    interval.review_status = REVIEW_CONFIRMED

    job = db.get(WorkshopJob, interval.workshop_job_id) if interval.workshop_job_id else None
    workshop = db.get(Workshop, bay.workshop_id)
    mechanical = workshop is not None and workshop.workshop_type == WORKSHOP_TYPE_MECHANICAL
    new_prefix = plate_prefix(new_plate)

    # Запись мастера на исправленный номер (машину ждали, а камера прочитала не то): заезд
    # переезжает на неё, а запись, которую завела камера, отменяется. Только по номеру: записи
    # без номера (машина без номера) ни с чем не сопоставляются.
    if new_prefix and mechanical and (job is None or plate_prefix(job.plate) != new_prefix):
        planned = _find_planned_job(
            db,
            workshop,
            bay.sort_order,
            entry.occurred_at.astimezone(SHOP_TZ),
            new_prefix,
            any_post=True,
        )
        if planned is not None and (job is None or planned.id != job.id):
            if job is not None:
                before = _snapshot(job)
                if old_wo_id and job.work_order_id == old_wo_id and entry.work_order_id is None:
                    _drop_false_order(db, job, old_wo_id)
                made_by_camera = (
                    planner_service.audit_creator_name(db, ENTITY_WORKSHOP_JOB, job.id)
                    == ACTOR_NAME
                )
                cancelled = _status(db, STATUS_CANCELLED)
                if made_by_camera and cancelled is not None:
                    job.status_id = cancelled.id
                _log(db, job, before, actor=who)
            _start_job(
                db, planned, entry, actor=who, move_to_post=_post_to_move_to(db, workshop, bay)
            )
            interval.workshop_job_id = planned.id
            db.flush()
            if exit_event is not None:
                on_exit(db, exit_event)  # запись «Готова» с минутой выезда
            job = planned
            if entry.work_order_id is None and planned.work_order_id is not None:
                entry.work_order_id = planned.work_order_id

    if job is not None:
        before = _snapshot(job)
        if job.plate is None or plate_prefix(job.plate) == old_prefix:
            job.plate = new_plate
        if old_wo_id and job.work_order_id == old_wo_id and entry.work_order_id is None:
            _drop_false_order(db, job, old_wo_id)  # подтянулось из чужого заказ-наряда
        _log(db, job, before, actor=who)

    # К заезду привязан заказ-наряд ДРУГОЙ машины (не по прежнему номеру, а, например, перенесён из
    # соседнего заезда), а по исправленному номеру заказ-наряд в базе есть - берём его
    # (2026-12-14, Бокс 1: заезд BMW остался на заказ-наряде Nissan).
    if new_prefix and entry.work_order_id is not None:
        linked_prefix = _wo_plate_prefix(db, entry.work_order_id)
        if linked_prefix is not None and linked_prefix != new_prefix:
            for known in known_plates(db):
                if plate_prefix(known["plate"]) == new_prefix:
                    wrong_id = entry.work_order_id
                    entry.work_order_id = known["work_order_id"]
                    if job is not None and job.work_order_id == wrong_id:
                        before = _snapshot(job)
                        _drop_false_order(db, job, wrong_id)
                        # описание машины и клиент в записи тоже чужие: заполнятся из нового ЗН
                        job.car_description = job.vin = job.client_name = None
                        _log(db, job, before, actor=who)
                    break

    # По новому номеру - заказ-наряд заново.
    if new_prefix and entry.work_order_id is None:
        for known in known_plates(db):
            if plate_prefix(known["plate"]) == new_prefix:
                entry.work_order_id = known["work_order_id"]
                break
    if entry.work_order_id is not None and job is not None and job.work_order_id is None:
        before = _snapshot(job)
        _fill_from_work_order(db, job, entry.work_order_id)
        _log(db, job, before, actor=who)
    if entry.work_order_id is None and job is not None and job.work_order_id is not None:
        entry.work_order_id = job.work_order_id  # привязан в плане руками
    # В нашей базе по новому номеру нет - то же, что «Получить ЗН» в записи плана (5Systems).
    if entry.work_order_id is None and new_plate:
        _live_lookup_into(db, entry, job, who)

    # Нет записи плана (номер читался неуверенно): заводим, чтобы было куда привязать заказ-наряд.
    if job is None and mechanical:
        moment = interval.started_at.astimezone(SHOP_TZ)
        job = _create_job(db, workshop, bay.sort_order, moment, entry)
        if job is not None:
            interval.workshop_job_id = job.id
            db.flush()
            if exit_event is not None:
                on_exit(db, exit_event)  # запись «Готова» с минутой выезда

    # Ошибка «нет заказ-наряда» этого заезда: актуализируем или закрываем, или заводим.
    who_text = f"Машина {new_plate}" if new_plate else "Машина без номера"
    for issue in db.scalars(
        select(BayIssue).where(
            BayIssue.occupancy_id == interval.id,
            BayIssue.resolved_at.is_(None),
            BayIssue.kind == ISSUE_NO_WORK_ORDER,
        )
    ):
        issue.plate = new_plate
        issue.message = (
            f"{who_text} стоит в боксе «{bay.name}», а заказ-наряда по её номеру нет."
            if new_plate
            else f"{who_text} стоит в боксе «{bay.name}»: привяжите заказ-наряд в записи плана."
        )
        if entry.work_order_id is not None:
            issue.resolved_at = datetime.now(UTC)
            issue.resolution = ISSUE_RESOLVED_AUTO
            issue.resolved_by = who
            issue.resolution_note = "Номер исправлен, заказ-наряд найден"
    if entry.work_order_id is None:  # и у уехавшей машины: работа без заказ-наряда остаётся ошибкой
        _open_issue(db, bay, entry, interval)
    merged = merge_same_plate_stay(db, interval, who=who)
    if merged is None:
        split_swallowed_stay(db, interval, who=who)
    interval = merged or interval
    db.commit()
    db.refresh(interval)
    return interval, bay


# ---- объединение заездов одной машины (после исправления номера) -----------------


def _is_real_stay(db: Session, stay: BayOccupancy) -> bool:
    """Настоящая машина, а не ложное срабатывание: простояла не меньше OTHER_CAR_MIN_STAY (или ещё
    стоит), номер прочитан уверенно при въезде и выезде либо заезд подтвердил оператор. Заезд с
    номером, исправленным вручную, - настоящий всегда, каким бы коротким он ни был."""
    entry = db.get(BayEvent, stay.entry_event_id)
    if entry is not None and MANUAL_PLATE_NOTE in (entry.note or ""):
        return True
    if stay.ended_at is not None and stay.ended_at - stay.started_at < OTHER_CAR_MIN_STAY:
        return False
    if stay.review_status == REVIEW_CONFIRMED:
        return True
    exit_event = db.get(BayEvent, stay.exit_event_id) if stay.exit_event_id else None
    return _confident(entry) and (stay.ended_at is None or _confident(exit_event))


def _find_same_plate_stay(db: Session, interval: BayOccupancy) -> BayOccupancy | None:
    """ПРЕДЫДУЩИЙ по времени заезд этого бокса, если у него тот же номер (первые 6 знаков), - с
    ним надо объединить `interval`. Сутки не важны: машина могла остаться на ночь, узел
    оборвался, а утром она та же. Ложные срабатывания между ними (короткие или неуверенные
    заезды) пропускаются; если предыдущая настоящая машина другая - None: это разные заезды."""
    if not interval.plate:
        return None
    previous = db.scalars(
        select(BayOccupancy)
        .where(
            BayOccupancy.bay_id == interval.bay_id,
            BayOccupancy.id != interval.id,
            BayOccupancy.started_at <= interval.started_at,
        )
        .order_by(BayOccupancy.started_at.desc())
        .limit(30)
    )
    for stay in previous:
        if stay.plate and stay.plate[:6] == interval.plate[:6]:
            return stay
        if _is_real_stay(db, stay):
            return None  # перед ним стояла другая машина
    return None


def _fmt_stay(interval: BayOccupancy) -> str:
    start = interval.started_at.astimezone(SHOP_TZ).strftime("%H:%M")
    if interval.ended_at is None:
        return f"{start}-"
    return f"{start}-{interval.ended_at.astimezone(SHOP_TZ).strftime('%H:%M')}"


def _add_note(event: BayEvent | None, text: str) -> None:
    if event is not None:
        event.note = f"{event.note}; {text}" if event.note else text


def _cancel_camera_job(db: Session, job: WorkshopJob | None, who: str, by_camera) -> None:
    """Запись плана, которую завела камера и которая стала лишней, удаляется (след остаётся в
    журнале планировщика); запись, созданную людьми, не трогаем."""
    if job is None or not by_camera(job):
        return
    audit_log_service.record_change(
        db,
        entity_type=ENTITY_WORKSHOP_JOB,
        entity_id=job.id,
        action="delete",
        changes={f: {"old": _jsonable(getattr(job, f)), "new": None} for f in _JOB_LOGGED_FIELDS},
        actor_user_id=None,
        actor_name=who,
        work_order_id=job.work_order_id,
        car_description=job.car_description,
    )
    db.delete(job)


def merge_same_plate_stay(db: Session, interval: BayOccupancy, *, who: str) -> BayOccupancy | None:
    """После исправления номера: если ПРЕДЫДУЩИЙ по времени заезд этого бокса (в том числе
    вчерашний, когда машина осталась на ночь) с таким же номером (камера прочитала номер той
    же машины по-разному и открыла второй заезд, 2026-12-09 Бокс 3), заезды объединяются в один - от
    первого въезда до последнего выезда. Возвращает оставшийся заезд или None, если объединять
    не с чем.

    Остаётся более ранний заезд: его первый въезд и запись плана. События второго заезда
    сохраняются в истории с пометкой «не учтён», его запись плана (если её завела камера)
    отменяется, ошибка «нет заказ-наряда» закрывается."""
    other = _find_same_plate_stay(db, interval)
    if other is None:
        return None
    keep, absorb = other, interval
    keep_entry = db.get(BayEvent, keep.entry_event_id)
    absorb_entry = db.get(BayEvent, absorb.entry_event_id)
    keep_exit = db.get(BayEvent, keep.exit_event_id) if keep.exit_event_id else None
    absorb_exit = db.get(BayEvent, absorb.exit_event_id) if absorb.exit_event_id else None
    label = f"{IGNORED_MARK}: объединён с заездом {_fmt_stay(keep)} ({who})"

    # Конец общего заезда: позже из двух выездов; если одна из машин ещё в боксе - заезд открыт.
    if keep.ended_at is None or absorb.ended_at is None:
        if keep.ended_at is not None:  # keep уже закрывали, а второй заезд ещё открыт
            _add_note(keep_exit, f"{CANCELLED_EXIT_MARK}: заезды объединены")
        keep.ended_at = None
        keep.exit_event_id = None
        if absorb_exit is not None and absorb.ended_at is not None:
            _add_note(absorb_exit, label)
    elif absorb.ended_at > keep.ended_at:
        _add_note(keep_exit, label)
        keep.ended_at = absorb.ended_at
        keep.exit_event_id = absorb.exit_event_id
    else:
        _add_note(absorb_exit, label)
    if absorb_exit is not None and keep.exit_event_id != absorb_exit.id:
        absorb_exit.review_status = REVIEW_CONFIRMED
    _add_note(absorb_entry, label)
    if keep_entry is not None and keep_entry.work_order_id is None and absorb_entry is not None:
        keep_entry.work_order_id = absorb_entry.work_order_id

    # Записи плана: остаётся одна (созданная людьми важнее созданной камерой).
    keep_job = db.get(WorkshopJob, keep.workshop_job_id) if keep.workshop_job_id else None
    absorb_job = db.get(WorkshopJob, absorb.workshop_job_id) if absorb.workshop_job_id else None

    def by_camera(job: WorkshopJob | None) -> bool:
        return (
            job is not None
            and planner_service.audit_creator_name(db, ENTITY_WORKSHOP_JOB, job.id) == ACTOR_NAME
        )

    if absorb_job is not None and (keep_job is None or absorb_job.id != keep_job.id):
        if keep_job is not None and keep_job.job_date != absorb_job.job_date:
            # Заезды в разные сутки: у каждого дня своя запись плана. Вчерашняя остаётся как была,
            # заезд привязывается к записи последнего дня.
            keep_job = absorb_job
            keep.workshop_job_id = keep_job.id
        elif keep_job is None or (by_camera(keep_job) and not by_camera(absorb_job)):
            loser, keep_job = keep_job, absorb_job
            keep.workshop_job_id = keep_job.id
            _cancel_camera_job(db, loser, who, by_camera)
        else:
            _cancel_camera_job(db, absorb_job, who, by_camera)
            keep.workshop_job_id = keep_job.id
    if keep_job is not None:
        before = _snapshot(keep_job)
        in_work = _status(db, STATUS_IN_WORK)
        done = _status(db, STATUS_DONE)
        today = absorb.started_at.astimezone(SHOP_TZ).date()
        if keep.ended_at is None:
            # Запись прошлых суток остаётся закрытой: новую создаст _roll_over_open_jobs.
            if (
                in_work is not None
                and keep_job.job_date >= today
                and keep_job.status_id != in_work.id
            ):
                keep_job.status_id = in_work.id
        else:
            ended = keep.ended_at.astimezone(SHOP_TZ)
            if done is not None and keep_job.job_date == ended.date():
                keep_job.end_time = _at(
                    max(_minutes(ended.time()), _minutes(keep_job.start_time) + 1)
                )
        _log(db, keep_job, before, actor=who)

    # Ошибки «нет заказ-наряда» второго заезда закрываются: остаётся ошибка общего заезда.
    for issue in db.scalars(select(BayIssue).where(BayIssue.occupancy_id == absorb.id)):
        if issue.resolved_at is None:
            issue.resolved_at = datetime.now(UTC)
            issue.resolution = ISSUE_RESOLVED_AUTO
            issue.resolved_by = who
            issue.resolution_note = f"Заезд объединён с заездом {_fmt_stay(keep)}"
        issue.occupancy_id = keep.id
    db.flush()
    db.delete(absorb)
    db.flush()
    logger.info("bay_stays_merged", keep=str(keep.id), absorbed=str(absorb.id), who=who)
    return keep


def split_swallowed_stay(db: Session, stay: BayOccupancy, *, who: str) -> BayOccupancy | None:
    """Обратное объединению. Заезд другой машины был неуверенным, и пока оператор его не исправил,
    возврат первой машины склеился с её прежним заездом, а чужой заезд оказался «внутри»
    (2026-12-16, Бокс 5: В606МО777, между её заездами - В838МВ797 с номером, прочитанным на
    25%). Когда этот заезд стал настоящим (номер исправлен), общий заезд снова делится на два:
    до чужой машины и после неё. Возвращает вновь открытый заезд или None, если делить нечего."""
    if stay.ended_at is None or not stay.plate or not _is_real_stay(db, stay):
        return None
    outer = db.scalars(
        select(BayOccupancy)
        .where(
            BayOccupancy.bay_id == stay.bay_id,
            BayOccupancy.id != stay.id,
            BayOccupancy.started_at < stay.started_at,
            BayOccupancy.ended_at.is_(None),
        )
        .order_by(BayOccupancy.started_at.desc())
        .limit(1)
    ).first()
    if outer is None or not outer.plate or outer.plate[:6] == stay.plate[:6]:
        return None
    prefix = outer.plate[:6]
    swallowed_mark = f"{IGNORED_MARK}: объединён с заездом"
    cancelled_mark = f"{CANCELLED_EXIT_MARK}: заезды объединены"
    entries = db.scalars(
        select(BayEvent)
        .where(
            BayEvent.bay_id == stay.bay_id,
            BayEvent.event_type == EVENT_ENTRY_CONFIRMED,
            BayEvent.occurred_at >= stay.ended_at,
            BayEvent.note.contains(swallowed_mark),
        )
        .order_by(BayEvent.occurred_at)
    )
    entry = next((e for e in entries if (e.plate or "")[:6] == prefix), None)
    exits = db.scalars(
        select(BayEvent)
        .where(
            BayEvent.bay_id == stay.bay_id,
            BayEvent.event_type == EVENT_EXIT_CONFIRMED,
            BayEvent.occurred_at >= outer.started_at,
            BayEvent.occurred_at <= stay.started_at,
            BayEvent.note.contains(cancelled_mark),
        )
        .order_by(BayEvent.occurred_at.desc())
    )
    exit_event = next((e for e in exits if (e.plate or "")[:6] == prefix), None)
    if entry is None or exit_event is None:
        return None
    if (
        db.scalar(select(BayOccupancy.id).where(BayOccupancy.entry_event_id == entry.id))
        is not None
    ):
        return None
    exit_event.note = (
        (exit_event.note or "").replace(f"; {cancelled_mark}", "").replace(cancelled_mark, "")
    )
    entry.note = (entry.note or "").split(f"; {swallowed_mark}")[0]
    outer.ended_at = exit_event.occurred_at
    outer.exit_event_id = exit_event.id
    reopened = BayOccupancy(
        bay_id=outer.bay_id,
        plate=outer.plate,
        started_at=entry.occurred_at,
        entry_event_id=entry.id,
        review_status=entry.review_status,
        workshop_job_id=outer.workshop_job_id,
    )
    db.add(reopened)
    db.flush()
    logger.info("bay_stay_split", outer=str(outer.id), reopened=str(reopened.id), who=who)
    return reopened


def tick(db: Session, now: datetime | None = None) -> tuple[int, int]:
    """(записей продлено, ошибок закрыто автоматически)."""
    now = now or datetime.now(UTC)
    _close_orphaned(db, now)
    _roll_over_open_jobs(db, now)
    extended = _extend_open_jobs(db, now)
    resolved = _resolve_found_work_orders(db)
    gate_service.reconcile(db)  # кузов: машина в цеху, чья карточка плана появилась позже
    db.commit()
    return extended, resolved


# ---- лист «Ошибки» ----------------------------------------------------------


def count_open_issues(db: Session) -> int:
    return len(db.scalars(select(BayIssue.id).where(BayIssue.resolved_at.is_(None))).all())


def _format_stay(delta: timedelta) -> str:
    minutes = max(int(delta.total_seconds() // 60), 0)
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    parts = []
    if days:
        parts.append(f"{days} дн")
    if hours:
        parts.append(f"{hours} ч")
    if mins or not parts:
        parts.append(f"{mins} мин")
    return " ".join(parts)


def _message_with_stay(issue: BayIssue, interval: BayOccupancy | None) -> str:
    """Текст ошибки «нет заказ-наряда» + сколько машина провела в ремонте: пока не выехала -
    «Машина в боксе.», после выезда - длительность заезда. Считается при показе, в базе текст
    прежний."""
    if issue.kind != ISSUE_NO_WORK_ORDER or interval is None:
        return issue.message
    if interval.ended_at is None:
        return f"{issue.message} Машина в боксе."
    stay = _format_stay(interval.ended_at - interval.started_at)
    message = issue.message.replace(" стоит в боксе ", " стояла в боксе ", 1)
    return f"{message} Провела в ремонте: {stay}."


def list_issues(db: Session, *, status: str = "all") -> list[dict]:
    query = (
        select(BayIssue, Bay, Workshop, Department)
        .outerjoin(Bay, Bay.id == BayIssue.bay_id)
        .outerjoin(Workshop, Workshop.id == Bay.workshop_id)
        .outerjoin(Department, Department.id == Workshop.department_id)
        .order_by(BayIssue.occurred_at.desc())
    )
    if status == "open":
        query = query.where(BayIssue.resolved_at.is_(None))
    elif status == "resolved":
        query = query.where(BayIssue.resolved_at.is_not(None))
    items = []
    rows = db.execute(query.limit(500)).all()
    occupancy_ids = {issue.occupancy_id for issue, *_ in rows if issue.occupancy_id}
    intervals = (
        {
            o.id: o
            for o in db.scalars(select(BayOccupancy).where(BayOccupancy.id.in_(occupancy_ids)))
        }
        if occupancy_ids
        else {}
    )
    for issue, bay, workshop, department in rows:
        message = _message_with_stay(issue, intervals.get(issue.occupancy_id))
        items.append(
            {
                "id": issue.id,
                "bay_id": bay.id if bay else None,
                "bay_name": bay.name if bay else "Импорт из 1С",
                "workshop_label": (
                    f"{department.name} / {workshop.workshop_type}"
                    if bay and workshop and department
                    else "Интеграция"
                ),
                "kind": issue.kind,
                "plate": issue.plate,
                "message": message,
                "occurred_at": issue.occurred_at,
                "entry_event_id": issue.entry_event_id,
                "resolved_at": issue.resolved_at,
                "resolution": issue.resolution,
                "resolved_by": issue.resolved_by,
                "resolution_note": issue.resolution_note,
            }
        )
    return items


def resolve_issue(db: Session, issue_id: uuid.UUID, *, who: str, note: str | None) -> BayIssue:
    issue = db.get(BayIssue, issue_id)
    if issue is None:
        raise IssueNotFound(str(issue_id))
    if issue.resolved_at is None:
        issue.resolved_at = datetime.now(UTC)
        issue.resolution = ISSUE_RESOLVED_MANUAL
        issue.resolved_by = who
        issue.resolution_note = (note or "").strip() or None
        db.commit()
        db.refresh(issue)
    return issue


# ---- заказ-наряд вручную, когда номер не помогает ----------------------------------

ISSUE_WORK_ORDER_LOOKBACK_DAYS = 100
ISSUE_WORK_ORDER_LIMIT = 30


class WorkOrderNotAllowed(Exception):
    pass


def _issue_context(db: Session, issue_id: uuid.UUID) -> tuple[BayIssue, Bay, BayOccupancy | None]:
    issue = db.get(BayIssue, issue_id)
    if issue is None or issue.bay_id is None or issue.kind != ISSUE_NO_WORK_ORDER:
        raise IssueNotFound(str(issue_id))
    bay = db.get(Bay, issue.bay_id)
    if bay is None:
        raise IssueNotFound(str(issue_id))
    interval = db.get(BayOccupancy, issue.occupancy_id) if issue.occupancy_id else None
    return issue, bay, interval


def _workshop_departments(db: Session, workshop_id: uuid.UUID) -> list[str]:
    return list(
        db.scalars(
            select(WorkshopSourceDepartment.source_department).where(
                WorkshopSourceDepartment.workshop_id == workshop_id
            )
        )
    )


def search_issue_work_orders(db: Session, issue_id: uuid.UUID, q: str) -> list[WorkOrder]:
    """Заказ-наряды цеха, где возникла ошибка (подразделения цеха из Настроек), за последние 100
    дней, новые сверху; q сужает по номеру, машине, VIN, клиенту."""
    _, bay, _ = _issue_context(db, issue_id)
    departments = _workshop_departments(db, bay.workshop_id)
    if not departments:
        return []
    cutoff = datetime.now(UTC) - timedelta(days=ISSUE_WORK_ORDER_LOOKBACK_DAYS)
    conditions = [WorkOrder.department.in_(departments), WorkOrder.created_date >= cutoff]
    text = q.strip()
    if text:
        like = f"%{text}%"
        conditions.append(
            or_(
                WorkOrder.external_number.ilike(like),
                WorkOrder.vehicle_description.ilike(like),
                WorkOrder.vin.ilike(like),
                WorkOrder.customer_name.ilike(like),
            )
        )
    return list(
        db.scalars(
            select(WorkOrder)
            .where(*conditions)
            .order_by(WorkOrder.created_date.desc())
            .limit(ISSUE_WORK_ORDER_LIMIT)
        )
    )


def link_issue_work_order(
    db: Session, issue_id: uuid.UUID, work_order_id: uuid.UUID, *, who: str, note: str | None = None
) -> BayIssue:
    """Заказ-наряд машины, которую по номеру не найти (без номера, иностранный), указан вручную:
    привязываем к заезду и записи плана, ошибку закрываем. Заказ-наряд - из цеха ошибки."""
    issue, bay, interval = _issue_context(db, issue_id)
    work_order = db.get(WorkOrder, work_order_id)
    departments = _workshop_departments(db, bay.workshop_id)
    if work_order is None or work_order.department not in departments:
        raise WorkOrderNotAllowed("Заказ-наряд не из цеха, где возникла ошибка")
    entry = db.get(BayEvent, issue.entry_event_id) if issue.entry_event_id else None
    if entry is None and interval is not None:
        entry = db.get(BayEvent, interval.entry_event_id)
    if entry is not None:
        entry.work_order_id = work_order.id
        _add_note(entry, f"заказ-наряд указан вручную ({who}): {work_order.external_number}")
    job = (
        db.get(WorkshopJob, interval.workshop_job_id)
        if interval and interval.workshop_job_id
        else None
    )
    workshop = db.get(Workshop, bay.workshop_id)
    if (
        job is None
        and interval is not None
        and entry is not None
        and workshop is not None
        and workshop.workshop_type == WORKSHOP_TYPE_MECHANICAL
    ):
        job = _create_job(
            db, workshop, bay.sort_order, interval.started_at.astimezone(SHOP_TZ), entry
        )
        if job is not None:
            interval.workshop_job_id = job.id
            db.flush()
    if job is not None:
        before = _snapshot(job)
        _fill_from_work_order(db, job, work_order.id)
        _log(db, job, before, actor=who)
    issue.resolved_at = datetime.now(UTC)
    issue.resolution = ISSUE_RESOLVED_MANUAL
    issue.resolved_by = who
    issue.resolution_note = f"Заказ-наряд указан вручную: {work_order.external_number}"
    if (note or "").strip():
        issue.resolution_note += f". {note.strip()}"
    db.commit()
    db.refresh(issue)
    return issue


class ExitNotCancellable(Exception):
    pass


def cancel_exit(db: Session, occupancy_id: uuid.UUID, *, who: str) -> tuple[BayOccupancy, Bay]:
    """«Отменить выезд» в истории бокса: последняя запись закрыта выездом, и после неё в бокс никто
    не заезжал, а машина на самом деле стоит (2026-12-11, Бокс 1). Событие выезда и его снимок
    удаляются, заезд снова открыт, запись плана возвращается «В работе»."""
    interval = db.get(BayOccupancy, occupancy_id)
    if interval is None:
        raise StayNotFound(str(occupancy_id))
    bay = db.get(Bay, interval.bay_id)
    exit_event = db.get(BayEvent, interval.exit_event_id) if interval.exit_event_id else None
    if bay is None or interval.ended_at is None or exit_event is None:
        raise ExitNotCancellable("У этого заезда нет выезда")
    later = db.scalars(
        select(BayOccupancy.id)
        .where(
            BayOccupancy.bay_id == interval.bay_id,
            BayOccupancy.id != interval.id,
            BayOccupancy.started_at >= interval.started_at,
        )
        .limit(1)
    ).first()
    if later is not None:
        raise ExitNotCancellable(
            "После этого выезда в бокс уже заезжали: отменить можно только последний"
        )
    interval.ended_at = None
    interval.exit_event_id = None
    db.flush()
    db.delete(exit_event)
    today = datetime.now(SHOP_TZ).date()
    if interval.workshop_job_id is not None:
        job = db.get(WorkshopJob, interval.workshop_job_id)
        in_work = _status(db, STATUS_IN_WORK)
        if (
            job is not None
            and in_work is not None
            and job.job_date >= today
            and job.status_id != in_work.id
        ):
            before = _snapshot(job)
            job.status_id = in_work.id
            _log(db, job, before, actor=who)
    db.commit()
    db.refresh(interval)
    return interval, bay


def delete_stay(db: Session, occupancy_id: uuid.UUID, *, who: str) -> None:
    """«Удалить заезд» (админ): заезд ложный (камера увидела человека, а не машину). Удаляются
    заезд, события въезда и выезда, открытые ошибки по нему. Запись планировщика, которую завела
    камера и на которую больше никто не ссылается, отменяется; запись мастера не трогаем.
    Снимки на Яндекс.Диске не удаляются."""
    interval = db.get(BayOccupancy, occupancy_id)
    if interval is None:
        raise StayNotFound(str(occupancy_id))
    job_id = interval.workshop_job_id
    event_ids = [interval.entry_event_id]
    if interval.exit_event_id is not None:
        event_ids.append(interval.exit_event_id)
    for issue in db.scalars(
        select(BayIssue).where(
            (BayIssue.occupancy_id == interval.id) | (BayIssue.entry_event_id.in_(event_ids))
        )
    ).all():
        db.delete(issue)
    db.delete(interval)
    db.flush()
    for event_id in event_ids:
        event = db.get(BayEvent, event_id)
        if event is not None:
            db.delete(event)
    db.flush()
    if job_id is not None:
        job = db.get(WorkshopJob, job_id)
        still_used = db.scalars(
            select(BayOccupancy.id).where(BayOccupancy.workshop_job_id == job_id).limit(1)
        ).first()
        cancelled = _status(db, STATUS_CANCELLED)
        if (
            job is not None
            and still_used is None
            and cancelled is not None
            and job.status_id != cancelled.id
            and planner_service.audit_creator_name(db, ENTITY_WORKSHOP_JOB, job.id) == ACTOR_NAME
        ):
            before = _snapshot(job)
            job.status_id = cancelled.id
            _log(db, job, before, actor=who)
    db.commit()


# ---- повторное распознавание номера у стоящей машины -----------------------------------


class NoOpenStay(Exception):
    pass


FOUND_PLATE_OTHER_CAR_MIN_CONFIDENCE = 0.8  # уверенность найденного номера для «другая машина»
UNRELIABLE_READ_MAX_PERCENT = 50  # прежнее чтение номера заезда слабее этого - «ненадёжное»
# Заезд без номера или со слабым чтением (2026-12-27, Бокс 2): пока он не старше этого срока,
# найденный номер - номер той же машины (заезд получает номер и кадр, где номер прочитан); если за
# это время уверенно (от 80 %) прочитать не удалось, СЛЕДУЮЩИЙ уверенный номер - уже новая машина.
PLATELESS_SAME_CAR_WINDOW = timedelta(minutes=15)


def other_car_behind_found_plate(
    db: Session,
    bay_id: uuid.UUID,
    plate: str,
    confidence: float | None = None,
    moment: datetime | None = None,
) -> BayOccupancy | None:
    """Повторное чтение номера нашло другую машину. Возвращает заезд прежней машины; None - та же
    машина (уточнение номера). Другая машина, если номер ПОЛНОСТЬЮ другой и:
    - прежний у открытого заезда прочитан уверенно (2026-12-14, Бокс 1, Nissan -> BMW); либо
    - прежний был ненадёжным (слабее 50 %), а найденный уверенный (от 80 %): 2026-12-19, Бокс 2,
      ложное «Р111РЕ11» на 20 %, потом чистый номер другой машины; либо
    - человек уже решил по заезду («Без номера» или номер введён вручную): автомат это решение не
      переписывает, любой другой номер - другая машина.
    Заезд без номера и заезд со слабым чтением (меньше 50 %) - по сроку: не старше 15 минут к
    моменту чтения (moment, по умолчанию сейчас) найденный номер - той же машины; старше - если
    найденный уверенный (от 80 %), это другая машина."""
    new_plate = normalize_plate(plate)
    if new_plate is None:
        return None
    found_sure = confidence is not None and confidence >= FOUND_PLATE_OTHER_CAR_MIN_CONFIDENCE
    interval = db.scalars(
        select(BayOccupancy)
        .where(BayOccupancy.bay_id == bay_id, BayOccupancy.ended_at.is_(None))
        .order_by(BayOccupancy.started_at.desc())
        .limit(1)
    ).first()
    if interval is None:
        return None
    entry = db.get(BayEvent, interval.entry_event_id)
    if entry is None:
        return None
    if interval.review_status == REVIEW_CONFIRMED:
        # Решение человека: «без номера» (номера нет вовсе) или введённый им номер. Узел сам
        # такой заезд уже не «уточняет»: любой другой номер (порог узла - 60 %) - другая машина,
        # новый заезд получает пометку «проверить».
        if not interval.plate or clearly_different(interval.plate, new_plate):
            return interval
        return None
    match = _CONSENSUS.search(entry.note or "")
    weak_read = bool(interval.plate) and (
        match is not None and int(match.group(1)) < UNRELIABLE_READ_MAX_PERCENT
    )
    if not interval.plate or weak_read:
        # Без номера или слабое чтение: решает срок заезда (пока он не вышел - машина та же).
        if not found_sure or (interval.plate and not clearly_different(interval.plate, new_plate)):
            return None
        at = moment or datetime.now(UTC)
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        return interval if at - interval.started_at > PLATELESS_SAME_CAR_WINDOW else None
    if not clearly_different(interval.plate, new_plate):
        return None
    if _is_confident_read(entry):
        return interval
    return None


def replace_entry_snapshot(db: Session, event: BayEvent, snapshot_base64: str | None) -> None:
    """Кадр заезда заменяется кадром, на котором номер успешно прочитан (на диске тот же файл)."""
    image = _decode_image(snapshot_base64)
    if image is None:
        return
    path = event.snapshot_path or _event_path(event.bay_id, event.id)
    if _upload(db, event.bay_id, path, image, overwrite=True):
        event.snapshot_path = path
        db.commit()


def apply_found_plate(
    db: Session,
    bay_id: uuid.UUID,
    plate: str,
    confidence: float,
    snapshot_base64: str | None = None,
) -> BayEvent | None:
    """Узел повторно прочитал номер машины, въехавшей «без номера» (или с неуверенным номером):
    заезд получает номер, как при исправлении оператором, - заказ-наряд, запись плана, ошибка и
    слияние с прежним заездом этой машины. Возвращает событие въезда заезда."""
    new_plate = normalize_plate(plate)
    if new_plate is None or not 6 <= len(new_plate) <= 9:
        raise InvalidPlate(plate)
    interval = db.scalars(
        select(BayOccupancy)
        .where(BayOccupancy.bay_id == bay_id, BayOccupancy.ended_at.is_(None))
        .order_by(BayOccupancy.started_at.desc())
        .limit(1)
    ).first()
    if interval is None:
        raise NoOpenStay(str(bay_id))
    entry = db.get(BayEvent, interval.entry_event_id)
    if interval.plate and plate_prefix(interval.plate) == plate_prefix(new_plate):
        return entry  # тот же номер: нечего менять
    if interval.review_status == REVIEW_CONFIRMED and interval.plate:
        return entry  # номер подтвердил человек: автомат его не меняет
    interval, _ = correct_plate(
        db, interval.id, plate=new_plate, no_plate=False, who=ACTOR_NAME, automatic=True
    )
    entry = db.get(BayEvent, interval.entry_event_id)
    if entry is not None:
        replace_entry_snapshot(db, entry, snapshot_base64)
    if confidence < 0.8:  # порог повторной попытки ниже обычного: пусть человек глянет
        interval.review_status = REVIEW_NEEDS
        entry = db.get(BayEvent, interval.entry_event_id)
        if entry is not None:
            entry.review_status = REVIEW_NEEDS
        db.commit()
    return db.get(BayEvent, interval.entry_event_id)
