// Server-only helper for calling the backend's protected API.
//
// Deliberately NOT called from client components: BACKEND_API_TOKEN must
// never reach the browser. Only Server Components / route handlers may
// import this file - the browser talks to same-origin /api/* proxy routes
// instead (see app/api/admin/*, app/api/planner/*), which hold this token
// server-side and forward the caller's own session identity (for Planner
// writes' audit logging) via X-Actor-* headers instead.
import "server-only";

import type { BudgetRevenueKind } from "@/lib/budget-revenue";
import { API_URL } from "@/lib/config";

export type WorkOrderListItem = {
  id: string;
  external_number: string;
  // "work_order" (Заказ-наряд) or "repair_request" (Заявка на ремонт - a free defect-check
  // visit; no revenue/payments). Rows cached before this field existed have none = work order.
  doc_type?: "work_order" | "repair_request";
  // Repair requests: numbers of the work orders created from it, comma-separated.
  linked_work_orders?: string | null;
  document_date: string;
  // Alpha-Auto's own document requisites (ДатаСоздания/ДатаНачала/
  // ДатаОкончания/ДатаЗакрытия) - distinct from document_date above.
  created_date: string | null;
  start_date: string | null;
  end_date: string | null;
  closed_date: string | null;
  customer_name: string | null;
  phone: string | null;
  payer_name: string | null;
  vehicle_description: string | null;
  status: string | null;
  department: string | null;
  // ЗаказНаряд.ВидРемонта - accident repair, scheduled maintenance,
  // warranty, etc; exact values are per-client 1C data.
  repair_type: string | null;
  // ЗаказНаряд.Организация - which of the client's own legal entities the
  // work order was raised under.
  organization: string | null;
  // Computed at import time from the car's VIN + org/payer rules (see
  // backend services/internal_order_rules.py) - "Специфика PanMotors".
  // Shown and filterable on the list; AppSettings.order_exclusion_mode ("internal")
  // can additionally exclude these from dashboard aggregates entirely.
  is_internal: boolean;
  amount: string;
  // Settlement state as of the last import - 5S AUTO's own
  // ВзаиморасчетыКомпании calculation (see 1c/TestExportOrders.bsl), not
  // recomputed here. null just means the source export didn't send
  // payment data for this work order yet.
  deal_amount: string | null;
  debt_amount: string | null;
  paid_amount: string | null;
  payment_percent: string | null;
  // Whether this ЗН has any Планировщик record (either цех) - see backend
  // services/planner_service.scheduled_work_order_ids. Feeds the Work
  // Orders list's "Запланирован" Да/Нет column/filter.
  is_scheduled: boolean;
  // Whether WorkOrder.comment is set - drives the small "has a note" icon
  // next to "Номер" on the list (see WorkOrdersTable.tsx). The comment
  // text itself isn't shipped here - see WorkOrderDetail.comment.
  has_comment: boolean;
  // Staff-set "Закрыть без оплат" flag (product ask, 2026-10-07) -
  // settable only by the Админ role (see
  // app/api/work-orders/[id]/closed-without-payment/route.ts, middleware.ts).
  // Drives the red ₽ icon next to "Номер" on the list and excludes this
  // order from ДЗ (receivables) entirely - see backend
  // work_order_query_service.list_work_orders/cockpit_service._receivables.
  closed_without_payment: boolean;
  // Whether customer_name (контрагент) reads as an individual rather than
  // a company/IP - backend services/internal_order_rules.is_physical_person
  // applied to customer_name, not a real column. Drives the "Физ.лицо"
  // list filter and the closed/unpaid/individual row highlight (see
  // WorkOrdersTable.tsx) - product ask, 2026-10-17.
  is_individual_customer: boolean;
  // Repair requests (контроль заявок): "first" / "second" = the first / second call to the
  // client is overdue - the list paints such rows pink; the request was disqualified by staff.
  // Rows cached before these fields existed have neither (= no issue).
  request_issue?: RequestIssueKind | null;
  request_disqualified?: boolean;
  // Время в цеху по видеоконтролю (ч, в рабочее время), оплаченные нормочасы и окупаемость, %
  // (backend services/shop_time_service.py); null у ЗН цехов без видеоконтроля - там прочерки.
  // is_losing: закрытый ЗН с окупаемостью ниже 100% - жёлтая строка и фильтр «Минусовые машины».
  shop_hours?: string | null;
  norm_hours?: string | null;
  payback_percent?: string | null;
  is_losing?: boolean;
  // «Лампочка» рекомендаций по автомобилю ЗН: none - нет, stale - есть, но нет актуальных, actual - есть актуальные.
  recommendation_state?: RecommendationState;
};

export type RecommendationState = "none" | "stale" | "actual";

export type RequestIssueKind = "first" | "second";

export type WorkOrderListResponse = {
  items: WorkOrderListItem[];
  total: number;
  limit: number;
  offset: number;
};

export type MonthlySummaryItem = {
  month: string; // "YYYY-MM"
  work_order_count: number;
  total_amount: string;
};

export type MonthlySummaryResponse = {
  items: MonthlySummaryItem[];
};

export type RevenuePaidSummaryResponse = {
  // Of the work orders making up the revenue figure for this period, how
  // much of their amount is actually paid - the small badge on the
  // "Выручка за период" tile.
  total_amount: string;
};

export type DepartmentSummaryItem = {
  department: string;
  work_order_count: number;
  total_amount: string;
};

export type DepartmentSummaryResponse = {
  items: DepartmentSummaryItem[];
};

export type DepartmentListResponse = {
  departments: string[];
};

export type RepairTypeListResponse = {
  repair_types: string[];
};

export type OrderExclusionMode = "none" | "internal" | "external";

export type AppSettings = {
  // Контроль заявок на ремонт (backend services/request_control_service.py): master switch,
  // the days from the request's creation by which the 1st / 2nd conversation with the client
  // must have happened, the minimum talk time that makes a call an attempt, the yellow
  // popup in the Planner and its period, and the age after which a request is disqualified.
  request_control_enabled: boolean;
  request_first_call_days: number;
  request_second_call_days: number;
  request_min_talk_sec: number;
  request_popup_enabled: boolean;
  request_popup_interval_minutes: number;
  request_auto_disqualify_days: number;
  // Доска задач CRM: days a card may sit in "На контроле" before it turns pink / red
  // (backend services/crm_task_service.py).
  crm_task_warn_days: number;
  crm_task_overdue_days: number;
  // Days after which a card in "Отказ" / "Заказ-наряд" goes to the board's archive.
  crm_task_archive_days: number;
  // Видеоконтроль: true - запись ищется только на посту камеры; false - на всех постах цеха.
  control_posts_enabled: boolean;
  // Стоимость нормочаса, руб. (окупаемость ЗН: нормочасы = стоимость работ / эта цифра).
  norm_hour_cost: number | string;
  // Касса: the locked period (both inclusive, "YYYY-MM-DD") - no cash entry
  // can be created, changed or deleted on those days. Both set or both null.
  cash_lock_from: string | null;
  cash_lock_to: string | null;
  // ЗаказНаряд.ВидРемонта value that identifies an insurance-company
  // repair - one of the values from getRepairTypes(), or null if not
  // configured yet. Older, separate feature - not related to is_internal
  // below (see "Специфика PanMotors" fields).
  insurance_repair_type: string | null;
  exclude_internal_insurance: boolean;
  // "Специфика PanMotors" group - what the dashboard-style figures leave out:
  // nothing / the internal orders / the insurance ones (backend services/order_exclusion.py).
  order_exclusion_mode: OrderExclusionMode;
  // «Аллоцировать внешние»: на Бюджетах выручка страхового ЗН делится между цехами его
  // внутренних ЗН пропорционально их суммам (backend services/insurance_allocation.py).
  allocate_external: boolean;
  // Debts older than this many days are not shown (ДЗ table, ESP plate); null = no limit.
  receivables_max_age_days: number | null;
  // Not wired to any filtering logic yet - deliberately inert (see
  // SettingsForm.tsx).
  hide_internal_orders: boolean;
  // ЗаказНаряд.ВидРемонта values that count as warranty work - multi-select
  // (several distinct repair-type strings can all mean "warranty" for this
  // client). Feeds the Финансы -> Дебиторская задолженность aging table's
  // own Все/Страховые/Текущие filter only (see ReceivablesAgingView.tsx) -
  // not cockpit's own ДЗ figure, not the work orders list.
  warranty_repair_types: string[];
  // "Виртуальные" (2026-10-25): picked from the same list; like the warranty
  // ones they never count as revenue on any tab.
  virtual_repair_types: string[];
  // Runtime on/off switch for the Planner's "Получить ЗН" live 5Systems
  // plate lookup - see backend/app/models/app_settings.py for how this
  // differs from ENABLE_FIVESYSTEMS_LOOKUP (the env var).
  fivesystems_api_enabled: boolean;
  // "ЧЧ:ММ", Moscow time - every non-Admin session still active at/after
  // this time gets force-logged-out (see lib/auth.ts's nextDailyBoundary).
  daily_logout_time: string;
  // Auto-links an unlinked Planner record (WorkshopJob/BodyCar with no
  // ЗН yet) to a work order imported shortly afterward, matched by phone
  // or VIN - see backend services/planner_service.auto_match_planner_records
  // and services/planner_match_relay.py. Off by default.
  planner_auto_match_enabled: boolean;
  planner_auto_match_interval_minutes: number;
  // Hides ЗН already "Закрыт"/"Выполнен" from the Planner's "Заказ-наряд"
  // search (WorkOrderAutocomplete) - see backend services/planner_service.
  // search_work_orders. Off by default.
  planner_search_exclude_closed_orders: boolean;
  // Планировщик: автообновление страницы, секунд (0 - выключено).
  planner_refresh_sec: number;
  // Доска задач CRM: автообновление, секунд (0 - выключено).
  crm_board_refresh_sec: number;
  // Планировщик: через сколько секунд бездействия открытая запись сама сохраняется и закрывается (0 - не закрывать).
  planner_dialog_idle_sec: number;
};

export type StatusSummaryItem = {
  status: string;
  work_order_count: number;
  total_amount: string;
};

export type StatusSummaryResponse = {
  items: StatusSummaryItem[];
};

export type TrendSummaryItem = {
  period: string; // "YYYY-MM-DD" - start of the bucket (day/week/month)
  work_order_count: number;
  total_amount: string;
};

export type TrendSummaryResponse = {
  items: TrendSummaryItem[];
  granularity: "day" | "week" | "month";
};

export type PaymentTrendItem = {
  period: string; // "YYYY-MM-DD" - start of the bucket (day/week/month)
  // Sum of real payment amounts whose actual 1C payment date falls in this
  // bucket (see getPaymentTrendSummary below).
  total_amount: string;
};

export type PaymentTrendResponse = {
  items: PaymentTrendItem[];
  granularity: "day" | "week" | "month";
};

export type WorkOrderExecutorItem = {
  line_key: string | null;
  employee_name: string | null;
  workshop_name: string | null;
  percent: string | null;
};

export type WorkOrderLaborLineItem = {
  // 1С «Идентификатор строки работы»: по нему к строке привязаны исполнители.
  line_key?: string | null;
  operation_name: string | null;
  price: string | null;
  amount: string | null; // before the discount
  // Filled from the export of 2026-10-28; null for older lines.
  discount_percent: string | null;
  discount_amount: string | null;
  total_amount: string | null; // after the discount
  discount_name: string | null;
};

export type WorkOrderPartLineItem = {
  item_name: string | null;
  quantity: string | null;
  price: string | null;
  amount: string | null; // before the discount
  discount_percent: string | null;
  discount_amount: string | null;
  total_amount: string | null; // after the discount
  discount_name: string | null;
};

export type StatusHistoryItem = {
  // A real status change, sourced from 1C's own
  // РегистрСведений.пп_ВерсииОбъектов version log (see
  // models/work_order_status_history.py on the backend) - changed_at is
  // 1C's own ДатаВерсии, never an import/observation timestamp.
  status: string;
  changed_at: string;
  author: string | null;
  // Technical/traceability fields - not shown in the UI.
  version_number: number;
  status_uuid: string | null;
};

export type PaymentHistoryItem = {
  observed_at: string;
  deal_amount: string | null;
  debt_amount: string | null;
  paid_amount: string | null;
  payment_percent: string | null;
};

export type PaymentEventItem = {
  id: string;
  // The real 1C payment date - not when we happened to import/observe it.
  paid_at: string;
  amount: string;
  source_document_type: string | null;
  source_document_number: string | null;
  // A duplicate line of the same payment - not counted anywhere, shown in red.
  is_fictitious: boolean;
  // Внесена руками на карточке («Внести оплату»): комментарий вместо документа, кто создал;
  // только такие строки можно изменить или удалить.
  is_manual: boolean;
  comment: string | null;
  created_by_name: string | null;
};

// Счёт на оплату linked to this work order - see backend
// schemas/work_order.py's InvoiceItem and models/work_order_invoice.py.
export type InvoiceItem = {
  external_number: string | null;
  document_date: string | null;
  amount: string;
  paid_amount: string | null;
  debt_amount: string | null;
  posted: boolean | null;
  // Derived on the backend from amount vs paid_amount - "Оплачен" |
  // "Частично оплачен" | "Не оплачен" (Alpha-Auto's own status field(s)
  // for this document type aren't confirmed yet, so this isn't a raw 1C
  // passthrough).
  status: string;
};

// Where this ЗН is scheduled, for the detail page's "Перейти к записи"
// button - see backend services/planner_service.find_planner_record.
export type PlannerRecordRef = {
  kind: "body" | "mechanical";
  workshop_id: string;
  date: string; // "YYYY-MM-DD" - the planner's own date window positions on this day
};

export type WorkOrderDetail = WorkOrderListItem & {
  // ЗаказНаряд.Автомобиль.VIN - shown on the detail card only, never on
  // the list or dashboard (see backend services/internal_order_rules.py).
  vin: string | null;
  // Free-text staff note - the one user-editable field on this otherwise
  // read-only (1C-imported) card. See updateWorkOrderComment below.
  comment: string | null;
  // Repair requests: the work orders made from it that exist in the system.
  linked_work_order_refs?: { id: string; external_number: string }[];
  labor: WorkOrderLaborLineItem[];
  executors?: WorkOrderExecutorItem[];
  parts: WorkOrderPartLineItem[];
  status_history: StatusHistoryItem[];
  payment_history: PaymentHistoryItem[];
  payment_events: PaymentEventItem[];
  invoices: InvoiceItem[];
  planner_record: PlannerRecordRef | null;
};

export type RecommendationItem = {
  id: string;
  item_name: string | null;
  comment: string | null;
  item_kind: string | null;
  quantity: string | null;
  amount: string | null;
  damage: string | null;
  criticality: string | null;
  period: string;
  actual_until: string | null;
  status: "actual" | "done" | "refused" | "stale";
  done_date: string | null;
  refusal_reason: string | null;
  author: string | null;
  executor: string | null;
  work_order_number: string | null;
};

export type WorkOrderRecommendations = {
  vehicle_description: string | null;
  state: RecommendationState;
  items: RecommendationItem[];
  totals: { work: string; part: string; total: string };
};

/** Рекомендации по автомобилю заказ-наряда (окно по «лампочке»). */
export function getWorkOrderRecommendations(id: string): Promise<WorkOrderRecommendations> {
  return backendGet<WorkOrderRecommendations>(`/api/v1/work-orders/${id}/recommendations`);
}

/** Status of the local mirror (banner): `mirror: false` on the real site. */
export async function getMirrorStatus(): Promise<{
  mirror: boolean;
  refreshed_at?: string;
  seconds?: number;
}> {
  return backendGet("/api/v1/mirror/status");
}

