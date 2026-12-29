"""Боксы: текущее состояние, журнал событий въезда/выезда, снимки, запросы кадра.

Снимки лежат на Яндекс.Диске (disk:/Bays/<бокс>/...), тем же аккаунтом, что фото
заявок и записи звонков (см. lead_photos_service) - браузер к Диску не обращается,
картинку отдаёт наш бэкенд. Загрузка снимка best-effort: сбой Диска не должен терять
само событие (как и для фото заявок).

Состояние бокса выводится из интервалов занятости (BayOccupancy): подтверждённый
въезд (entry_confirmed) открывает интервал, подтверждённый выезд (exit_confirmed)
закрывает. Кандидаты и «номер замечен» состояние не меняют. Исчезновение машины из
кадра выездом не считается - его подтверждает узел на площадке.
"""

from __future__ import annotations

import base64
import binascii
import re
import uuid
from datetime import UTC, date, datetime, time, timedelta
from time import monotonic
from zoneinfo import ZoneInfo

import httpx
import structlog
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.bay import (
    BAY_KIND_GATE,
    EVENT_ENTRY_CONFIRMED,
    EVENT_EXIT_CONFIRMED,
    EVENT_TYPES,
    REVIEW_NEEDS,
    SNAPSHOT_DONE,
    SNAPSHOT_FAILED,
    SNAPSHOT_PENDING,
    Bay,
    BayEvent,
    BayLatestFrame,
    BayOccupancy,
    BaySnapshotRequest,
    CameraStatus,
    GateStay,
)
from app.models.employee import Employee
from app.models.work_order import WorkOrder
from app.models.workshop import Workshop
from app.models.workshop_job import WorkshopJob
from app.models.workshop_source_department import WorkshopSourceDepartment
from app.services import file_store, telephony_settings_service, yandex_disk_client
from app.services.yandex_disk_client import YaDiskError

logger = structlog.get_logger(__name__)

DISK_BASE_PATH = "disk:/Bays"
# Окно, в котором узел камеры присылает кадр бокса раз в минуту: с 08:00 до 24:00 (решение
# 2026-11-20, вне часов работы цеха - иначе ночью и утром на карточке висит вчерашний кадр).
# Узел сам расширяет присланное окно на NODE_FRAME_MARGIN в обе стороны (Camera/watcher.py,
# WORK_MARGIN), поэтому отдаём окно, суженное на этот запас: на узле получится ровно 08:00-24:00.
VIDEO_FRAMES_FROM = timedelta(hours=8)
VIDEO_FRAMES_TO = timedelta(hours=24)
NODE_FRAME_MARGIN = timedelta(minutes=30)


def _clock(delta: timedelta) -> str:
    seconds = int(delta.total_seconds())
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:00"


SHOP_TZ = ZoneInfo("Europe/Moscow")  # границы «дня» в истории - по времени цеха
# Автоматическое событие со временем «из будущего» дальше этого допуска - часы ПК узла идут вперёд
# (2026-12-10: новый ПК показывал на 5 часов больше, въезд «19:03» создал заезд из будущего и сломал
# историю Бокса 2). Такое событие принимается со временем получения.
FUTURE_EVENT_TOLERANCE = timedelta(minutes=2)
HISTORY_LIMIT = 500
# Запрос кадра, который узел не обработал за это время, считается проваленным.
SNAPSHOT_REQUEST_TTL = timedelta(minutes=2)
DOWNLOAD_ATTEMPTS = 3

# Российские номера используют только эти кириллические буквы; латинские
# двойники (A, B, E, K, M, H, O, P, C, T, Y, X) приводим к кириллице.
_LATIN_TO_CYRILLIC = str.maketrans(
    {
        "A": "А",
        "B": "В",
        "E": "Е",
        "K": "К",
        "M": "М",
        "H": "Н",
        "O": "О",
        "P": "Р",
        "C": "С",
        "T": "Т",
        "Y": "У",
        "X": "Х",
    }
)


class BayNotFound(Exception):
    pass


class SnapshotRequestNotFound(Exception):
    pass


class InvalidEvent(Exception):
    pass


def normalize_plate(plate: str | None) -> str | None:
    if not plate:
        return None
    cleaned = "".join(plate.split()).upper().translate(_LATIN_TO_CYRILLIC)
    return cleaned or None


_EMPLOYEE_PLATE_PREFIX = 6  # регион распознаётся нестабильно (М330ОЕ19 / М330ОЕ197): сверяем основу


def employee_for_plate(db: Session, plate: str | None) -> Employee | None:
    """Сотрудник, у которого этот госномер указан в поле «Гос.номер авто» (через запятую).
    Сверяем нормализованный номер, а при длине от 6 знаков - его основу без региона."""
    wanted = normalize_plate(plate)
    if not wanted:
        return None
    key = wanted[:_EMPLOYEE_PLATE_PREFIX]
    for employee in db.scalars(
        select(Employee).where(Employee.car_plates.is_not(None)).order_by(Employee.full_name)
    ):
        for raw in re.split(r"[,;\n]+", employee.car_plates or ""):
            own = normalize_plate(raw)
            if not own:
                continue
            if own == wanted or (
                len(own) >= _EMPLOYEE_PLATE_PREFIX
                and len(wanted) >= _EMPLOYEE_PLATE_PREFIX
                and own[:_EMPLOYEE_PLATE_PREFIX] == key
            ):
                return employee
    return None


# В заказ-наряде 1С номер стоит после знака «№»: «Шкода Октавиа № А612СМ777 VIN ...».
_PLATE_IN_DESCRIPTION = re.compile(
    r"№\s*([A-Za-zА-Яа-яЁё]\d{3}[A-Za-zА-Яа-яЁё]{2}\d{2,3})(?![\dA-Za-zА-Яа-я])"
)


def plate_from_description(description: str | None) -> str | None:
    """Госномер из строки автомобиля заказ-наряда (нормализованный) или None."""
    if not description:
        return None
    match = _PLATE_IN_DESCRIPTION.search(description)
    return normalize_plate(match.group(1)) if match else None


# Заказ-наряды в этих статусах машину в боксе не объясняют: 2026-11-19 к заезду Peugeot подтянулся
# закрытый ЗН от августа 2025. Номера ищем только среди остальных (в работе, ожидание и т. д.).
# «Выполнен» - машину уже отдали/закончили, к боксу такой ЗН тоже не подтягиваем.
INACTIVE_ORDER_STATUSES = ("Закрыт", "Выполнен", "Отказ")


def camera_source_departments(db: Session) -> list[str] | None:
    """Сырые WorkOrder.department всех цехов того подразделения, где у боксов есть камера
    (сейчас - Каховка: и слесарный, и кузовной). Заказ-наряды других подразделений (Солнцево)
    машину в наших боксах не объясняют: 2026-12-28 к боксу 5 подтянулся чужой ЗН. None - камер
    нет вообще, тогда подразделением не фильтруем."""
    department_ids = select(Workshop.department_id).where(
        Workshop.id.in_(select(Bay.workshop_id).where(Bay.camera_code.is_not(None)))
    )
    if db.scalar(select(func.count()).select_from(department_ids.subquery())) == 0:
        return None
    return list(
        db.scalars(
            select(WorkshopSourceDepartment.source_department).where(
                WorkshopSourceDepartment.workshop_id.in_(
                    select(Workshop.id).where(Workshop.department_id.in_(department_ids))
                )
            )
        )
    )


