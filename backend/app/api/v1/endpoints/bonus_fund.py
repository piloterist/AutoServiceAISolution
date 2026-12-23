"""Read/write API for the Бонусный фонд page - a copy of the Бюджеты page with its own plan,
see services/bonus_fund_service.py. Same bearer-token protection as endpoints/budget.py.
"""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import verify_api_token
from app.db.session import get_db
from app.schemas.budget import BudgetEntryUpdate, BudgetYearResponse
from app.services import bonus_fund_service

router = APIRouter(
    prefix="/bonus-fund", tags=["bonus-fund"], dependencies=[Depends(verify_api_token)]
)


@router.get("", response_model=BudgetYearResponse)
def read_bonus_fund_year(
    year: int | None = None, db: Session = Depends(get_db)
) -> BudgetYearResponse:
    """`year` omitted defaults to the current calendar year."""
    resolved_year = year or datetime.now(UTC).year
    rows = bonus_fund_service.get_bonus_fund_year(db, resolved_year)
    return BudgetYearResponse(year=resolved_year, workshops=rows)


@router.put("", status_code=status.HTTP_204_NO_CONTENT)
def write_bonus_fund_value(payload: BudgetEntryUpdate, db: Session = Depends(get_db)) -> None:
    try:
        bonus_fund_service.set_bonus_fund_value(
            db,
            workshop_id=payload.workshop_id,
            year=payload.year,
            month=payload.month,
            field=payload.field,
            value=payload.value,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