function backendToken(): string {
  const token = process.env.BACKEND_API_TOKEN;
  if (!token) {
    throw new Error(
      "BACKEND_API_TOKEN is not set - required for the frontend's server-side backend calls (see .env.example).",
    );
  }
  return token;
}

async function backendGet<T>(
  path: string,
  params?: Record<string, string>,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  const url = new URL(path, API_URL);
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value) url.searchParams.set(key, value);
    }
  }

  const res = await fetch(url, {
    headers: { Authorization: `Bearer ${backendToken()}`, ...extraHeaders },
    cache: "no-store",
  });

  if (!res.ok) {
    throw new Error(`Backend request failed: ${res.status} ${await res.text()}`);
  }

  return res.json() as Promise<T>;
}

export async function fetchLeadPhoto(
  leadId: string,
  filename: string,
): Promise<{ body: ArrayBuffer; contentType: string } | null> {
  const res = await fetch(new URL(`/api/v1/leads/${leadId}/photos/${filename}`, API_URL), {
    headers: { Authorization: `Bearer ${backendToken()}` },
    cache: "no-store",
  });
  if (!res.ok) return null;
  return { body: await res.arrayBuffer(), contentType: res.headers.get("content-type") ?? "application/octet-stream" };
}

// PLAY button (product ask, 2026-10-21, both Телефония and a lead's call
// list) - same proxy-through-our-backend shape as fetchLeadPhoto above, so
// the browser never needs Zeon credentials. See backend endpoints/
// telephony.py's GET /calls/{call_id}/recording.
export async function fetchCallRecording(
  callId: string,
): Promise<{ body: ArrayBuffer; contentType: string } | null> {
  const res = await fetch(new URL(`/api/v1/telephony/calls/${callId}/recording`, API_URL), {
    headers: { Authorization: `Bearer ${backendToken()}` },
    cache: "no-store",
  });
  if (!res.ok) return null;
  return { body: await res.arrayBuffer(), contentType: res.headers.get("content-type") ?? "audio/mpeg" };
}

async function backendPut<T>(
  path: string,
  body: unknown,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  const res = await fetch(new URL(path, API_URL), {
    method: "PUT",
    headers: {
      Authorization: `Bearer ${backendToken()}`,
      "Content-Type": "application/json",
      ...extraHeaders,
    },
    body: JSON.stringify(body),
    cache: "no-store",
  });

  if (!res.ok) {
    throw new Error(`Backend request failed: ${res.status} ${await res.text()}`);
  }

  return res.json() as Promise<T>;
}

async function backendPatch<T>(
  path: string,
  body: unknown,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  const res = await fetch(new URL(path, API_URL), {
    method: "PATCH",
    headers: {
      Authorization: `Bearer ${backendToken()}`,
      "Content-Type": "application/json",
      ...extraHeaders,
    },
    body: JSON.stringify(body),
    cache: "no-store",
  });

  if (!res.ok) {
    throw new Error(`Backend request failed: ${res.status} ${await res.text()}`);
  }

  return res.json() as Promise<T>;
}

async function backendPost<T>(
  path: string,
  body: unknown,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  const res = await fetch(new URL(path, API_URL), {
    method: "POST",
    headers: {
      Authorization: `Bearer ${backendToken()}`,
      "Content-Type": "application/json",
      ...extraHeaders,
    },
    body: JSON.stringify(body),
    cache: "no-store",
  });

  if (!res.ok) {
    throw new Error(`Backend request failed: ${res.status} ${await res.text()}`);
  }

  return res.json() as Promise<T>;
}

async function backendDelete(path: string, extraHeaders?: Record<string, string>): Promise<void> {
  const res = await fetch(new URL(path, API_URL), {
    method: "DELETE",
    headers: { Authorization: `Bearer ${backendToken()}`, ...extraHeaders },
    cache: "no-store",
  });

  if (!res.ok) {
    throw new Error(`Backend request failed: ${res.status} ${await res.text()}`);
  }
}

type PeriodAndDepartmentParams = {
  dateFrom?: string;
  dateTo?: string;
  departments?: string[];
};

function departmentsParam(departments?: string[]): string {
  return departments && departments.length > 0 ? departments.join(",") : "";
}

/** The date pickers feeding `dateTo` are date-only (no time component), but
 * the backend treats `date_to` as an EXCLUSIVE upper bound
 * (`closed_date < date_to` / `document_date < date_to`) - sending a bare
 * "YYYY-MM-DD" as-is would exclude everything on that day, when picking
 * "по 13.09" obviously should include all of the 13th. Push it to the
 * start of the next day before sending, computed in UTC (matching how the
 * date-only string itself parses as UTC midnight) so this doesn't depend on
 * the server container's local timezone. */
function dateToParam(dateTo?: string): string {
  if (!dateTo) return "";
  const parsed = new Date(dateTo);
  if (Number.isNaN(parsed.getTime())) return dateTo;
  parsed.setUTCDate(parsed.getUTCDate() + 1);
  return parsed.toISOString().slice(0, 10);
}

export function getWorkOrders(
  params?: PeriodAndDepartmentParams & {
    /** Restricts to work orders with a real payment (paid_at) in this
     * range - what the dashboard's "Оплаты за период" tile links to (see
     * work_order_query_service.list_work_orders on the backend). Distinct
     * from dateFrom/dateTo, which filter by document_date. */
    paidFrom?: string;
    paidTo?: string;
    /** Restricts to exactly the work orders behind Cockpit's ДЗ figure (see
     * work_order_query_service.list_work_orders's only_receivables) - what
     * the ДЗ bar on Cockpit links to. `workshopId` scopes it the same way
     * Cockpit's own цех filter does; omitted means company-wide. */
    onlyReceivables?: boolean;
    /** Restricts to exactly the work orders behind the dashboard's Выручка
     * figure (closed, revenue status, not Гарантийный/Виртуальный) - what the
     * Выручка tile links to; the period/department come from the link's own
     * closed_from/closed_to/departments. */
    onlyRevenue?: boolean;
    /** Только ЗН ячейки Бюджета «Выручка факт страховые/основные» (цех - workshopId, без него -
     * вся компания). */
    budgetRevenue?: {
      kind: BudgetRevenueKind;
      year: number;
      month: number;
      yearTo?: number;
      monthTo?: number;
      fund?: "bonus";
      workshopIds?: string[];
    };
    workshopId?: string;
    /** Also list the repair requests (Заявки на ремонт) - the work orders list page. */
    includeRequests?: boolean;
    /** Only the repair requests with an overdue call in the caller's цех - what the
     * Planner's bell links to. Needs `actor` (whose цех). */
    onlyRequestIssues?: boolean;
    actor?: { id: string; fullName: string };
    limit?: number;
    offset?: number;
  },
): Promise<WorkOrderListResponse> {
  return backendGet<WorkOrderListResponse>(
    "/api/v1/work-orders",
    {
      date_from: params?.dateFrom ?? "",
      date_to: dateToParam(params?.dateTo),
      departments: departmentsParam(params?.departments),
      paid_from: params?.paidFrom ?? "",
      paid_to: dateToParam(params?.paidTo),
      only_receivables: params?.onlyReceivables ? "true" : "",
      only_revenue: params?.onlyRevenue ? "true" : "",
      budget_revenue: params?.budgetRevenue?.kind ?? "",
      budget_fund: params?.budgetRevenue?.fund ?? "",
      budget_year: params?.budgetRevenue ? String(params.budgetRevenue.year) : "",
      budget_month: params?.budgetRevenue ? String(params.budgetRevenue.month) : "",
      budget_year_to: params?.budgetRevenue?.yearTo ? String(params.budgetRevenue.yearTo) : "",
      budget_month_to: params?.budgetRevenue?.monthTo ? String(params.budgetRevenue.monthTo) : "",
      workshop_id: params?.workshopId ?? "",
      workshop_ids: params?.budgetRevenue?.workshopIds?.join(",") ?? "",
      include_requests: params?.includeRequests ? "true" : "",
      only_request_issues: params?.onlyRequestIssues ? "true" : "",
      limit: params?.limit ? String(params.limit) : "",
      offset: params?.offset ? String(params.offset) : "",
    },
    params?.actor ? actorHeaders(params.actor) : undefined,
  );
}

// Конверсия новых клиентов в заказ-наряды за период (страница Аналитика) -
// see backend conversion_service.get_conversion_summary for the rules.
export type ConversionSummary = {
  start_date: string;
  end_date: string;
  calls_total: number;
  talk_phones: number;
  topic_phones: number;
  new_clients: number;
  converted_new_clients: number;
  work_orders_new_clients: number;
  work_orders_total: number;
  // Of the period's work orders: those preceded by a target call of the same
  // number (counted in the funnels), and the rest (walk-ins, repeat clients...).
  work_orders_after_call: number;
  work_orders_without_call: number;
  conversion_pct: number | null;
  // The same funnel for existing clients (all earlier work orders finished).
  existing_topic_phones: number;
  existing_excluded: number;
  existing_clients: number;
  converted_existing_clients: number;
  work_orders_existing_clients: number;
  // The repair requests (Заявки на ремонт) they got - counted like work orders in the conversion.
  repair_requests_new_clients: number;
  repair_requests_existing_clients: number;
  existing_conversion_pct: number | null;
  // Figures beside the donuts, all in unique phone numbers: the target ones
  // (= new_clients + existing_clients) and those missed and never reached
  // within the period.
  target_phones: number;
  unanswered_new: number;
  unanswered_existing: number;
};

// The work orders counted in a donut's "Заказ-нарядов" figure.
export function getConversionWorkOrderIds(params: {
  kind: "new" | "existing" | "new_requests" | "existing_requests" | "total" | "after_call" | "without_call";
  startDate: string;
  endDate: string;
  departments?: string[];
  includeRequests?: boolean;
}): Promise<{ work_order_ids: string[] }> {
  return backendGet<{ work_order_ids: string[] }>("/api/v1/telephony/conversion/work-orders", {
    kind: params.kind,
    start_date: params.startDate,
    end_date: params.endDate,
    departments: departmentsParam(params.departments),
    include_requests: params.includeRequests ? "true" : "",
  });
}

export function getConversionSummary(params: {
  dateFrom: string;
  dateTo: string;
  // The dashboard's department filter (raw 1C names): the figures are then
  // for the workshop(s) mapped to them in Settings.
  departments?: string[];
  // "Включить заявки на ремонт": a repair request after the call converts like a work order.
  includeRequests?: boolean;
}): Promise<ConversionSummary> {
  return backendGet<ConversionSummary>("/api/v1/telephony/conversion/summary", {
    start_date: params.dateFrom,
    end_date: params.dateTo,
    departments: departmentsParam(params.departments),
    include_requests: params.includeRequests ? "true" : "",
  });
}

export function getMonthlySummary(
  params?: PeriodAndDepartmentParams,
): Promise<MonthlySummaryResponse> {
  return backendGet<MonthlySummaryResponse>("/api/v1/work-orders/summary/monthly", {
    date_from: params?.dateFrom ?? "",
    date_to: dateToParam(params?.dateTo),
    departments: departmentsParam(params?.departments),
  });
}

export function getRevenuePaidSummary(
  params?: PeriodAndDepartmentParams,
): Promise<RevenuePaidSummaryResponse> {
  return backendGet<RevenuePaidSummaryResponse>("/api/v1/work-orders/summary/revenue-paid", {
    date_from: params?.dateFrom ?? "",
    date_to: dateToParam(params?.dateTo),
    departments: departmentsParam(params?.departments),
  });
}

export function getDepartmentSummary(
  params?: PeriodAndDepartmentParams,
): Promise<DepartmentSummaryResponse> {
  return backendGet<DepartmentSummaryResponse>("/api/v1/work-orders/summary/by-department", {
    date_from: params?.dateFrom ?? "",
    date_to: dateToParam(params?.dateTo),
    departments: departmentsParam(params?.departments),
  });
}

/** Same shape as getDepartmentSummary, but grouped/filtered by the real
 * payment date (paid_at on work_order_payment_events) instead of
 * closed_date - the "Оплаты по подразделениям" sidebar card. */
export function getPaymentDepartmentSummary(
  params?: PeriodAndDepartmentParams,
): Promise<DepartmentSummaryResponse> {
  return backendGet<DepartmentSummaryResponse>(
    "/api/v1/work-orders/summary/payment-by-department",
    {
      date_from: params?.dateFrom ?? "",
      date_to: dateToParam(params?.dateTo),
      departments: departmentsParam(params?.departments),
    },
  );
}

export function getDepartments(): Promise<DepartmentListResponse> {
  return backendGet<DepartmentListResponse>("/api/v1/work-orders/departments");
}

export function getRepairTypes(): Promise<RepairTypeListResponse> {
  return backendGet<RepairTypeListResponse>("/api/v1/work-orders/repair-types");
}

export function getAppSettings(): Promise<AppSettings> {
  return backendGet<AppSettings>("/api/v1/settings");
}

export function updateAppSettings(settings: AppSettings): Promise<AppSettings> {
  return backendPut<AppSettings>("/api/v1/settings", settings);
}

export type AutoMatchResult = { processed: number; matched: number };

/** "Выполнить сейчас" button next to the planner_auto_match_* settings -
 * runs the same matching pass the background relay does periodically,
 * on demand instead of waiting for the next scheduled one. */
export function runPlannerAutoMatch(): Promise<AutoMatchResult> {
  return backendPost<AutoMatchResult>("/api/v1/planner/auto-match", {});
}

export function getStatusSummary(
  params?: PeriodAndDepartmentParams,
): Promise<StatusSummaryResponse> {
  return backendGet<StatusSummaryResponse>("/api/v1/work-orders/summary/by-status", {
    date_from: params?.dateFrom ?? "",
    date_to: dateToParam(params?.dateTo),
    departments: departmentsParam(params?.departments),
  });
}

/** `date_from`/`date_to` are required here (unlike the other summary
 * endpoints) - the backend auto-detects bucket size (day/week/month) from
 * the span between them, so an open-ended range has nothing to detect from.
 * The dashboard always resolves a concrete range before calling this (see
 * app/dashboard/page.tsx and lib/period.ts). */
export function getTrendSummary(params: {
  dateFrom: string;
  dateTo: string;
  departments?: string[];
  granularity?: "day" | "week" | "month";
}): Promise<TrendSummaryResponse> {
  return backendGet<TrendSummaryResponse>("/api/v1/work-orders/summary/trend", {
    date_from: params.dateFrom,
    date_to: dateToParam(params.dateTo),
    departments: departmentsParam(params.departments),
    granularity: params.granularity ?? "",
  });
}

/** `granularity` should normally be the value the matching `getTrendSummary`
 * call resolved to (its response's `granularity` field) - passing it
 * explicitly here keeps both series bucketed identically so they overlay
 * on the same x-axis. "period" here is the real 1C payment date (paid_at on
 * work_order_payment_events), not an import/observation timestamp - see
 * work_order_query_service.payment_trend_summary on the backend. */
export function getPaymentTrendSummary(params: {
  dateFrom: string;
  dateTo: string;
  departments?: string[];
  granularity?: "day" | "week" | "month";
}): Promise<PaymentTrendResponse> {
  return backendGet<PaymentTrendResponse>("/api/v1/work-orders/summary/payment-trend", {
    date_from: params.dateFrom,
    date_to: dateToParam(params.dateTo),
    departments: departmentsParam(params.departments),
    granularity: params.granularity ?? "",
  });
}