def known_plates(db: Session) -> list[dict]:
    """Номера из заказ-нарядов 1С - то, с чем узел сверяет прочитанное камерой.

    Только заказ-наряды не в статусах «Закрыт», «Выполнен» и «Отказ» (статус не указан - тоже
    подходит) и только цехов подразделения, где стоят камеры (Каховка). По одному номеру берётся
    самый свежий из них (по дате документа). Заявки на ремонт сюда не попадают: ORM скрывает их,
    пока запрос не включит их явно.
    """
    query = (
        select(WorkOrder.id, WorkOrder.external_number, WorkOrder.vehicle_description)
        .where(WorkOrder.vehicle_description.is_not(None))
        .where(
            or_(
                WorkOrder.status.is_(None),
                WorkOrder.status.not_in(INACTIVE_ORDER_STATUSES),
            )
        )
        .order_by(WorkOrder.document_date.desc())
    )
    departments = camera_source_departments(db)
    if departments is not None:
        query = query.where(WorkOrder.department.in_(departments))
    rows = db.execute(query).all()
    seen: dict[str, dict] = {}
    for work_order_id, number, description in rows:
        plate = plate_from_description(description)
        if plate is not None and plate not in seen:
            seen[plate] = {
                "plate": plate,
                "work_order_id": work_order_id,
                "work_order_number": number,
            }
    return list(seen.values())


def plates_compatible(read: str | None, known: str | None) -> bool:
    """Номер, прочитанный камерой, и номер из заказ-наряда - одна машина: совпадают целиком, либо
    у одного из них не хватает ОДНОГО знака (в конце - регион «О130ОН97» / «О130ОН977», или в
    середине), либо совпадают 6 знаков основы при совместимом регионе (один - начало другого)."""
    first, second = normalize_plate(read), normalize_plate(known)
    if not first or not second:
        return False
    if first == second:
        return True
    shorter, longer = sorted((first, second), key=len)
    if len(shorter) >= 7 and len(longer) - len(shorter) == 1:
        if any(longer[:i] + longer[i + 1 :] == shorter for i in range(len(longer))):
            return True
    if len(first) >= 6 and len(second) >= 6 and first[:6] == second[:6]:
        return first[6:].startswith(second[6:]) or second[6:].startswith(first[6:])
    return False


def _match_known_plate(
    db: Session, plate: str | None, known: list[dict] | None = None
) -> dict | None:
    """Номер из открытого заказ-наряда для прочитанного номера: точное совпадение, а если его нет -
    единственный совместимый (не хватает одного знака). Несколько кандидатов - не гадаем."""
    if plate is None:
        return None
    if known is None:
        known = known_plates(db)
    for item in known:
        if item["plate"] == plate:
            return item
    candidates = [item for item in known if plates_compatible(plate, item["plate"])]
    return candidates[0] if len(candidates) == 1 else None


_KNOWN_CACHE_SECONDS = 15.0
_known_cache: tuple[float, list[dict]] | None = None


def _cached_known_plates(db: Session) -> list[dict]:
    """Список известных номеров на 15 секунд: ввод номера с телефона не гоняет по базе всё, что
    открыто в цехах, при каждой набранной цифре."""
    global _known_cache
    now = monotonic()
    if _known_cache is None or now - _known_cache[0] > _KNOWN_CACHE_SECONDS:
        _known_cache = (now, known_plates(db))
    return _known_cache[1]


def open_work_order_for_plate(db: Session, plate: str | None) -> dict | None:
    """Открытый заказ-наряд для номера - тем же правилом, что при въезде машины в бокс
    (то же сопоставление `_match_known_plate`). Нужен вводу номера с телефона механика."""
    normalized = normalize_plate(plate)
    match = _match_known_plate(db, normalized, known=_cached_known_plates(db))
    if match is None:
        return None
    return {
        "work_order_id": match["work_order_id"],
        "work_order_number": match["work_order_number"],
        "plate": match["plate"],
    }


def _work_order_id_for_plate(db: Session, plate: str | None) -> uuid.UUID | None:
    match = _match_known_plate(db, plate)
    return match["work_order_id"] if match else None


