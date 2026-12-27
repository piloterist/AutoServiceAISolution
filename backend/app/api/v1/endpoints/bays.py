"""API листа «Боксы» и узла видеоконтроля на площадке - see services/bay_service.py.

Тот же bearer-токен, что и у остального API (см. endpoints/settings.py). Узел на
площадке ходит сюда исходящим HTTPS: отправляет события и снимки, раз в несколько
секунд спрашивает, не нужен ли кадр (`/snapshot-requests/pending`).
"""

import base64
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from urllib.parse import unquote

import structlog
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import verify_api_token
from app.api.v1.endpoints.planner import actor
from app.db.session import get_db
from app.models.bay import (
    BAY_KIND_GATE,
    EVENT_ENTRY_CONFIRMED,
    EVENT_EXIT_CONFIRMED,
    EVENT_PLATE_FOUND,
    SNAPSHOT_DONE,
    Bay,
    BayOccupancy,
    BaySnapshotRequest,
)
from app.schemas.bays import (
    BayCreate,
    BayEventCreate,
    BayEventOut,
    BayHistoryItem,
    BayHistoryResponse,
    BayIssueResolveIn,
    BayIssuesResponse,
    BayIssueSummary,
    BayIssueWorkOrderIn,
    BaysResponse,
    BayStayPlateIn,
    BayUpdate,
    GateStayCreate,
    GateStayExit,
    GateStayOut,
    GateStaysResponse,
    GateStayUpdate,
    HeartbeatIn,
    KnownPlatesResponse,
    LatestFrameIn,
    OtherCarIn,
    PendingSnapshotRequestsResponse,
    SnapshotRequestOut,
    SnapshotResult,
)
from app.schemas.planner import WorkOrderSearchResult
from app.services import bay_planner, bay_service, gate_service
from app.services.live_relay import MAX_SEGMENT_BYTES, relay

router = APIRouter(prefix="/bays", tags=["bays"], dependencies=[Depends(verify_api_token)])

_NO_STORE = {"Cache-Control": "no-store"}


def _request_out(request: BaySnapshotRequest, camera_code: str | None = None) -> SnapshotRequestOut:
    return SnapshotRequestOut(
        id=request.id,
        bay_id=request.bay_id,
        camera_code=camera_code,
        status=request.status,
        requested_at=request.requested_at,
        completed_at=request.completed_at,
    )


def _not_found(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc) or "Not found")


@router.get("", response_model=BaysResponse)
def read_bays(workshop_id: uuid.UUID | None = None, db: Session = Depends(get_db)) -> BaysResponse:
    return BaysResponse(bays=bay_service.list_bay_cards(db, workshop_id))


@router.post("", response_model=BaysResponse, status_code=status.HTTP_201_CREATED)
def create_bay(payload: BayCreate, db: Session = Depends(get_db)) -> BaysResponse:
    try:
        bay_service.create_bay(
            db,
            workshop_id=payload.workshop_id,
            name=payload.name,
            camera_code=payload.camera_code,
            kind=payload.kind,
        )
    except bay_service.BayNotFound as exc:
        raise _not_found(exc) from exc
    return BaysResponse(bays=bay_service.list_bay_cards(db, payload.workshop_id))


@router.post("/defaults", response_model=BaysResponse)
def create_default_bays(workshop_id: uuid.UUID, db: Session = Depends(get_db)) -> BaysResponse:
    try:
        bay_service.create_default_bays(db, workshop_id)
    except bay_service.BayNotFound as exc:
        raise _not_found(exc) from exc
    return BaysResponse(bays=bay_service.list_bay_cards(db, workshop_id))


# Static paths below are declared before the /{bay_id} ones so they are not
# swallowed by the UUID path parameter.


@router.get("/gate/stays", response_model=GateStaysResponse)
def read_gate_stays(
    workshop_id: uuid.UUID | None = None,
    status_filter: Literal["inside", "all"] = Query("inside", alias="status"),
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
) -> GateStaysResponse:
    """Кузовной цех: «Сейчас в цехе» (status=inside) и история заездов за период (status=all)."""
    return GateStaysResponse(
        stays=gate_service.list_stays(
            db,
            workshop_id=workshop_id,
            inside_only=status_filter == "inside",
            date_from=date_from,
            date_to=date_to,
        )
    )


