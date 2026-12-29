"""Integration API used by 1C/Alpha-Auto to push Work Order data."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import verify_api_token
from app.db.session import get_db
from app.models.import_batch import ImportBatch
from app.schemas.import_work_order import (
    ImportCarRecommendationsRequest,
    ImportWorkOrdersRequest,
    ImportWorkOrdersResponse,
)
from app.services.import_service import ImportProcessingError, process_work_order_import
from app.services.recommendation_service import (
    RecommendationImportError,
    process_recommendations_import,
)

router = APIRouter(tags=["import"])


@router.post(
    "/import/work-orders",
    response_model=ImportWorkOrdersResponse,
    dependencies=[Depends(verify_api_token)],
)
def import_work_orders(
    payload: ImportWorkOrdersRequest,
    db: Session = Depends(get_db),
) -> ImportWorkOrdersResponse:
    try:
        batch = process_work_order_import(db, payload)
    except ImportProcessingError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Import failed: {exc}",
        ) from exc

    return ImportWorkOrdersResponse(
        status="ok",
        received=batch.records_received,
        inserted=batch.records_inserted,
        updated=batch.records_updated,
        batch_id=batch.batch_id,
    )


@router.post(
    "/import/car-recommendations",
    response_model=ImportWorkOrdersResponse,
    dependencies=[Depends(verify_api_token)],
)
def import_car_recommendations(
    payload: ImportCarRecommendationsRequest,
    db: Session = Depends(get_db),
) -> ImportWorkOrdersResponse:
    try:
        batch = process_recommendations_import(db, payload)
    except RecommendationImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Import failed: {exc}",
        ) from exc
    return ImportWorkOrdersResponse(
        status="ok",
        received=batch.records_received,
        inserted=batch.records_inserted,
        updated=batch.records_updated,
        batch_id=batch.batch_id,
    )


@router.get("/import/last-batch", dependencies=[Depends(verify_api_token)])
def last_import_batch(db: Session = Depends(get_db)) -> dict:
    """Когда пришёл последний успешный пакет из 1С. Скрипт на сервере в сервисе по нему решает,
    открыт ли на 5Systems сеанс, в котором идёт выгрузка (пакеты идут - сеанс живой, подключаться
    туда и перехватывать его нельзя)."""
    last = db.scalar(
        select(func.max(ImportBatch.received_at)).where(ImportBatch.status == "success")
    )
    if last is None:
        return {"last_received_at": None, "age_minutes": None}
    age = (datetime.now(UTC) - last).total_seconds() / 60
    return {"last_received_at": last.isoformat(), "age_minutes": round(age, 1)}
