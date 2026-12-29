"""Read-side contracts for browsing/reporting on Work Orders.

Separate from schemas/import_work_order.py (the write-side 1C contract) on
purpose - the two evolve independently.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


def effective_payment(
    payments_total: Decimal | None,
    amount: Decimal | None,
    source_paid: Decimal | None,
    source_debt: Decimal | None,
    source_percent: Decimal | None,
    repair_type: str | None = None,
    is_internal: bool = False,
) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    """(«Оплачено», «Долг», «% оплаты») ЗН (product ask, 2026-11-27; 26.12.2026): если к ЗН
    привязаны платежи (история оплат) - оплачено их итог, долг - сумма ЗН минус итог, процент -
    итог / сумма.
    Платежей нет: гарантийный ЗН - как пришло из 1С; внутренний (не гарантийный) - пусто, его оплата
    считается по внешним ЗН; остальные - оплачено 0, долг вся сумма (поле 1С не верим, оно считает
    и зачёты авансов). Тот же выбор в SQL у services/order_payments.py (Бюджеты, дебиторка)."""
    warranty = bool(repair_type) and repair_type.startswith("Гарантийный")
    if is_internal and not warranty:
        return None, None, None
    if payments_total is None:
        if warranty:
            return source_paid, source_debt, source_percent
        total = Decimal(0)
    else:
        total = Decimal(payments_total)
    amount = Decimal(amount or 0)
    debt = amount - total
    if not amount:
        return total, debt, source_percent if warranty else Decimal(0)
    return total, debt, (total / amount * 100).quantize(Decimal("0.01"))


class WorkOrderListItem(BaseModel):
    id: UUID
    external_number: str
    # "work_order" (Заказ-наряд) or "repair_request" (Заявка на ремонт).
    doc_type: str
    # Repair requests: numbers of the work orders made from it, comma-separated.
    linked_work_orders: str | None
    document_date: datetime
    # Alpha-Auto's own document requisites (ДатаСоздания/ДатаНачала/
    # ДатаОкончания/ДатаЗакрытия) - distinct from document_date above.
    created_date: datetime | None
    start_date: datetime | None
    end_date: datetime | None
    closed_date: datetime | None
    customer_name: str | None
    phone: str | None
    payer_name: str | None
    vehicle_description: str | None
    status: str | None
    department: str | None
    # ЗаказНаряд.ВидРемонта - accident repair, scheduled maintenance,
    # warranty, etc; exact values are per-client 1C data, never hardcoded.
    repair_type: str | None
    # ЗаказНаряд.Организация - which of the client's own legal entities the
    # work order was raised under.
    organization: str | None
    # Computed at import time from the car's VIN + org/payer rules - see
    # services/internal_order_rules.py. Shown and filterable on the list;
    # AppSettings.order_exclusion_mode ("internal") can additionally exclude these
    # from dashboard aggregates entirely (see work_order_query_service.py).
    is_internal: bool
    amount: Decimal
    # Settlement state as of the last import - 5S AUTO's own
    # ВзаиморасчетыКомпании calculation (see
    # schemas/import_work_order.py), not recomputed here. None on either
    # field just means the source export didn't send payment data for this
    # work order yet (older export, or before 1C priced it).
    deal_amount: Decimal | None
    debt_amount: Decimal | None
    paid_amount: Decimal | None
    # paid_amount / payment_percent: see effective_payment - the linked payments when there
    # are any, else what 1C sent.
    payment_percent: Decimal | None
    # Sum of the work order's linked payments (work_order_payment_events), None when there are
    # none. Same attach-before-validate pattern as is_scheduled; not part of the response.
    payments_total: Decimal | None = Field(default=None, exclude=True)
    # Whether this ЗН has any Планировщик record (WorkshopJob or BodyCar,
    # either цех) - see services/planner_service.scheduled_work_order_ids.
    # Not a real WorkOrder column - the endpoint attaches it as a plain
    # instance attribute before validation (from_attributes just does a
    # getattr, it doesn't care that it isn't a mapped SQLAlchemy column).
    is_scheduled: bool
    # Whether WorkOrder.comment is set - drives a small "has a note" icon
    # on the list (see frontend/components/WorkOrdersTable.tsx), without
    # shipping the comment's own (possibly long) text to every row on the
    # list. Same attach-before-validate pattern as is_scheduled above - see
    # endpoints/work_orders.py's get_work_orders.
    has_comment: bool
    # Staff-set "Закрыть без оплат" flag - a real column (unlike
    # is_scheduled/has_comment above), settable only by the Админ role (see
    # models/work_order.py's own docstring). Drives both the red ₽ icon on
    # the list and exclusion from ДЗ (receivables) - see
    # work_order_query_service.list_work_orders/cockpit_service._receivables.
    closed_without_payment: bool
    # Whether customer_name (контрагент) reads as an individual rather than
    # a company/IP - services/internal_order_rules.is_physical_person
    # applied to customer_name, not a real column. Drives the "Физ.лицо"
    # list filter and the "closed, unpaid, individual" row highlight (see
    # frontend/components/WorkOrdersTable.tsx) - product ask, 2026-10-17.
    # Same attach-before-validate pattern as is_scheduled/has_comment above.
    is_individual_customer: bool
    # Repair requests only (контроль заявок): "first" / "second" - просрочен первый / второй
    # звонок клиенту; the list highlights such rows pink. Same attach-before-validate pattern.
    request_issue: Literal["first", "second"] | None = None
    # The request was disqualified by staff (WorkOrder.request_disqualified_at is set).
    request_disqualified: bool = False
    # Время в цеху по видеоконтролю (часы в рабочее время), оплаченные нормочасы и окупаемость, %
    # (services/shop_time_service.py). None у ЗН цехов без видеоконтроля и у ЗН без заездов в бокс.
    # is_losing: закрытый ЗН, окупаемость меньше 100% (жёлтая строка, фильтр «Минусовые машины»).
    shop_hours: Decimal | None = None
    norm_hours: Decimal | None = None
    payback_percent: Decimal | None = None
    is_losing: bool = False
    # «Лампочка» рекомендаций по автомобилю ЗН: none - нет, stale - есть, но нет актуальных,
    # actual - есть актуальные (services/recommendation_service.py). Времянка, как is_scheduled.
    recommendation_state: Literal["none", "stale", "actual"] = "none"

    model_config = {"from_attributes": True}

    @model_validator(mode="after")
    def _payment_percent_from_paid_amount(self):
        self.paid_amount, self.debt_amount, self.payment_percent = effective_payment(
            self.payments_total,
            self.amount,
            self.paid_amount,
            self.debt_amount,
            self.payment_percent,
            self.repair_type,
            self.is_internal,
        )
        return self


class WorkOrderListResponse(BaseModel):
    items: list[WorkOrderListItem]
    total: int
    limit: int
    offset: int


class MonthlySummaryItem(BaseModel):
    month: str  # "YYYY-MM"
    work_order_count: int
    total_amount: Decimal


class MonthlySummaryResponse(BaseModel):
    items: list[MonthlySummaryItem]


class TrendSummaryItem(BaseModel):
    period: str  # "YYYY-MM-DD" - start of the bucket (day/week/month)
    work_order_count: int
    total_amount: Decimal


class TrendSummaryResponse(BaseModel):
    items: list[TrendSummaryItem]
    granularity: str  # "day" | "week" | "month"


class PaymentTrendItem(BaseModel):
    period: str  # "YYYY-MM-DD" - start of the bucket (day/week/month)
    # Sum of real payment amounts (work_order_payment_events.amount) whose
    # paid_at falls in this bucket - see
    # work_order_query_service.payment_trend_summary.
    total_amount: Decimal


class PaymentTrendResponse(BaseModel):
    items: list[PaymentTrendItem]
    granularity: str  # "day" | "week" | "month"


class RevenuePaidSummaryResponse(BaseModel):
    # Of the work orders that make up the revenue figure for this period
    # (same closed_date/department/revenue_statuses filter as
    # monthly_summary), how much of their amount is actually paid
    # (sum of WorkOrder.paid_amount) - the small badge on the "Выручка за
    # период" tile.
    total_amount: Decimal


class DepartmentSummaryItem(BaseModel):
    department: str
    work_order_count: int
    total_amount: Decimal


class DepartmentSummaryResponse(BaseModel):
    items: list[DepartmentSummaryItem]


class DepartmentListResponse(BaseModel):
    departments: list[str]


class RepairTypeListResponse(BaseModel):
    repair_types: list[str]


class StatusSummaryItem(BaseModel):
    status: str
    work_order_count: int
    total_amount: Decimal


class StatusSummaryResponse(BaseModel):
    items: list[StatusSummaryItem]


class WorkOrderExecutorItem(BaseModel):
    line_key: str | None = None
    employee_name: str | None = None
    workshop_name: str | None = None
    percent: Decimal | None = None

    model_config = {"from_attributes": True}


class WorkOrderLaborLineItem(BaseModel):
    # 1С «Идентификатор строки работы»: по нему к строке привязаны исполнители.
    line_key: str | None = None
    operation_name: str | None
    price: Decimal | None
    amount: Decimal | None  # before the discount
    discount_percent: Decimal | None = None
    discount_amount: Decimal | None = None
    total_amount: Decimal | None = None  # after the discount
    discount_name: str | None = None

    model_config = {"from_attributes": True}


class WorkOrderPartLineItem(BaseModel):
    item_name: str | None
    quantity: Decimal | None
    price: Decimal | None
    amount: Decimal | None  # before the discount
    discount_percent: Decimal | None = None
    discount_amount: Decimal | None = None
    total_amount: Decimal | None = None  # after the discount
    discount_name: str | None = None

    model_config = {"from_attributes": True}


class StatusHistoryItem(BaseModel):
    """A real status change, sourced from 1C's own
    РегистрСведений.пп_ВерсииОбъектов version log - see
    models/work_order_status_history.py. `version_number`/`status_uuid`
    are technical/traceability fields, not required for display (the UI
    shows changed_at/author/status)."""

    status: str
    changed_at: datetime
    author: str | None
    version_number: int
    status_uuid: str | None

    model_config = {"from_attributes": True}


class PaymentHistoryItem(BaseModel):
    observed_at: datetime
    deal_amount: Decimal | None
    debt_amount: Decimal | None
    paid_amount: Decimal | None
    payment_percent: Decimal | None

    model_config = {"from_attributes": True}


class PaymentEventItem(BaseModel):
    """A real, dated payment - see models/work_order_payment_event.py."""

    id: UUID
    paid_at: datetime
    amount: Decimal
    source_document_type: str | None
    source_document_number: str | None
    # A duplicate line (see services/payment_duplicates.py): not counted anywhere.
    is_fictitious: bool = False
    # Entered by hand on the card (services/manual_payments.py): `comment` replaces the document,
    # `created_by_name` is who made the line; only such lines can be edited or deleted.
    is_manual: bool = False
    comment: str | None = None
    created_by_name: str | None = None

    model_config = {"from_attributes": True}


class ManualPaymentWrite(BaseModel):
    """«Внести оплату»: сумма и комментарий обязательны (проверяет services/manual_payments.py)."""

    amount: Decimal | None = None
    comment: str | None = None


class InvoiceItem(BaseModel):
    """A Счёт на оплату linked to this work order - see
    models/work_order_invoice.py. `status` is derived here, not stored:
    Alpha-Auto's own status field(s) for this document type haven't been
    confirmed yet, so "paid/partial/unpaid" is computed from amount vs
    paid_amount rather than guessed."""

    external_number: str | None
    document_date: datetime | None
    amount: Decimal
    paid_amount: Decimal | None
    debt_amount: Decimal | None
    posted: bool | None
    status: str

    model_config = {"from_attributes": True}

    @classmethod
    def from_model(cls, invoice) -> "InvoiceItem":
        paid = invoice.paid_amount or Decimal("0")
        if paid <= 0:
            status = "Не оплачен"
        elif invoice.amount is not None and paid >= invoice.amount:
            status = "Оплачен"
        else:
            status = "Частично оплачен"
        return cls(
            external_number=invoice.external_number,
            document_date=invoice.document_date,
            amount=invoice.amount,
            paid_amount=invoice.paid_amount,
            debt_amount=invoice.debt_amount,
            posted=invoice.posted,
            status=status,
        )


class PlannerRecordOut(BaseModel):
    """Where this ЗН is scheduled, for the detail page's "Перейти к
    записи" button - see services/planner_service.find_planner_record."""

    kind: str  # "body" | "mechanical"
    workshop_id: UUID
    # The planner's own date window should open positioned on this day -
    # see frontend app/planner/page.tsx's `date` query param.
    date: date