@router.post("/gate/stays", response_model=GateStayOut, status_code=status.HTTP_201_CREATED)
def create_gate_stay(payload: GateStayCreate, db: Session = Depends(get_db)) -> GateStayOut:
    """Ручной въезд: машина без номера или заезд, которого камера не увидела."""
    try:
        stay = gate_service.create_manual_stay(
            db,
            payload.bay_id,
            plate=payload.plate,
            label=payload.label,
            entered_at=payload.entered_at,
        )
    except bay_service.BayNotFound as exc:
        raise _not_found(exc) from exc
    except bay_service.InvalidEvent as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return GateStayOut(**gate_service.stay_out(db, stay))


@router.post("/gate/stays/{stay_id}/exit", response_model=GateStayOut)
def exit_gate_stay(
    stay_id: uuid.UUID, payload: GateStayExit, db: Session = Depends(get_db)
) -> GateStayOut:
    """Ручной выезд."""
    try:
        stay = gate_service.exit_stay(db, stay_id, exited_at=payload.exited_at)
    except (gate_service.StayNotFound, bay_service.BayNotFound) as exc:
        raise _not_found(exc) from exc
    except bay_service.InvalidEvent as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return GateStayOut(**gate_service.stay_out(db, stay))


@router.patch("/gate/stays/{stay_id}", response_model=GateStayOut)
def update_gate_stay(
    stay_id: uuid.UUID, payload: GateStayUpdate, db: Session = Depends(get_db)
) -> GateStayOut:
    """Поправить номер или описание машины; запись плана ищется заново."""
    try:
        stay = gate_service.update_stay(db, stay_id, plate=payload.plate, label=payload.label)
    except (gate_service.StayNotFound, bay_service.BayNotFound) as exc:
        raise _not_found(exc) from exc
    except bay_service.InvalidEvent as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return GateStayOut(**gate_service.stay_out(db, stay))


