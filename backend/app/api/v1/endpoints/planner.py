"""Planner (Слесарный/Кузовной цех) - see services/planner_service.py.

Same bearer-token protection as the rest of the API. The acting user for
audit logging comes from X-Actor-User-Id/X-Actor-Name headers, set by the
Next.js proxy from the caller's own session cookie (see
frontend/app/api/planner/*/route.ts) - the backend has no session of its
own, same trust boundary as everywhere else here (see endpoints/admin.py).
"""

import uuid
from datetime import date
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import verify_api_token
from app.core.config import get_settings
from app.db.session import get_db
from app.models.bay import BayIssue, BayOccupancy
from app.models.body_car import BodyCar
from app.models.employee import Employee
from app.models.planner_day_master import PlannerDayMaster
from app.models.workshop import Workshop
from app.models.workshop_job import WorkshopJob
from app.schemas.planner import (
    AutoMatchResult,
    BodyCarOut,
    BodyCarStageOut,
    BodyCarWrite,
    DayMasterOut,
    DayMasterWrite,
    WorkOrderSearchResult,
    WorkshopJobOut,
    WorkshopJobWrite,
)
from app.services import planner_service
from app.services.fivesystems_client import FiveSystemsError, lookup_work_order_by_plate
from app.services.planner_service import VIDEO_CONTROL_ACTOR, NotFoundError, SchedulingError
from app.services.role_permissions import (
    FLAG_PLANNER_ANY_STATUS_ORDERS,
    FLAG_VIDEO_JOBS_MANAGE,
    user_has_flag,
)
from app.services.settings_service import get_app_settings

router = APIRouter(prefix="/planner", tags=["planner"], dependencies=[Depends(verify_api_token)])


def actor(
    x_actor_user_id: str | None = Header(default=None),
    # percent-encoded by the Next.js proxy (see frontend/lib/planner-actor.ts) -
    # raw header VALUES are ASCII/Latin-1-only in both the Fetch API and
    # httpx, and actor names here are routinely Cyrillic.
    x_actor_name: str | None = Header(default=None),
) -> tuple[uuid.UUID | None, str]:
    user_id = None
    if x_actor_user_id:
        try:
            user_id = uuid.UUID(x_actor_user_id)
        except ValueError:
            user_id = None
    return user_id, unquote(x_actor_name) if x_actor_name else "Неизвестно"


@router.post("/auto-match", response_model=AutoMatchResult)
def run_auto_match(db: Session = Depends(get_db)) -> AutoMatchResult:
    """ "Выполнить сейчас" button in Settings - same matching logic the
    background relay runs periodically (see services/planner_match_relay.py),
    triggered on demand instead of waiting for the next scheduled pass."""
    stats = planner_service.auto_match_planner_records(db)
    return AutoMatchResult(processed=stats.processed, matched=stats.matched)


@router.get("/work-orders/search", response_model=list[WorkOrderSearchResult])
def search_work_orders(
    q: str,
    db: Session = Depends(get_db),
    who: tuple[uuid.UUID | None, str] = Depends(actor),
) -> list[WorkOrderSearchResult]:
    if not q or len(q.strip()) < 2:
        return []
    # Роль с галкой «ЗН в любом статусе» (Админ и Управляющий по умолчанию) видит и закрытые.
    exclude_closed = get_app_settings(
        db
    ).planner_search_exclude_closed_orders and not user_has_flag(
        db, who[0], FLAG_PLANNER_ANY_STATUS_ORDERS
    )
    return [
        WorkOrderSearchResult.model_validate(w)
        for w in planner_service.search_work_orders(db, q.strip(), exclude_closed=exclude_closed)
    ]


