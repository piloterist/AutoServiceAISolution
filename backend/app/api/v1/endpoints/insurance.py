"""Финансы -> Страховые: аналитический отчёт по страховым заказ-нарядам (онлайн, по данным ESP),
см. services/insurance_report_service.py. Та же защита bearer-токеном, что у остальных."""

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import verify_api_token
from app.db.session import get_db
from app.services import insurance_report_service

router = APIRouter(
    prefix="/insurance", tags=["insurance"], dependencies=[Depends(verify_api_token)]
)

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/report")
def read_report(
    fresh: bool = Query(default=False, description="Пересчитать, не беря результат из кэша"),
    db: Session = Depends(get_db),
) -> dict:
    return insurance_report_service.get_report(db, fresh=fresh)


@router.get("/report.xlsx")
def download_report(db: Session = Depends(get_db)) -> Response:
    return Response(
        content=insurance_report_service.export_xlsx(db),
        media_type=XLSX_MEDIA_TYPE,
    )