export function getWorkOrder(id: string): Promise<WorkOrderDetail> {
  return backendGet<WorkOrderDetail>(`/api/v1/work-orders/${id}`);
}

export function updateWorkOrderComment(
  id: string,
  comment: string | null,
): Promise<{ comment: string | null }> {
  return backendPatch<{ comment: string | null }>(`/api/v1/work-orders/${id}/comment`, {
    comment,
  });
}

export function updateWorkOrderClosedWithoutPayment(
  id: string,
  closedWithoutPayment: boolean,
): Promise<{ closed_without_payment: boolean }> {
  return backendPatch<{ closed_without_payment: boolean }>(
    `/api/v1/work-orders/${id}/closed-without-payment`,
    { closed_without_payment: closedWithoutPayment },
  );
}

// ============================================================================
// Per-user auth + Settings admin tables (Пользователи/Подразделения/Цеха/
// Статусы слесарки/аудит-лог). "Admin"/"Org" prefixes below avoid colliding
// with getDepartments()/DepartmentListResponse above, which is a completely
// different thing (distinct WorkOrder.department free-text values from 1C,
// used for filter dropdowns) - not the structural Department/Workshop
// entities this product now has for RBAC and the Planner.
// ============================================================================

export type AuthenticatedUser = {
  id: string;
  full_name: string;
  login: string;
  role: string;
  theme: string;
  department_id: string | null;
  department_name: string | null;
  workshop_id: string | null;
  default_repair_type: string | null;
  allowed_tabs: string[];
  finance_bonus_only?: boolean;
};

/** Throws with a message the login form can show as-is on 401; any other
 * failure (network, 5xx) throws the generic backendPost error. */
export function loginUser(login: string, password: string): Promise<AuthenticatedUser> {
  return backendPost<AuthenticatedUser>("/api/v1/auth/login", { login, password });
}

export type OrgDepartment = {
  id: string;
  name: string;
};

export function getOrgDepartments(): Promise<OrgDepartment[]> {
  return backendGet<OrgDepartment[]>("/api/v1/settings/departments");
}

export function createOrgDepartment(name: string): Promise<OrgDepartment> {
  return backendPost<OrgDepartment>("/api/v1/settings/departments", { name });
}

export function updateOrgDepartment(id: string, name: string): Promise<OrgDepartment> {
  return backendPut<OrgDepartment>(`/api/v1/settings/departments/${id}`, { name });
}

export function deleteOrgDepartment(id: string): Promise<void> {
  return backendDelete(`/api/v1/settings/departments/${id}`);
}

export type Workshop = {
  id: string;
  department_id: string;
  department_name: string;
  workshop_type: string;
  area: string | null;
  posts_count: number;
  is_default: boolean;
  start_time: string; // "HH:MM:SS"
  end_time: string;
  working_days: number[]; // 0=Monday..6=Sunday
  // Планирование - см. backend app/models/workshop.py.
  zero_revenue: string | null;
  target_revenue: string | null;
  target_norm_hours: string | null;
};

export type WorkshopWrite = {
  department_id: string;
  workshop_type: string;
  area?: string | null;
  posts_count: number;
  is_default: boolean;
  start_time: string;
  end_time: string;
  working_days: number[];
  zero_revenue?: string | null;
  target_revenue?: string | null;
  target_norm_hours?: string | null;
};

export function getWorkshops(): Promise<Workshop[]> {
  return backendGet<Workshop[]>("/api/v1/settings/workshops");
}

export function createWorkshop(payload: WorkshopWrite): Promise<Workshop> {
  return backendPost<Workshop>("/api/v1/settings/workshops", payload);
}

export function updateWorkshop(id: string, payload: WorkshopWrite): Promise<Workshop> {
  return backendPut<Workshop>(`/api/v1/settings/workshops/${id}`, payload);
}

export function deleteWorkshop(id: string): Promise<void> {
  return backendDelete(`/api/v1/settings/workshops/${id}`);
}

// Раздел 1С -> цех: maps a raw WorkOrder.department string (as sent by 1C)
// to a Workshop - see app/models/workshop_source_department.py for why this
// mapping table exists (many raw strings can map to one Workshop; company-
// wide totals include unmapped revenue too, but a specific-workshop filter
// only sees revenue whose department string is mapped here).
export type WorkshopSourceDepartment = {
  id: string;
  workshop_id: string;
  workshop_label: string; // "<Подразделение> — <Тип цеха>"
  source_department: string;
};

export type WorkshopSourceDepartmentWrite = {
  workshop_id: string;
  source_department: string;
};

export function getWorkshopSourceDepartments(): Promise<WorkshopSourceDepartment[]> {
  return backendGet<WorkshopSourceDepartment[]>("/api/v1/settings/workshop-source-departments");
}

/** Raw WorkOrder.department strings with real closed work orders but no
 * mapping row yet - surfaced in the tab as one-click "add" suggestions. */
export function getUnmappedSourceDepartments(): Promise<string[]> {
  return backendGet<{ values: string[] }>(
    "/api/v1/settings/workshop-source-departments/unmapped",
  ).then((r) => r.values);
}

export function createWorkshopSourceDepartment(
  payload: WorkshopSourceDepartmentWrite,
): Promise<WorkshopSourceDepartment> {
  return backendPost<WorkshopSourceDepartment>(
    "/api/v1/settings/workshop-source-departments",
    payload,
  );
}

export function updateWorkshopSourceDepartment(
  id: string,
  payload: WorkshopSourceDepartmentWrite,
): Promise<WorkshopSourceDepartment> {
  return backendPut<WorkshopSourceDepartment>(
    `/api/v1/settings/workshop-source-departments/${id}`,
    payload,
  );
}

export function deleteWorkshopSourceDepartment(id: string): Promise<void> {
  return backendDelete(`/api/v1/settings/workshop-source-departments/${id}`);
}

export type OrgUser = {
  id: string;
  full_name: string;
  login: string;
  role: string;
  theme: string;
  department_id: string | null;
  department_name: string | null;
  workshop_id: string | null;
  default_repair_type: string | null;
  // The employee of the directory this login is (each employee only once).
  employee_id: string | null;
  // KPI по звонкам: коды линий (источников), минуты на перезвон, «Контролировать звонки».
  kpi_source_lines: string[];
  kpi_callback_minutes: number;
  kpi_control_calls: boolean;
};

export type OrgUserCreate = {
  full_name: string;
  login: string;
  password: string;
  role: string;
  theme: string;
  department_id: string | null;
  workshop_id: string | null;
  default_repair_type: string | null;
  employee_id: string | null;
  kpi_source_lines: string[];
  kpi_callback_minutes: number;
  kpi_control_calls: boolean;
};

export type OrgUserUpdate = {
  full_name: string;
  login: string;
  password?: string | null; // empty/omitted keeps the existing password
  role: string;
  theme: string;
  department_id: string | null;
  workshop_id: string | null;
  default_repair_type: string | null;
  employee_id: string | null;
  kpi_source_lines: string[];
  kpi_callback_minutes: number;
  kpi_control_calls: boolean;
};

export type KpiSourceOption = { line_code: string; name: string; group_name: string };

export type KpiCallRow = LineCallEvent & {
  // Только у пропущенного входящего: был перезвон / остался без ответа.
  callback_status: "called_back" | "no_reply" | null;
  callback_minutes: number | null;
  callback_by: "us" | "client" | null;
  // Нет перезвона или он позже «Времени на перезвон» - строка красная.
  violation: boolean;
};

export type KpiReport = {
  start_date: string;
  end_date: string;
  callback_limit_minutes: number;
  rows: KpiCallRow[];
  total: number;
  answered: number;
  missed: number;
  called_back: number;
  no_reply: number;
  late: number;
};

export function getKpiSources(): Promise<{ sources: KpiSourceOption[] }> {
  return backendGet<{ sources: KpiSourceOption[] }>("/api/v1/telephony/kpi/sources");
}

export function getKpiReport(params: {
  start_date: string;
  end_date: string;
  lines: string;
  callback_minutes: string;
}): Promise<KpiReport> {
  return backendGet<KpiReport>("/api/v1/telephony/kpi/report", params);
}

export function getOrgUsers(): Promise<OrgUser[]> {
  return backendGet<OrgUser[]>("/api/v1/settings/users");
}

export function createOrgUser(payload: OrgUserCreate): Promise<OrgUser> {
  return backendPost<OrgUser>("/api/v1/settings/users", payload);
}

export function updateOrgUser(id: string, payload: OrgUserUpdate): Promise<OrgUser> {
  return backendPut<OrgUser>(`/api/v1/settings/users/${id}`, payload);
}

export function deleteOrgUser(id: string): Promise<void> {
  return backendDelete(`/api/v1/settings/users/${id}`);
}

export type SlesarkaStatus = {
  id: string;
  name: string;
  color: string; // "#rrggbb"
};

export function getSlesarkaStatuses(): Promise<SlesarkaStatus[]> {
  return backendGet<SlesarkaStatus[]>("/api/v1/settings/slesarka-statuses");
}

export function createSlesarkaStatus(name: string, color: string): Promise<SlesarkaStatus> {
  return backendPost<SlesarkaStatus>("/api/v1/settings/slesarka-statuses", { name, color });
}

export function updateSlesarkaStatus(id: string, name: string, color: string): Promise<SlesarkaStatus> {
  return backendPut<SlesarkaStatus>(`/api/v1/settings/slesarka-statuses/${id}`, { name, color });
}

export function deleteSlesarkaStatus(id: string): Promise<void> {
  return backendDelete(`/api/v1/settings/slesarka-statuses/${id}`);
}

export type AuditLogEntry = {
  id: string;
  entity_type: string;
  entity_id: string;
  action: string;
  changes: Record<string, { old: unknown; new: unknown }>;
  actor_name: string;
  created_at: string;
  work_order_number: string | null;
  car_description: string | null;
};

export function getAuditLog(params?: {
  entityType?: string;
  entityId?: string;
}): Promise<AuditLogEntry[]> {
  return backendGet<AuditLogEntry[]>("/api/v1/settings/audit-log", {
    entity_type: params?.entityType ?? "",
    entity_id: params?.entityId ?? "",
  });
}

export type Employee = {
  id: string;
  full_name: string;
  specialty: string;
  phone: string | null;
  birth_date: string | null; // "YYYY-MM-DD"
  car_plates: string | null; // госномера через запятую
  department_id: string | null;
  department_name: string | null;
  workshop_id: string | null;
  workshop_label: string | null; // "Каховка / Слесарный"
};

export type EmployeeWrite = {
  full_name: string;
  specialty: string;
  phone: string | null;
  birth_date: string | null; // "YYYY-MM-DD"
  car_plates: string | null;
  department_id: string | null;
  workshop_id: string | null;
};

export function getEmployees(): Promise<Employee[]> {
  return backendGet<Employee[]>("/api/v1/settings/employees");
}

export function createEmployee(payload: EmployeeWrite): Promise<Employee> {
  return backendPost<Employee>("/api/v1/settings/employees", payload);
}

export function updateEmployee(id: string, payload: EmployeeWrite): Promise<Employee> {
  return backendPut<Employee>(`/api/v1/settings/employees/${id}`, payload);
}

export function deleteEmployee(id: string): Promise<void> {
  return backendDelete(`/api/v1/settings/employees/${id}`);
}

export type RoleTabVisibility = {
  id: string;
  role: string;
  visible_tabs: string[];
  // "Все подразделения": this role sees every cash desk on the Касса page.
  all_departments: boolean;
  // "Корректировка кассы": may edit the cash book for any day, not only today.
  cash_correction: boolean;
  // "Дисквалификация заявок без попыток": may disqualify a repair request that has fewer than
  // two counted attempts to reach the client.
  request_disqualify_unchecked: boolean;
  // "Ручная оплата ЗН": may add / change / delete a payment by hand on the work order card.
  manual_payments: boolean;
  // "Выбор сотрудника на доске задач": may change the board's employee filter (others: «Все»).
  task_board_employee_filter: boolean;
  // "Записи видеоконтроля": may delete them and change post / date / time in them.
  video_jobs_manage: boolean;
  // "Видеть кассу": без галки роль видит в кассе только записи, сделанные самим пользователем.
  cash_view: boolean;
  // "ЗН в любом статусе": поиск ЗН в планировщике показывает и закрытые/выполненные.
  planner_any_status_orders: boolean;
  // "Расчет бонусов": вкладка «Расчет бонусов» на странице Финансы.
  bonus_calc: boolean;
  // Какие закладки «Расчета бонусов» видны (при bonus_calc и открытом листе Финансы).
  bonus_calc_manager: boolean;
  bonus_calc_insurance: boolean;
  bonus_calc_receptionist: boolean;
  // "Видеоархив": закладка «Видео» бокса (запись камер, сохранение клипов).
  video_archive: boolean;
};

export type RoleTabVisibilityWrite = {
  role: string;
  visible_tabs: string[];
  all_departments: boolean;
  cash_correction: boolean;
  request_disqualify_unchecked: boolean;
  manual_payments: boolean;
  task_board_employee_filter: boolean;
  video_jobs_manage: boolean;
  cash_view: boolean;
  planner_any_status_orders: boolean;
  bonus_calc: boolean;
  bonus_calc_manager: boolean;
  bonus_calc_insurance: boolean;
  bonus_calc_receptionist: boolean;
  video_archive: boolean;
};

/** Право роли из «Права доступа» (галка действует и для Админа). Роль без строки - право по
 * умолчанию только у Админа и Управляющего; сбой чтения - нет. */
export async function roleHasFlag(
  role: string,
  flag:
    | "manual_payments"
    | "task_board_employee_filter"
    | "video_jobs_manage"
    | "bonus_calc"
    | "video_archive",
): Promise<boolean> {
  try {
    const row = (await getRoleTabVisibility()).find((r) => r.role === role);
    if (row) return row[flag];
    return flag === "video_archive"
      ? role === "Админ" || role === "Директор"
      : role === "Админ" || role === "Управляющий" || role === "Директор";
  } catch {
    return false;
  }
}

const BONUS_CALC_GROUP_FLAGS = {
  manager: "bonus_calc_manager",
  insurance: "bonus_calc_insurance",
  receptionist: "bonus_calc_receptionist",
} as const;

/** Какие закладки «Расчета бонусов» видны роли: стоит галка «Расчет бонусов» и отмечена сама закладка.
 * Лист «Финансы» для этого открывать не нужно (см. roleFinanceBonusOnly). Роль без строки: все три у
 * Админа, Управляющего и Директора. Сбой чтения - ничего. */
export async function roleBonusCalcGroups(role: string): Promise<BonusCalcGroupKey[]> {
  const all = Object.keys(BONUS_CALC_GROUP_FLAGS) as BonusCalcGroupKey[];
  try {
    const row = (await getRoleTabVisibility()).find((r) => r.role === role);
    if (!row) return role === "Админ" || role === "Управляющий" || role === "Директор" ? all : [];
    if (!row.bonus_calc) return [];
    return all.filter((group) => row[BONUS_CALC_GROUP_FLAGS[group]]);
  } catch {
    return [];
  }
}

/** Лист «Финансы» закрыт в закладках роли, но ей открыты закладки «Расчета бонусов»: на листе видна
 * только закладка «Расчет бонусов» (без Прибыли, Бонусного фонда, Расходов и остального). */
export async function roleFinanceBonusOnly(role: string): Promise<boolean> {
  try {
    const row = (await getRoleTabVisibility()).find((r) => r.role === role);
    if (!row || row.visible_tabs.includes("/budget")) return false;
    return (await roleBonusCalcGroups(role)).length > 0;
  } catch {
    return false;
  }
}

export type ManualPaymentWrite = { amount: number | null; comment: string };

