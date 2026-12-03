"""Ручная оплата заказ-наряда: «Внести оплату» на закладке «История оплат» (product ask,
2026-12-03). Строка попадает в work_order_payment_events (is_manual), поэтому входит в «Оплачено»,
«Долг» и процент оплаты по общему правилу (services/order_payments.py). Импорт из 1С такие строки
не трогает: у них свой source_document_id «manual:<uuid>». Создание, правка и удаление пишутся в
журнал изменений (schedule_audit_log, «Настройки → Журнал»).
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.work_order import WorkOrder
from app.models.work_order_payment_event import WorkOrderPaymentEvent
from app.services import audit_log_service

ENTITY_TYPE = "work_order_payment"
MANUAL_DOCUMENT_TYPE = "Ручной ввод"
MAX_COMMENT = 500
MAX_ABS_AMOUNT = Decimal("1000000000")


class ManualPaymentError(Exception):
    """Неверные данные или запись не найдена; .status - HTTP-код ответа."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def _clean(comment: str | None, amount: Decimal | None) -> tuple[str, Decimal]:
    text = (comment or "").strip()
    if not text:
        raise ManualPaymentError("Комментарий обязателен")
    if len(text) > MAX_COMMENT:
        raise ManualPaymentError(f"Комментарий длиннее {MAX_COMMENT} символов")
    if amount is None or amount == 0:
        raise ManualPaymentError("Сумма обязательна и не может быть нулевой")
    if abs(amount) >= MAX_ABS_AMOUNT:
        raise ManualPaymentError("Слишком большая сумма")
    return text, amount.quantize(Decimal("0.01"))


def _values(event: WorkOrderPaymentEvent) -> dict:
    return {
        "paid_at": event.paid_at.isoformat(),
        "amount": str(event.amount),
        "comment": event.comment,
    }


def _order(db: Session, work_order_id: uuid.UUID) -> WorkOrder:
    order = db.get(WorkOrder, work_order_id)
    if order is None:
        raise ManualPaymentError("Заказ-наряд не найден", 404)
    return order


def _manual_event(
    db: Session, work_order_id: uuid.UUID, event_id: uuid.UUID
) -> WorkOrderPaymentEvent:
    event = db.get(WorkOrderPaymentEvent, event_id)
    if event is None or event.work_order_id != work_order_id:
        raise ManualPaymentError("Оплата не найдена", 404)
    if not event.is_manual:
        raise ManualPaymentError("Оплаты из 1С не редактируются", 409)
    return event


def _log(
    db: Session,
    order: WorkOrder,
    event: WorkOrderPaymentEvent,
    action: str,
    changes: dict,
    actor_user_id: uuid.UUID | None,
    actor_name: str,
) -> None:
    audit_log_service.record_change(
        db,
        entity_type=ENTITY_TYPE,
        entity_id=event.id,
        action=action,
        changes=changes,
        actor_user_id=actor_user_id,
        actor_name=actor_name,
        work_order_id=order.id,
        car_description=order.vehicle_description,
    )


def create_payment(
    db: Session,
    work_order_id: uuid.UUID,
    *,
    amount: Decimal | None,
    comment: str | None,
    actor_user_id: uuid.UUID | None,
    actor_name: str,
) -> WorkOrderPaymentEvent:
    order = _order(db, work_order_id)
    text, value = _clean(comment, amount)
    event_id = uuid.uuid4()
    event = WorkOrderPaymentEvent(
        id=event_id,
        work_order_id=work_order_id,
        paid_at=datetime.now(UTC),  # дата и время создания записи
        amount=value,
        source_document_id=f"manual:{event_id}",
        source_document_type=MANUAL_DOCUMENT_TYPE,
        line_number=1,
        is_manual=True,
        comment=text,
        created_by_name=actor_name,
        created_by_id=actor_user_id,
    )
    db.add(event)
    db.flush()
    changes = {field: {"old": None, "new": new} for field, new in _values(event).items()}
    _log(db, order, event, "create", changes, actor_user_id, actor_name)
    db.commit()
    db.refresh(event)
    return event


def update_payment(
    db: Session,
    work_order_id: uuid.UUID,
    event_id: uuid.UUID,
    *,
    amount: Decimal | None,
    comment: str | None,
    actor_user_id: uuid.UUID | None,
    actor_name: str,
) -> WorkOrderPaymentEvent:
    order = _order(db, work_order_id)
    event = _manual_event(db, work_order_id, event_id)
    text, value = _clean(comment, amount)
    before = _values(event)
    event.amount = value
    event.comment = text
    after = _values(event)
    changes = {
        field: {"old": before[field], "new": after[field]}
        for field in after
        if before[field] != after[field]
    }
    if changes:
        _log(db, order, event, "update", changes, actor_user_id, actor_name)
    db.commit()
    db.refresh(event)
    return event


def delete_payment(
    db: Session,
    work_order_id: uuid.UUID,
    event_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None,
    actor_name: str,
) -> None:
    order = _order(db, work_order_id)
    event = _manual_event(db, work_order_id, event_id)
    changes = {field: {"old": old, "new": None} for field, old in _values(event).items()}
    _log(db, order, event, "delete", changes, actor_user_id, actor_name)
    db.delete(event)
    db.commit()