@router.get("/work-orders/lookup-by-plate", response_model=WorkOrderSearchResult)
def lookup_work_order_by_plate_endpoint(
    plate: str,
    db: Session = Depends(get_db),
    who: tuple[uuid.UUID | None, str] = Depends(actor),
) -> WorkOrderSearchResult:
    """Live lookup against 5Systems for a work order not yet in our own DB -
    see services/fivesystems_client.py's module docstring for why this
    exists and what it can/can't find. On a hit, creates (or reuses) a
    minimal WorkOrder row so the Planner's usual "attach to a ЗН" flow
    works unchanged from here on.

    When the ЗН already existed (not a fresh stub - see
    get_or_create_stub_work_order's `inserted` flag), any Planner record
    already linked to it gets its car/VIN/client/phone (+ this lookup's
    plate) refreshed from the ЗН's own data - see
    planner_service.sync_planner_records_from_work_order.

    Gated behind two independent switches - both must be on: the env var
    (is this integration even configured on this deployment - credentials,
    requires a redeploy to change) and AppSettings.fivesystems_api_enabled
    (a runtime on/off switch staff can flip from the product's own Settings
    page, no deploy needed - see models/app_settings.py)."""
    settings = get_settings()
    if not settings.enable_fivesystems_lookup or not get_app_settings(db).fivesystems_api_enabled:
        raise HTTPException(status_code=503, detail="5Systems lookup is not enabled")
    if not plate or not plate.strip():
        raise HTTPException(status_code=422, detail="plate is required")

    try:
        result = lookup_work_order_by_plate(plate.strip())
    except FiveSystemsError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if result is None:
        raise HTTPException(
            status_code=404, detail="Открытый заказ-наряд с таким номером не найден"
        )

    work_order, inserted = planner_service.get_or_create_stub_work_order(db, result)
    # The freshly looked-up phone (see fivesystems_client's /exr/{user_id}
    # call) takes priority over whatever's already on the ЗН row - falls
    # back to it only when this lookup didn't find a user_id/phone at all.
    phone = result.phone or work_order.phone
    if not inserted:
        planner_service.sync_planner_records_from_work_order(
            db, work_order, result.plate, phone, actor_user_id=who[0], actor_name=who[1]
        )
    response = WorkOrderSearchResult.model_validate(work_order)
    # Never written to WorkOrder.phone itself (see
    # get_or_create_stub_work_order) - only the response the Planner
    # dialog auto-fills from carries it, same reasoning as the sync above.
    response.phone = phone
    return response


# ---- Слесарный --------------------------------------------------------------


