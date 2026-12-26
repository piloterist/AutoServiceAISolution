"""«Оплачено» и «Долг» заказ-наряда с учётом привязанных платежей (product ask, 2026-11-27).

Если к заказ-наряду привязаны платежи (work_order_payment_events - «История оплат»), то
оплачено - это их сумма, а долг - сумма ЗН минус оплачено. Если платежей нет, «оплачено» = 0 и
долг = сумма ЗН (правка 26.12.2026: поле 1С не верим, оно считает и зачёты авансов, чьи деньги
уже учтены в других ЗН). Как пришло из 1С (WorkOrder.paid_amount / debt_amount) остаётся только у
гарантийных ЗН; у внутренних (не гарантийных) своих оплат нет вовсе, они считаются по внешним ЗН.
Одно правило на всё: список ЗН, Бюджеты, дебиторка, головной экран - они берут эти выражения, а
не поля из 1С.
"""

from sqlalchemy import and_, case, func, select

from app.models.work_order import WorkOrder
from app.models.work_order_payment_event import WorkOrderPaymentEvent


def linked_payments_total():
    """Correlated scalar subquery: the sum of the order's linked payments, NULL when none."""
    return (
        select(func.sum(WorkOrderPaymentEvent.amount))
        .where(
            WorkOrderPaymentEvent.work_order_id == WorkOrder.id,
            WorkOrderPaymentEvent.is_fictitious.is_(False),
        )
        .correlate(WorkOrder)
        .scalar_subquery()
    )


WARRANTY_LIKE = "Гарантийный%"


def is_warranty():
    return and_(WorkOrder.repair_type.is_not(None), WorkOrder.repair_type.like(WARRANTY_LIKE))


def is_own_payments_free():
    """Внутренний ЗН (не гарантийный): своих оплат и долга у него нет - его оплата считается по
    оплатам связанных внешних ЗН (services/bonus_fund_service.py), в списке и карточке пусто."""
    return and_(func.coalesce(WorkOrder.is_internal, False).is_(True), ~is_warranty())


def effective_paid():
    """«Оплачено» (product ask, 2026-12-26): сумма привязанных платежей; платежей нет - 0, а не
    поле 1С (1С считает ЗН оплаченным и зачётом аванса, деньги которого уже учтены в других ЗН).
    Исключения: гарантийные - поле 1С (там оно всегда равно сумме ЗН, деньги не приходят);
    внутренние (не гарантийные) - всегда 0."""
    return case(
        (is_own_payments_free(), 0),
        else_=func.coalesce(
            linked_payments_total(), case((is_warranty(), WorkOrder.paid_amount), else_=0)
        ),
    )


def effective_debt():
    """«Долг»: сумма ЗН минус привязанные платежи; платежей нет - вся сумма ЗН (а не долг 1С).
    Исключения: гарантийные - долг 1С (может быть NULL); внутренние (не гарантийные) - 0."""
    total = linked_payments_total()
    return case(
        (is_own_payments_free(), 0),
        (total.is_not(None), WorkOrder.amount - total),
        (is_warranty(), WorkOrder.debt_amount),
        else_=WorkOrder.amount,
    )