export function createManualPayment(
  workOrderId: string,
  payload: ManualPaymentWrite,
  actor: { id: string; fullName: string },
): Promise<PaymentEventItem> {
  return backendPost<PaymentEventItem>(
    `/api/v1/work-orders/${workOrderId}/payments`,
    payload,
    actorHeaders(actor),
  );
}

export function updateManualPayment(
  workOrderId: string,
  eventId: string,
  payload: ManualPaymentWrite,
  actor: { id: string; fullName: string },
): Promise<PaymentEventItem> {
  return backendPut<PaymentEventItem>(
    `/api/v1/work-orders/${workOrderId}/payments/${eventId}`,
    payload,
    actorHeaders(actor),
  );
}

export function deleteManualPayment(
  workOrderId: string,
  eventId: string,
  actor: { id: string; fullName: string },
): Promise<void> {
  return backendDelete(`/api/v1/work-orders/${workOrderId}/payments/${eventId}`, actorHeaders(actor));
}

export function getRoleTabVisibility(): Promise<RoleTabVisibility[]> {
  return backendGet<RoleTabVisibility[]>("/api/v1/settings/role-tab-visibility");
}

export function createRoleTabVisibility(payload: RoleTabVisibilityWrite): Promise<RoleTabVisibility> {
  return backendPost<RoleTabVisibility>("/api/v1/settings/role-tab-visibility", payload);
}

export function updateRoleTabVisibility(
  id: string,
  payload: RoleTabVisibilityWrite,
): Promise<RoleTabVisibility> {
  return backendPut<RoleTabVisibility>(`/api/v1/settings/role-tab-visibility/${id}`, payload);
}

export function deleteRoleTabVisibility(id: string): Promise<void> {
  return backendDelete(`/api/v1/settings/role-tab-visibility/${id}`);
}

// ============================================================================
// Planner (Слесарный/Кузовной цех) - see backend app/services/planner_service.py.
// Writes carry the acting user's identity for audit logging (see
// schedule_audit_log) via X-Actor-* headers - the header VALUE must be
// percent-encoded (encodeURIComponent) since HTTP header values are
// ASCII/Latin-1-only and actor names are routinely Cyrillic; the backend's
// actor() dependency unquotes it back.
// ============================================================================

export function actorHeaders(actor: { id: string; fullName: string }): Record<string, string> {
  return {
    "X-Actor-User-Id": actor.id,
    "X-Actor-Name": encodeURIComponent(actor.fullName),
  };
}

export type PlannerWorkOrder = {
  id: string;
  external_number: string;
  vehicle_description: string | null;
  vin: string | null;
  customer_name: string | null;
  phone: string | null;
  amount: string;
};

export function searchPlannerWorkOrders(
  q: string,
  actor?: { id: string; fullName: string },
): Promise<PlannerWorkOrder[]> {
  return backendGet<PlannerWorkOrder[]>(
    "/api/v1/planner/work-orders/search",
    { q },
    actor ? actorHeaders(actor) : undefined,
  );
}

/** Live 5Systems lookup for a work order not yet reached by the (now
 * once-daily) 1C export - see backend/app/services/fivesystems_client.py's
 * module docstring for the full why/how. Throws on any backend error,
 * including the expected "not found" (404) and "feature disabled" (503)
 * cases - the caller distinguishes them by the thrown message/status, same
 * pattern as every other backend-api.ts function here. */
export function lookupPlannerWorkOrderByPlate(plate: string): Promise<PlannerWorkOrder> {
  return backendGet<PlannerWorkOrder>("/api/v1/planner/work-orders/lookup-by-plate", { plate });
}

export type WorkshopJob = {
  id: string;
  workshop_id: string;
  work_order_id: string | null;
  work_order_number: string | null;
  work_order_status: string | null; // ЗН.Статус (1C) - "Факт" totals use "Закрыт"
  amount: string | null;
  car_description: string | null;
  vin: string | null;
  plate: string | null;
  client_name: string | null;
  phone: string | null;
  work_description: string | null;
  job_date: string; // "YYYY-MM-DD"
  post_number: number;
  start_time: string; // "HH:MM:SS"
  end_time: string;
  norm_hours: string | null;
  status_id: string | null;
  status_name: string | null;
  status_color: string | null;
  employee_id: string | null;
  employee_name: string | null;
  // Read-only "RecId"/"CreatedBy"/"Создан" footer in WorkshopJobDialog.tsx -
  // `id` above is RecId (per product ask, 2026-10-01; created_at added
  // 2026-10-04).
  created_at: string;
  created_by_name: string | null;
  // Запись создал видеоконтроль, а не человек: на плашке планировщика она с рамкой.
  auto_created?: boolean;
  // С записью связан заезд видеоконтроля: в карточке записи есть кнопка «Фото».
  has_video?: boolean;
  has_error?: boolean;
  // Ошибка по записи была, но исправлена («Ошибка (испр.)»); id строки листа «Ошибки» для перехода.
  error_fixed?: boolean;
  error_issue_id?: string | null;
};

export type WorkshopJobWrite = {
  work_order_id: string | null;
  car_description: string | null;
  vin: string | null;
  plate: string | null;
  client_name: string | null;
  phone: string | null;
  employee_id: string | null;
  work_description: string | null;
  job_date: string;
  post_number: number;
  start_time: string;
  end_time: string;
  norm_hours: string | null;
  status_id: string | null;
};

export function getWorkshopJobs(workshopId: string, dateFrom: string, dateTo: string): Promise<WorkshopJob[]> {
  return backendGet<WorkshopJob[]>(`/api/v1/planner/workshops/${workshopId}/jobs`, {
    date_from: dateFrom,
    date_to: dateTo,
  });
}

export function createWorkshopJob(
  workshopId: string,
  payload: WorkshopJobWrite,
  actor: { id: string; fullName: string },
): Promise<WorkshopJob> {
  return backendPost<WorkshopJob>(`/api/v1/planner/workshops/${workshopId}/jobs`, payload, actorHeaders(actor));
}

export function updateWorkshopJob(
  id: string,
  payload: WorkshopJobWrite,
  actor: { id: string; fullName: string },
): Promise<WorkshopJob> {
  return backendPut<WorkshopJob>(`/api/v1/planner/jobs/${id}`, payload, actorHeaders(actor));
}

export function deleteWorkshopJob(id: string, actor: { id: string; fullName: string }): Promise<void> {
  return backendDelete(`/api/v1/planner/jobs/${id}`, actorHeaders(actor));
}

/** Мастер-приёмщик дня слесарного цеха (в ответе - только дни с выбранным мастером). */
export type DayMaster = { day: string; employee_id: string | null };

export function getDayMasters(workshopId: string, dateFrom: string, dateTo: string): Promise<DayMaster[]> {
  return backendGet<DayMaster[]>(`/api/v1/planner/workshops/${workshopId}/day-masters`, {
    date_from: dateFrom,
    date_to: dateTo,
  });
}

export function setDayMaster(
  workshopId: string,
  payload: DayMaster,
  actor: { id: string; fullName: string },
): Promise<DayMaster> {
  return backendPut<DayMaster>(
    `/api/v1/planner/workshops/${workshopId}/day-masters`,
    payload,
    actorHeaders(actor),
  );
}

export type PlateFrame = {
  id: string;
  event_id: string; // снимок: /api/bays/events/{event_id}/snapshot
  bay_name: string;
  camera_code: string | null;
  captured_at: string;
  reason: "hard" | "fixed" | "easy" | string;
  auto_box: number[] | null; // доли кадра x1, y1, x2, y2 - предложение детектора
  auto_conf: number | null;
  label_box: number[] | null;
  status: "pending" | "labeled" | "no_plate" | "skipped";
  labeled_by: string | null;
  labeled_at: string | null;
};

export type PlateFramesResponse = {
  frames: PlateFrame[];
  pending: number;
  labeled: number;
  no_plate: number;
  skipped: number;
};

export function getPlateFrames(): Promise<PlateFramesResponse> {
  return backendGet<PlateFramesResponse>("/api/v1/plate-labeling/frames");
}

export function writePlateFrame(
  id: string,
  payload: { status: PlateFrame["status"]; box?: number[] | null },
  actor: { id: string; fullName: string },
): Promise<PlateFrame> {
  return backendPut<PlateFrame>(`/api/v1/plate-labeling/frames/${id}`, payload, actorHeaders(actor));
}

export type BodyCarStage = {
  id: string;
  stage_name: string;
  note: string | null;
  start_date: string;
  end_date: string;
  employee_id: string | null;
  employee_name: string | null;
};

export type BodyCarStageWrite = {
  stage_name: string;
  note: string | null;
  start_date: string;
  end_date: string;
  employee_id: string | null;
};

export type BodyCar = {
  id: string;
  workshop_id: string;
  work_order_id: string | null;
  work_order_number: string | null;
  // ЗаказНаряд.Статус (1С) привязанного ЗН; null - ЗН не привязан. Для фильтра «Активные».
  work_order_status?: string | null;
  // ЗаказНаряд.ВидРемонта, live from the linked ЗН - shown as its own
  // field on the card.
  repair_type: string | null;
  // WorkOrder.is_internal, live from the linked ЗН - drives the red
  // "Страховой" label on the Planner car list (see components/planner/
  // BodyView.tsx). False when there's no linked ЗН yet.
  is_internal: boolean;
  amount: string | null;
  car_description: string | null;
  vin: string | null;
  plate: string | null;
  client_name: string | null;
  phone: string | null;
  work_description: string | null;
  color: string;
  status: string;
  on_site: boolean;
  stages: BodyCarStage[];
  created_at: string;
  // Read-only "RecId"/"CreatedBy" footer in BodyCarDialog.tsx - same as
  // WorkshopJob.created_by_name above.
  created_by_name: string | null;
};

export type BodyCarWrite = {
  work_order_id: string | null;
  car_description: string | null;
  vin: string | null;
  plate: string | null;
  client_name: string | null;
  phone: string | null;
  work_description: string | null;
  status: string;
  on_site: boolean;
  stages: BodyCarStageWrite[];
};

export function getBodyCars(workshopId: string): Promise<BodyCar[]> {
  return backendGet<BodyCar[]>(`/api/v1/planner/workshops/${workshopId}/cars`);
}

export function createBodyCar(
  workshopId: string,
  payload: BodyCarWrite,
  actor: { id: string; fullName: string },
): Promise<BodyCar> {
  return backendPost<BodyCar>(`/api/v1/planner/workshops/${workshopId}/cars`, payload, actorHeaders(actor));
}

export function updateBodyCar(
  id: string,
  payload: BodyCarWrite,
  actor: { id: string; fullName: string },
): Promise<BodyCar> {
  return backendPut<BodyCar>(`/api/v1/planner/cars/${id}`, payload, actorHeaders(actor));
}

export function deleteBodyCar(id: string, actor: { id: string; fullName: string }): Promise<void> {
  return backendDelete(`/api/v1/planner/cars/${id}`, actorHeaders(actor));
}

// ============================================================================
// IP-телефония (Settings -> IP-телефония + /telephony stats page) - see
// backend app/api/v1/endpoints/telephony.py.
// ============================================================================

export type TelephonySettings = {
  provider: string;
  enabled: boolean;
  zeon_api_url: string | null;
  zeon_api_key: string | null;
  zeon_auth: "bearer" | "hash";
  yandex_disk_token: string | null;
  yandex_disk_base_path: string | null;
  operator_names: string | null;
  poll_interval_minutes: number | null;
  zeon_audio_method: "get-mp3" | "get-file";
  yc_api_key: string | null;
  yc_folder_id: string | null;
  speechkit_model: string;
  speechkit_language: string;
  speechkit_timeout_min: number;
  // Call-topic classification (YandexGPT) - see backend
  // services/call_transcription_relay.py. Off by default - an extra paid
  // call per transcript, on top of SpeechKit's own.
  classify_calls_enabled: boolean;
  yandexgpt_model: string;
  // Per-call QA review + 1-10 rating (YandexGPT) - independent of
  // classify_calls_enabled above, either can run without the other.
  assess_quality_enabled: boolean;
  // Swaps the usual light transcript touch-up for a much more aggressive
  // YandexGPT rewrite (paraphrases freely, keeps only the client's request
  // and the gist of the answer) - see backend services/yandexgpt_client.py's
  // rewrite_transcript. Off by default, independent of classify/assess.
  transcript_rewrite_enabled: boolean;
  // Light YandexGPT touch-up of the transcript (a separate paid call per call); off by default.
  transcript_adapt_enabled: boolean;
  // How often the transcribe/summarize/assess background loop re-runs
  // (minutes) once there's something to do, and how many pending calls it
  // takes on per run - see backend services/call_transcription_relay.py.
  transcription_poll_interval_minutes: number;
  transcription_batch_size: number;
};

export type TelephonySettingsWrite = {
  enabled: boolean;
  zeon_api_url: string | null;
  zeon_api_key: string | null;
  zeon_auth: "bearer" | "hash";
  yandex_disk_token: string | null;
  yandex_disk_base_path: string | null;
  operator_names: string | null;
  poll_interval_minutes: number | null;
  zeon_audio_method: "get-mp3" | "get-file";
  yc_api_key: string | null;
  yc_folder_id: string | null;
  speechkit_model: string;
  speechkit_language: string;
  speechkit_timeout_min: number;
  classify_calls_enabled: boolean;
  yandexgpt_model: string;
  assess_quality_enabled: boolean;
  transcript_rewrite_enabled: boolean;
  transcript_adapt_enabled: boolean;
  transcription_poll_interval_minutes: number;
  transcription_batch_size: number;
};

export function getTelephonySettings(): Promise<TelephonySettings> {
  return backendGet<TelephonySettings>("/api/v1/telephony/settings");
}

export function updateTelephonySettings(payload: TelephonySettingsWrite): Promise<TelephonySettings> {
  return backendPut<TelephonySettings>("/api/v1/telephony/settings", payload);
}

export type TelephonyPingResult = { ok: boolean; error: string | null };

export function pingTelephony(): Promise<TelephonyPingResult> {
  return backendPost<TelephonyPingResult>("/api/v1/telephony/ping", {});
}

export type TelephonyImportResult = { fetched: number; upserted: number };

export function triggerTelephonyImport(
  range?: { startDate: string; endDate: string },
): Promise<TelephonyImportResult> {
  return backendPost<TelephonyImportResult>("/api/v1/telephony/import", {
    start_date: range?.startDate ?? null,
    end_date: range?.endDate ?? null,
  });
}

export type CallRecordingExportResult = { status: string; start_date: string; end_date: string };

/** "Выгрузить и расшифровать" button - fetches call recordings from Zeon,
 * archives them to Yandex.Disk, and transcribes them via Yandex SpeechKit.
 * Runs in the background on the backend (see endpoints/telephony.py) - this
 * call returns as soon as the run is accepted, not once it's finished. */
export function triggerCallRecordingExport(range: {
  startDate: string;
  endDate: string;
}): Promise<CallRecordingExportResult> {
  return backendPost<CallRecordingExportResult>("/api/v1/telephony/recordings/export", {
    start_date: range.startDate,
    end_date: range.endDate,
  });
}

export type PhoneSource = {
  id: string;
  line_code: string;
  name: string;
  caption: string | null;
  group_name: string;
  sort_order: number;
};

// ---- Справочник камер (Настройки -> Камеры) -------------------------------

export type Camera = {
  id: string;
  code: string;
  mac: string;
  // Что снимает камера: бокс или ворота кузовного цеха.
  mode: "bay" | "gate";
  name: string | null;
  model: string | null;
  note: string | null;
  // Текущий IP присылает узел, найдя камеру по MAC; вручную не вводится.
  ip: string | null;
  ip_seen_at: string | null;
  node_seen_at: string | null;
  camera_ok: boolean | null;
};