def _decode_image(snapshot_base64: str | None) -> bytes | None:
    if not snapshot_base64:
        return None
    try:
        return base64.b64decode(snapshot_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidEvent("snapshot_base64 is not valid base64") from exc


def _event_path(bay_id: uuid.UUID, event_id: uuid.UUID) -> str:
    return f"{DISK_BASE_PATH}/{bay_id}/{event_id}.jpg"


def _upload(db: Session, bay_id: uuid.UUID, path: str, data: bytes, overwrite: bool) -> bool:
    """Best-effort upload to Yandex.Disk; False when it can't be stored."""
    token = telephony_settings_service.get_telephony_settings(db).yandex_disk_token
    if not token:
        logger.warning("bay_snapshot_storage_not_configured", bay_id=str(bay_id))
        return False
    try:
        with yandex_disk_client.new_client() as client:
            yandex_disk_client.ensure_path(client, token, DISK_BASE_PATH, str(bay_id))
            yandex_disk_client.upload(client, token, path, data, overwrite=overwrite)
    except YaDiskError as exc:
        logger.error("bay_snapshot_upload_failed", bay_id=str(bay_id), error=str(exc))
        return False
    file_store.mirror_write(path, data)  # dual write: also on the local disk (mode dual/local)
    return True


def download_snapshot(db: Session, path: str) -> bytes | None:
    local = file_store.read_preferred(path)  # mode "local": the local copy first
    if local is not None:
        return local
    token = telephony_settings_service.get_telephony_settings(db).yandex_disk_token
    if not token:
        return file_store.read_fallback(path)
    # The Disk download link sometimes drops the connection (seen in the TEST container:
    # SSL EOF, 18 s responses) - a couple of retries make the frame show up anyway.
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            with yandex_disk_client.new_client() as client:
                return yandex_disk_client.download(client, token, path)
        except (YaDiskError, httpx.HTTPError) as exc:
            logger.warning(
                "bay_snapshot_download_failed", path=path, attempt=attempt, error=str(exc)
            )
    return file_store.read_fallback(path)  # Yandex.Disk failed: the local copy, if there is one


# ---- bays -------------------------------------------------------------------


def get_bay(db: Session, bay_id: uuid.UUID) -> Bay:
    bay = db.get(Bay, bay_id)
    if bay is None:
        raise BayNotFound(str(bay_id))
    return bay


def create_bay(
    db: Session,
    *,
    workshop_id: uuid.UUID,
    name: str,
    camera_code: str | None = None,
    kind: str = "bay",
) -> Bay:
    if db.get(Workshop, workshop_id) is None:
        raise BayNotFound(f"workshop {workshop_id}")
    next_order = (
        db.scalar(
            select(func.coalesce(func.max(Bay.sort_order), 0)).where(Bay.workshop_id == workshop_id)
        )
        or 0
    ) + 1
    bay = Bay(
        workshop_id=workshop_id,
        name=name.strip(),
        camera_code=camera_code,
        sort_order=next_order,
        kind=kind,
    )
    db.add(bay)
    db.commit()
    db.refresh(bay)
    return bay


def create_default_bays(db: Session, workshop_id: uuid.UUID) -> list[Bay]:
    """«Бокс 1..N» по числу постов цеха - только если у цеха ещё нет боксов."""
    workshop = db.get(Workshop, workshop_id)
    if workshop is None:
        raise BayNotFound(f"workshop {workshop_id}")
    existing = db.scalar(
        select(func.count()).select_from(Bay).where(Bay.workshop_id == workshop_id)
    )
    if existing:
        return []
    bays = [
        Bay(workshop_id=workshop_id, name=f"Бокс {n}", sort_order=n)
        for n in range(1, workshop.posts_count + 1)
    ]
    db.add_all(bays)
    db.commit()
    return bays


def update_bay(
    db: Session,
    bay_id: uuid.UUID,
    *,
    name: str | None = None,
    camera_code: str | None = None,
    enabled: bool | None = None,
) -> Bay:
    bay = get_bay(db, bay_id)
    if name is not None:
        bay.name = name.strip()
    if camera_code is not None:
        bay.camera_code = camera_code.strip() or None
    if enabled is not None:
        bay.enabled = enabled
    db.commit()
    db.refresh(bay)
    return bay


def delete_bay(db: Session, bay_id: uuid.UUID) -> None:
    db.delete(get_bay(db, bay_id))
    db.commit()


# ---- overview ---------------------------------------------------------------


def event_out(event: BayEvent | None) -> dict | None:
    if event is None:
        return None
    return {
        "id": event.id,
        "event_type": event.event_type,
        "occurred_at": event.occurred_at,
        "plate": event.plate,
        "ocr_confidence": event.ocr_confidence,
        "has_snapshot": event.snapshot_path is not None,
        "review_status": event.review_status,
        "source": event.source,
        "note": event.note,
        "created_at": event.created_at,
        "created_by_name": event.created_by_name,
    }


def latest_entry_event(db: Session, bay_id: uuid.UUID) -> BayEvent | None:
    return _latest_event(db, bay_id, EVENT_ENTRY_CONFIRMED)


def _latest_event(db: Session, bay_id: uuid.UUID, event_type: str) -> BayEvent | None:
    return db.scalars(
        select(BayEvent)
        .where(
            BayEvent.bay_id == bay_id,
            BayEvent.event_type == event_type,
            # События, которые не учтены (шум), на карточке бокса не показываем.
            or_(
                BayEvent.note.is_(None),
                ~(
                    BayEvent.note.contains(IGNORED_MARK)
                    | BayEvent.note.contains(CANCELLED_EXIT_MARK)
                ),
            ),
        )
        .order_by(BayEvent.occurred_at.desc())
        .limit(1)
    ).first()


def record_heartbeat(
    db: Session, camera_code: str, *, camera_ok: bool, detail: str | None = None
) -> CameraStatus:
    """Узел на площадке жив; камера отдаёт (не отдаёт) видео. Момент смены состояния камеры
    запоминается - от него считается «камера недоступна уже N минут»."""
    now = datetime.now(UTC)
    status = db.get(CameraStatus, camera_code)
    if status is None:
        status = CameraStatus(
            camera_code=camera_code, seen_at=now, camera_ok=camera_ok, camera_ok_since=now
        )
        db.add(status)
    else:
        if status.camera_ok != camera_ok:
            status.camera_ok_since = now
        status.seen_at = now
        status.camera_ok = camera_ok
    status.detail = detail
    db.commit()
    db.refresh(status)
    return status


def list_bay_cards(db: Session, workshop_id: uuid.UUID | None = None) -> list[dict]:
    query = select(Bay).order_by(Bay.workshop_id, Bay.sort_order, Bay.name)
    if workshop_id is not None:
        query = query.where(Bay.workshop_id == workshop_id)
    cards = []
    for bay in db.scalars(query):
        workshop = db.get(Workshop, bay.workshop_id)
        camera = db.get(CameraStatus, bay.camera_code) if bay.camera_code else None
        open_interval = db.scalars(
            select(BayOccupancy)
            .where(BayOccupancy.bay_id == bay.id, BayOccupancy.ended_at.is_(None))
            .order_by(BayOccupancy.started_at.desc())
            .limit(1)
        ).first()
        work_order = None
        plate_check = False
        employee_name = None
        if open_interval is None:
            state, plate, since = "free", None, None
            no_plate = False
        else:
            state = "review" if open_interval.review_status == REVIEW_NEEDS else "occupied"
            plate, since = open_interval.plate, open_interval.started_at
            entry = db.get(BayEvent, open_interval.entry_event_id)
            no_plate = bool(entry and entry.note and NO_PLATE_NOTE in entry.note)
            if entry is not None and entry.work_order_id is not None:
                work_order = db.get(WorkOrder, entry.work_order_id)
            elif no_plate and bay.kind != BAY_KIND_GATE:
                # «Без номера» не снимает ошибку: пока в записи планировщика не привязан
                # заказ-наряд, карточка бокса остаётся в состоянии проверки.
                job = (
                    db.get(WorkshopJob, open_interval.workshop_job_id)
                    if open_interval.workshop_job_id
                    else None
                )
                if job is not None and job.work_order_id is not None:
                    work_order = db.get(WorkOrder, job.work_order_id)
                else:
                    state = "review"
            elif plate and not no_plate and bay.kind != BAY_KIND_GATE:
                owner = employee_for_plate(db, plate)
                if owner is not None:
                    # Личная машина сотрудника: заказ-наряда может не быть - это не ошибка.
                    employee_name = owner.full_name
                else:
                    # Номер распознан, а заказ-наряда по нему нет (ни в базе, ни в 5Systems):
                    # скорее всего, номер прочитан неверно - просим оператора проверить.
                    plate_check = True
                    state = "review"
        cards.append(
            {
                "id": bay.id,
                "workshop_id": bay.workshop_id,
                "name": bay.name,
                "camera_code": bay.camera_code,
                "enabled": bay.enabled,
                "kind": bay.kind,
                "inside_count": (
                    db.scalar(
                        select(func.count())
                        .select_from(GateStay)
                        .where(GateStay.bay_id == bay.id, GateStay.exited_at.is_(None))
                    )
                    or 0
                ),
                "state": state,
                "plate": plate,
                "no_plate": no_plate,
                "plate_check": plate_check,
                "employee_name": employee_name,
                "occupied_since": since,
                # Окно присылки кадров узлом (не часы работы цеха), см. VIDEO_FRAMES_FROM.
                "work_start": _clock(VIDEO_FRAMES_FROM + NODE_FRAME_MARGIN) if workshop else None,
                "work_end": _clock(VIDEO_FRAMES_TO - NODE_FRAME_MARGIN) if workshop else None,
                "work_days": list(workshop.working_days) if workshop else [],
                "node_seen_at": camera.seen_at if camera else None,
                "camera_ok": camera.camera_ok if camera else None,
                "camera_ok_since": camera.camera_ok_since if camera else None,
                "work_order_id": work_order.id if work_order else None,
                "work_order_number": work_order.external_number if work_order else None,
                "latest_frame_at": db.scalar(
                    select(BayLatestFrame.captured_at).where(BayLatestFrame.bay_id == bay.id)
                ),
                "last_entry": event_out(_latest_event(db, bay.id, EVENT_ENTRY_CONFIRMED)),
                "last_exit": event_out(_latest_event(db, bay.id, EVENT_EXIT_CONFIRMED)),
            }
        )
    return cards


# ---- events -----------------------------------------------------------------


# Въезд на том же боксе в течение этого срока после выезда не считается: это та же машина, у
# которой выезд зафиксировался раньше времени (опустили подъёмник, номер закрыли люди), а не
# новая. Такой выезд отменяется (интервал занятости снова открыт), а въезд не создаёт ничего.
REENTRY_GRACE = timedelta(seconds=90)
IGNORED_MARK = "не учтён"
# Выезд, отменённый, когда машина тут же вернулась в кадр (bay_planner._cancel_false_exit).
CANCELLED_EXIT_MARK = "выезд отменён"
REENTRY_NOTE = f"въезд менее чем через 90 секунд после выезда: машина не уезжала, {IGNORED_MARK}"
OCCUPIED_NOTE = f"въезд при занятом боксе без выезда: {IGNORED_MARK}"
# Въезд при занятом боксе с меньшей уверенностью номера (или тем же номером) - шум, а не новая
# машина. Уверенный въезд другого номера не отбрасываем: возможно, выезд был пропущен.
OCCUPIED_NOISE_CONFIDENCE = 0.70
# За один день у бокса не бывает двух заездов одной машины: повторный въезд тот же машины
# цепляется к её заезду (выезд между ними был ложным), если между ними в боксе не было другой
# машины с уверенным въездом и выездом.
SAME_CAR_NOTE = f"повторный въезд той же машины за день: {IGNORED_MARK}"
# Машина без номера (узел увидел её детектором машин, номера нет) то пропадает из кадра (подняли на
# подъёмник), то появляется снова: пока перед ней в боксе не было машины с номером, это один и тот
# же заезд, он продолжается (2026-12-11, Бокс 3: «заезды» каждые 3 минуты). Окончательно он
# закрывается, когда заедет машина с номером (последним заездом бокса становится другой).
SAME_PLATELESS_NOTE = (
    f"машина без номера снова в боксе: продолжение прежнего заезда, {IGNORED_MARK}"
)
OTHER_CAR_CONFIDENCE = 0.70
# Заезд, закрытый автоматически, потому что узел камеры долго не был на связи (bay_planner). Если
# тот же номер увидят при первом запуске узла, заезд продолжается, а не открывается новый.
OFFLINE_NOTE = "узел видеоконтроля не был на связи больше 3 часов: заезд закрыт автоматически"
# Заезд, у которого оператор отметил «машина без номера» (bay_planner.correct_plate): номер, что
# прочитала камера, был ложным (перекупщики гоняют машины без номеров).
NO_PLATE_NOTE = "машина без номера (отмечено вручную)"
# Другая машина между двумя въездами - только если она простояла в боксе не меньше этого: короткий
# «заезд» - ложное срабатывание (опустили подъёмник, номер закрыли), а не реальная машина.
# Пометка в заметке въезда: номер заезда исправил человек (bay_planner.correct_stay_plate). Такой
# заезд - настоящая машина, какой бы короткой и неуверенной ни была запись камеры (2026-12-11,
# Бокс 1: машина простояла 4 минуты с чтением 31 %, номер исправили вручную, а повторный въезд
# Mazda всё равно склеился с её прежним заездом поверх).
MANUAL_PLATE_NOTE = "номер исправлен вручную"
# Между машинами бокс был пуст: выезд прежней и въезд этой, выезд этой и возврат первой разделяет
# не меньше этого, а оба выезда зафиксированы по треку номера («машина уехала вдаль»), а не по
# проверке кадром без номера (она ошибается: машину на подъёмнике детектор «не видит»). Тогда это
# другая машина, как бы коротко и неуверенно её ни прочитали, - без порога по времени стоянки.
EMPTY_BOX_MIN_GAP = timedelta(seconds=30)
# Нижняя граница стоянки для такого пути: в базе почти нет «заездов» короче двух минут (шум узел
# отсеивает до заезда: 2 из 25 заездов короче 3 минут за месяц), но минутные «машины» с мусорным
# номером между выездом и возвратом той же машины разделять заезд не должны.
EMPTY_BOX_MIN_STAY = timedelta(minutes=2)
OTHER_CAR_MIN_STAY = timedelta(minutes=10)
# Если въезд другой машины прочитан очень надёжно (в заметке: 80 %+ на 5+ кадрах), ей хватает
# и этого срока, а выезд может быть прочитан плохо (2026-12-10, Бокс 5: Мерседес простоял
# 8 минут, на выезде номер прочитан мусором на 33 %, и Тойота склеилась через него с прошлым
# заездом).
OTHER_CAR_SOLID_STAY = timedelta(minutes=5)
# Номера считаются одной машиной, если из первых 6 знаков (серия и цифры, без региона) совпадают
# хотя бы 5 на тех же позициях, то есть расходится один знак: камера путает знак (2026-11-18:
# «С151СС41» вместо «С151СА99», уверенно, на 9 кадрах, и это принимали за новую машину). 4 из 6
# мало: Audi «К279КО» и Ford «К679ОО» того же дня - разные машины, а совпадают ровно на 4.
PLATE_MATCH_MIN = 5
# Только при поиске заезда этой же машины за день (повторный въезд, между которым не было другой
# уверенной машины на 10+ минут) достаточно 4 из 6: там ошибиться в сторону «та же машина» дешевле.
SAME_DAY_PLATE_MATCH_MIN = 4


def plates_match(first: str | None, second: str | None, minimum: int = PLATE_MATCH_MIN) -> bool:
    if not first or not second:
        return False
    a, b = first[:6], second[:6]
    if a == b:
        return True
    if len(a) < 6 or len(b) < 6:
        return False
    return sum(x == y for x, y in zip(a, b, strict=True)) >= minimum


def _confident(event: BayEvent | None) -> bool:
    return (
        event is not None
        and event.ocr_confidence is not None
        and float(event.ocr_confidence) > OTHER_CAR_CONFIDENCE
    )


# Машина, «уехавшая» вечером и вернувшаяся утром (выезд был ложным), - один заезд, если между ними
# в боксе не было другой машины и прошло не больше этого срока (2026-12-13, Бокс 4).
OVERNIGHT_RETURN = timedelta(hours=16)


def same_car_interval(db: Session, event: BayEvent) -> BayOccupancy | None:
    """Закрытый заезд этой же машины в этом боксе за день события, к которому надо прицепить
    повторный въезд; None, если такого нет или между ними была другая машина (уверенно)."""
    if not event.plate:
        return None
    day_start = datetime.combine(
        event.occurred_at.astimezone(SHOP_TZ).date(), time.min, tzinfo=SHOP_TZ
    )
    offline_exits = select(BayEvent.id).where(BayEvent.note.contains(OFFLINE_NOTE))
    intervals = db.scalars(
        select(BayOccupancy)
        .where(
            BayOccupancy.bay_id == event.bay_id,
            BayOccupancy.started_at <= event.occurred_at,
            BayOccupancy.ended_at.is_not(None),
            or_(
                BayOccupancy.started_at >= day_start,
                # заезд с прошлых суток, закрытый сегодня (ложный выезд): тоже можно продолжить
                BayOccupancy.ended_at >= day_start,
                BayOccupancy.exit_event_id.in_(offline_exits),
                # машина «уехала» вечером (ложный выезд: подняли на подъёмник), а утром она та же
                BayOccupancy.ended_at >= event.occurred_at - OVERNIGHT_RETURN,
            ),
        )
        .order_by(BayOccupancy.started_at.desc())
    ).all()

    def same_car(interval: BayOccupancy) -> bool:
        entry = db.get(BayEvent, interval.entry_event_id)
        order_id = entry.work_order_id if entry is not None else None
        # Номер одинаков целиком (первые 6 знаков) - это та же машина, даже если за день у неё
        # завели второй заказ-наряд (2026-12-07: СЦН0003137 в 11:02, СЦН0003201 в 12:53, номер
        # О942ТВ777 тот же, и заезды не склеились). Заказ-наряд решает, только когда номера
        # различаются.
        if interval.plate and event.plate and interval.plate[:6] == event.plate[:6]:
            return True
        if event.work_order_id is not None and order_id is not None:
            return order_id == event.work_order_id  # у обоих известен заказ-наряд: он и решает
        return plates_match(interval.plate, event.plate, SAME_DAY_PLATE_MATCH_MIN)

    prior = next((i for i in intervals if same_car(i)), None)
    if prior is None:
        return None
    if prior.ended_at is not None and prior.ended_at < day_start:
        # Выезд был в прошлые сутки: продолжаем только при том же номере (первые 6 знаков) или том
        # же заказ-наряде. Приблизительное совпадение номеров здесь не годится.
        entry = db.get(BayEvent, prior.entry_event_id)
        order_id = entry.work_order_id if entry is not None else None
        same_plate = bool(prior.plate and prior.plate[:6] == event.plate[:6])
        same_order = event.work_order_id is not None and order_id == event.work_order_id
        if not (same_plate or same_order):
            return None
    if (
        prior.started_at < day_start
        and db.scalars(
            select(BayOccupancy.id).where(
                BayOccupancy.bay_id == event.bay_id,
                BayOccupancy.started_at > prior.started_at,
                BayOccupancy.started_at <= event.occurred_at,
                BayOccupancy.id != prior.id,
            )
        ).first()
    ):
        return None  # заезд прошлых суток продолжаем, только если после него в боксе никого не было
    between = sorted(
        (
            other
            for other in intervals
            if other.id != prior.id and other.started_at > prior.started_at and not same_car(other)
        ),
        key=lambda other: other.started_at,
    )
    chain = [prior, *between]
    for index, other in enumerate(between, start=1):
        next_start = between[index].started_at if index < len(between) else event.occurred_at
        if _is_real_other_car(db, other, previous=chain[index - 1], next_start=next_start):
            return None  # между въездами была другая машина
    return prior


def _exit_by_plate_track(exit_event: BayEvent | None) -> bool:
    """Выезд зафиксирован, пока номер был виден (машина уехала вдаль), либо человеком вручную, а
    не по проверке кадром «номера нет» и не автозакрытием при потере связи с узлом."""
    note = exit_event.note or "" if exit_event is not None else ""
    return exit_event is not None and "номер не виден" not in note and OFFLINE_NOTE not in note


def _box_was_empty_around(
    db: Session, stay: BayOccupancy, previous: BayOccupancy, next_start: datetime
) -> bool:
    """До заезда бокс был пуст (прежняя машина уехала по треку номера, и до этой прошло не меньше
    EMPTY_BOX_MIN_GAP), и после её выезда (тоже по треку) - снова не меньше, до следующего
    въезда."""
    if previous.ended_at is None or stay.ended_at is None:
        return False
    if stay.ended_at - stay.started_at < EMPTY_BOX_MIN_STAY:
        return False
    previous_exit = db.get(BayEvent, previous.exit_event_id) if previous.exit_event_id else None
    stay_exit = db.get(BayEvent, stay.exit_event_id) if stay.exit_event_id else None
    return (
        _exit_by_plate_track(previous_exit)
        and _exit_by_plate_track(stay_exit)
        and stay.started_at - previous.ended_at >= EMPTY_BOX_MIN_GAP
        and next_start - stay.ended_at >= EMPTY_BOX_MIN_GAP
    )


def _is_real_other_car(
    db: Session, stay: BayOccupancy, *, previous: BayOccupancy, next_start: datetime
) -> bool:
    """Закрытый заезд - настоящая машина, а не ложное срабатывание: простоял достаточно и номер
    прочитан уверенно (при очень надёжном чтении на въезде плохо прочитанный выезд не мешает)."""
    entry = db.get(BayEvent, stay.entry_event_id)
    if entry is not None and MANUAL_PLATE_NOTE in (entry.note or ""):
        return True  # номер исправил человек: он видел эту машину, это не ложное срабатывание
    if _box_was_empty_around(db, stay, previous, next_start):
        return True
    exit_event = db.get(BayEvent, stay.exit_event_id) if stay.exit_event_id else None
    solid = _is_confident_read(entry) if entry is not None else False
    stayed = stay.ended_at - stay.started_at
    if stayed < OTHER_CAR_MIN_STAY and not (solid and stayed >= OTHER_CAR_SOLID_STAY):
        return False  # слишком коротко для настоящей машины
    return _confident(entry) and (_confident(exit_event) or solid)


def plateless_prior_interval(db: Session, event: BayEvent) -> BayOccupancy | None:
    """Закрытый заезд «без номера», который последним был в боксе, - если этот въезд тоже без номера
    и между ними не было машины с номером; иначе None."""
    if event.plate:
        return None
    last = db.scalars(
        select(BayOccupancy)
        .where(BayOccupancy.bay_id == event.bay_id, BayOccupancy.started_at <= event.occurred_at)
        .order_by(BayOccupancy.started_at.desc())
        .limit(1)
    ).first()
    if last is None or last.plate or last.ended_at is None:
        return None
    return last


# Въезд без номера, вид которого сильно отличается от прежней машины бокса, - другая машина, а не
# продолжение заезда. Порог низкий: тёмные машины между собой различаются плохо, поэтому отсекаем
# только явно разные (белая и тёмная). Сходство пишется в примечание каждого такого въезда - по
# этим цифрам порог можно уточнять.
APPEARANCE_DIFFERENT = 0.30
# Узел сам увидел смену машины (бокс освобождался, вид другой, номер не читается): такой въезд
# без номера - не возврат уехавшей и не продолжение заезда без номера (Camera/bay_tracker.py).
OTHER_CAR_MARK = "бокс освобождался, вид машины другой"


def appearance_similarity(first: list[float], second: list[float]) -> float:
    """Пересечение гистограмм: 1 - одинаковый вид, 0 - ничего общего."""
    return float(sum(min(a, b) for a, b in zip(first, second, strict=False)))


def _looks_like_another_car(db: Session, event: BayEvent) -> bool:
    """Въезд без номера: отпечаток сравнивается с въездом прежней (последней в боксе) машины.
    Результат дописывается в примечание; True - вид явно другой."""
    if event.plate or not event.appearance:
        return False
    prior = db.scalars(
        select(BayEvent)
        .join(BayOccupancy, BayOccupancy.entry_event_id == BayEvent.id)
        .where(
            BayOccupancy.bay_id == event.bay_id,
            BayOccupancy.started_at <= event.occurred_at,
            BayEvent.appearance.is_not(None),
        )
        .order_by(BayOccupancy.started_at.desc())
        .limit(1)
    ).first()
    if prior is None or not prior.appearance:
        return False
    similarity = appearance_similarity(event.appearance, prior.appearance)
    other = similarity < APPEARANCE_DIFFERENT
    mark = f"вид машины: сходство с прежней {similarity:.2f}" + (
        " - другая машина" if other else ""
    )
    event.note = f"{event.note}; {mark}" if event.note else mark
    return other


def _visited_other_bay(db: Session, event: BayEvent) -> bool:
    """Та же машина (номер) после выезда из ЭТОГО бокса побывала в другом боксе и теперь вернулась
    (2026-12-12: Tiguan Бокс 5 -> Бокс 1 -> Бокс 5). Это не ложный выезд, а новый заезд: в боксе
    заезд создаётся заново, и записи плана - отдельные."""
    if not event.plate:
        return False
    last_here = db.scalars(
        select(BayOccupancy)
        .where(
            BayOccupancy.bay_id == event.bay_id,
            BayOccupancy.started_at <= event.occurred_at,
            BayOccupancy.ended_at.is_not(None),
        )
        .order_by(BayOccupancy.started_at.desc())
        .limit(20)
    ).all()
    prior = next((i for i in last_here if i.plate and plates_match(i.plate, event.plate)), None)
    if prior is None or prior.ended_at is None:
        return False
    elsewhere = db.scalars(
        select(BayOccupancy)
        .join(Bay, Bay.id == BayOccupancy.bay_id)
        .where(
            BayOccupancy.bay_id != event.bay_id,
            Bay.kind != BAY_KIND_GATE,
            BayOccupancy.started_at >= prior.ended_at,
            BayOccupancy.started_at <= event.occurred_at,
        )
    ).all()
    return any(i.plate and plates_match(i.plate, event.plate) for i in elsewhere)


def _quick_reentry_exit(db: Session, bay_id: uuid.UUID, occurred_at: datetime) -> BayEvent | None:
    previous_exit = db.scalars(
        select(BayEvent)
        .where(
            BayEvent.bay_id == bay_id,
            BayEvent.event_type == EVENT_EXIT_CONFIRMED,
            BayEvent.occurred_at <= occurred_at,
        )
        .order_by(BayEvent.occurred_at.desc())
        .limit(1)
    ).first()
    if previous_exit is not None and occurred_at - previous_exit.occurred_at <= REENTRY_GRACE:
        return previous_exit
    return None


_CONSENSUS = re.compile(r"первые 6 символов: (\d+)%, кадров: (\d+)")
# Номер, считанный стабильно на многих кадрах, - реальная машина, а не мусорное чтение.
CONSENSUS_MIN_PERCENT = 80
CONSENSUS_MIN_FRAMES = 5


def _is_confident_read(event: BayEvent, min_percent: int = CONSENSUS_MIN_PERCENT) -> bool:
    match = _CONSENSUS.search(event.note or "")
    return bool(
        match and int(match.group(1)) >= min_percent and int(match.group(2)) >= CONSENSUS_MIN_FRAMES
    )


def _is_other_known_car(db: Session, event: BayEvent, last_exit: BayEvent) -> bool:
    """Въезд сразу после выезда - другая машина, а не возврат уехавшей: у номера другой
    заказ-наряд в базе либо номер стабильно считан на многих кадрах и отличается от уехавшего.
    Заказ-наряды есть не у всех машин, поэтому одного этого признака мало."""
    # Сравниваем с машиной, которую выезд закрыл (номер её заезда), а не с номером самого выезда:
    # у выезда он мог быть считан криво (2026-11-18: «С151АА11» вместо «С151СА99»).
    interval = db.scalars(
        select(BayOccupancy).where(BayOccupancy.exit_event_id == last_exit.id)
    ).first()
    prior_plate = (interval.plate if interval is not None else None) or last_exit.plate
    prior_order_id = _work_order_id_for_plate(db, prior_plate)
    if event.work_order_id is not None and prior_order_id is not None:
        if prior_order_id != event.work_order_id:
            return True
    if plates_match(event.plate, prior_plate):
        return False
    if _is_confident_read(event):
        return True
    # Номера сильно отличаются (совпало не больше половины из 6 знаков - не просто опечатка OCR) и
    # прочитан стабильно, пусть и не на 80%: тоже другая машина (2026-12-12, Бокс 2: С057АМ797
    # уехала, через 83 с заехала С056ЕР55 с чтением 87% - выезд первой ошибочно отменился).
    return clearly_different(event.plate, prior_plate) and _is_confident_read(
        event, DIFFERENT_CAR_MIN_PERCENT
    )


DIFFERENT_CAR_MIN_PERCENT = 70


def clearly_different(first: str | None, second: str | None) -> bool:
    if not first or not second or len(first) < 6 or len(second) < 6:
        return False
    return sum(x == y for x, y in zip(first[:6], second[:6], strict=True)) <= 3


def _is_noise_while_occupied(open_interval: BayOccupancy, event: BayEvent) -> bool:
    if event.ocr_confidence is not None and float(event.ocr_confidence) < OCCUPIED_NOISE_CONFIDENCE:
        return True
    return plates_match(open_interval.plate, event.plate)


def record_event(
    db: Session,
    bay_id: uuid.UUID,
    *,
    event_type: str,
    plate: str | None = None,
    ocr_confidence=None,
    occurred_at: datetime | None = None,
    note: str | None = None,
    snapshot_base64: str | None = None,
    source: str = "auto",
    needs_review: bool = False,
    actor_name: str | None = None,
    skip_rules: bool = False,
    appearance: list[float] | None = None,
) -> BayEvent:
    """skip_rules: автоматический въезд не проверяется на «шум»/возврат прежней машины (его создал
    сам сервер: в боксе другая машина)."""
    if event_type not in EVENT_TYPES:
        raise InvalidEvent(f"Unknown event_type: {event_type}")
    bay = get_bay(db, bay_id)
    image = _decode_image(snapshot_base64)
    if source == "manual":
        # Ручной ввод: время события обязательно и не должно ломать порядок въезд/выезд.
        if occurred_at is None:
            raise InvalidEvent("Укажите время события")
        _check_manual_event_time(db, bay.id, event_type, normalize_plate(plate), occurred_at)
    occurred_at = occurred_at or datetime.now(UTC)
    now = datetime.now(UTC)
    if (
        source == "auto"
        and occurred_at.tzinfo is not None
        and occurred_at > now + FUTURE_EVENT_TOLERANCE
    ):
        ahead = occurred_at - now
        hours, rest = divmod(int(ahead.total_seconds()), 3600)
        warning = (
            f"время события было на {hours} ч {rest // 60} мин впереди сервера (часы ПК узла): "
            "принято время получения"
        )
        note = f"{note}; {warning}" if note else warning
        logger.warning("bay_event_from_the_future", bay_id=str(bay.id), ahead_sec=ahead.seconds)
        occurred_at = now

    event = BayEvent(
        id=uuid.uuid4(),
        bay_id=bay.id,
        event_type=event_type,
        occurred_at=occurred_at,
        plate=normalize_plate(plate),
        ocr_confidence=ocr_confidence,
        note=note,
        source=source,
        created_by_name=actor_name if source == "manual" else None,
        appearance=appearance or None,
        review_status=(
            "confirmed" if source == "manual" else REVIEW_NEEDS if needs_review else "auto"
        ),
    )
    skip_interval = False
    if event_type == EVENT_ENTRY_CONFIRMED:
        matched = _match_known_plate(db, event.plate)
        event.work_order_id = matched["work_order_id"] if matched else None
        if matched is not None and matched["plate"] != event.plate:
            # Нашли заказ-наряд по номеру, где не хватало знака: в заезде ставим номер из ЗН.
            mark = (
                f"номер уточнён по заказ-наряду {matched['work_order_number']}: "
                f"камера прочитала {event.plate}"
            )
            event.note = f"{event.note}; {mark}" if event.note else mark
            event.plate = matched["plate"]
        # Только автоматические события: ручной ввод оператора всегда считается.
        if source == "auto" and not skip_rules:
            open_now = db.scalars(
                select(BayOccupancy)
                .where(BayOccupancy.bay_id == bay.id, BayOccupancy.ended_at.is_(None))
                .order_by(BayOccupancy.started_at.desc())
                .limit(1)
            ).first()
            reason = None
            # Машина ездила в другой бокс и вернулась: это новый заезд здесь, а не ложный выезд.
            moved = open_now is None and (
                _visited_other_bay(db, event)
                or _looks_like_another_car(db, event)
                or OTHER_CAR_MARK in (event.note or "")
            )
            if open_now is None and not moved and same_car_interval(db, event) is not None:
                reason = SAME_CAR_NOTE
            elif open_now is None and not moved and plateless_prior_interval(db, event) is not None:
                reason = SAME_PLATELESS_NOTE
            elif open_now is None:
                last_exit = None if moved else _quick_reentry_exit(db, bay.id, occurred_at)
                # Въезд с номером, которому в базе соответствует ДРУГОЙ заказ-наряд, - это новая
                # машина, а не возврат уехавшей (2026-11-18: Audi уехала, через минуту заехал
                # Ford, и выезд Audi был ошибочно отменён).
                if last_exit is not None and not _is_other_known_car(db, event, last_exit):
                    reason = REENTRY_NOTE
            elif _is_noise_while_occupied(open_now, event):
                reason = OCCUPIED_NOTE
            if reason:
                skip_interval = True
                event.note = f"{event.note}; {reason}" if event.note else reason
    if image is not None:
        path = _event_path(bay.id, event.id)
        if _upload(db, bay.id, path, image, overwrite=False):
            event.snapshot_path = path
    db.add(event)
    db.flush()

    if event_type == EVENT_ENTRY_CONFIRMED:
        if not skip_interval:
            _open_interval(db, event, pair_with_exit=source == "manual")
    elif event_type == EVENT_EXIT_CONFIRMED:
        _close_interval(db, event)
    db.commit()
    db.refresh(event)
    return event


def _fmt_local(moment: datetime) -> str:
    return moment.astimezone(SHOP_TZ).strftime("%d.%m %H:%M")


def _orphan_exit_after(
    db: Session, bay_id: uuid.UUID, moment: datetime, plate: str | None
) -> BayEvent | None:
    """Ближайший после `moment` выезд бокса, у которого нет въезда (заезда), если между ними нет
    другого въезда и номера не противоречат друг другу."""
    exits = db.scalars(
        select(BayEvent)
        .where(
            BayEvent.bay_id == bay_id,
            BayEvent.event_type == EVENT_EXIT_CONFIRMED,
            BayEvent.occurred_at > moment,
            ~select(BayOccupancy.id).where(BayOccupancy.exit_event_id == BayEvent.id).exists(),
        )
        .order_by(BayEvent.occurred_at)
    ).all()
    for candidate in exits:
        next_entry = db.scalars(
            select(BayEvent.id).where(
                BayEvent.bay_id == bay_id,
                BayEvent.event_type == EVENT_ENTRY_CONFIRMED,
                BayEvent.occurred_at > moment,
                BayEvent.occurred_at < candidate.occurred_at,
            )
        ).first()
        if next_entry is not None:
            return None  # между ними чужой въезд: этот выезд - не наш
        if plate and candidate.plate and not plates_match(plate, candidate.plate):
            return None
        return candidate
    return None


def _check_manual_event_time(
    db: Session, bay_id: uuid.UUID, event_type: str, plate: str | None, moment: datetime
) -> None:
    """Время ручного события: не в будущем, выезд не раньше въезда, въезд не позже уже
    записанного выезда и не посреди чужого заезда."""
    if moment > datetime.now(UTC):
        raise InvalidEvent("Время события не может быть в будущем")
    if event_type == EVENT_EXIT_CONFIRMED:
        interval = db.scalars(
            select(BayOccupancy)
            .where(BayOccupancy.bay_id == bay_id, BayOccupancy.ended_at.is_(None))
            .order_by(BayOccupancy.started_at.desc())
            .limit(1)
        ).first()
        if interval is not None and moment < interval.started_at:
            raise InvalidEvent(
                f"Выезд не может быть раньше въезда ({_fmt_local(interval.started_at)})"
            )
        return
    if event_type != EVENT_ENTRY_CONFIRMED:
        return
    inside = db.scalars(
        select(BayOccupancy).where(
            BayOccupancy.bay_id == bay_id,
            BayOccupancy.started_at < moment,
            BayOccupancy.ended_at.is_not(None),
            BayOccupancy.ended_at > moment,
        )
    ).first()
    if inside is not None:
        raise InvalidEvent(
            f"В это время бокс был занят: заезд с {_fmt_local(inside.started_at)} "
            f"по {_fmt_local(inside.ended_at)}"
        )
    # Выезд этой же машины уже записан (без въезда), а въезд указан позже него.
    if plate:
        earlier_exit = db.scalars(
            select(BayEvent)
            .where(
                BayEvent.bay_id == bay_id,
                BayEvent.event_type == EVENT_EXIT_CONFIRMED,
                BayEvent.occurred_at <= moment,
                ~select(BayOccupancy.id).where(BayOccupancy.exit_event_id == BayEvent.id).exists(),
            )
            .order_by(BayEvent.occurred_at.desc())
            .limit(1)
        ).first()
        if earlier_exit is not None and plates_match(plate, earlier_exit.plate):
            between = db.scalars(
                select(BayEvent.id).where(
                    BayEvent.bay_id == bay_id,
                    BayEvent.event_type == EVENT_ENTRY_CONFIRMED,
                    BayEvent.occurred_at > earlier_exit.occurred_at,
                    BayEvent.occurred_at <= moment,
                )
            ).first()
            if between is None:
                raise InvalidEvent(
                    "Въезд не может быть позже выезда: выезд этой машины уже записан "
                    f"в {_fmt_local(earlier_exit.occurred_at)}"
                )


def _open_interval(db: Session, event: BayEvent, *, pair_with_exit: bool = False) -> None:
    review = event.review_status
    if pair_with_exit:
        # Ручной въезд за уже записанным выездом (машина «уехала» без въезда): заезд сразу закрыт.
        orphan = _orphan_exit_after(db, event.bay_id, event.occurred_at, event.plate)
        if orphan is not None:
            db.add(
                BayOccupancy(
                    bay_id=event.bay_id,
                    plate=event.plate or orphan.plate,
                    started_at=event.occurred_at,
                    entry_event_id=event.id,
                    ended_at=orphan.occurred_at,
                    exit_event_id=orphan.id,
                    review_status=review,
                )
            )
            return
    still_open = db.scalars(
        select(BayOccupancy).where(
            BayOccupancy.bay_id == event.bay_id, BayOccupancy.ended_at.is_(None)
        )
    ).all()
    if still_open:
        # Второй въезд, пока предыдущий не закрыт: не гадаем, отправляем на проверку.
        for interval in still_open:
            interval.review_status = REVIEW_NEEDS
        review = REVIEW_NEEDS
    db.add(
        BayOccupancy(
            bay_id=event.bay_id,
            plate=event.plate,
            started_at=event.occurred_at,
            entry_event_id=event.id,
            review_status=review,
        )
    )


def _close_interval(db: Session, event: BayEvent) -> None:
    interval = db.scalars(
        select(BayOccupancy)
        .where(BayOccupancy.bay_id == event.bay_id, BayOccupancy.ended_at.is_(None))
        .order_by(BayOccupancy.started_at.desc())
        .limit(1)
    ).first()
    if interval is None:
        return  # выезд без открытого интервала: остаётся в журнале для разбора
    interval.ended_at = event.occurred_at
    interval.exit_event_id = event.id


def get_event(db: Session, event_id: uuid.UUID) -> BayEvent | None:
    return db.get(BayEvent, event_id)


def list_history(
    db: Session,
    *,
    bay_id: uuid.UUID | None = None,
    workshop_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    job_id: uuid.UUID | None = None,
    work_order_id: uuid.UUID | None = None,
) -> list[dict]:
    """Заезды (интервалы занятости) за дни [date_from, date_to] по времени цеха, свежие первыми.

    День определяется по началу заезда; заезд, который ещё идёт, считается до «сейчас».
    С job_id - заезды, связанные с этой записью планировщика (кнопка «Фото» в записи), за любые дни.
    С work_order_id - заезды, привязанные к этому ЗН (кнопка «Фото» в карточке ЗН), за любые дни:
    те же, что составляют «Время в цеху» ЗН.
    """
    query = (
        select(BayOccupancy, Bay)
        .join(Bay, Bay.id == BayOccupancy.bay_id)
        .order_by(BayOccupancy.started_at.desc())
        .limit(HISTORY_LIMIT)
    )
    if job_id is not None:
        query = query.where(BayOccupancy.workshop_job_id == job_id)
    elif work_order_id is not None:
        query = query.where(
            BayOccupancy.entry_event_id.in_(
                select(BayEvent.id).where(BayEvent.work_order_id == work_order_id)
            )
        )
    else:
        if date_from is None or date_to is None:
            raise ValueError("date_from and date_to are required without job_id/work_order_id")
        start = datetime.combine(date_from, time.min, tzinfo=SHOP_TZ)
        end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=SHOP_TZ)
        query = query.where(BayOccupancy.started_at >= start, BayOccupancy.started_at < end)
    if bay_id is not None:
        query = query.where(Bay.id == bay_id)
    if workshop_id is not None:
        query = query.where(Bay.workshop_id == workshop_id)
    now = datetime.now(UTC)
    return [history_item(db, interval, bay, now) for interval, bay in db.execute(query).all()]


