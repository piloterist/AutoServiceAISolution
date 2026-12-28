"""Финансы -> Расчет бонусов (services/bonus_calc_service.py). Доступ к вкладке по галке роли
«Расчет бонусов» проверяет Next.js (страница и API-прокси); здесь - защита bearer-токеном."""

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import verify_api_token
from app.db.session import get_db
from app.services import bonus_calc_service as svc

router = APIRouter(
    prefix="/bonus-calc", tags=["bonus-calc"], dependencies=[Depends(verify_api_token)]
)


class CalculateRequest(BaseModel):
    year: int
    month: int
    # «Страховщик»: исключённые блоки листа «Прибыльность» и подпись данных, что видел пользователь
    excluded: list[int] = []
    signature: str | None = None


def _actor_name(raw: str | None) -> str | None:
    if not raw:
        return None
    from urllib.parse import unquote

    return unquote(raw)


@router.get("/groups/{group_key}")
def list_versions(group_key: str, db: Session = Depends(get_db)) -> dict:
    try:
        rows = svc.list_versions(db, group_key)
    except svc.BonusCalcError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {
        "group_key": group_key,
        "title": svc.GROUPS[group_key],
        "rows": rows,
        "config": svc.get_config(db, group_key),
    }


class SettingsWrite(BaseModel):
    salary: float
    tiers: list[dict] | None = None
    # «Управляющий»
    rate: float | None = None
    late_coefs: list[float] | None = None
    workshops: list[str] | None = None


@router.get("/settings/{group_key}")
def read_settings(group_key: str, db: Session = Depends(get_db)) -> dict:
    if group_key not in svc.GROUPS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Неизвестная закладка")
    return {
        "group_key": group_key,
        "title": svc.GROUPS[group_key],
        "config": svc.get_config(db, group_key),
        "workshop_options": svc.manager_bonus_service.workshop_options(db)
        if group_key == "manager"
        else None,
    }


@router.put("/settings/{group_key}")
def write_settings(group_key: str, payload: SettingsWrite, db: Session = Depends(get_db)) -> dict:
    try:
        config = svc.save_config(db, group_key, payload.model_dump(exclude_none=True))
    except svc.BonusCalcError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return {"group_key": group_key, "title": svc.GROUPS[group_key], "config": config}


@router.post("/groups/{group_key}/calculate", status_code=status.HTTP_201_CREATED)
def calculate(
    group_key: str,
    payload: CalculateRequest,
    db: Session = Depends(get_db),
    x_actor_name: str | None = Header(default=None),
) -> dict:
    try:
        return svc.calculate(
            db,
            group_key,
            payload.year,
            payload.month,
            _actor_name(x_actor_name),
            {"excluded": payload.excluded, "signature": payload.signature},
        )
    except svc.StaleSheetError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except svc.BonusCalcError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.post("/groups/{group_key}/preview")
def preview(group_key: str, payload: CalculateRequest, db: Session = Depends(get_db)) -> dict:
    """Расчёт без сохранения: цифры формы и строки листа «Прибыльность» за месяц."""
    try:
        return svc.preview(db, group_key, payload.year, payload.month, payload.excluded)
    except svc.BonusCalcError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@router.get("/manager/calculator-defaults")
def manager_calculator_defaults(db: Session = Depends(get_db)) -> dict:
    """Значения по умолчанию «Калькулятора» управляющего (Финансы -> Расчет бонусов)."""
    return svc.manager_bonus_service.calculator_defaults(db, svc.get_config(db, "manager"))


@router.get("/items/{item_id}")
def read_item(item_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    item = svc.get_version(db, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Расчёт не найден")
    return item


@router.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(item_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    """Удалить версию расчёта (и утверждённую). Права «только Админ» проверяет Next.js."""
    if not svc.delete_version(db, item_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Расчёт не найден")


@router.post("/items/{item_id}/approve")
def approve_item(
    item_id: uuid.UUID,
    db: Session = Depends(get_db),
    x_actor_name: str | None = Header(default=None),
) -> dict:
    item = svc.approve(db, item_id, _actor_name(x_actor_name))
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Расчёт не найден")
    return item
