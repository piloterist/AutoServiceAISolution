"""Read API for browsing/reporting on Work Orders (table view + dashboard).

Protected by the same bearer token as the import endpoint - there is no
per-user auth system yet (see ARCHITECTURE.md), so this is a deliberate,
temporary compromise: callers (the frontend's own server, not the browser
directly) must present API_TOKEN just like the 1C integration does.
"""

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import verify_api_token
from app.api.v1.endpoints.planner import actor
from app.core.config import get_settings
from app.db.session import get_db
from app.models.work_order_executor import WorkOrderExecutor
from app.schemas.work_order import (
    DepartmentListResponse,
    DepartmentSummaryItem,
    DepartmentSummaryResponse,
    InvoiceItem,
    LinkedWorkOrder,
    ManualPaymentWrite,
    MonthlySummaryItem,
    MonthlySummaryResponse,
    PaymentEventItem,
    PaymentHistoryItem,
    PaymentTrendItem,
    PaymentTrendResponse,
    PlannerRecordOut,
    RecommendationItem,
    RecommendationTotals,
    RepairTypeListResponse,
    RevenuePaidSummaryResponse,
    StatusHistoryItem,
    StatusSummaryItem,
    StatusSummaryResponse,
    TrendSummaryItem,
    TrendSummaryResponse,
    WorkOrderClosedWithoutPaymentUpdate,
    WorkOrderCommentUpdate,
    WorkOrderDetail,
    WorkOrderExecutorItem,
    WorkOrderLaborLineItem,
    WorkOrderListItem,
    WorkOrderListResponse,
    WorkOrderPartLineItem,
    WorkOrderRecommendations,
)
from app.services import (
    bonus_fund_service,
    budget_service,
    manual_payments,
    planner_service,
    recommendation_service,
    request_control_service,
    shop_time_service,
)
from app.services.cockpit_service import _mapped_source_departments
from app.services.internal_order_rules import is_physical_person
from app.services.order_exclusion import (
    order_exclusion,
)
from app.services.role_permissions import FLAG_MANUAL_PAYMENTS, user_has_flag
from app.services.settings_service import get_app_settings, revenue_excluded_repair_types
from app.services.work_order_query_service import (
    delete_work_order,
    department_summary,
    get_work_order,
    list_departments,
    list_invoices,
    list_labor_lines,
    list_linked_work_orders,
    list_part_lines,
    list_payment_events,
    list_payment_history,
    list_recent_revenue_departments,
    list_repair_types,
    list_status_history,
    list_work_orders,
    monthly_summary,
    payment_department_summary,
    payment_event_totals,
    payment_trend_summary,
    revenue_paid_amount,
    status_summary,
    trend_summary,
    update_work_order_closed_without_payment,
    update_work_order_comment,
)

router = APIRouter(tags=["work-orders"], dependencies=[Depends(verify_api_token)])


def _split_departments(departments: str | None) -> list[str] | None:
    """Query param comes in as a single comma-separated string (simplest for
    a plain query param, no repeated-key parsing needed on either side)."""
    if not departments:
        return None
    return [d.strip() for d in departments.split(",") if d.strip()]


def _parse_uuid_list(value: str | None) -> list[UUID] | None:
    """«uuid,uuid,...» -> list; None when the param is absent; 422 on a malformed id."""
    if not value:
        return None
    try:
        return [UUID(part.strip()) for part in value.split(",") if part.strip()] or None
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, detail="workshop_ids: invalid UUID"
        ) from exc