export type CameraWrite = {
  code: string;
  mac: string;
  mode: "bay" | "gate";
  name: string | null;
  model: string | null;
  note: string | null;
};

export function getCameras(): Promise<Camera[]> {
  return backendGet<Camera[]>("/api/v1/cameras");
}

export function createCamera(payload: CameraWrite): Promise<Camera> {
  return backendPost<Camera>("/api/v1/cameras", payload);
}

export function updateCamera(id: string, payload: CameraWrite): Promise<Camera> {
  return backendPut<Camera>(`/api/v1/cameras/${id}`, payload);
}

export function deleteCamera(id: string): Promise<void> {
  return backendDelete(`/api/v1/cameras/${id}`);
}

export type PhoneSourceWrite = {
  line_code: string;
  name: string;
  caption: string | null;
  group_name: string;
  sort_order: number;
};

export function getPhoneSources(): Promise<PhoneSource[]> {
  return backendGet<PhoneSource[]>("/api/v1/telephony/sources");
}

export function createPhoneSource(payload: PhoneSourceWrite): Promise<PhoneSource> {
  return backendPost<PhoneSource>("/api/v1/telephony/sources", payload);
}

export function updatePhoneSource(id: string, payload: PhoneSourceWrite): Promise<PhoneSource> {
  return backendPut<PhoneSource>(`/api/v1/telephony/sources/${id}`, payload);
}

export function deletePhoneSource(id: string): Promise<void> {
  return backendDelete(`/api/v1/telephony/sources/${id}`);
}

// ---- Цех — Телефон — Добавочный (workshop_phone_mappings) -----------------

export type WorkshopPhoneMapping = {
  id: string;
  workshop_id: string;
  workshop_label: string;
  phone: string | null;
  extension: string | null;
};

export type WorkshopPhoneMappingWrite = {
  workshop_id: string;
  phone: string | null;
  extension: string | null;
};

export function getWorkshopPhoneMappings(): Promise<WorkshopPhoneMapping[]> {
  return backendGet<WorkshopPhoneMapping[]>("/api/v1/telephony/workshop-phones");
}

export function createWorkshopPhoneMapping(
  payload: WorkshopPhoneMappingWrite,
): Promise<WorkshopPhoneMapping> {
  return backendPost<WorkshopPhoneMapping>("/api/v1/telephony/workshop-phones", payload);
}

export function updateWorkshopPhoneMapping(
  id: string,
  payload: WorkshopPhoneMappingWrite,
): Promise<WorkshopPhoneMapping> {
  return backendPut<WorkshopPhoneMapping>(`/api/v1/telephony/workshop-phones/${id}`, payload);
}

export function deleteWorkshopPhoneMapping(id: string): Promise<void> {
  return backendDelete(`/api/v1/telephony/workshop-phones/${id}`);
}

export function recomputeCallWorkshops(): Promise<{ processed: number }> {
  return backendPost<{ processed: number }>("/api/v1/telephony/workshop-phones/recompute", {});
}

export type SourceSummaryRow = {
  line_code: string;
  name: string;
  caption: string | null;
  group_name: string;
  inbound_total: number;
  answered: number;
  missed: number;
  missed_pct: number | null;
  unique_callers: number;
  unique_missed_callers: number;
  outcome_called_back_reached: number;
  outcome_called_back_not_reached: number;
  outcome_client_called_back: number;
  outcome_no_reaction: number;
  reached_pct: number | null;
};

export type SourceSummaryResponse = {
  start_date: string;
  end_date: string;
  rows: SourceSummaryRow[];
};

export function getSourceSummary(params?: { startDate?: string; endDate?: string }): Promise<SourceSummaryResponse> {
  return backendGet<SourceSummaryResponse>("/api/v1/telephony/source-summary", {
    start_date: params?.startDate ?? "",
    end_date: params?.endDate ?? "",
  });
}

export type LineCallEvent = {
  // The real CallRecord.id (product ask, 2026-10-21: a PLAY button per
  // call) - fetch its recording from /api/telephony/calls/{call_id}/recording.
  call_id: string;
  has_recording: boolean;
  time: string; // "YYYY-MM-DD HH:MM:SS", Moscow-local
  direction: "in" | "out";
  // "outgoing" - our own call-out not tied to a missed call (only from the
  // phone-number history search, see getClientCallHistory).
  role: "incoming" | "outgoing" | "callback" | "client_recall";
  client: string | null;
  operator: string | null;
  // Extensions that also rang but didn't pick up (Zeon's "lost", minus
  // whichever extension ended up as `operator`) - together with `operator`
  // (when answered), every extension the call rang on. Both empty means
  // the call never got routed to any extension (e.g. abandoned in an IVR).
  rang_not_answered: string[];
  answered: boolean;
  wait_sec: number;
  talk_sec: number;
  // YandexGPT's short free-text call summary (e.g. "Стоимость замены
  // колодок на Chery Tiggo 8") - null until transcribed+summarized (see
  // backend services/call_transcription_relay.py) or always null for a
  // call with no real talk time to transcribe.
  topic_tag: string | null;
  transcript_text: string | null;
  // SpeechKit's own raw, pre-adaptation transcript - kept alongside
  // transcript_text purely so the two can be compared (see backend
  // services/yandexgpt_client.py's adapt_transcript).
  transcript_text_raw: string | null;
  // YandexGPT's QA review - null until assessed (see
  // TelephonySettings.assess_quality_enabled), independent of topic_tag.
  quality_score: number | null;
  quality_review: string | null;
  // "<Подразделение> — <Тип цеха>" (see Settings -> IP-телефония's
  // "Цех — Телефон — Добавочный" table) - null if nothing matched this
  // call, or the mapping table is empty / hasn't been recomputed yet.
  workshop_label: string | null;
  // The same цех as an id - preselected in the "На контроль" dialog (Доска задач).
  workshop_id?: string | null;
  // «Целевой» звонок (идёт в конверсию) и «цех выбран вручную» - см. components/telephony/CallEditCells.tsx.
  is_target?: boolean;
  workshop_manual?: boolean;
  // "Куда звонили"/"Кто ответил" columns - dst is the raw destination
  // dialed (client's own line for IN, the number we dialed for OUT/
  // callback); dst_extension/answered_phone are its paired добавочный/
  // phone from the same "Цех — Телефон — Добавочный" table above, null
  // when nothing pairs with it (a pure advertising line, an unmapped
  // number, or the table is still empty).
  dst: string | null;
  dst_extension: string | null;
  answered_phone: string | null;
  // Only filled by the phone-number history search: the advertising line's
  // human name for an inbound call, and - for an unanswered inbound - what
  // happened to it within 24h.
  source_name?: string | null;
  outcome?:
    | "called_back_reached"
    | "called_back_not_reached"
    | "client_called_back"
    | "no_reaction"
    | null;
};

// Телефония -> "Конверсия" row: every call of one phone that led to the same
// work order (work_order_id null = the calls with no work order created
// after them).
export type ConversionGroup = {
  client: string;
  work_order_id: string | null;
  work_order_number: string | null;
  // The work order's real creation date (ДатаСоздания), not our import time.
  work_order_created_date: string | null;
  // The phone already had a work order (any status) before this group's
  // first call.
  is_existing: boolean;
  calls: LineCallEvent[]; // oldest first
  // How the Аналитика conversion treats this phone ("none" = no real
  // conversation with a defined topic in the period) and whether it got a
  // work order - see lib/conversion-cohorts.ts.
  segment: "new" | "existing_counted" | "existing_excluded" | "none";
  phone_converted: boolean;
  // The phone's class whether or not it had a topic conversation.
  client_class: "new" | "existing_counted" | "existing_excluded";
  // Missed and not reached by the end of the period.
  phone_unanswered: boolean;
  // The phone's first group that led to a counted work order - one row per
  // converted number ("Заявки + Заказ-наряды").
  conversion_row: boolean;
  // The repair request (Заявка на ремонт) created after the group's first call - found
  // like the work order; a phone may have both.
  request_id: string | null;
  request_number: string | null;
  request_created_date: string | null;
};

export type ConversionResponse = {
  start_date: string;
  end_date: string;
  groups: ConversionGroup[];
};

export function getConversion(params: {
  startDate?: string;
  endDate?: string;
  departments?: string[];
  includeRequests?: boolean;
}): Promise<ConversionResponse> {
  return backendGet<ConversionResponse>("/api/v1/telephony/conversion", {
    start_date: params.startDate ?? "",
    end_date: params.endDate ?? "",
    departments: departmentsParam(params.departments),
    include_requests: params.includeRequests ? "true" : "",
  });
}

export type ClientCallHistoryResponse = {
  query: string;
  truncated: boolean;
  events: LineCallEvent[];
};

export function getClientCallHistory(phone: string): Promise<ClientCallHistoryResponse> {
  return backendGet<ClientCallHistoryResponse>("/api/v1/telephony/calls/history", { phone });
}

export type LineCallsResponse = {
  line_code: string;
  start_date: string;
  end_date: string;
  events: LineCallEvent[];
};

export function getLineCalls(params: {
  lineCode: string;
  startDate?: string;
  endDate?: string;
}): Promise<LineCallsResponse> {
  return backendGet<LineCallsResponse>("/api/v1/telephony/source-summary/calls", {
    line_code: params.lineCode,
    start_date: params.startDate ?? "",
    end_date: params.endDate ?? "",
  });
}

// Planner's phone-icon badge (see backend telephony_stats_service.
// get_open_missed_calls for the resolution rules - a rolling 2-Moscow-day
// window, >=5s real talk time to count as reached, one real contact clears
// every earlier open miss from that number). Company-wide, not filtered by
// цех - but each call now carries its own best-guess цех (below).
export type OpenMissedCall = {
  id: string;
  client: string;
  line: string | null;
  source_label: string | null;
  direction: "in" | "callback";
  time: string; // "YYYY-MM-DD HH:MM:SS", Moscow-local
  operator: string | null;
  // Extensions that rang for an inbound miss (always [] for an outbound
  // callback attempt - `operator` already says which of our own
  // extensions placed that one).
  rang_not_answered: string[];
  // "<Подразделение> — <Тип цеха>" (see Settings -> IP-телефония's
  // "Цех — Телефон — Добавочный" table) - null if nothing matched this
  // call, or the mapping table is empty / hasn't been recomputed yet.
  workshop_label: string | null;
};

export type OpenMissedCallsResponse = {
  count: number;
  calls: OpenMissedCall[];
};

export function getOpenMissedCalls(): Promise<OpenMissedCallsResponse> {
  return backendGet<OpenMissedCallsResponse>("/api/v1/telephony/missed-calls/open");
}

// ============================================================================
// Заявки (pan-motors.ru website leads) - Planner envelope badge, /leads
// full history page, Settings -> Заявки. See backend
// app/api/v1/endpoints/leads.py, app/services/leads_service.py.
// ============================================================================

export type LeadStatus = "open" | "resolved" | "stale";

export type WebsiteLead = {
  id: string;
  source: string;
  phone: string;
  name: string | null;
  photos: string[] | null;
  raw_payload: Record<string, unknown>;
  // Origin / Referer / IP / User-Agent of the intake request; `site` = host of Origin or Referer.
  request_meta: Record<string, string> | null;
  site: string | null;
  created_at: string;
  status: LeadStatus;
  // The first ЗН on this same phone created after the lead itself - see
  // backend services/leads_service.py's own _match_work_order. Computed
  // live on every read, so it appears as soon as the matching work order
  // is next imported from 1C, no extra action needed.
  matched_work_order_id: string | null;
  matched_work_order_number: string | null;
  // Кнопка «Обработано»: когда, кто и что написал (null - руками не обработана).
  handled_at: string | null;
  handled_by_name: string | null;
  handled_comment: string | null;
};

// One call to/from this lead's own phone number (product ask, 2026-10-21:
// an expanded lead's detail card shows its call history) - mirrors
// LineCallEvent's transcript/quality fields, see backend schemas/leads.py's
// LeadCallOut for the full rationale.
export type LeadCall = {
  call_id: string;
  occurred_at: string;
  call_type: "IN" | "OUT" | "LOCAL" | "TRANSIT";
  operator: string | null;
  answered: boolean;
  wait_sec: number;
  talk_sec: number;
  transcript_status: string | null;
  transcript_text: string | null;
  transcript_text_raw: string | null;
  topic_tag: string | null;
  quality_score: number | null;
  quality_review: string | null;
  has_recording: boolean;
};

export type LeadCallsResponse = {
  calls: LeadCall[];
};

export function getLeadCalls(leadId: string): Promise<LeadCallsResponse> {
  return backendGet<LeadCallsResponse>(`/api/v1/leads/${leadId}/calls`);
}

export type WebsiteLeadsResponse = {
  leads: WebsiteLead[];
};

export type OpenLeadsResponse = {
  count: number;
  leads: WebsiteLead[];
};

export type LeadsSettings = {
  enabled: boolean;
  stale_after_days: number;
  has_intake_token: boolean;
};

export type LeadsSettingsWrite = {
  enabled: boolean;
  stale_after_days: number;
};

export function getLeads(): Promise<WebsiteLeadsResponse> {
  return backendGet<WebsiteLeadsResponse>("/api/v1/leads");
}

/** «Обработано» в раскрытой заявке: комментарий обязателен, повторно нельзя (409). */
export function markLeadHandled(leadId: string, comment: string, actor: Actor): Promise<WebsiteLead> {
  return backendPost<WebsiteLead>(`/api/v1/leads/${leadId}/handled`, { comment }, actorHeaders(actor));
}

export function getOpenLeads(): Promise<OpenLeadsResponse> {
  return backendGet<OpenLeadsResponse>("/api/v1/leads/open");
}

export function getLeadsSettings(): Promise<LeadsSettings> {
  return backendGet<LeadsSettings>("/api/v1/leads/settings");
}

export function updateLeadsSettings(payload: LeadsSettingsWrite): Promise<LeadsSettings> {
  return backendPut<LeadsSettings>("/api/v1/leads/settings", payload);
}

export function regenerateLeadsIntakeToken(): Promise<{ intake_token: string }> {
  return backendPost<{ intake_token: string }>("/api/v1/leads/settings/regenerate-token", {});
}

// ============================================================================
// Cockpit - see backend app/api/v1/endpoints/cockpit.py,
// app/services/cockpit_service.py.
// ============================================================================

export type GaugeScale = {
  step_millions: number;
  max_millions: number;
  labels_millions: number[];
  marker_fraction: number;
};

export type GaugeReading = {
  scale: GaugeScale;
  needle_fraction: number;
  overflow: boolean;
  underflow: boolean;
};

export type CockpitPlan = {
  total_rub: string;
  complete: boolean;
  usable: boolean;
  workshop_count: number;
};

export type CockpitSnapshot = {
  period_start: string;
  period_end: string;
  timezone: string;
  workshop_id: string | null;
  workshop_label: string | null;
  revenue_rub: string;
  nzp_rub: string | null;
  effective_revenue_rub: string;
  payments_rub: string;
  receivables_rub: string;
  budget_plan_revenue_rub: string;
  plan: CockpitPlan;
  revenue_gauge: GaugeReading;
  payments_gauge: GaugeReading;
  has_unattributed_revenue: boolean;
  // Closed work order, individual customer, not fully paid, within the
  // last 3 months - a fixed rolling window, independent of the selected
  // period/scope (see backend cockpit_service._has_unpaid_individual_
  // closed_orders). Drives a Cockpit lamp - product ask, 2026-10-17.
  has_unpaid_individual_closed_orders: boolean;
};