# Въезд, закрывший заезд без выезда, начинается в тот же момент (допуск - сдвиги времени).
CLOSING_ENTRY_TOLERANCE = timedelta(seconds=60)


def _closing_entry_event(db: Session, interval: BayOccupancy) -> BayEvent | None:
    """Въезд следующей машины, которым закрыт заезд без события выезда; None - такого нет."""
    assert interval.ended_at is not None
    following = db.scalars(
        select(BayOccupancy)
        .where(
            BayOccupancy.bay_id == interval.bay_id,
            BayOccupancy.id != interval.id,
            BayOccupancy.started_at >= interval.ended_at - CLOSING_ENTRY_TOLERANCE,
            BayOccupancy.started_at <= interval.ended_at + CLOSING_ENTRY_TOLERANCE,
        )
        .order_by(BayOccupancy.started_at)
        .limit(1)
    ).first()
    return db.get(BayEvent, following.entry_event_id) if following is not None else None


def history_item(
    db: Session, interval: BayOccupancy, bay: Bay, now: datetime | None = None
) -> dict:
    now = now or datetime.now(UTC)
    entry = db.get(BayEvent, interval.entry_event_id)
    exit_event = db.get(BayEvent, interval.exit_event_id) if interval.exit_event_id else None
    exit_inferred = False
    if exit_event is None and interval.ended_at is not None:
        # Заезд закрыт без выезда (машина без номера закрывается въездом другой машины): кадр
        # «выезда» - кадр этого въезда, он и закрыл заезд (2026-12-12, Бокс 5).
        exit_event = _closing_entry_event(db, interval)
        exit_inferred = exit_event is not None
    work_order = db.get(WorkOrder, entry.work_order_id) if entry and entry.work_order_id else None
    finished = interval.ended_at or now
    return {
        "id": interval.id,
        "bay_id": bay.id,
        "bay_name": bay.name,
        "plate": interval.plate,
        "no_plate": bool(entry and entry.note and NO_PLATE_NOTE in entry.note),
        "workshop_job_id": interval.workshop_job_id,
        "started_at": interval.started_at,
        "ended_at": interval.ended_at,
        "duration_seconds": max(int((finished - interval.started_at).total_seconds()), 0),
        "review_status": interval.review_status,
        "entry": event_out(entry),
        "exit": event_out(exit_event),
        "exit_inferred": exit_inferred,
        "work_order_id": work_order.id if work_order else None,
        "work_order_number": work_order.external_number if work_order else None,
    }