@router.get("/work-orders", response_model=WorkOrderListResponse)
def get_work_orders(
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    departments: str | None = Query(default=None, description="Comma-separated department names"),
    paid_from: datetime | None = Query(
        default=None, description="Restrict to work orders with a real payment (paid_at) in range"
    ),
    paid_to: datetime | None = Query(default=None),
    only_receivables: bool = Query(
        default=False,
        description="Restrict to exactly the work orders behind Cockpit's ДЗ figure",
    ),
    only_revenue: bool = Query(
        default=False,
        description="Restrict to the work orders that make up the dashboard's Выручка figure",
    ),
    budget_revenue: Literal["insurance", "main", "all", "paid", "unpaid", "overdue", "not_due"]
    | None = Query(
        default=None,
        description="Только заказ-наряды ячейки Бюджета «Выручка факт страховые/основные» "
        "за budget_year/budget_month (цех - workshop_id, без него - вся компания)",
    ),
    budget_fund: Literal["bonus"] | None = Query(
        default=None,
        description="С budget_revenue: лист «Бонусный фонд» (внутренние ЗН вместо внешних), "
        "а не «Бюджеты»",
    ),
    budget_year: int | None = Query(default=None),
    budget_month: int | None = Query(default=None, ge=1, le=12),
    budget_year_to: int | None = Query(default=None, description="Конец периода (столбец ИТОГО)"),
    budget_month_to: int | None = Query(default=None, ge=1, le=12),
    workshop_ids: str | None = Query(
        default=None,
        description="С budget_revenue: только эти цеха (UUID через запятую) - «Вся компания» "
        "при скрытых подразделениях; без workshop_id и workshop_ids - все цеха",
    ),
    workshop_id: UUID | None = Query(
        default=None,
        description="Scopes only_receivables (like Cockpit's own filter) and only_request_issues "
        "(the Planner bell's workshop) to one workshop",
    ),
    include_requests: bool = Query(
        default=False,
        description="Also list the repair requests (Заявки на ремонт) - the list page only",
    ),
    only_request_issues: bool = Query(
        default=False,
        description="Only the repair requests with an overdue call in the caller's цех "
        "(the Planner bell's link); implies include_requests",
    ),
    # The work orders list page fetches everything in one call and filters
    # client-side (see WorkOrdersTable) so its own filters stay correct
    # across the whole dataset - it needs a limit comfortably above the
    # real row count, not a tight pagination-style cap. 5000 silently
    # truncated once the export history grew past it (see 1c/TestExportOrders.bsl's
    # 2025-01-01 start date change).
    limit: int = Query(default=100, ge=1, le=100_000),
    offset: int = Query(default=0, ge=0),
    who: tuple[UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> WorkOrderListResponse:
    resolved_departments = _split_departments(departments)
    issue_ids: set[UUID] | None = None
    if only_request_issues:
        include_requests = True
        issue_departments = (
            request_control_service.departments_for_workshop(db, who[0], workshop_id)
            if workshop_id is not None
            else request_control_service.departments_for_user(db, who[0])
        )
        issue_ids = {
            state.request.id
            for state in request_control_service.overdue_states(db, departments=issue_departments)
        }
    if only_receivables and workshop_id is not None:
        # Same workshop -> raw-department-string resolution Cockpit's own
        # ДЗ figure uses - see cockpit_service._receivables/
        # _mapped_source_departments. Overrides a manual `departments` param
        # since a receivables click-through always comes from Cockpit's own
        # цех scope, never a hand-picked department list.
        resolved_departments = _mapped_source_departments(db, workshop_id=workshop_id)

    budget_filters = None
    if budget_revenue is not None:
        if budget_year is None or budget_month is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="budget_revenue requires budget_year and budget_month",
            )
        fact_filters = (
            bonus_fund_service.fact_order_filters
            if budget_fund == "bonus"
            else budget_service.fact_order_filters
        )
        budget_filters = fact_filters(
            db,
            year=budget_year,
            month=budget_month,
            kind=budget_revenue,
            workshop_id=workshop_id,
            year_to=budget_year_to,
            month_to=budget_month_to,
            workshop_ids=_parse_uuid_list(workshop_ids),
        )

    items, total = list_work_orders(
        db,
        date_from=date_from,
        date_to=date_to,
        departments=resolved_departments,
        paid_from=paid_from,
        paid_to=paid_to,
        only_receivables=only_receivables,
        only_revenue=only_revenue,
        extra_filters=budget_filters,
        include_requests=include_requests,
        only_ids=issue_ids,
        limit=limit,
        offset=offset,
    )
    scheduled_ids = planner_service.scheduled_work_order_ids(db, [item.id for item in items])
    request_issues = request_control_service.overdue_for_items(db, items)
    control_enabled = get_app_settings(db).request_control_enabled
    payments_totals = payment_event_totals(db, [item.id for item in items])
    shop_time_service.attach_shop_times(db, items)
    lamps = recommendation_service.lamp_states(db, [item.car_key for item in items])
    for item in items:
        item.recommendation_state = lamps.get(item.car_key, "none")
        item.payments_total = payments_totals.get(item.id)
        # Not a real column - see WorkOrderListItem.is_scheduled's own
        # comment for why a plain transient attribute works fine here.
        item.is_scheduled = item.id in scheduled_ids
        item.has_comment = item.comment is not None
        item.is_individual_customer = is_physical_person(item.customer_name)
        item.request_issue = request_issues.get(item.id)
        # "Дисквалифицирована" is a request-control mark - nothing about it with control off.
        item.request_disqualified = control_enabled and item.request_disqualified_at is not None
    return WorkOrderListResponse(
        items=[WorkOrderListItem.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/work-orders/departments", response_model=DepartmentListResponse)
def get_departments(db: Session = Depends(get_db)) -> DepartmentListResponse:
    return DepartmentListResponse(departments=list_departments(db))


@router.get("/work-orders/repair-types", response_model=RepairTypeListResponse)
def get_repair_types(db: Session = Depends(get_db)) -> RepairTypeListResponse:
    return RepairTypeListResponse(repair_types=list_repair_types(db))


@router.get("/work-orders/summary/monthly", response_model=MonthlySummaryResponse)
def get_monthly_summary(
    date_from: datetime | None = Query(
        default=None, description="Filters/groups by closed_date (ДатаЗакрытия), not document_date"
    ),
    date_to: datetime | None = Query(default=None),
    departments: str | None = Query(default=None, description="Comma-separated department names"),
    db: Session = Depends(get_db),
) -> MonthlySummaryResponse:
    # Revenue reporting only counts work orders in the configured "closed"
    # status(es) - an open/in-progress order's amount isn't earned revenue
    # yet. The status value itself is deployment config (Settings.
    # revenue_statuses), never hardcoded here.
    revenue_statuses = get_settings().revenue_statuses_list
    rows = monthly_summary(
        db,
        date_from=date_from,
        date_to=date_to,
        departments=_split_departments(departments),
        revenue_statuses=revenue_statuses or None,
        exclusion=order_exclusion(get_app_settings(db)),
        excluded_repair_types=revenue_excluded_repair_types(get_app_settings(db)),
    )
    return MonthlySummaryResponse(items=[MonthlySummaryItem(**row) for row in rows])


@router.get("/work-orders/summary/revenue-paid", response_model=RevenuePaidSummaryResponse)
def get_revenue_paid_summary(
    date_from: datetime | None = Query(
        default=None, description="Filters by closed_date (ДатаЗакрытия), not document_date"
    ),
    date_to: datetime | None = Query(default=None),
    departments: str | None = Query(default=None, description="Comma-separated department names"),
    db: Session = Depends(get_db),
) -> RevenuePaidSummaryResponse:
    revenue_statuses = get_settings().revenue_statuses_list
    total = revenue_paid_amount(
        db,
        date_from=date_from,
        date_to=date_to,
        departments=_split_departments(departments),
        revenue_statuses=revenue_statuses or None,
        exclusion=order_exclusion(get_app_settings(db)),
        excluded_repair_types=revenue_excluded_repair_types(get_app_settings(db)),
    )
    return RevenuePaidSummaryResponse(total_amount=total)


def _department_response(
    db: Session, rows: list[dict], selected: list[str] | None
) -> DepartmentSummaryResponse:
    """Ряды с выручкой плюс нулевые строки для остальных подразделений: список не
    зависит от того, была ли за период выручка, и по подразделению всегда можно
    поставить фильтр страницы (конверсия, звонки). При выбранном фильтре - только
    выбранные."""
    present = {row["department"] for row in rows}
    zero_rows = [
        {"department": name, "work_order_count": 0, "total_amount": Decimal("0")}
        for name in list_recent_revenue_departments(db)
        if name not in present and (not selected or name in selected)
    ]
    return DepartmentSummaryResponse(
        items=[DepartmentSummaryItem(**row) for row in [*rows, *zero_rows]]
    )


@router.get("/work-orders/summary/by-department", response_model=DepartmentSummaryResponse)
def get_department_summary(
    date_from: datetime | None = Query(
        default=None, description="Filters by closed_date (ДатаЗакрытия), not document_date"
    ),
    date_to: datetime | None = Query(default=None),
    departments: str | None = Query(default=None, description="Comma-separated department names"),
    db: Session = Depends(get_db),
) -> DepartmentSummaryResponse:
    revenue_statuses = get_settings().revenue_statuses_list
    rows = department_summary(
        db,
        date_from=date_from,
        date_to=date_to,
        departments=_split_departments(departments),
        revenue_statuses=revenue_statuses or None,
        exclusion=order_exclusion(get_app_settings(db)),
        excluded_repair_types=revenue_excluded_repair_types(get_app_settings(db)),
    )
    return _department_response(db, rows, _split_departments(departments))


@router.get("/work-orders/summary/payment-by-department", response_model=DepartmentSummaryResponse)
def get_payment_department_summary(
    date_from: datetime | None = Query(
        default=None, description="Filters by the real payment date (paid_at)"
    ),
    date_to: datetime | None = Query(default=None),
    departments: str | None = Query(default=None, description="Comma-separated department names"),
    db: Session = Depends(get_db),
) -> DepartmentSummaryResponse:
    rows = payment_department_summary(
        db,
        date_from=date_from,
        date_to=date_to,
        departments=_split_departments(departments),
        exclusion=order_exclusion(get_app_settings(db)),
    )
    return _department_response(db, rows, _split_departments(departments))


@router.get("/work-orders/summary/by-status", response_model=StatusSummaryResponse)
def get_status_summary(
    date_from: datetime | None = Query(
        default=None, description="Filters by document_date, not closed_date"
    ),
    date_to: datetime | None = Query(default=None),
    departments: str | None = Query(default=None, description="Comma-separated department names"),
    db: Session = Depends(get_db),
) -> StatusSummaryResponse:
    # Deliberately NOT restricted to revenue_statuses - this chart exists
    # specifically to show the distribution across every status, not just
    # the ones that count as recognized revenue.
    rows = status_summary(
        db,
        date_from=date_from,
        date_to=date_to,
        departments=_split_departments(departments),
        exclusion=order_exclusion(get_app_settings(db)),
    )
    return StatusSummaryResponse(items=[StatusSummaryItem(**row) for row in rows])


@router.get("/work-orders/summary/trend", response_model=TrendSummaryResponse)
def get_trend_summary(
    date_from: datetime = Query(
        ..., description="Filters/groups by closed_date; bucket size auto-detects from the span"
    ),
    date_to: datetime = Query(...),
    departments: str | None = Query(default=None, description="Comma-separated department names"),
    granularity: str | None = Query(
        default=None,
        pattern="^(day|week|month)$",
        description="Overrides auto-detected bucket size",
    ),
    db: Session = Depends(get_db),
) -> TrendSummaryResponse:
    # Used for the dashboard's period-over-period trend chart: the caller
    # fetches this twice (current period, previous period) and relies on
    # both auto-detecting the same granularity, since the two periods are
    # the same length by construction (see app/dashboard/page.tsx).
    revenue_statuses = get_settings().revenue_statuses_list
    rows, resolved_granularity = trend_summary(
        db,
        date_from=date_from,
        date_to=date_to,
        departments=_split_departments(departments),
        revenue_statuses=revenue_statuses or None,
        exclusion=order_exclusion(get_app_settings(db)),
        excluded_repair_types=revenue_excluded_repair_types(get_app_settings(db)),
        granularity=granularity,
    )
    return TrendSummaryResponse(
        items=[TrendSummaryItem(**row) for row in rows], granularity=resolved_granularity
    )


@router.get("/work-orders/summary/payment-trend", response_model=PaymentTrendResponse)
def get_payment_trend_summary(
    date_from: datetime = Query(
        ...,
        description="Filters/groups by the real payment date (paid_at)",
    ),
    date_to: datetime = Query(...),
    departments: str | None = Query(default=None, description="Comma-separated department names"),
    granularity: str | None = Query(
        default=None,
        pattern="^(day|week|month)$",
        description="Pass the same value /summary/trend resolved to, to align both charts' buckets",
    ),
    db: Session = Depends(get_db),
) -> PaymentTrendResponse:
    rows, resolved_granularity = payment_trend_summary(
        db,
        date_from=date_from,
        date_to=date_to,
        departments=_split_departments(departments),
        exclusion=order_exclusion(get_app_settings(db)),
        granularity=granularity,
    )
    return PaymentTrendResponse(
        items=[PaymentTrendItem(**row) for row in rows], granularity=resolved_granularity
    )


@router.get("/work-orders/{work_order_id}", response_model=WorkOrderDetail)
def get_work_order_detail(work_order_id: UUID, db: Session = Depends(get_db)) -> WorkOrderDetail:
    """Header (same fields as the list row) plus labor/parts tabular-section
    lines for one work order - backs the work order detail page.

    Registered after the literal-path routes above (/departments,
    /summary/...) on purpose: FastAPI/Starlette matches routes in
    registration order, so a generic /{work_order_id} route registered
    first would swallow those literal paths as an (invalid) id instead of
    falling through to them.
    """
    work_order = get_work_order(db, work_order_id)
    if work_order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work order not found")

    record = planner_service.find_planner_record(db, work_order_id)
    work_order.is_scheduled = record is not None
    work_order.has_comment = work_order.comment is not None
    work_order.is_individual_customer = is_physical_person(work_order.customer_name)
    work_order.payments_total = payment_event_totals(db, [work_order_id]).get(work_order_id)
    shop_time_service.attach_shop_times(db, [work_order])
    work_order.recommendation_state = recommendation_service.lamp_states(
        db, [work_order.car_key]
    ).get(work_order.car_key, "none")

    return WorkOrderDetail(
        **WorkOrderListItem.model_validate(work_order).model_dump(),
        vin=work_order.vin,
        comment=work_order.comment,
        linked_work_order_refs=[
            LinkedWorkOrder(id=row.id, external_number=row.external_number)
            for row in list_linked_work_orders(db, work_order)
        ],
        planner_record=PlannerRecordOut(
            kind=record.kind, workshop_id=record.workshop_id, date=record.date
        )
        if record
        else None,
        labor=[
            WorkOrderLaborLineItem.model_validate(line)
            for line in list_labor_lines(db, work_order_id)
        ],
        executors=[
            WorkOrderExecutorItem.model_validate(row)
            for row in db.scalars(
                select(WorkOrderExecutor)
                .where(WorkOrderExecutor.work_order_id == work_order_id)
                .order_by(WorkOrderExecutor.employee_name)
            )
        ],
        parts=[
            WorkOrderPartLineItem.model_validate(line)
            for line in list_part_lines(db, work_order_id)
        ],
        status_history=[
            StatusHistoryItem.model_validate(row) for row in list_status_history(db, work_order_id)
        ],
        payment_history=[
            PaymentHistoryItem.model_validate(row)
            for row in list_payment_history(db, work_order_id)
        ],
        payment_events=[
            PaymentEventItem.model_validate(row) for row in list_payment_events(db, work_order_id)
        ],
        invoices=[InvoiceItem.from_model(row) for row in list_invoices(db, work_order_id)],
    )


@router.get("/work-orders/{work_order_id}/recommendations", response_model=WorkOrderRecommendations)
def get_work_order_recommendations(
    work_order_id: UUID, db: Session = Depends(get_db)
) -> WorkOrderRecommendations:
    """Рекомендации по автомобилю заказ-наряда (окно по «лампочке» в карточке ЗН)."""
    work_order = get_work_order(db, work_order_id)
    if work_order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work order not found")
    records = (
        recommendation_service.list_for_car(db, work_order.car_key) if work_order.car_key else []
    )
    items = [
        RecommendationItem(
            id=rec.id,
            item_name=rec.item_name,
            comment=rec.comment,
            item_kind=rec.item_kind,
            quantity=rec.quantity,
            amount=rec.amount,
            damage=rec.damage,
            criticality=rec.criticality,
            period=rec.period,
            actual_until=rec.actual_until,
            status=recommendation_service.status_of(rec),
            done_date=rec.done_date,
            refusal_reason=rec.refusal_reason,
            author=rec.author,
            executor=rec.executor,
            work_order_number=rec.work_order_number,
        )
        for rec in records
    ]
    actual = [rec for rec in records if recommendation_service.status_of(rec) == "actual"]
    state = "none" if not records else ("actual" if actual else "stale")
    return WorkOrderRecommendations(
        vehicle_description=records[0].vehicle_description
        if records
        else work_order.vehicle_description,
        state=state,
        items=items,
        totals=RecommendationTotals(**recommendation_service.totals(actual)),
    )


def _manual_payment_call(db: Session, who: tuple[UUID | None, str], action):
    """Право «Ручная оплата ЗН» проверяется и здесь (по X-Actor-User-Id), не только в интерфейсе."""
    user_id, name = who
    if not user_has_flag(db, user_id, FLAG_MANUAL_PAYMENTS):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Нет права на ручную оплату")
    try:
        return action(user_id, name)
    except manual_payments.ManualPaymentError as exc:
        raise HTTPException(exc.status, detail=str(exc)) from exc


@router.post("/work-orders/{work_order_id}/payments", response_model=PaymentEventItem)
def create_manual_payment(
    work_order_id: UUID,
    payload: ManualPaymentWrite,
    who: tuple[UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> PaymentEventItem:
    """«Внести оплату» - строка в истории оплат; дата и время - момент создания."""
    event = _manual_payment_call(
        db,
        who,
        lambda uid, name: manual_payments.create_payment(
            db,
            work_order_id,
            amount=payload.amount,
            comment=payload.comment,
            actor_user_id=uid,
            actor_name=name,
        ),
    )
    return PaymentEventItem.model_validate(event)


@router.put("/work-orders/{work_order_id}/payments/{event_id}", response_model=PaymentEventItem)
def update_manual_payment(
    work_order_id: UUID,
    event_id: UUID,
    payload: ManualPaymentWrite,
    who: tuple[UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> PaymentEventItem:
    event = _manual_payment_call(
        db,
        who,
        lambda uid, name: manual_payments.update_payment(
            db,
            work_order_id,
            event_id,
            amount=payload.amount,
            comment=payload.comment,
            actor_user_id=uid,
            actor_name=name,
        ),
    )
    return PaymentEventItem.model_validate(event)


@router.delete("/work-orders/{work_order_id}/payments/{event_id}", status_code=204)
def delete_manual_payment(
    work_order_id: UUID,
    event_id: UUID,
    who: tuple[UUID | None, str] = Depends(actor),
    db: Session = Depends(get_db),
) -> None:
    _manual_payment_call(
        db,
        who,
        lambda uid, name: manual_payments.delete_payment(
            db, work_order_id, event_id, actor_user_id=uid, actor_name=name
        ),
    )


@router.patch("/work-orders/{work_order_id}/comment", response_model=WorkOrderCommentUpdate)
def update_work_order_comment_endpoint(
    work_order_id: UUID, payload: WorkOrderCommentUpdate, db: Session = Depends(get_db)
) -> WorkOrderCommentUpdate:
    """Saves the detail card's free-text "Комментарий" field - the one
    user-editable field on an otherwise read-only (1C-imported) work order."""
    work_order = update_work_order_comment(db, work_order_id, payload.comment)
    if work_order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work order not found")
    return WorkOrderCommentUpdate(comment=work_order.comment)


@router.patch(
    "/work-orders/{work_order_id}/closed-without-payment",
    response_model=WorkOrderClosedWithoutPaymentUpdate,
)
def update_work_order_closed_without_payment_endpoint(
    work_order_id: UUID, payload: WorkOrderClosedWithoutPaymentUpdate, db: Session = Depends(get_db)
) -> WorkOrderClosedWithoutPaymentUpdate:
    """Saves the detail card's "Закрыть без оплат" checkbox - Админ role
    only. There's no per-request user auth on this API yet (see this
    module's own docstring), so the role check happens in the frontend's
    own API route/middleware, not here - see middleware.ts's isAdminApi."""
    work_order = update_work_order_closed_without_payment(
        db, work_order_id, payload.closed_without_payment
    )
    if work_order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work order not found")
    return WorkOrderClosedWithoutPaymentUpdate(
        closed_without_payment=work_order.closed_without_payment
    )


@router.delete("/work-orders/{work_order_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_work_order(work_order_id: UUID, db: Session = Depends(get_db)) -> None:
    """Manual cleanup of a bad/test record - not part of the normal 1C flow."""
    deleted = delete_work_order(db, work_order_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Work order not found")
