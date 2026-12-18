"""Contracts for the Planner (Слесарный/Кузовной цех) - see
services/planner_service.py and models/workshop_job.py, models/body_car.py.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from app.models.planner_constants import BODY_STAGE_TYPES, CAR_STATUSES

# ---- ЗН autocomplete (used by both dialogs) --------------------------------


class WorkOrderSearchResult(BaseModel):
    id: uuid.UUID
    external_number: str
    vehicle_description: str | None
    vin: str | None
    customer_name: str | None
    phone: str | None
    amount: Decimal

    model_config = {"from_attributes": True}


class DayMasterOut(BaseModel):
    """Мастер-приёмщик дня слесарного цеха (None - не выбран)."""

    day: date
    employee_id: uuid.UUID | None

    model_config = {"from_attributes": True}


class DayMasterWrite(BaseModel):
    day: date
    employee_id: uuid.UUID | None = None


class AutoMatchResult(BaseModel):
    processed: int
    matched: int


# ---- Слесарный (WorkshopJob) -----------------------------------------------


class WorkshopJobOut(BaseModel):
    id: uuid.UUID
    workshop_id: uuid.UUID
    work_order_id: uuid.UUID | None
    work_order_number: str | None
    # ЗН.Статус (1C), e.g. "Закрыт" - drives the day header's "Факт" total
    # (product brief: "Факт по заказ-нарядам которые прошли и получили
    # статус Закрыт"), distinct from status_id/status_name below (the
    # Слесарный-record's own SlesarkaStatus).
    work_order_status: str | None
    amount: Decimal | None  # live from the linked ЗН, never stored - see model docstring
    car_description: str | None
    vin: str | None
    plate: str | None
    client_name: str | None
    phone: str | None
    work_description: str | None
    job_date: date
    post_number: int
    start_time: time
    end_time: time
    norm_hours: Decimal | None
    status_id: uuid.UUID | None
    status_name: str | None
    status_color: str | None
    employee_id: uuid.UUID | None
    # Resolved from employee_id - see services/planner_service.employee_lookup.
    employee_name: str | None
    # Read-only "RecId"/"CreatedBy"/"Создан" footer in WorkshopJobDialog.tsx
    # (per product ask, 2026-10-01 - logs were unreadable without a stable
    # link back to the record). `id` above already serves as RecId;
    # created_by_name is resolved from WorkshopJob.created_by_id via
    # services/planner_service.user_lookup, None for a record predating
    # that column or whose creator was since deleted. created_at added per
    # product ask, 2026-10-04.
    created_at: datetime
    created_by_name: str | None
    # Запись создал видеоконтроль, а не человек: на плашке планировщика она с рамкой.
    auto_created: bool = False
    # С записью связан заезд видеоконтроля: в карточке записи есть кнопка «Фото» (история заездов).
    has_video: bool = False
    # Заезд записи выпал в ошибку (неисправленная строка листа «Ошибки»): на плашке и в
    # карточке первой строкой красным «ОШИБКА!».
    has_error: bool = False
    # Ошибка по записи была, но исправлена: на плашке серым «Ошибка (испр.)», запись остаётся.
    error_fixed: bool = False
    # Строка листа «Ошибки» по записи (открытая, иначе последняя исправленная): кнопка «К ошибке».
    error_issue_id: uuid.UUID | None = None

    model_config = {"from_attributes": True}


class WorkshopJobWrite(BaseModel):
    work_order_id: uuid.UUID | None = None
    car_description: str | None = None
    vin: str | None = None
    plate: str | None = None
    client_name: str | None = None
    phone: str | None = None
    employee_id: uuid.UUID | None = None
    work_description: str | None = None
    job_date: date
    post_number: int = Field(gt=0)
    start_time: time
    end_time: time
    norm_hours: Decimal | None = None
    status_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check_times(self) -> WorkshopJobWrite:
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        return self


# ---- Кузовной (BodyCar + BodyCarStage) -------------------------------------


class BodyCarStageWrite(BaseModel):
    stage_name: str
    note: str | None = None
    start_date: date
    end_date: date
    employee_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _check_dates(self) -> BodyCarStageWrite:
        if self.stage_name not in BODY_STAGE_TYPES:
            raise ValueError(f"stage_name must be one of {BODY_STAGE_TYPES}")
        if self.end_date < self.start_date:
            raise ValueError("end_date must not be before start_date")
        return self


class BodyCarStageOut(BodyCarStageWrite):
    id: uuid.UUID
    # Resolved from employee_id - see services/planner_service.employee_lookup.
    employee_name: str | None = None

    model_config = {"from_attributes": True}


class BodyCarOut(BaseModel):
    id: uuid.UUID
    workshop_id: uuid.UUID
    work_order_id: uuid.UUID | None
    work_order_number: str | None
    # ЗаказНаряд.ВидРемонта, live from the linked ЗН like work_order_number/
    # amount above - shown as its own field on the car card.
    repair_type: str | None
    # ЗаказНаряд.Статус (1С), live from the linked ЗН: фильтр «Активные» на планировщике кузовного
    # скрывает машины, чей заказ-наряд «Закрыт». None - ЗН не привязан.
    work_order_status: str | None = None
    # WorkOrder.is_internal, live from the linked ЗН - drives the red
    # "Страховой" label on the Planner car list (see BodyView.tsx).
    # Despite the label text, this is no longer about repair_type at all
    # (was `repair_type == "Страховой"` before) - product ask, 2026-10-06:
    # "она должна ставиться для внутренних заказ-нарядов. Вид ремонта
    # проверять вообще не надо". False (not None) when there's no linked
    # ЗН yet, same convention as on_site/status below - a BodyCar always
    # has SOME value here, never "unknown".
    is_internal: bool
    amount: Decimal | None
    car_description: str | None
    vin: str | None
    plate: str | None
    client_name: str | None
    phone: str | None
    work_description: str | None
    color: str
    status: str
    on_site: bool
    stages: list[BodyCarStageOut]
    # Sort key for the car list (product ask: earliest-created first among
    # cars with a stage covering today, latest-created first among the
    # rest) - see BodyView.tsx. Also shown directly in the "RecId"/
    # "CreatedBy"/"Создан" footer in BodyCarDialog.tsx since product ask,
    # 2026-10-04.
    created_at: datetime
    # Same footer as above - see WorkshopJobOut.created_by_name's own comment.
    created_by_name: str | None

    model_config = {"from_attributes": True}


class BodyCarWrite(BaseModel):
    work_order_id: uuid.UUID | None = None
    car_description: str | None = None
    vin: str | None = None
    plate: str | None = None
    client_name: str | None = None
    phone: str | None = None
    work_description: str | None = None
    status: str
    on_site: bool = False
    stages: list[BodyCarStageWrite] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> BodyCarWrite:
        if self.status not in CAR_STATUSES:
            raise ValueError(f"status must be one of {CAR_STATUSES}")
        # "Проверять, что выбранные даты строк позже не раньше даты строки
        # которая выше" - each stage's start must not precede the previous
        # stage's start (rows may still share a date).
        for previous, current in zip(self.stages, self.stages[1:], strict=False):
            if current.start_date < previous.start_date:
                raise ValueError("stage dates must not go backwards row by row")
        return self