# ---- последний кадр бокса (раз в минуту) --------------------------------------------------------


def set_latest_frame(db: Session, bay_id: uuid.UUID, snapshot_base64: str) -> None:
    bay = get_bay(db, bay_id)
    image = _decode_image(snapshot_base64)
    if image is None:
        raise InvalidEvent("snapshot_base64 is empty")
    frame = db.get(BayLatestFrame, bay.id)
    if frame is None:
        db.add(BayLatestFrame(bay_id=bay.id, image=image, captured_at=datetime.now(UTC)))
    else:
        frame.image = image
        frame.captured_at = datetime.now(UTC)
    db.commit()


def get_latest_frame(db: Session, bay_id: uuid.UUID) -> BayLatestFrame | None:
    return db.get(BayLatestFrame, bay_id)


# ---- «получить кадр сейчас» --------------------------------------------------


def request_snapshot(db: Session, bay_id: uuid.UUID) -> BaySnapshotRequest:
    """Создаёт запрос кадра; уже ожидающий свежий запрос бокса переиспользуется."""
    bay = get_bay(db, bay_id)
    expire_stale_requests(db)
    existing = db.scalars(
        select(BaySnapshotRequest).where(
            BaySnapshotRequest.bay_id == bay.id, BaySnapshotRequest.status == SNAPSHOT_PENDING
        )
    ).first()
    if existing is not None:
        return existing
    request = BaySnapshotRequest(bay_id=bay.id)
    db.add(request)
    db.commit()
    db.refresh(request)
    return request