export function getCockpitSnapshot(params?: {
  workshopId?: string;
  includeNzp?: boolean;
  year?: number;
  month?: number;
}): Promise<CockpitSnapshot> {
  return backendGet<CockpitSnapshot>("/api/v1/cockpit", {
    workshop_id: params?.workshopId ?? "",
    include_nzp: params?.includeNzp ? "true" : "",
    year: params?.year ? String(params.year) : "",
    month: params?.month ? String(params.month) : "",
  });
}

export type WorkshopOption = {
  id: string;
  department_name: string;
  workshop_type: string;
};

/** Cockpit's own "цех" filter dropdown - reuses the existing Settings ->
 * Цеха list rather than a separate endpoint (see getWorkshops for the
 * fuller admin shape; this is the same data, just typed for the filter). */
export function getWorkshopOptions(): Promise<WorkshopOption[]> {
  return backendGet<WorkshopOption[]>("/api/v1/settings/workshops");
}

// ---- Бюджет ----------------------------------------------------------------

export type BudgetMonthValues = {
  month: number; // 1-12
  plan_revenue: string; // manually entered
  // Fact revenue is two rows (2026-10-26): closed orders with the insurance
  // repair type and with "Текущий"; fact_revenue is their sum.
  fact_revenue_insurance: string;
  // Sub-rows of the two above: the labor and part lines of the same orders.
  fact_revenue_insurance_labor: string;
  fact_revenue_insurance_parts: string;
  fact_revenue_main: string;
  fact_revenue_main_labor: string;
  fact_revenue_main_parts: string;
  fact_revenue: string;
  expenses: string; // sum of the cost items entered on Финансы -> Расходы
  profit: string; // fact_revenue - expenses (Чистая прибыль)
  cash_profit: string; // profit - revenue_unpaid (Денежная прибыль)
  revenue_unpaid: string; // remaining debts of the orders not paid in full (Без оплат)
  revenue_overdue: string; // ... of which overdue (Просрочено)
  revenue_not_due: string; // ... of which not yet overdue (Ожидание)
  revenue_paid: string; // paid part of the orders behind fact_revenue (Оплачено)
  payments: string; // received payments, by paid_at (Приход денег)
  money: string; // payments - expenses
};

export type BudgetWorkshopRow = {
  workshop_id: string;
  workshop_label: string; // "<Подразделение> — <Тип цеха>"
  months: BudgetMonthValues[]; // always 12, index 0 = January
};

export type BudgetYear = {
  year: number;
  workshops: BudgetWorkshopRow[];
};

export function getBudgetYear(year: number): Promise<BudgetYear> {
  return backendGet<BudgetYear>("/api/v1/budget", { year: String(year) });
}

/** Бонусный фонд - копия Бюджетов со своим планом (backend /api/v1/bonus-fund). */
export function getBonusFundYear(year: number): Promise<BudgetYear> {
  return backendGet<BudgetYear>("/api/v1/bonus-fund", { year: String(year) });
}

// ---- Дебиторская задолженность (ДЗ aging report) ---------------------------

export type ReceivablesAgingBucket = "lt_10" | "d10_30" | "d30_60" | "d60_90" | "gte_90";

export type ReceivablesAgingRow = {
  work_order_id: string;
  work_order_number: string;
  status: string | null;
  customer_name: string | null;
  is_individual_customer: boolean;
  closed_date: string | null;
  invoice_date: string | null; // the order's own Счет на оплату date, if it has one
  reference_date: string | null; // invoice_date if present, else closed_date
  days_overdue: number;
  debt_amount: string;
  bucket: ReceivablesAgingBucket;
  // ЗаказНаряд.ВидРемонта - drives the Все/Страховые/Текущие filter (see
  // ReceivablesAging's own insurance_repair_type/warranty_repair_types).
  repair_type: string | null;
};

export type ReceivablesAgingTotals = {
  lt_10: string;
  d10_30: string;
  d30_60: string;
  d60_90: string;
  gte_90: string;
  total: string;
};

export type ReceivablesAging = {
  as_of: string;
  rows: ReceivablesAgingRow[];
  totals: ReceivablesAgingTotals;
  // Mirrors AppSettings - which ВидРемонта value means "страховой" and
  // which ones mean "гарантийный", for the Все/Страховые/Текущие filter.
  insurance_repair_type: string | null;
  warranty_repair_types: string[];
};

export function getReceivablesAging(): Promise<ReceivablesAging> {
  return backendGet<ReceivablesAging>("/api/v1/receivables/aging");
}

export type BudgetField = "plan_revenue";

/** Upserts one cell - the backend only ever stores the two manually-entered
 * fields (see models/budget_entry.py), so this is the only write this page
 * ever makes. No response body (backend returns 204). */
export async function updateBudgetValue(params: {
  workshopId: string;
  year: number;
  month: number;
  field: BudgetField;
  value: number;
}): Promise<void> {
  return putPlanValue("/api/v1/budget", params);
}

/** Тот же upsert для «Бонусного фонда» (своя таблица плана). */
export async function updateBonusFundValue(params: {
  workshopId: string;
  year: number;
  month: number;
  field: BudgetField;
  value: number;
}): Promise<void> {
  return putPlanValue("/api/v1/bonus-fund", params);
}

async function putPlanValue(
  path: string,
  params: { workshopId: string; year: number; month: number; field: BudgetField; value: number },
): Promise<void> {
  const res = await fetch(new URL(path, API_URL), {
    method: "PUT",
    headers: { Authorization: `Bearer ${backendToken()}`, "Content-Type": "application/json" },
    body: JSON.stringify({
      workshop_id: params.workshopId,
      year: params.year,
      month: params.month,
      field: params.field,
      value: params.value,
    }),
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Backend request failed: ${res.status} ${await res.text()}`);
  }
}

// ============================================================================
// Касса (cash book) - see backend app/services/cash_service.py. The acting
// user travels in X-Actor-* headers; the BACKEND decides which cash desks that
// user may see, so a page can never read another desk's book.
// ============================================================================

export type CashKind = "cash_in" | "card_in" | "cash_out";

export type CashWorkshop = {
  id: string;
  department_id: string;
  department_name: string;
  workshop_type: string;
};

export type CashCardHolder = { id: string; name: string };

export type CashScope = "all" | "cash" | "personal";

export type CashContext = {
  workshops: CashWorkshop[];
  default_workshop_id: string | null;
  all_departments: boolean;
  can_correct: boolean;
  // Без галки роли «Видеть кассу» видны только записи, сделанные самим пользователем.
  own_entries_only?: boolean;
  // Today on the Moscow clock - the only editable day without can_correct.
  today: string;
  lock_from: string | null;
  lock_to: string | null;
  // The employee linked to the acting user (default card holder; null = not linked)
  // and the employees a personal card can be tied to (any employee of the directory).
  current_employee_id: string | null;
  card_holders: CashCardHolder[];
};

export type CashSearchHit = {
  id: string;
  entry_date: string;
  kind: CashKind;
  work_order_number: string | null;
};

export type CashEntry = {
  id: string;
  workshop_id: string;
  entry_date: string; // "YYYY-MM-DD"
  kind: CashKind;
  amount: string;
  comment: string | null;
  work_order_id: string | null;
  work_order_number: string | null;
  // "Личная карта": a Приход/Расход НАЛ that went through an employee's own card.
  personal_card: boolean;
  card_holder_id: string | null;
  card_holder_name: string | null;
  // Расход НАЛ: «Запчасти», «Зарплата» (с сотрудником, которому выплачено).
  is_parts: boolean;
  is_salary: boolean;
  salary_employee_id: string | null;
  salary_employee_name: string | null;
  created_by_name: string;
  created_at: string;
  updated_by_name: string | null;
  updated_at: string | null;
  // Inside the locked period: shown, but not editable.
  locked: boolean;
};

export type CashBook = {
  // null - the book of every desk (department) the user may see.
  workshop_id: string | null;
  date_from: string;
  date_to: string;
  opening: string;
  closing: string;
  totals: { cash_in: string; card_in: string; cash_out: string };
  entries: CashEntry[];
  lock_from: string | null;
  lock_to: string | null;
  scope: CashScope;
  card_holder_id: string | null;
  // Only with card_holder_id: that card's balance as of today (all visible desks).
  card_balance_today: string | null;
};

export type CashEntryWrite = {
  workshop_id: string;
  entry_date: string;
  kind: CashKind;
  // On update, 0 deletes the entry.
  amount: string;
  comment: string | null;
  work_order_id: string | null;
  work_order_number: string | null;
  // Only for Приход НАЛ / Расход НАЛ; the holder defaults to the employee linked to
  // the acting user, another one needs "Корректировка кассы".
  personal_card: boolean;
  card_holder_id: string | null;
  // Только Расход НАЛ; «Зарплата» требует сотрудника.
  is_parts: boolean;
  is_salary: boolean;
  salary_employee_id: string | null;
};

export type CashWorkOrder = {
  id: string;
  external_number: string;
  vehicle_description: string | null;
  customer_name: string | null;
  status: string | null;
  document_date: string;
};

type CashActor = { id: string; fullName: string };

export function getCashContext(actor: CashActor): Promise<CashContext> {
  return backendGet<CashContext>("/api/v1/cash/context", undefined, actorHeaders(actor));
}

export function getCashBook(
  params: {
    workshopId?: string;
    dateFrom: string;
    dateTo: string;
    scope?: CashScope;
    cardHolderId?: string;
  },
  actor: CashActor,
): Promise<CashBook> {
  return backendGet<CashBook>(
    "/api/v1/cash/book",
    {
      ...(params.workshopId ? { workshop_id: params.workshopId } : {}),
      date_from: params.dateFrom,
      date_to: params.dateTo,
      ...(params.scope ? { scope: params.scope } : {}),
      ...(params.cardHolderId ? { card_holder_id: params.cardHolderId } : {}),
    },
    actorHeaders(actor),
  );
}

// "В Excel": the cash book of one desk over a period as an .xlsx file (the raw bytes
// and the backend's own Content-Disposition, which carries the file name).
export async function getCashExcel(
  params: { workshopId?: string | null; dateFrom: string; dateTo: string },
  actor: CashActor,
): Promise<{ body: ArrayBuffer; contentType: string; contentDisposition: string | null }> {
  const url = new URL("/api/v1/cash/export", API_URL);
  if (params.workshopId) url.searchParams.set("workshop_id", params.workshopId); // без цеха - все доступные
  url.searchParams.set("date_from", params.dateFrom);
  url.searchParams.set("date_to", params.dateTo);
  const res = await fetch(url, {
    headers: { Authorization: `Bearer ${backendToken()}`, ...actorHeaders(actor) },
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Backend request failed: ${res.status} ${await res.text()}`);
  }
  return {
    body: await res.arrayBuffer(),
    contentType: res.headers.get("content-type") ?? "application/octet-stream",
    contentDisposition: res.headers.get("content-disposition"),
  };
}

export function searchCashEntries(
  workshopId: string | null,
  q: string,
  actor: CashActor,
  flags: { parts?: boolean; salary?: boolean } = {},
): Promise<CashSearchHit[]> {
  return backendGet<CashSearchHit[]>(
    "/api/v1/cash/search",
    {
      ...(workshopId ? { workshop_id: workshopId } : {}),
      q,
      ...(flags.parts ? { parts: "true" } : {}),
      ...(flags.salary ? { salary: "true" } : {}),
    },
    actorHeaders(actor),
  );
}

export function searchCashWorkOrders(
  workshopId: string,
  q: string,
  actor: CashActor,
): Promise<CashWorkOrder[]> {
  return backendGet<CashWorkOrder[]>(
    "/api/v1/cash/work-orders",
    { workshop_id: workshopId, q },
    actorHeaders(actor),
  );
}

export function createCashEntry(payload: CashEntryWrite, actor: CashActor): Promise<CashEntry> {
  return backendPost<CashEntry>("/api/v1/cash/entries", payload, actorHeaders(actor));
}

export function updateCashEntry(
  id: string,
  payload: CashEntryWrite,
  actor: CashActor,
): Promise<{ deleted: boolean; entry: CashEntry | null }> {
  return backendPut<{ deleted: boolean; entry: CashEntry | null }>(
    `/api/v1/cash/entries/${id}`,
    payload,
    actorHeaders(actor),
  );
}

export function deleteCashEntry(id: string, actor: CashActor): Promise<void> {
  return backendDelete(`/api/v1/cash/entries/${id}`, actorHeaders(actor));
}

// ---- Финансы: статьи затрат (Настройки -> Финансы) и Расходы ----------------

export type CostItem = { id: string; name: string; is_active: boolean };
export type CostItemWrite = { name: string; is_active: boolean };

// budget_only - строка из импорта «X»: считается только в Бюджете, в Бонусный фонд не идёт.
export type ExpenseItemRow = { cost_item_id: string; budget_only: boolean; months: string[] }; // 12, index 0 = January
export type ExpenseWorkshop = {
  workshop_id: string;
  workshop_label: string;
  rows: ExpenseItemRow[];
  totals: string[]; // per month, across every item (без строк «X» - как в Бонусном фонде)
  budget_totals: string[]; // per month, только строки «X» (только Бюджет)
};
export type ExpensesYear = {
  year: number;
  items: CostItem[];
  budget_item_ids: string[];
  workshops: ExpenseWorkshop[];
};

export function getCostItems(): Promise<CostItem[]> {
  return backendGet<CostItem[]>("/api/v1/finance/cost-items");
}

export function createCostItem(payload: CostItemWrite): Promise<CostItem> {
  return backendPost<CostItem>("/api/v1/finance/cost-items", payload);
}

export function updateCostItem(id: string, payload: CostItemWrite): Promise<CostItem> {
  return backendPut<CostItem>(`/api/v1/finance/cost-items/${id}`, payload);
}

export function reorderCostItems(ids: string[]): Promise<CostItem[]> {
  return backendPut<CostItem[]>("/api/v1/finance/cost-items/order", { ids });
}

export function deleteCostItem(id: string): Promise<void> {
  return backendDelete(`/api/v1/finance/cost-items/${id}`);
}

export function getExpensesYear(year: number): Promise<ExpensesYear> {
  return backendGet<ExpensesYear>("/api/v1/finance/expenses", { year: String(year) });
}

export function setExpense(payload: {
  cost_item_id: string;
  workshop_id: string;
  year: number;
  month: number;
  amount: string;
  budget_only?: boolean;
}): Promise<void> {
  return backendPut<void>("/api/v1/finance/expenses", payload);
}

// ---- Финансы: Страховые (аналитический отчёт по страховым ЗН, считается онлайн) ----------------

/** Один лист отчёта = одна подзакладка. formats[i] - тип столбца i: date | int | number | money | null. */
export type InsuranceSheet = {
  key: string;
  title: string;
  description: string;
  headers: string[];
  formats: (string | null)[];
  rows: (string | number | null)[][];
  /** Только «Прибыльность»: цвет блока каждой строки (green | red | blue). */
  row_colors?: string[];
};
export type InsuranceReport = {
  built_at: string;
  sheets: InsuranceSheet[];
  /** Номер ЗН -> id карточки (для ссылок в колонках с номером ЗН). */
  order_ids?: Record<string, string>;
};

export function getInsuranceReport(fresh = false): Promise<InsuranceReport> {
  return backendGet<InsuranceReport>("/api/v1/insurance/report", fresh ? { fresh: "true" } : undefined);
}