class LinkedWorkOrder(BaseModel):
    """A work order created from a repair request - for the card's "Перейти к
    заказ-наряду" button."""

    id: UUID
    external_number: str


class WorkOrderDetail(WorkOrderListItem):
    """Single work order's header (same fields as the list, plus `vin`)
    plus its labor (Работы) and parts (Товары) tabular-section lines, its
    status timeline (oldest first - see
    models/work_order_status_history.py), its payment/settlement snapshots
    (oldest first - see models/work_order_payment_history.py), its real
    dated payments (oldest first - see models/work_order_payment_event.py),
    and its linked Счета на оплату (newest first - see
    models/work_order_invoice.py).

    `vin` is deliberately not on WorkOrderListItem - shown on the detail
    card only, never on the list or dashboard (see
    services/internal_order_rules.py's module docstring)."""

    @model_validator(mode="after")
    def _payment_percent_from_paid_amount(self):
        # Оплачено/долг/% уже выбраны в WorkOrderListItem (данные приходят его model_dump без
        # payments_total): второй раз выбор не повторяем, иначе платежи «потеряются».
        return self

    vin: str | None
    # Free-text staff note - see models/work_order.py's own docstring.
    # Shown/edited on the detail card only, like `vin` above.
    comment: str | None
    # Repair requests only: the work orders made from it that exist here (a number in
    # linked_work_orders whose work order is not imported yet is left out).
    linked_work_order_refs: list[LinkedWorkOrder] = []
    labor: list[WorkOrderLaborLineItem]
    # Исполнители строк работ (связь со строкой - по line_key).
    executors: list[WorkOrderExecutorItem] = []
    parts: list[WorkOrderPartLineItem]
    status_history: list[StatusHistoryItem]
    payment_history: list[PaymentHistoryItem]
    payment_events: list[PaymentEventItem]
    invoices: list[InvoiceItem]
    planner_record: PlannerRecordOut | None


class WorkOrderCommentUpdate(BaseModel):
    comment: str | None = None


class WorkOrderClosedWithoutPaymentUpdate(BaseModel):
    closed_without_payment: bool


class RecommendationItem(BaseModel):
    id: UUID
    item_name: str | None
    comment: str | None
    item_kind: str | None
    quantity: Decimal | None
    amount: Decimal | None
    damage: Decimal | None
    criticality: str | None
    period: date
    actual_until: date | None
    # actual / done / refused / stale - считается при чтении
    status: str
    done_date: datetime | None
    refusal_reason: str | None
    author: str | None
    executor: str | None
    work_order_number: str | None


class RecommendationTotals(BaseModel):
    work: Decimal
    part: Decimal
    total: Decimal


class WorkOrderRecommendations(BaseModel):
    vehicle_description: str | None
    state: Literal["none", "stale", "actual"]
    items: list[RecommendationItem]
    totals: RecommendationTotals  # по актуальным