def _video_job_ids(db: Session, job_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Записи, с которыми связан заезд видеоконтроля (создал её видеоконтроль или привязался)."""
    if not job_ids:
        return set()
    return set(
        db.scalars(
            select(BayOccupancy.workshop_job_id).where(BayOccupancy.workshop_job_id.in_(job_ids))
        )
    )


def _error_issues(db: Session, job_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[uuid.UUID, bool]]:
    """Строки листа «Ошибки» по записям: id записи -> (id строки, открыта ли она). Открытая строка
    важнее исправленной; из исправленных - последняя."""
    if not job_ids:
        return {}
    rows = db.execute(
        select(BayOccupancy.workshop_job_id, BayIssue.id, BayIssue.resolved_at, BayIssue.created_at)
        .join(BayIssue, BayIssue.occupancy_id == BayOccupancy.id)
        .where(BayOccupancy.workshop_job_id.in_(job_ids))
        .order_by(BayIssue.created_at)
    )
    found: dict[uuid.UUID, tuple[uuid.UUID, bool]] = {}
    for job_id, issue_id, resolved_at, _created in rows:
        is_open = resolved_at is None
        previous = found.get(job_id)
        if previous is None or is_open or not previous[1]:
            found[job_id] = (issue_id, is_open)
    return found


def _job_out(
    db: Session,
    job: WorkshopJob,
    video_job_ids: set[uuid.UUID] | None = None,
    error_issues: dict[uuid.UUID, tuple[uuid.UUID, bool]] | None = None,
) -> WorkshopJobOut:
    work_order = planner_service.work_order_lookup(
        db, {job.work_order_id} if job.work_order_id else set()
    ).get(job.work_order_id)
    status_row = planner_service.status_lookup(db, {job.status_id} if job.status_id else set()).get(
        job.status_id
    )
    employee = planner_service.employee_lookup(
        db, {job.employee_id} if job.employee_id else set()
    ).get(job.employee_id)
    creator = planner_service.user_lookup(
        db, {job.created_by_id} if job.created_by_id else set()
    ).get(job.created_by_id)
    created_by_name = (
        creator.full_name
        if creator
        else (
            planner_service.audit_creator_name(db, "workshop_job", job.id)
            if job.created_by_id is None
            else None
        )
    )
    issues = error_issues if error_issues is not None else _error_issues(db, [job.id])
    issue = issues.get(job.id)
    return WorkshopJobOut(
        id=job.id,
        workshop_id=job.workshop_id,
        work_order_id=job.work_order_id,
        work_order_number=work_order.external_number if work_order else None,
        work_order_status=work_order.status if work_order else None,
        amount=work_order.amount if work_order else None,
        car_description=job.car_description,
        vin=job.vin,
        plate=job.plate,
        client_name=job.client_name,
        phone=job.phone,
        work_description=job.work_description,
        job_date=job.job_date,
        post_number=job.post_number,
        start_time=job.start_time,
        end_time=job.end_time,
        norm_hours=job.norm_hours,
        status_id=job.status_id,
        status_name=status_row.name if status_row else None,
        status_color=status_row.color if status_row else None,
        employee_id=job.employee_id,
        employee_name=employee.full_name if employee else None,
        created_at=job.created_at,
        created_by_name=created_by_name,
        auto_created=created_by_name == VIDEO_CONTROL_ACTOR,
        has_video=job.id
        in (video_job_ids if video_job_ids is not None else _video_job_ids(db, [job.id])),
        has_error=issue is not None and issue[1],
        error_fixed=issue is not None and not issue[1],
        error_issue_id=issue[0] if issue else None,
    )


@router.get("/workshops/{workshop_id}/jobs", response_model=list[WorkshopJobOut])
def list_jobs(
    workshop_id: uuid.UUID, date_from: date, date_to: date, db: Session = Depends(get_db)
) -> list[WorkshopJobOut]:
    jobs = planner_service.list_workshop_jobs(db, workshop_id, date_from=date_from, date_to=date_to)
    video_ids = _video_job_ids(db, [j.id for j in jobs])
    error_issues = _error_issues(db, [j.id for j in jobs])
    return [_job_out(db, j, video_ids, error_issues) for j in jobs]


def _is_master_receiver(specialty: str) -> bool:
    return specialty.strip().lower().replace("ё", "е") == "мастер приемщик"


@router.get("/workshops/{workshop_id}/day-masters", response_model=list[DayMasterOut])
def list_day_masters(
    workshop_id: uuid.UUID, date_from: date, date_to: date, db: Session = Depends(get_db)
) -> list[DayMasterOut]:
    """Мастера-приёмщики по дням цеха за период (дни без выбора в ответ не попадают)."""
    rows = db.scalars(
        select(PlannerDayMaster).where(
            PlannerDayMaster.workshop_id == workshop_id,
            PlannerDayMaster.day >= date_from,
            PlannerDayMaster.day <= date_to,
            PlannerDayMaster.employee_id.is_not(None),
        )
    )
    return [DayMasterOut.model_validate(row) for row in rows]


@router.put("/workshops/{workshop_id}/day-masters", response_model=DayMasterOut)
def set_day_master(
    workshop_id: uuid.UUID,
    payload: DayMasterWrite,
    db: Session = Depends(get_db),
    who: tuple[uuid.UUID | None, str] = Depends(actor),
) -> DayMasterOut:
    """Выбрать (или снять, employee_id = null) мастера-приёмщика дня. Выбрать можно только
    сотрудника с ролью «Мастер приёмщик» этого цеха."""
    if db.get(Workshop, workshop_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Цех не найден")
    if payload.employee_id is not None:
        employee = db.get(Employee, payload.employee_id)
        if employee is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Сотрудник не найден")
        if not _is_master_receiver(employee.specialty):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Выбрать можно только сотрудника с ролью «Мастер приёмщик»",
            )
        if employee.workshop_id != workshop_id:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Этот мастер-приёмщик закреплён за другим цехом",
            )
    row = db.scalars(
        select(PlannerDayMaster).where(
            PlannerDayMaster.workshop_id == workshop_id, PlannerDayMaster.day == payload.day
        )
    ).first()
    if row is None:
        row = PlannerDayMaster(workshop_id=workshop_id, day=payload.day)
        db.add(row)
    row.employee_id = payload.employee_id
    row.updated_by_name = who[1]
    db.commit()
    db.refresh(row)
    return DayMasterOut.model_validate(row)


@router.post(
    "/workshops/{workshop_id}/jobs",
    response_model=WorkshopJobOut,
    status_code=status.HTTP_201_CREATED,
)
def create_job(
    workshop_id: uuid.UUID,
    payload: WorkshopJobWrite,
    db: Session = Depends(get_db),
    who: tuple[uuid.UUID | None, str] = Depends(actor),
) -> WorkshopJobOut:
    try:
        job = planner_service.create_workshop_job(
            db, workshop_id, payload, actor_user_id=who[0], actor_name=who[1]
        )
    except SchedulingError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _job_out(db, job)


def _is_video_job(db: Session, job_id: uuid.UUID) -> bool:
    """Запись создала камера (видеоконтроль), а не человек."""
    creator = planner_service.audit_creator_name(db, planner_service.ENTITY_WORKSHOP_JOB, job_id)
    return creator == VIDEO_CONTROL_ACTOR


@router.put("/jobs/{job_id}", response_model=WorkshopJobOut)
def update_job(
    job_id: uuid.UUID,
    payload: WorkshopJobWrite,
    db: Session = Depends(get_db),
    who: tuple[uuid.UUID | None, str] = Depends(actor),
) -> WorkshopJobOut:
    existing = db.get(WorkshopJob, job_id)
    if (
        existing is not None
        and (
            (existing.job_date, existing.post_number, existing.start_time, existing.end_time)
            != (payload.job_date, payload.post_number, payload.start_time, payload.end_time)
        )
        and _is_video_job(db, job_id)
        and not user_has_flag(db, who[0], FLAG_VIDEO_JOBS_MANAGE)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Запись создана видеоконтролем: пост, дату и время в ней менять нельзя",
        )
    try:
        job = planner_service.update_workshop_job(
            db, job_id, payload, actor_user_id=who[0], actor_name=who[1]
        )
    except SchedulingError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _job_out(db, job)


@router.delete("/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_job(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    who: tuple[uuid.UUID | None, str] = Depends(actor),
) -> None:
    if _is_video_job(db, job_id) and not user_has_flag(db, who[0], FLAG_VIDEO_JOBS_MANAGE):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Запись создана видеоконтролем: удалять её могут только Админ и Управляющий",
        )
    try:
        planner_service.delete_workshop_job(db, job_id, actor_user_id=who[0], actor_name=who[1])
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


# ---- Кузовной -----------------------------------------------------------


def _car_out(db: Session, car: BodyCar) -> BodyCarOut:
    work_order = planner_service.work_order_lookup(
        db, {car.work_order_id} if car.work_order_id else set()
    ).get(car.work_order_id)
    employees = planner_service.employee_lookup(
        db, {s.employee_id for s in car.stages if s.employee_id}
    )
    creator = planner_service.user_lookup(
        db, {car.created_by_id} if car.created_by_id else set()
    ).get(car.created_by_id)
    return BodyCarOut(
        id=car.id,
        workshop_id=car.workshop_id,
        work_order_id=car.work_order_id,
        work_order_number=work_order.external_number if work_order else None,
        work_order_status=work_order.status if work_order else None,
        repair_type=work_order.repair_type if work_order else None,
        is_internal=work_order.is_internal if work_order else False,
        amount=work_order.amount if work_order else None,
        car_description=car.car_description,
        vin=car.vin,
        plate=car.plate,
        client_name=car.client_name,
        phone=car.phone,
        work_description=car.work_description,
        color=car.color,
        status=car.status,
        on_site=car.on_site,
        stages=[
            BodyCarStageOut(
                id=s.id,
                stage_name=s.stage_name,
                note=s.note,
                start_date=s.start_date,
                end_date=s.end_date,
                employee_id=s.employee_id,
                employee_name=employees[s.employee_id].full_name
                if s.employee_id in employees
                else None,
            )
            for s in car.stages
        ],
        created_at=car.created_at,
        created_by_name=creator.full_name if creator else None,
    )


@router.get("/workshops/{workshop_id}/cars", response_model=list[BodyCarOut])
def list_cars(workshop_id: uuid.UUID, db: Session = Depends(get_db)) -> list[BodyCarOut]:
    return [_car_out(db, c) for c in planner_service.list_body_cars(db, workshop_id)]


@router.post(
    "/workshops/{workshop_id}/cars", response_model=BodyCarOut, status_code=status.HTTP_201_CREATED
)
def create_car(
    workshop_id: uuid.UUID,
    payload: BodyCarWrite,
    db: Session = Depends(get_db),
    who: tuple[uuid.UUID | None, str] = Depends(actor),
) -> BodyCarOut:
    car = planner_service.create_body_car(
        db, workshop_id, payload, actor_user_id=who[0], actor_name=who[1]
    )
    return _car_out(db, car)


@router.put("/cars/{car_id}", response_model=BodyCarOut)
def update_car(
    car_id: uuid.UUID,
    payload: BodyCarWrite,
    db: Session = Depends(get_db),
    who: tuple[uuid.UUID | None, str] = Depends(actor),
) -> BodyCarOut:
    try:
        car = planner_service.update_body_car(
            db, car_id, payload, actor_user_id=who[0], actor_name=who[1]
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _car_out(db, car)


@router.delete("/cars/{car_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_car(
    car_id: uuid.UUID,
    db: Session = Depends(get_db),
    who: tuple[uuid.UUID | None, str] = Depends(actor),
) -> None:
    try:
        planner_service.delete_body_car(db, car_id, actor_user_id=who[0], actor_name=who[1])
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