/** Отчёт книгой Excel (сырые байты). */
export async function downloadInsuranceReport(): Promise<ArrayBuffer> {
  const res = await fetch(new URL("/api/v1/insurance/report.xlsx", API_URL), {
    headers: { Authorization: `Bearer ${backendToken()}` },
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Backend request failed: ${res.status} ${await res.text()}`);
  }
  return res.arrayBuffer();
}

export type ExpensesImportReport = {
  applied: boolean;
  year: number;
  month: number;
  sheet: string;
  workshops: { file_label: string; workshop: string | null }[];
  rows: number;
  cells: number;
  total: string;
  budget_cells: number; // из них строки «X» (только Бюджет)
  budget_total: string;
  // Names in the file that are not in the cost-item directory: NOT loaded.
  missing_items: string[];
  skipped_inactive: string[];
  warnings: string[];
};

/** Sends the P&L workbook (raw bytes) to the backend; `dryRun` only reports. */
export async function importExpensesFile(params: {
  year: number;
  month: number;
  dryRun: boolean;
  content: ArrayBuffer;
}): Promise<ExpensesImportReport> {
  const url = new URL("/api/v1/finance/expenses/import", API_URL);
  url.searchParams.set("year", String(params.year));
  url.searchParams.set("month", String(params.month));
  url.searchParams.set("dry_run", String(params.dryRun));
  const res = await fetch(url, {
    method: "POST",
    headers: { Authorization: `Bearer ${backendToken()}`, "Content-Type": "application/octet-stream" },
    body: params.content,
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Backend request failed: ${res.status} ${await res.text()}`);
  }
  return res.json() as Promise<ExpensesImportReport>;
}

// Боксы (видеоконтроль въезда/выезда) - see backend app/services/bay_service.py.
// Снимки лежат на Яндекс.Диске, браузер получает их только через наш бэкенд.
export type BayState = "free" | "occupied" | "review";

export type BayEvent = {
  id: string;
  event_type: string;
  occurred_at: string;
  plate: string | null;
  ocr_confidence: string | null;
  has_snapshot: boolean;
  review_status: string;
  source: string;
  note: string | null;
  /** Когда событие внесено в систему и кем (для ручных; у событий узла имени нет). */
  created_at: string | null;
  created_by_name: string | null;
};

export type BayCard = {
  id: string;
  workshop_id: string;
  name: string;
  // "gate" - ворота кузовного цеха (боксов нет, машины заезжают и выезжают): вместо карточки бокса
  // показывается список «Сейчас в цехе» (GateView). inside_count - сколько машин сейчас внутри.
  kind: "bay" | "gate";
  inside_count: number;
  camera_code: string | null;
  enabled: boolean;
  state: BayState;
  plate: string | null;
  no_plate?: boolean;
  // Номер распознан, а заказ-наряда по нему нет: возможно, номер прочитан неверно.
  plate_check?: boolean;
  employee_name?: string | null; // машина сотрудника (справочник сотрудников)
  occupied_since: string | null;
  // Заказ-наряд, привязанный в момент въезда машины, которая сейчас в боксе.
  work_order_id: string | null;
  work_order_number: string | null;
  // Рабочие часы цеха ("HH:MM:SS", дни 0=пн..6=вс): узел шлёт кадр бокса только в них.
  work_start: string | null;
  work_end: string | null;
  work_days: number[];
  // Связь с узлом на площадке: когда он выходил на связь, отдаёт ли камера видео, с какого момента.
  node_seen_at: string | null;
  camera_ok: boolean | null;
  camera_ok_since: string | null;
  // Когда снят последний кадр бокса (узел шлёт раз в минуту), иначе null.
  latest_frame_at: string | null;
  last_entry: BayEvent | null;
  last_exit: BayEvent | null;
};

export type BaysResponse = { bays: BayCard[] };

export type BayHistoryItem = {
  id: string;
  bay_id: string;
  bay_name: string;
  plate: string | null;
  /** Оператор отметил «машина без номера» (камера прочитала ложный номер). */
  no_plate?: boolean;
  workshop_job_id?: string | null;
  started_at: string;
  ended_at: string | null;
  duration_seconds: number;
  review_status: string;
  entry: BayEvent | null;
  exit: BayEvent | null;
  /** Выезда не было: в exit - кадр въезда другой машины, закрывшей этот заезд. */
  exit_inferred?: boolean;
  work_order_id: string | null;
  work_order_number: string | null;
};

export type BayHistoryResponse = { items: BayHistoryItem[] };

// Ворота кузовного цеха (см. backend services/gate_service.py): заезд = машина въехала и ещё не
// выехала. Один номер за день может иметь несколько заездов (выехала и вернулась) - все они
// привязываются к одной записи кузовного планировщика.
export type GateStay = {
  id: string;
  bay_id: string;
  bay_name: string;
  plate: string | null;
  // Описание машины без номера (вводится руками).
  label: string | null;
  entered_at: string;
  exited_at: string | null;
  duration_seconds: number;
  review_status: "auto" | "needs_review" | "confirmed";
  source: "auto" | "manual";
  note: string | null;
  entry: BayEvent | null;
  exit: BayEvent | null;
  // Карточка кузовного планировщика, к которой привязан заезд (null - в плане её нет).
  body_car_id: string | null;
  car_description: string | null;
  client_name: string | null;
  car_status: string | null;
  work_order_id: string | null;
  work_order_number: string | null;
  has_plan: boolean;
};

export type GateStaysResponse = { stays: GateStay[] };

// Лист «Ошибки»: машина в боксе без заказ-наряда (см. backend services/bay_planner.py).
export type BayIssue = {
  id: string;
  bay_id: string | null; // пусто у ошибки «нет данных из 1С»
  bay_name: string;
  workshop_label: string;
  kind: string;
  plate: string | null;
  message: string;
  occurred_at: string;
  entry_event_id: string | null;
  resolved_at: string | null;
  resolution: "auto" | "manual" | null;
  resolved_by: string | null;
  resolution_note: string | null;
};
export type BayIssuesResponse = { issues: BayIssue[] };

export function getBayIssues(status: "all" | "open" | "resolved" = "all"): Promise<BayIssuesResponse> {
  return backendGet<BayIssuesResponse>("/api/v1/bays/issues", { status });
}

export function getBayIssueSummary(): Promise<{ open_count: number }> {
  return backendGet<{ open_count: number }>("/api/v1/bays/issues/summary");
}

export function resolveBayIssue(
  id: string,
  note: string | null,
  actor: { id: string; fullName: string },
): Promise<BayIssuesResponse> {
  return backendPost<BayIssuesResponse>(`/api/v1/bays/issues/${id}/resolve`, { note }, actorHeaders(actor));
}

export function searchBayIssueWorkOrders(issueId: string, q: string): Promise<PlannerWorkOrder[]> {
  return backendGet<PlannerWorkOrder[]>(`/api/v1/bays/issues/${issueId}/work-orders`, { q });
}

export function linkBayIssueWorkOrder(
  issueId: string,
  workOrderId: string,
  note: string | null,
  actor: { id: string; fullName: string },
): Promise<BayIssuesResponse> {
  return backendPost<BayIssuesResponse>(
    `/api/v1/bays/issues/${issueId}/work-order`,
    { work_order_id: workOrderId, note },
    actorHeaders(actor),
  );
}

export function cancelBayStayExit(
  id: string,
  actor: { id: string; fullName: string },
): Promise<BayHistoryItem> {
  return backendPost<BayHistoryItem>(`/api/v1/bays/stays/${id}/cancel-exit`, {}, actorHeaders(actor));
}

export function deleteBayStay(id: string, actor: { id: string; fullName: string }): Promise<void> {
  return backendDelete(`/api/v1/bays/stays/${id}`, actorHeaders(actor));
}

export function correctBayStayPlate(
  id: string,
  payload: { plate?: string | null; no_plate?: boolean },
  actor: { id: string; fullName: string },
): Promise<BayHistoryItem> {
  return backendPatch<BayHistoryItem>(`/api/v1/bays/stays/${id}/plate`, payload, actorHeaders(actor));
}

// Контроль заявок на ремонт (backend services/request_control_service.py).
export type OverdueRequest = {
  id: string;
  external_number: string;
  customer_name: string | null;
  phone: string | null;
  vehicle_description: string | null;
  department: string | null;
  created_at: string;
  overdue: RequestIssueKind;
  /** The deadline that was missed (of the first or of the second call). */
  deadline: string;
  attempts_count: number;
};

export type OverdueRequestsResponse = {
  enabled: boolean;
  popup_enabled: boolean;
  popup_interval_minutes: number;
  first_count: number;
  second_count: number;
  items: OverdueRequest[];
};

export type RequestAttempt = {
  at: string;
  kind: "call" | "manual";
  operator: string | null;
  talk_sec: number | null;
  comment: string | null;
  by: string | null;
};

export type RequestControl = {
  id: string;
  status: "open" | "converted" | "disqualified" | "expired";
  overdue: RequestIssueKind | null;
  created_at: string;
  first_deadline: string;
  second_deadline: string;
  attempts_count: number;
  attempts_required: number;
  missed_calls: number;
  attempts: RequestAttempt[];
  disqualified_at: string | null;
  disqualified_by: string | null;
  disqualify_reason: string | null;
  disqualify_comment: string | null;
  can_disqualify: boolean;
  can_disqualify_unchecked: boolean;
  reasons: string[];
  min_talk_sec: number;
  control_enabled: boolean;
};

type Actor = { id: string; fullName: string };

/** scope "mine" = the caller's цех (Planner bell/popup), "all" = every цех (лист «Ошибки»). */
export function getOverdueRequests(
  scope: "mine" | "all",
  actor: Actor,
  workshopId?: string,
): Promise<OverdueRequestsResponse> {
  return backendGet<OverdueRequestsResponse>(
    "/api/v1/repair-requests/overdue",
    { scope, ...(workshopId ? { workshop_id: workshopId } : {}) },
    actorHeaders(actor),
  );
}

export function getRequestControl(id: string, actor: Actor): Promise<RequestControl> {
  return backendGet<RequestControl>(`/api/v1/repair-requests/${id}/control`, undefined, actorHeaders(actor));
}

export function addRequestAttempt(
  id: string,
  payload: { comment: string; attempted_at?: string | null },
  actor: Actor,
): Promise<RequestControl> {
  return backendPost<RequestControl>(`/api/v1/repair-requests/${id}/attempts`, payload, actorHeaders(actor));
}

export function disqualifyRequest(
  id: string,
  payload: { reason: string; comment?: string | null },
  actor: Actor,
): Promise<RequestControl> {
  return backendPost<RequestControl>(`/api/v1/repair-requests/${id}/disqualify`, payload, actorHeaders(actor));
}

// Доска задач CRM (backend services/crm_task_service.py).
export type CrmTaskStatus = "control" | "inspection" | "thinking" | "refused" | "work_order";

export type CrmTask = {
  id: string;
  phone: string;
  // Откуда взята на контроль: звонок или заявка с сайта (call_at - время того или другого).
  source: "call" | "lead" | "manual";
  lead_id: string | null;
  status: CrmTaskStatus;
  status_changed_at: string;
  call_at: string;
  workshop_id: string | null;
  workshop_label: string | null;
  employee_id: string | null;
  employee_name: string | null;
  /** Planned date of the next action ("YYYY-MM-DD"): the pink / red terms count from it. */
  next_action_date: string | null;
  client_name: string | null;
  car_description: string | null;
  request_number: string | null;
  work_order_number: string | null;
  refuse_reason: string | null;
  /** «Отказ» без исходящего звонка клиенту с последнего изменения карточки (перечёркнутая трубка). */
  refused_without_call?: boolean | null;
  /** The planner record: when it was made, and the inspection stage's dates (date-only). */
  inspection_at: string | null;
  inspection_date: string | null;
  inspection_end_date: string | null;
  planner_record: boolean;
  planner_record_id: string | null;
  created_by_name: string;
  moved_by_name: string | null;
  /** Pink / red card colour in "На контроле" (thresholds are in Settings); null elsewhere. */
  alert: "warn" | "overdue" | null;
  comments_count: number;
};

export type CrmTaskComment = {
  id: string;
  /** The column the card was in when the comment was left. */
  status: CrmTaskStatus;
  text: string;
  author_name: string;
  created_at: string;
};

export type CrmTaskAction = {
  id: string;
  planned_date: string; // "YYYY-MM-DD"
  comment: string;
  author_name: string;
  created_at: string;
};

/** The lead window: the card, links to the repair request / work order and the comments (newest first). */
export type CrmTaskLead = {
  id: string;
  source: string;
  phone: string;
  name: string | null;
  photos: string[] | null;
  raw_payload: Record<string, unknown>;
  request_meta: Record<string, string> | null;
  site: string | null;
  created_at: string;
};

export type CrmTaskDetail = {
  task: CrmTask;
  request_id: string | null;
  work_order_id: string | null;
  /** «Записан на осмотр»: заявка на ремонт, созданная раньше звонка (предложение «Связать»). */
  request_candidate: { id: string; number: string; created_at: string } | null;
  comments: CrmTaskComment[];
  /** The website lead the task was taken from (form fields, photos, site), else null. */
  lead: CrmTaskLead | null;
  /** History of the planned actions, newest first. */
  actions: CrmTaskAction[];
};

export type CrmTaskListResponse = {
  warn_days: number;
  overdue_days: number;
  items: CrmTask[];
};

export type CrmTaskOverdueCount = {
  /** Cards in "На контроле" that reached at least the pink threshold (red ones included). */
  count: number;
  overdue_count: number;
  warn_days: number;
  overdue_days: number;
};

export function getCrmTasks(
  workshopId?: string | null,
  archived?: boolean,
  employeeId?: string | null,
): Promise<CrmTaskListResponse> {
  return backendGet<CrmTaskListResponse>("/api/v1/crm-tasks", {
    workshop_id: workshopId ?? "",
    employee_id: employeeId ?? "",
    archived: archived ? "true" : "",
  });
}

export function getCrmTaskOverdueCount(workshopId?: string | null): Promise<CrmTaskOverdueCount> {
  return backendGet<CrmTaskOverdueCount>(
    "/api/v1/crm-tasks/overdue-count",
    workshopId ? { workshop_id: workshopId } : undefined,
  );
}

export function createCrmTask(
  source: { callId?: string | null; leadId?: string | null },
  workshopId: string,
  employeeId: string | null,
  actor: Actor,
): Promise<{ task: CrmTask; created: boolean }> {
  return backendPost<{ task: CrmTask; created: boolean }>(
    "/api/v1/crm-tasks",
    {
      call_id: source.callId ?? null,
      lead_id: source.leadId ?? null,
      workshop_id: workshopId,
      employee_id: employeeId,
    },
    actorHeaders(actor),
  );
}

/** Задача доски по телефону записи планировщика (любой статус, кроме «На контроле») или null. */
export function getCrmTaskByPhone(phone: string): Promise<CrmTask | null> {
  return backendGet<CrmTask | null>(`/api/v1/crm-tasks/by-phone?phone=${encodeURIComponent(phone)}`);
}

export function moveCrmTask(
  id: string,
  payload: {
    status: CrmTaskStatus;
    reason?: string | null;
    body_car_id?: string | null;
    workshop_job_id?: string | null;
  },
  actor: Actor,
): Promise<CrmTask> {
  return backendPost<CrmTask>(`/api/v1/crm-tasks/${id}/move`, payload, actorHeaders(actor));
}

export function linkCrmTaskRequest(id: string, actor: Actor): Promise<CrmTask> {
  return backendPost<CrmTask>(`/api/v1/crm-tasks/${id}/link-request`, {}, actorHeaders(actor));
}

