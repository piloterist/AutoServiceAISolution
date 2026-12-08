"""Ручные правки звонка в телефонии: цех и галка «Целевой» (product ask, 2026-12-08).

Цех звонка определяется по настройкам (call_workshop_service), но сотрудник может поправить его
вручную - тогда workshop_source = "manual" и ни повторный импорт окна, ни «Пересчитать цеха» его не
перезапишут. Галка «Целевой» ставится сама, когда распознана тема, и тоже правится вручную. Каждое
изменение пишется в журнал (schedule_audit_log, entity_type "telephony_call"); цех звонка идёт в
расчёт конверсии именно того цеха, который выбран здесь.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.call_record import WORKSHOP_SOURCE_MANUAL, CallRecord
from app.models.workshop import Workshop
from app.services import admin_service, audit_log_service

ENTITY_TYPE = "telephony_call"


class CallNotFound(Exception):
    pass


class WorkshopNotFound(Exception):
    pass


class _Unset:
    """Отличает «цех не передан» от «передан null» (null не допускается, см. update_call)."""


UNSET = _Unset()


def _label_map(db: Session) -> dict[uuid.UUID, str]:
    return {
        w.id: f"{department_name} — {w.workshop_type}"
        for w, department_name in admin_service.list_workshops(db)
    }


def update_call(
    db: Session,
    call_id: uuid.UUID,
    *,
    workshop_id: uuid.UUID | None | _Unset = UNSET,
    is_target: bool | None = None,
    actor_user_id: uuid.UUID | None,
    actor_name: str,
) -> CallRecord:
    call = db.get(CallRecord, call_id)
    if call is None:
        raise CallNotFound(str(call_id))

    changes: dict[str, dict] = {}
    if isinstance(workshop_id, uuid.UUID):
        if db.scalar(select(Workshop.id).where(Workshop.id == workshop_id)) is None:
            raise WorkshopNotFound(str(workshop_id))
        if workshop_id != call.workshop_id:
            labels = _label_map(db)
            changes["workshop_label"] = {
                "old": labels.get(call.workshop_id) if call.workshop_id else None,
                "new": labels.get(workshop_id),
            }
            call.workshop_id = workshop_id
        # Даже если выбрали тот же цех, что определился сам, фиксируем выбор как ручной.
        call.workshop_source = WORKSHOP_SOURCE_MANUAL
    if is_target is not None:
        if is_target != call.is_target:
            changes["is_target"] = {"old": call.is_target, "new": is_target}
            call.is_target = is_target
        call.is_target_manual = True

    if changes:
        audit_log_service.record_change(
            db,
            entity_type=ENTITY_TYPE,
            entity_id=call.id,
            action="update",
            changes=changes,
            actor_user_id=actor_user_id,
            actor_name=actor_name,
            car_description=call.client,
        )
    db.commit()
    db.refresh(call)
    return call
