"""Рекомендации по автомобилю: приём из 1С, статус и «лампочка» заказ-наряда.

Лампочка ЗН (по автомобилю ЗН, WorkOrder.car_key = VIN):
  none   (серая)   - у автомобиля нет рекомендаций;
  stale  (жёлтая)  - рекомендации есть, но актуальных нет;
  actual (зелёная) - есть хотя бы одна актуальная.

Статус записи: «отклонена» (есть причина отказа) > «выполнена» > «устарела» (дата актуальности
прошла) > «актуальна». Статус считается при чтении, поэтому «устарела» наступает сама собой.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import case, delete, func, select
from sqlalchemy.orm import Session

from app.models.car_recommendation import CarRecommendation
from app.models.import_batch import ImportBatch
from app.schemas.import_work_order import ImportCarRecommendationsRequest
from app.services.internal_order_rules import normalize_vin

_MSK = timezone(timedelta(hours=3))
# Старее не грузим (требование: рекомендации с 01.01.2025).
MIN_PERIOD = date(2025, 1, 1)

STATUS_ACTUAL = "actual"
STATUS_DONE = "done"
STATUS_REFUSED = "refused"
STATUS_STALE = "stale"

LAMP_NONE = "none"
LAMP_STALE = "stale"
LAMP_ACTUAL = "actual"


def _today(today: date | None = None) -> date:
    return today or datetime.now(UTC).astimezone(_MSK).date()


def _msk_date(value: datetime) -> date:
    """Naive 1C timestamps are MSK local time; aware ones are converted."""
    if value.tzinfo is None:
        return value.date()
    return value.astimezone(_MSK).date()


def status_of(rec: CarRecommendation, today: date | None = None) -> str:
    if rec.refusal_reason:
        return STATUS_REFUSED
    if rec.done:
        return STATUS_DONE
    if rec.actual_until is not None and rec.actual_until < _today(today):
        return STATUS_STALE
    return STATUS_ACTUAL


def lamp_states(
    db: Session, car_keys: Iterable[str | None], today: date | None = None
) -> dict[str, str]:
    """car_key -> lamp state, одним запросом. Автомобили без записей в результат не попадают."""
    keys = {key for key in car_keys if key}
    if not keys:
        return {}
    actual = (
        (CarRecommendation.refusal_reason.is_(None) | (CarRecommendation.refusal_reason == ""))
        & CarRecommendation.done.is_(False)
        & (
            CarRecommendation.actual_until.is_(None)
            | (CarRecommendation.actual_until >= _today(today))
        )
    )
    rows = db.execute(
        select(
            CarRecommendation.car_key,
            func.count(),
            func.sum(case((actual, 1), else_=0)),
        )
        .where(CarRecommendation.car_key.in_(keys))
        .group_by(CarRecommendation.car_key)
    ).all()
    return {key: (LAMP_ACTUAL if (n_actual or 0) > 0 else LAMP_STALE) for key, _, n_actual in rows}


def list_for_car(db: Session, car_key: str) -> list[CarRecommendation]:
    return list(
        db.scalars(
            select(CarRecommendation)
            .where(CarRecommendation.car_key == car_key)
            .order_by(CarRecommendation.period.desc(), CarRecommendation.item_name)
        )
    )


class RecommendationImportError(Exception):
    pass


def process_recommendations_import(
    db: Session, payload: ImportCarRecommendationsRequest
) -> ImportBatch:
    """Записи по автомобилям из пакета заменяют прежние целиком (1С - источник правды).
    Автомобиль с VIN, не прошедшим проверку, пропускается."""
    batch = ImportBatch(
        batch_id=payload.batch_id,
        source=payload.source,
        entity=payload.entity,
        branch=payload.branch,
        exported_at=payload.exported_at,
        records_received=sum(len(car.records) for car in payload.cars),
        records_inserted=0,
        records_updated=0,
        status="processing",
    )
    db.add(batch)
    db.commit()
    db.refresh(batch)

    inserted = 0
    try:
        for car in payload.cars:
            car_key = normalize_vin(car.vin)
            if car_key is None:
                continue
            db.execute(delete(CarRecommendation).where(CarRecommendation.car_key == car_key))
            for record in car.records:
                period = _msk_date(record.period)
                if period < MIN_PERIOD:
                    continue
                db.add(
                    CarRecommendation(
                        id=uuid.uuid4(),
                        car_key=car_key,
                        vehicle_description=car.vehicle,
                        item_name=record.item,
                        comment=(record.comment or None),
                        item_kind=record.item_kind,
                        quantity=record.quantity,
                        amount=record.amount,
                        damage=record.damage,
                        criticality=(record.criticality or None),
                        period=period,
                        actual_until=_msk_date(record.actual_until)
                        if record.actual_until
                        else None,
                        done=bool(record.done),
                        done_date=record.done_date,
                        refusal_reason=(record.refusal_reason or None),
                        author=(record.author or None),
                        executor=(record.executor or None),
                        work_order_number=(record.work_order_number or None),
                        source_key=(record.source_key or None),
                    )
                )
                inserted += 1
        db.commit()
    except Exception as exc:
        db.rollback()
        raise RecommendationImportError(str(exc)) from exc
    batch.records_inserted = inserted
    batch.status = "success"
    db.commit()
    return batch


def totals(recs: Iterable[CarRecommendation]) -> dict[str, Decimal]:
    """Итоги окна: работы / запчасти / всего (сумма справочно); вид неизвестен - во «всего»."""
    work = part = total = Decimal(0)
    for rec in recs:
        amount = rec.amount or Decimal(0)
        total += amount
        if rec.item_kind == "work":
            work += amount
        elif rec.item_kind == "part":
            part += amount
    return {"work": work, "part": part, "total": total}