export function assignCrmTask(
  id: string,
  payload: { workshop_id: string | null; employee_id: string | null },
  actor: Actor,
): Promise<CrmTask> {
  return backendPatch<CrmTask>(`/api/v1/crm-tasks/${id}`, payload, actorHeaders(actor));
}

export function getCrmTaskDetail(id: string): Promise<CrmTaskDetail> {
  return backendGet<CrmTaskDetail>(`/api/v1/crm-tasks/${id}`);
}

export function updateCrmTaskAction(
  id: string,
  actionId: string,
  payload: { planned_date: string; comment: string },
  actor: Actor,
): Promise<CrmTaskAction> {
  return backendPatch<CrmTaskAction>(
    `/api/v1/crm-tasks/${id}/actions/${actionId}`,
    payload,
    actorHeaders(actor),
  );
}

export function deleteCrmTaskAction(id: string, actionId: string, actor: Actor): Promise<void> {
  return backendDelete(`/api/v1/crm-tasks/${id}/actions/${actionId}`, actorHeaders(actor));
}

export function addCrmTaskComment(
  id: string,
  text: string,
  nextActionDate: string | null,
  actor: Actor,
): Promise<CrmTaskComment> {
  return backendPost<CrmTaskComment>(
    `/api/v1/crm-tasks/${id}/comments`,
    { text, next_action_date: nextActionDate },
    actorHeaders(actor),
  );
}

export type BayEventWrite = {
  event_type: string;
  plate?: string | null;
  note?: string | null;
  source?: "auto" | "manual";
  /** ISO со смещением; у ручного события обязательно. */
  occurred_at?: string | null;
};

export type BaySnapshotRequest = {
  id: string;
  bay_id: string;
  status: "pending" | "done" | "failed";
  requested_at: string;
  completed_at: string | null;
};

export function getBays(workshopId?: string): Promise<BaysResponse> {
  return backendGet<BaysResponse>("/api/v1/bays", { workshop_id: workshopId ?? "" });
}

export function getBayHistory(params: {
  date_from?: string;
  date_to?: string;
  bay_id?: string;
  workshop_id?: string;
  /** Заезды записи планировщика (без дат). */
  job_id?: string;
  /** Заезды заказ-наряда (без дат). */
  work_order_id?: string;
}): Promise<BayHistoryResponse> {
  return backendGet<BayHistoryResponse>("/api/v1/bays/history", {
    date_from: params.date_from ?? "",
    date_to: params.date_to ?? "",
    bay_id: params.bay_id ?? "",
    workshop_id: params.workshop_id ?? "",
    job_id: params.job_id ?? "",
    work_order_id: params.work_order_id ?? "",
  });
}

export function getGateStays(params: {
  workshop_id: string;
  status: "inside" | "all";
  date_from?: string;
  date_to?: string;
}): Promise<GateStaysResponse> {
  return backendGet<GateStaysResponse>("/api/v1/bays/gate/stays", {
    workshop_id: params.workshop_id,
    status: params.status,
    date_from: params.date_from ?? "",
    date_to: params.date_to ?? "",
  });
}

export function createGateStay(payload: {
  bay_id: string;
  plate?: string | null;
  label?: string | null;
  entered_at?: string | null;
}): Promise<GateStay> {
  return backendPost<GateStay>("/api/v1/bays/gate/stays", payload);
}

export function exitGateStay(id: string, payload: { exited_at?: string | null }): Promise<GateStay> {
  return backendPost<GateStay>(`/api/v1/bays/gate/stays/${id}/exit`, payload);
}

export function updateGateStay(
  id: string,
  payload: { plate?: string | null; label?: string | null },
): Promise<GateStay> {
  return backendPatch<GateStay>(`/api/v1/bays/gate/stays/${id}`, payload);
}

export function createBay(payload: {
  workshop_id: string;
  name: string;
  camera_code?: string | null;
  kind?: "bay" | "gate";
}): Promise<BaysResponse> {
  return backendPost<BaysResponse>("/api/v1/bays", payload);
}

export function createDefaultBays(workshopId: string): Promise<BaysResponse> {
  return backendPost<BaysResponse>(`/api/v1/bays/defaults?workshop_id=${workshopId}`, {});
}

export function updateBay(
  id: string,
  payload: { name?: string; camera_code?: string | null; enabled?: boolean },
): Promise<BaysResponse> {
  return backendPatch<BaysResponse>(`/api/v1/bays/${id}`, payload);
}

export function deleteBay(id: string): Promise<void> {
  return backendDelete(`/api/v1/bays/${id}`);
}

export function createBayEvent(
  bayId: string,
  payload: BayEventWrite,
  actor?: { id: string; fullName: string },
): Promise<BayEvent> {
  return backendPost<BayEvent>(
    `/api/v1/bays/${bayId}/events`,
    payload,
    actor ? actorHeaders(actor) : undefined,
  );
}

/** «Это другая машина»: прежний заезд закрывается выездом, новой машине (с номером или без) открывается заезд. */
export function createBayOtherCar(
  bayId: string,
  payload: { plate: string | null; occurred_at: string | null },
  actor: { id: string; fullName: string },
): Promise<BayEvent> {
  return backendPost<BayEvent>(`/api/v1/bays/${bayId}/other-car`, payload, actorHeaders(actor));
}

export function requestBaySnapshot(bayId: string): Promise<BaySnapshotRequest> {
  return backendPost<BaySnapshotRequest>(`/api/v1/bays/${bayId}/snapshot-requests`, {});
}

export function getBaySnapshotRequest(requestId: string): Promise<BaySnapshotRequest> {
  return backendGet<BaySnapshotRequest>(`/api/v1/bays/snapshot-requests/${requestId}`);
}

async function fetchBayImage(path: string): Promise<{ body: ArrayBuffer; contentType: string } | null> {
  const res = await fetch(new URL(path, API_URL), {
    headers: { Authorization: `Bearer ${backendToken()}` },
    cache: "no-store",
  });
  if (!res.ok) return null;
  return { body: await res.arrayBuffer(), contentType: res.headers.get("content-type") ?? "image/jpeg" };
}

export function fetchBayEventSnapshot(eventId: string) {
  return fetchBayImage(`/api/v1/bays/events/${eventId}/snapshot`);
}

export function fetchBaySnapshotRequestImage(requestId: string) {
  return fetchBayImage(`/api/v1/bays/snapshot-requests/${requestId}/image`);
}

export function fetchBayLatestFrame(bayId: string) {
  return fetchBayImage(`/api/v1/bays/${bayId}/latest-frame`);
}

/** Живое видео бокса: «я смотрю» (раз в несколько секунд); ready - видео уже идёт. */
export function watchBayLive(bayId: string): Promise<{ ready: boolean; audio: boolean | null }> {
  return backendPost<{ ready: boolean; audio: boolean | null }>(`/api/v1/bays/${bayId}/live/watch`, {});
}

export async function fetchBayLivePlaylist(bayId: string): Promise<string | null> {
  const res = await fetch(new URL(`/api/v1/bays/${bayId}/live/index.m3u8`, API_URL), {
    headers: { Authorization: `Bearer ${backendToken()}` },
    cache: "no-store",
  });
  return res.ok ? await res.text() : null;
}

export function fetchBayLiveSegment(bayId: string, seq: string) {
  return fetchBayImage(`/api/v1/bays/${bayId}/live/seg/${encodeURIComponent(seq)}`);
}

export type ManualCrmTaskInput = {
  phone: string;
  workshop_id: string;
  employee_id: string | null;
  client_name: string | null;
  comment: string | null;
  action_date: string | null;
  action_comment: string | null;
};

/** «Создать» на доске задач: карточка руками; телефон ищется в телефонии и заявках с сайта. */
export function createManualCrmTask(
  input: ManualCrmTaskInput,
  actor: Actor,
): Promise<{ task: CrmTask; created: boolean; linked: "call" | "lead" | null }> {
  return backendPost<{ task: CrmTask; created: boolean; linked: "call" | "lead" | null }>(
    "/api/v1/crm-tasks/manual",
    input,
    actorHeaders(actor),
  );
}

/** Ручная правка звонка во вкладках «Звонки»/«Конверсия звонков»: цех из справочника и/или галка «Целевой». */
export type CallUpdateResult = {
  call_id: string;
  workshop_id: string | null;
  workshop_label: string | null;
  workshop_manual: boolean;
  is_target: boolean;
};

export function updateTelephonyCall(
  callId: string,
  body: { workshop_id?: string; is_target?: boolean },
  actor: { id: string; fullName: string },
): Promise<CallUpdateResult> {
  return backendPatch<CallUpdateResult>(`/api/v1/telephony/calls/${callId}`, body, actorHeaders(actor));
}

// ---- Финансы -> Расчет бонусов ------------------------------------------------------------

export type BonusCalcGroupKey = "manager" | "insurance" | "receptionist";

export type BonusCalcRow = {
  id: string;
  group_key: BonusCalcGroupKey;
  year: number;
  month: number;
  month_name: string;
  version: number;
  bonus_fund: number | null;
  bonus: number | null;
  calculated_at: string;
  calculated_by: string | null;
  paid: boolean;
  paid_at: string | null;
  paid_by: string | null;
};

export type BonusCalcTier = {
  from: number;
  to: number | null;
  rate: number;
  part: number;
  amount: number;
};

/** Лист, замороженный в версии расчёта (для «Страховщика» - «Прибыльность» на момент расчёта). */
export type BonusCalcSheet = {
  title: string;
  headers: string[];
  formats: (string | null)[];
  rows: (string | number | null)[][];
  row_colors?: string[] | null;
  /** Номер блока расчётного месяца у каждой строки (на нём галка «Исключить»); null - вне месяца. */
  block_ids: (number | null)[];
  built_at: string;
};

/** Форма расчёта «Страховщика» (слайд «Расчет ежемесячного дохода») с цифрами на момент расчёта. */
export type BonusCalcDetails = {
  kind: "progressive";
  year: number;
  month: number;
  month_name: string;
  base: number;
  tiers: BonusCalcTier[];
  bonus: number;
  salary: number;
  total: number;
  /** Исключённые из расчёта блоки (номера из sheet.block_ids). */
  excluded: number[];
  blocks: number;
  /** Подпись данных листа, которые видел пользователь (защита «Сохранить» от устаревших цифр). */
  signature: string;
  sheet: BonusCalcSheet;
};

/** Форма расчёта «Управляющего»: цифры закладки «Бонусный фонд» на момент расчёта, доначисление
 * поздних оплат прошлых месяцев и списки ЗН (номер, плательщик, суммы, число оплат). */
export type ManagerBonusOrder = {
  /** Нет у версий, сохранённых до появления ссылок. */
  id?: string;
  number: string;
  kind: "main" | "internal";
  payer: string | null;
  amount: number;
  payments: number;
  paid: number;
  unpaid: number;
};

export type ManagerBonusLateOrder = {
  id?: string;
  number: string;
  kind: "main" | "internal";
  payer: string | null;
  closed_month: string;
  lag: number;
  coef: number;
  amount: number;
  payments: number;
  received: number;
  credited: number;
};

export type ManagerBonusDetails = {
  kind: "manager";
  year: number;
  month: number;
  month_name: string;
  workshop_labels: string[];
  as_of: string;
  revenue: number;
  expenses: number;
  profit: number;
  paid: number;
  unpaid: number;
  cash_profit: number;
  late_received: number;
  late_credited: number;
  late_by_lag: { lag: number; month_name: string; coef: number; received: number; credited: number }[];
  base: number;
  rate: number;
  bonus: number;
  salary: number;
  total: number;
  late_coefs: number[];
  orders: ManagerBonusOrder[];
  late_orders: ManagerBonusLateOrder[];
};

export type BonusCalcDetail = BonusCalcRow & {
  /** Слепок исходных цифр на момент расчёта. */
  snapshot: { title: string; value: string | number | null; note?: string }[];
  /** Формулы с подстановкой цифр. */
  formulas: { title: string; formula: string; calc: string; result: string }[];
  /** Форма расчёта и замороженный лист; null у закладок без формы. */
  details: BonusCalcDetails | ManagerBonusDetails | null;
};

/** Настраиваемые параметры расчёта «Страховщика»: ступени шкалы (to - верхняя граница, null - без границы;
 * rate - процент) и фиксированная часть оклада (Настройки -> Расчеты бонусов). */
export type BonusCalcConfig = {
  salary: number;
  tiers?: { to: number | null; rate: number }[];
  /** «Управляющий»: процент от базы, % зачёта оплат за 1-й, 2-й... месяц после закрытия ЗН, цеха. */
  rate?: number;
  late_coefs?: number[];
  workshops?: string[] | null;
};

export function getBonusCalcGroup(group: BonusCalcGroupKey): Promise<{
  group_key: BonusCalcGroupKey;
  title: string;
  rows: BonusCalcRow[];
  config: BonusCalcConfig | null;
}> {
  return backendGet(`/api/v1/bonus-calc/groups/${group}`);
}

export function getBonusCalcSettings(
  group: BonusCalcGroupKey,
): Promise<{
  group_key: BonusCalcGroupKey;
  title: string;
  config: BonusCalcConfig | null;
  workshop_options?: { id: string; label: string }[] | null;
}> {
  return backendGet(`/api/v1/bonus-calc/settings/${group}`);
}

export function saveBonusCalcSettings(
  group: BonusCalcGroupKey,
  config: BonusCalcConfig,
): Promise<{ group_key: BonusCalcGroupKey; title: string; config: BonusCalcConfig }> {
  return backendPut(`/api/v1/bonus-calc/settings/${group}`, config);
}

export function calculateBonus(
  group: BonusCalcGroupKey,
  year: number,
  month: number,
  actorName: string,
  excluded: number[] = [],
  signature?: string,
): Promise<BonusCalcDetail> {
  return backendPost(
    `/api/v1/bonus-calc/groups/${group}/calculate`,
    { year, month, excluded, signature },
    { "X-Actor-Name": encodeURIComponent(actorName) },
  );
}

/** Расчёт без сохранения («Рассчитать» до «Сохранить»): цифры формы и строки листа за месяц. */
export function previewBonus(
  group: BonusCalcGroupKey,
  year: number,
  month: number,
  excluded: number[],
): Promise<BonusCalcDetails | ManagerBonusDetails> {
  return backendPost(`/api/v1/bonus-calc/groups/${group}/preview`, { year, month, excluded });
}

export type ManagerCalculatorDefaults = {
  salary: number;
  rate: number;
  period_from: string;
  period_to: string;
  months: number;
  debt_period_to: string;
  workshops: {
    workshop_id: string;
    label: string;
    revenue: number;
    expenses: number; // средние расходы за месяц при средней выручке
    variable_expenses: number; // из них растущие вместе с выручкой
    fixed_expenses: number; // постоянные
    debt_percent: number;
  }[];
};

/** Значения по умолчанию «Калькулятора» бонуса управляющего (форма моделирования). */
export function getManagerCalculatorDefaults(): Promise<ManagerCalculatorDefaults> {
  return backendGet("/api/v1/bonus-calc/manager/calculator-defaults");
}

export function getBonusCalcItem(id: string): Promise<BonusCalcDetail> {
  return backendGet(`/api/v1/bonus-calc/items/${id}`);
}

export function deleteBonusCalc(id: string): Promise<void> {
  return backendDelete(`/api/v1/bonus-calc/items/${id}`);
}

export function approveBonusCalc(id: string, actorName: string): Promise<BonusCalcRow> {
  return backendPost(
    `/api/v1/bonus-calc/items/${id}/approve`,
    {},
    { "X-Actor-Name": encodeURIComponent(actorName) },
  );
}