@router.post("/heartbeat", status_code=status.HTTP_204_NO_CONTENT)
def post_heartbeat(payload: HeartbeatIn, db: Session = Depends(get_db)) -> Response:
    """Узел: «я на связи, камера отдаёт/не отдаёт видео» (раз в ~30 секунд по камере)."""
    bay_service.record_heartbeat(
        db, payload.camera_code, camera_ok=payload.camera_ok, detail=payload.detail
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/issues", response_model=BayIssuesResponse)
def read_issues(
    status_filter: Literal["all", "open", "resolved"] = Query("all", alias="status"),
    db: Session = Depends(get_db),
) -> BayIssuesResponse:
    """Лист «Ошибки»: машины в боксе без заказ-наряда."""
    return BayIssuesResponse(issues=bay_planner.list_issues(db, status=status_filter))


@router.get("/issues/summary", response_model=BayIssueSummary)
def read_issue_summary(db: Session = Depends(get_db)) -> BayIssueSummary:
    """Сколько ошибок не исправлено - по этому числу вкладка «Ошибки» красная или серая."""
    return BayIssueSummary(open_count=bay_planner.count_open_issues(db))


@router.post("/issues/{issue_id}/resolve", response_model=BayIssuesResponse)
def resolve_issue(
    issue_id: uuid.UUID,
    payload: BayIssueResolveIn,
    x_actor_name: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> BayIssuesResponse:
    """«Исправлено»: управляющий отметил ошибку разобранной."""
    who = unquote(x_actor_name) if x_actor_name else "Неизвестно"
    try:
        bay_planner.resolve_issue(db, issue_id, who=who, note=payload.note)
    except bay_planner.IssueNotFound as exc:
        raise _not_found(exc) from exc
    return BayIssuesResponse(issues=bay_planner.list_issues(db, status="all"))


@router.get("/issues/{issue_id}/work-orders", response_model=list[WorkOrderSearchResult])
def read_issue_work_orders(
    issue_id: uuid.UUID, q: str = Query(default=""), db: Session = Depends(get_db)
) -> list[WorkOrderSearchResult]:
    """Заказ-наряды цеха, где возникла ошибка: список для «Исправить» (машина без номера и т.п.)."""
    try:
        rows = bay_planner.search_issue_work_orders(db, issue_id, q)
    except bay_planner.IssueNotFound as exc:
        raise _not_found(exc) from exc
    return [WorkOrderSearchResult.model_validate(r) for r in rows]


@router.post("/issues/{issue_id}/work-order", response_model=BayIssuesResponse)
def link_issue_work_order(
    issue_id: uuid.UUID,
    payload: BayIssueWorkOrderIn,
    x_actor_name: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> BayIssuesResponse:
    """«Исправить»: оператор указал заказ-наряд вручную; ошибка закрывается."""
    who = unquote(x_actor_name) if x_actor_name else "Неизвестно"
    try:
        bay_planner.link_issue_work_order(
            db, issue_id, payload.work_order_id, who=who, note=payload.note
        )
    except bay_planner.IssueNotFound as exc:
        raise _not_found(exc) from exc
    except bay_planner.WorkOrderNotAllowed as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return BayIssuesResponse(issues=bay_planner.list_issues(db, status="all"))


@router.get("/known-plates", response_model=KnownPlatesResponse)
def read_known_plates(db: Session = Depends(get_db)) -> KnownPlatesResponse:
    """Номера из заказ-нарядов 1С: узел сверяет с ними прочитанный камерой номер."""
    return KnownPlatesResponse(plates=bay_service.known_plates(db))


@router.get("/history", response_model=BayHistoryResponse)
def read_history(
    date_from: date | None = None,
    date_to: date | None = None,
    bay_id: uuid.UUID | None = None,
    workshop_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
    work_order_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
) -> BayHistoryResponse:
    """Заезды по дням (время цеха), свежие первыми: фото въезда и выезда, время в боксе, ЗН.
    С job_id - заезды записи планировщика, с work_order_id - заезды заказ-наряда (без дат)."""
    if job_id is None and work_order_id is None:
        if date_from is None or date_to is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="date_from and date_to are required",
            )
        if date_to < date_from:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="date_to is before date_from",
            )
    items = bay_service.list_history(
        db,
        bay_id=bay_id,
        workshop_id=workshop_id,
        date_from=date_from,
        date_to=date_to,
        job_id=job_id,
        work_order_id=work_order_id,
    )
    return BayHistoryResponse(items=[BayHistoryItem(**item) for item in items])


@router.patch("/stays/{occupancy_id}/plate", response_model=BayHistoryItem)
def correct_stay_plate(
    occupancy_id: uuid.UUID,
    payload: BayStayPlateIn,
    x_actor_name: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> BayHistoryItem:
    """Исправить номер заезда или отметить «машина без номера» (камера прочитала не то)."""
    who = unquote(x_actor_name) if x_actor_name else "Неизвестно"
    try:
        interval, bay = bay_planner.correct_plate(
            db, occupancy_id, plate=payload.plate, no_plate=payload.no_plate, who=who
        )
    except bay_planner.StayNotFound as exc:
        raise _not_found(exc) from exc
    except bay_planner.InvalidPlate as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return BayHistoryItem(**bay_service.history_item(db, interval, bay))


@router.post("/stays/{occupancy_id}/cancel-exit", response_model=BayHistoryItem)
def cancel_stay_exit(
    occupancy_id: uuid.UUID,
    x_actor_name: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> BayHistoryItem:
    """«Отменить выезд»: последний выезд бокса ложный, машина на месте."""
    who = unquote(x_actor_name) if x_actor_name else "Неизвестно"
    try:
        interval, bay = bay_planner.cancel_exit(db, occupancy_id, who=who)
    except bay_planner.StayNotFound as exc:
        raise _not_found(exc) from exc
    except bay_planner.ExitNotCancellable as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return BayHistoryItem(**bay_service.history_item(db, interval, bay))


@router.delete("/stays/{occupancy_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_stay(
    occupancy_id: uuid.UUID,
    x_actor_name: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Response:
    """«Удалить заезд» (только админ, проверяет фронтенд): заезд ложный."""
    who = unquote(x_actor_name) if x_actor_name else "Неизвестно"
    try:
        bay_planner.delete_stay(db, occupancy_id, who=who)
    except bay_planner.StayNotFound as exc:
        raise _not_found(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/snapshot-requests/pending", response_model=PendingSnapshotRequestsResponse)
def read_pending_snapshot_requests(
    db: Session = Depends(get_db),
) -> PendingSnapshotRequestsResponse:
    """Опрос узла на площадке: какие кадры нужно снять прямо сейчас."""
    return PendingSnapshotRequestsResponse(
        requests=[_request_out(r, bay.camera_code) for r, bay in bay_service.pending_requests(db)]
    )


@router.get("/snapshot-requests/{request_id}", response_model=SnapshotRequestOut)
def read_snapshot_request(
    request_id: uuid.UUID, db: Session = Depends(get_db)
) -> SnapshotRequestOut:
    bay_service.expire_stale_requests(db)
    try:
        return _request_out(bay_service.get_request(db, request_id))
    except bay_service.SnapshotRequestNotFound as exc:
        raise _not_found(exc) from exc


@router.post("/snapshot-requests/{request_id}/result", response_model=SnapshotRequestOut)
def post_snapshot_result(
    request_id: uuid.UUID, payload: SnapshotResult, db: Session = Depends(get_db)
) -> SnapshotRequestOut:
    try:
        request = bay_service.complete_request(
            db, request_id, snapshot_base64=payload.snapshot_base64, failed=payload.failed
        )
    except bay_service.SnapshotRequestNotFound as exc:
        raise _not_found(exc) from exc
    except bay_service.InvalidEvent as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return _request_out(request)


@router.get("/snapshot-requests/{request_id}/image")
def read_snapshot_request_image(request_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    try:
        request = bay_service.get_request(db, request_id)
    except bay_service.SnapshotRequestNotFound as exc:
        raise _not_found(exc) from exc
    if request.status != SNAPSHOT_DONE or request.image is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snapshot not ready")
    return Response(content=request.image, media_type="image/jpeg", headers=_NO_STORE)


@router.get("/events/{event_id}/snapshot")
def read_event_snapshot(event_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    event = bay_service.get_event(db, event_id)
    if event is None or not event.snapshot_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snapshot not found")
    data = bay_service.download_snapshot(db, event.snapshot_path)
    if data is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snapshot not found")
    # An event's snapshot never changes, so the browser may keep it.
    return Response(
        content=data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"}
    )


@router.post("/{bay_id}/latest-frame", status_code=status.HTTP_204_NO_CONTENT)
def post_latest_frame(
    bay_id: uuid.UUID, payload: LatestFrameIn, db: Session = Depends(get_db)
) -> Response:
    """Узел: свежий кадр бокса (раз в минуту); предыдущий заменяется."""
    try:
        bay_service.set_latest_frame(db, bay_id, payload.snapshot_base64)
    except bay_service.BayNotFound as exc:
        raise _not_found(exc) from exc
    except bay_service.InvalidEvent as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{bay_id}/latest-frame")
def read_latest_frame(bay_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    frame = bay_service.get_latest_frame(db, bay_id)
    if frame is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No frame")
    return Response(content=frame.image, media_type="image/jpeg", headers=_NO_STORE)


# ---- живое видео бокса (HLS через бэкенд; см. services/live_relay.py) ---------------------


def _live_camera_code(db: Session, bay_id: uuid.UUID) -> str:
    try:
        bay = bay_service.get_bay(db, bay_id)
    except bay_service.BayNotFound as exc:
        raise _not_found(exc) from exc
    if not bay.camera_code:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="У бокса нет камеры")
    return bay.camera_code


@router.get("/live/wanted")
def read_live_wanted() -> dict[str, list[str]]:
    """Опрос узла: видео каких камер сейчас смотрят (остальные ffmpeg не нужен)."""
    return {"camera_codes": relay.wanted()}


@router.post("/live/segments/{camera_code}", status_code=status.HTTP_204_NO_CONTENT)
async def post_live_segment(
    camera_code: str,
    request: Request,
    duration: float,
    discontinuity: bool = False,
    audio: bool | None = None,
) -> Response:
    """Узел: очередной сегмент (MPEG-TS) живого видео камеры."""
    data = await request.body()
    if not data or len(data) > MAX_SEGMENT_BYTES or not 0.1 <= duration <= 30:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Некорректный сегмент")
    relay.add_segment(camera_code, data, duration, discontinuity=discontinuity, audio=audio)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{bay_id}/live/watch")
def post_live_watch(bay_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, bool | None]:
    """Страница с видео: «я смотрю» (раз в несколько секунд). ready - видео уже идёт, audio - есть
    ли в потоке камеры звук (False - в камере он выключен; None - неизвестно)."""
    code = _live_camera_code(db, bay_id)
    relay.watch(code)
    return {"ready": relay.ready(code), "audio": relay.audio(code)}


@router.get("/{bay_id}/live/index.m3u8")
def read_live_playlist(bay_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    code = _live_camera_code(db, bay_id)
    relay.watch(code)
    playlist = relay.playlist(code)
    if playlist is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Видео пока нет")
    return Response(content=playlist, media_type="application/vnd.apple.mpegurl", headers=_NO_STORE)


@router.get("/{bay_id}/live/seg/{seq}")
def read_live_segment(bay_id: uuid.UUID, seq: str, db: Session = Depends(get_db)) -> Response:
    code = _live_camera_code(db, bay_id)
    number = seq.removesuffix(".ts")
    data = relay.segment(code, int(number)) if number.isdigit() else None
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Сегмента нет")
    return Response(content=data, media_type="video/mp2t", headers=_NO_STORE)


@router.patch("/{bay_id}", response_model=BaysResponse)
def update_bay(
    bay_id: uuid.UUID, payload: BayUpdate, db: Session = Depends(get_db)
) -> BaysResponse:
    try:
        bay = bay_service.update_bay(
            db,
            bay_id,
            name=payload.name,
            camera_code=payload.camera_code,
            enabled=payload.enabled,
        )
    except bay_service.BayNotFound as exc:
        raise _not_found(exc) from exc
    return BaysResponse(bays=bay_service.list_bay_cards(db, bay.workshop_id))


@router.delete("/{bay_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_bay(bay_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    try:
        bay_service.delete_bay(db, bay_id)
    except bay_service.BayNotFound as exc:
        raise _not_found(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


logger = structlog.get_logger(__name__)


def _fetch_work_order_live(bind, entry_event_id: uuid.UUID) -> None:
    with Session(bind=bind) as session:
        try:
            bay_planner.fetch_missing_work_order(session, entry_event_id)
        except Exception:  # noqa: BLE001 - фоновая задача не должна падать молча без следа
            session.rollback()
            logger.exception("bay_live_lookup_task_failed")


def _switch_to_other_car(
    db: Session,
    bay_id: uuid.UUID,
    previous: BayOccupancy | None,
    *,
    plate: str | None,
    moment: datetime,
    confidence,
    entry_note: str,
    exit_note: str,
    snapshot_base64: str | None,
    background: BackgroundTasks,
) -> BayEventOut:
    """Выезд прежней машины (если она числится в боксе) и въезд новой. moment - когда сменились
    машины (если неизвестно точно - момент, когда это заметили)."""
    if previous is not None:
        exit_event = bay_service.record_event(
            db,
            bay_id,
            event_type=EVENT_EXIT_CONFIRMED,
            plate=previous.plate,
            occurred_at=max(moment - timedelta(seconds=1), previous.started_at),
            note=exit_note,
            source="auto",
            needs_review=True,
        )
        bay_planner.on_exit(db, exit_event)
    entry_event = bay_service.record_event(
        db,
        bay_id,
        event_type=EVENT_ENTRY_CONFIRMED,
        plate=plate,
        ocr_confidence=confidence,
        occurred_at=moment,
        note=entry_note,
        snapshot_base64=snapshot_base64,
        source="auto",
        needs_review=True,
        skip_rules=True,
    )
    bay_planner.on_entry(db, entry_event)
    if entry_event.work_order_id is None and plate:
        background.add_task(_fetch_work_order_live, db.get_bind(), entry_event.id)
    db.refresh(entry_event)
    return BayEventOut(**bay_service.event_out(entry_event))


def _replace_stay_by_other_car(
    db: Session,
    bay_id: uuid.UUID,
    previous: BayOccupancy,
    payload: BayEventCreate,
    background: BackgroundTasks,
) -> BayEventOut:
    """Выезд прежней машины и въезд новой по повторному чтению номера (время - момент чтения: когда
    именно сменились машины, узел не видел)."""
    note = f"{payload.note}; " if payload.note else ""
    return _switch_to_other_car(
        db,
        bay_id,
        previous,
        plate=payload.plate,
        moment=payload.occurred_at or datetime.now(UTC),
        confidence=payload.ocr_confidence,
        entry_note=f"{note}въезд найден повторным чтением номера: машина сменилась без выезда",
        exit_note=f"в боксе другая машина ({payload.plate}): прежняя уехала, выезд не был замечен",
        snapshot_base64=payload.snapshot_base64,
        background=background,
    )


@router.post("/{bay_id}/other-car", response_model=BayEventOut, status_code=status.HTTP_201_CREATED)
def post_other_car(
    bay_id: uuid.UUID,
    payload: OtherCarIn,
    background: BackgroundTasks,
    who: tuple[uuid.UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> BayEventOut:
    """«Это другая машина» в форме ручного ввода: узел принял новую машину за прежнюю (заезд без
    номера продолжился) - оператор делит заезд. Кадр новой машины - последний кадр бокса."""
    try:
        bay = bay_service.get_bay(db, bay_id)
    except bay_service.BayNotFound as exc:
        raise _not_found(exc) from exc
    now = datetime.now(UTC)
    moment = payload.occurred_at or now
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    if moment > now + timedelta(minutes=2):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Время в будущем")
    previous = db.scalars(
        select(BayOccupancy)
        .where(BayOccupancy.bay_id == bay.id, BayOccupancy.ended_at.is_(None))
        .order_by(BayOccupancy.started_at.desc())
        .limit(1)
    ).first()
    if previous is not None and moment <= previous.started_at:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Время раньше въезда прежней машины в этом боксе",
        )
    plate = bay_service.normalize_plate(payload.plate)
    if plate is not None and not 6 <= len(plate) <= 9:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Номер: 6-9 знаков или оставьте пустым"
        )
    frame = bay_service.get_latest_frame(db, bay.id)
    snapshot = base64.b64encode(frame.image).decode() if frame is not None else None
    by = f" ({who[1]})"
    return _switch_to_other_car(
        db,
        bay.id,
        previous,
        plate=plate,
        moment=moment,
        confidence=None if plate else 0,
        entry_note=f"заезд другой машины создан вручную{by}: «Это другая машина»"
        + ("" if plate else "; без номера"),
        exit_note=f"прежняя машина уехала: оператор отметил «Это другая машина»{by}",
        snapshot_base64=snapshot,
        background=background,
    )


@router.post("/{bay_id}/events", response_model=BayEventOut, status_code=status.HTTP_201_CREATED)
def create_bay_event(
    bay_id: uuid.UUID,
    payload: BayEventCreate,
    background: BackgroundTasks,
    x_actor_name: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> BayEventOut:
    bay = db.get(Bay, bay_id)
    if bay is not None and bay.kind == BAY_KIND_GATE:
        # Ворота кузовного цеха: свой разбор (много машин внутри, привязка к плану кузовного).
        try:
            event = gate_service.record_pass(
                db,
                bay_id,
                event_type=payload.event_type,
                plate=payload.plate,
                ocr_confidence=payload.ocr_confidence,
                occurred_at=payload.occurred_at,
                note=payload.note,
                snapshot_base64=payload.snapshot_base64,
                source=payload.source,
                needs_review=payload.needs_review,
            )
        except bay_service.InvalidEvent as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        return BayEventOut(**bay_service.event_out(event))
    if payload.event_type == EVENT_PLATE_FOUND:
        # Узел повторно прочитал номер стоящей машины: не событие, а правка текущего заезда.
        # Но если номер ПОЛНОСТЬЮ другой, а прежний прочитан уверенно, в боксе уже другая машина:
        # прежний заезд закрывается, а для этой открывается новый.
        previous = bay_planner.other_car_behind_found_plate(
            db,
            bay_id,
            payload.plate or "",
            None if payload.ocr_confidence is None else float(payload.ocr_confidence),
            payload.occurred_at,
        )
        if previous is not None:
            return _replace_stay_by_other_car(db, bay_id, previous, payload, background)
        try:
            entry = bay_planner.apply_found_plate(
                db,
                bay_id,
                payload.plate or "",
                float(payload.ocr_confidence or 0),
                payload.snapshot_base64,
            )
        except (bay_planner.InvalidPlate, bay_planner.NoOpenStay) as exc:
            # Не 4xx: очередь узла застряла бы на этом событии; ничего менять не нужно.
            logger.info("plate_found_ignored", bay_id=str(bay_id), reason=repr(exc))
            entry = bay_service.latest_entry_event(db, bay_id)
        if entry is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="В боксе нет заездов")
        return BayEventOut(**bay_service.event_out(entry))
    if (
        payload.event_type == EVENT_ENTRY_CONFIRMED
        and payload.source == "auto"
        and payload.plate
        and (
            payload.ocr_confidence is None
            or float(payload.ocr_confidence) >= bay_service.OCCUPIED_NOISE_CONFIDENCE
        )
    ):
        # Новая машина с уверенным номером, а в боксе висит заезд машины без номера: она уехала.
        bay_planner.close_plateless_stay(db, bay_id, payload.occurred_at or datetime.now(UTC))
    try:
        event = bay_service.record_event(
            db,
            bay_id,
            event_type=payload.event_type,
            plate=payload.plate,
            ocr_confidence=payload.ocr_confidence,
            occurred_at=payload.occurred_at,
            note=payload.note,
            snapshot_base64=payload.snapshot_base64,
            source=payload.source,
            needs_review=payload.needs_review,
            actor_name=unquote(x_actor_name) if x_actor_name else None,
            appearance=payload.appearance,
        )
    except bay_service.BayNotFound as exc:
        raise _not_found(exc) from exc
    except bay_service.InvalidEvent as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    # Планировщик и лист «Ошибки»: запись плана «В работе»/«Готова», ошибка без заказ-наряда.
    if event.event_type == EVENT_ENTRY_CONFIRMED:
        bay_planner.on_entry(db, event)
        if event.work_order_id is None:
            # Заказ-наряда в базе нет: ищем в 5Systems (как «Получить ЗН»), узел не ждёт.
            background.add_task(_fetch_work_order_live, db.get_bind(), event.id)
        paired = db.scalars(
            select(BayOccupancy).where(BayOccupancy.entry_event_id == event.id)
        ).first()
        if paired is not None and paired.exit_event_id is not None:
            exit_event = bay_service.get_event(db, paired.exit_event_id)
            if exit_event is not None:
                bay_planner.on_exit(db, exit_event)  # въезд внесён за уже записанным выездом
    elif event.event_type == EVENT_EXIT_CONFIRMED:
        bay_planner.on_exit(db, event)
    db.refresh(event)
    return BayEventOut(**bay_service.event_out(event))


@router.post(
    "/{bay_id}/snapshot-requests",
    response_model=SnapshotRequestOut,
    status_code=status.HTTP_201_CREATED,
)
def create_snapshot_request(bay_id: uuid.UUID, db: Session = Depends(get_db)) -> SnapshotRequestOut:
    try:
        return _request_out(bay_service.request_snapshot(db, bay_id))
    except bay_service.BayNotFound as exc:
        raise _not_found(exc) from exc