def expire_stale_requests(db: Session, now: datetime | None = None) -> None:
    cutoff = (now or datetime.now(UTC)) - SNAPSHOT_REQUEST_TTL
    for request in db.scalars(
        select(BaySnapshotRequest).where(
            BaySnapshotRequest.status == SNAPSHOT_PENDING, BaySnapshotRequest.requested_at < cutoff
        )
    ):
        request.status = SNAPSHOT_FAILED
        request.completed_at = datetime.now(UTC)
    db.commit()


def pending_requests(db: Session) -> list[tuple[BaySnapshotRequest, Bay]]:
    expire_stale_requests(db)
    rows = db.execute(
        select(BaySnapshotRequest, Bay)
        .join(Bay, Bay.id == BaySnapshotRequest.bay_id)
        .where(BaySnapshotRequest.status == SNAPSHOT_PENDING)
        .order_by(BaySnapshotRequest.requested_at)
    ).all()
    return [(r, b) for r, b in rows]


def get_request(db: Session, request_id: uuid.UUID) -> BaySnapshotRequest:
    request = db.get(BaySnapshotRequest, request_id)
    if request is None:
        raise SnapshotRequestNotFound(str(request_id))
    return request


def complete_request(
    db: Session, request_id: uuid.UUID, *, snapshot_base64: str | None, failed: bool
) -> BaySnapshotRequest:
    request = get_request(db, request_id)
    image = _decode_image(snapshot_base64)
    request.completed_at = datetime.now(UTC)
    if failed or image is None:
        request.status = SNAPSHOT_FAILED
    else:
        # Only the latest live frame of a bay is worth keeping.
        for older in db.scalars(
            select(BaySnapshotRequest).where(
                BaySnapshotRequest.bay_id == request.bay_id,
                BaySnapshotRequest.id != request.id,
                BaySnapshotRequest.image.is_not(None),
            )
        ):
            older.image = None
        request.image = image
        request.status = SNAPSHOT_DONE
    db.commit()
    db.refresh(request)
    return request
