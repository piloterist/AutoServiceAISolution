"use client";

import { useVirtualizer } from "@tanstack/react-virtual";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";

import { DateInput } from "@/components/DateInput";
import { MultiSelectDropdown } from "@/components/MultiSelectDropdown";
import { RecommendationLamp } from "@/components/RecommendationLamp";
import type { WorkOrderListItem } from "@/lib/backend-api";
import { BUDGET_REVENUE_TITLES } from "@/lib/budget-revenue";
import type { ConversionWorkOrdersKind } from "@/lib/conversion-cohorts";
import {
  type BudgetRevenueFilter,
  getCachedWorkOrders,
  loadWorkOrdersCached,
  loadWorkOrdersFiltered,
} from "@/lib/work-orders-cache";

const MONTH_NAMES = [
  "январь",
  "февраль",
  "март",
  "апрель",
  "май",
  "июнь",
  "июль",
  "август",
  "сентябрь",
  "октябрь",
  "ноябрь",
  "декабрь",
];

// Column widths as a CSS grid template (percentages), applied identically to
// the header row, the filter row and every virtualized body row so they
// stay aligned - see the "Virtualized Work Orders table" CSS in globals.css
// for why this is grid-per-row rather than a real <table>: a virtualizer
// has to absolutely-position each row by a computed offset, which a native
// <table>'s row-flow layout doesn't support.
// 1 Дата документа | 2 Дата закрытия | 3 Номер | 4 Тип | 5 Автомобиль |
// 6 Контрагент | 7 Статус | 8 Внутренний | 9 Запланирован | 10 Подразделение |
// 11 Вид ремонта | 12 Сумма | 13 Сумма оплаты | 14 % оплаты | 15 Окупаемость
// "Запланирован" (col 9) is a bit wider so its header does not wrap.
const GRID_TEMPLATE_COLUMNS = "6% 6% 6.5% 8% 8% 7% 6% 7% 6% 7.5% 7% 6.5% 6.5% 6% 6.5%";
// The "Заявки на ремонт" tab of CRM (requestsMode): Дата документа | Номер | Тип | Заказ-наряд |
// Автомобиль | Контрагент | Подразделение | Вид ремонта | Сумма.
const REQUESTS_GRID_TEMPLATE_COLUMNS = "8% 9% 9% 11% 17% 14% 12% 11% 9%";

function formatDateOrDash(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString("ru-RU", {
    timeZone: "Europe/Moscow",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
}

function formatAmount(amount: string | number): string {
  const value = typeof amount === "string" ? Number(amount) : amount;
  return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 }).format(value) + " ₽";
}

function formatAmountOrDash(amount: string | null): string {
  if (amount === null) return "—";
  return formatAmount(amount);
}

/** 0% and "no payment data at all" (null) both mean "no payment" - shown
 * identically as "—" instead of some rows reading "0%" and others "—" for
 * the same underlying state. Doesn't affect matchesPaymentFilter below,
 * which already treats null as 0. */
function formatPercentOrDash(percent: string | null): string {
  if (percent === null || Number(percent) === 0) return "—";
  return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(Number(percent)) + "%";
}

/** Окупаемость: оплаченные нормочасы / время в цеху по камере, % (прочерк - нет данных камеры). */
function formatPaybackOrDash(percent: string | null | undefined): string {
  if (percent == null) return "—";
  return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 }).format(Number(percent)) + "%";
}

// "Тип документа": Заказ-наряд / Заявка на ремонт (a free defect-check visit, see backend
// WorkOrder.doc_type) - a checkbox dropdown like Вид ремонта, nothing checked = both.
const DOC_TYPE_LABELS = {
  work_order: "Заказ-наряды",
  repair_request: "Заявки на ремонт",
} as const;
// The chip over the list when it is narrowed to the work orders of a dashboard donut.
const CONVERSION_KIND_LABELS: Record<ConversionWorkOrdersKind, string> = {
  new: "Конверсия новых клиентов",
  existing: "Конверсия существующих клиентов",
  new_requests: "Заявки на ремонт новых клиентов",
  existing_requests: "Заявки на ремонт существующих клиентов",
  total: "Источник заказ-нарядов: все за период",
  after_call: "Источник заказ-нарядов: после звонка",
  without_call: "Источник заказ-нарядов: без звонка",
};
const DOC_TYPE_OPTIONS = [DOC_TYPE_LABELS.work_order, DOC_TYPE_LABELS.repair_request];
type InternalFilter = "all" | "internal" | "external";
type ScheduledFilter = "all" | "yes" | "no";

/** "Внутренний" filter, analogous to the "Оплата" select above - a plain
 * boolean, so a 3-state dropdown reads more clearly here than a
 * multi-checkbox dropdown (which fits an open set of values, like
 * "Статус"). */
function matchesInternalFilter(isInternal: boolean, filter: InternalFilter): boolean {
  if (filter === "all") return true;
  return filter === "internal" ? isInternal : !isInternal;
}

/** "Запланирован" filter - same 3-state shape as "Внутренний" above (per
 * product ask, 2026-10-01). */
function matchesScheduledFilter(isScheduled: boolean, filter: ScheduledFilter): boolean {
  if (filter === "all") return true;
  return filter === "yes" ? isScheduled : !isScheduled;
}

/** "Физ.лицо" - a plain one-way checkbox, not a 3-state dropdown like
 * Внутренний/Запланирован above (product ask, 2026-10-17: a checked box
 * narrows to individuals only, unchecked shows everyone - there's no
 * separate "only companies" mode asked for). */
function matchesIndividualCustomerFilter(isIndividual: boolean, onlyIndividual: boolean): boolean {
  return !onlyIndividual || isIndividual;
}

/** Row-highlight rule (product ask, 2026-10-17): closed, nothing ever paid,
 * and the контрагент reads as an individual - a combination worth flagging
 * since a closed order for a private customer with zero payment is
 * unusual. "Нет оплат" is WorkOrder.paid_amount being null/zero, the same
 * "no money received" signal used elsewhere on this page (see
 * formatAmountOrDash). */
function isUnpaidClosedIndividual(item: WorkOrderListItem): boolean {
  if (item.status !== "Закрыт") return false;
  if (!item.is_individual_customer) return false;
  // A zero-sum order has nothing to pay - never "closed without payment".
  if (Number(item.amount) === 0) return false;
  const paid = item.paid_amount ? Number(item.paid_amount) : 0;
  return paid === 0;
}

/** "Оплата" bucket labels, derived from the same payment_percent 5S AUTO
 * already computes (see WorkOrderListItem) - not a new calculation. A null
 * payment_percent (no payment data from 1C yet) counts as "Без оплаты",
 * same as an explicit 0. Multi-select, same shape as "Статус"/"Вид
 * ремонта" below (product ask, 2026-10-06: Оплата should allow picking
 * several values at once, the same way Статус already did) - an empty
 * selection means "show everything", not "show nothing". */
const PAYMENT_BUCKETS = ["Полная оплата", "Частичная оплата", "Без оплаты"] as const;

function paymentBucketLabel(
  percent: string | null,
  amount: string | number,
): (typeof PAYMENT_BUCKETS)[number] {
  // A zero-sum order has nothing to pay, so it counts as fully paid (product
  // ask, 2026-10-25) - otherwise it lands in "Без оплаты".
  if (Number(amount) === 0) return "Полная оплата";
  const value = percent === null ? 0 : Number(percent);
  if (value <= 0) return "Без оплаты";
  if (value < 100) return "Частичная оплата";
  return "Полная оплата";
}

function matchesPaymentFilter(
  percent: string | null,
  amount: string | number,
  selected: string[],
): boolean {
  if (selected.length === 0) return true;
  return selected.includes(paymentBucketLabel(percent, amount));
}

// A bare "YYYY-MM-DD" from a plain <input type="date"> picker means a
// Moscow-local calendar day (every other date boundary in this app - e.g.
// backend services/work_order_query_service.py's _naive_msk_to_utc, which
// the dashboard's own date-range filters go through - already treats it
// that way). `new Date("YYYY-MM-DD")` parses it as UTC midnight instead,
// which is 3 hours off from Moscow midnight - exactly wrong enough to drop
// an order closed between 00:00 and 03:00 MSK from "today" while the
// dashboard still counts it (seen live, 2026-10-03: dashboard said 4
// closed today, this list showed only 2). Appending the MSK offset
// explicitly is the fix, not a UTC guess.
function mskMidnightUtcMs(dateStr: string): number {
  return new Date(`${dateStr}T00:00:00+03:00`).getTime();
}

/** `iso` falls within [dateFrom, dateTo] - dateTo is treated as inclusive of
 * that whole (Moscow-local) day (a plain <input type="date"> picker gives no
 * time component, and "по 13.09" should include everything on the 13th MSK).
 * A null `iso` (not closed yet) never matches an active range - there's no
 * date to fall inside it. */
function isWithinDateRange(iso: string | null, dateFrom: string, dateTo: string): boolean {
  if (!dateFrom && !dateTo) return true;
  if (!iso) return false;

  const orderTime = new Date(iso).getTime();

  if (dateFrom) {
    const fromTime = mskMidnightUtcMs(dateFrom);
    if (!Number.isNaN(fromTime) && orderTime < fromTime) return false;
  }

  if (dateTo) {
    const toTime = mskMidnightUtcMs(dateTo) + 24 * 60 * 60 * 1000;
    if (!Number.isNaN(toTime) && orderTime >= toTime) return false;
  }

  return true;
}

/** A column filter box accepts comma-separated values, OR'd together (e.g.
 * "СЦН0003096,ПС00010369" matches either number) - product ask,
 * 2026-10-06. Shared by every per-column text/numeric filter below. */
function splitFilterSegments(raw: string): string[] {
  return raw
    .split(",")
    .map((segment) => segment.trim())
    .filter(Boolean);
}

type NumericOp = ">" | "<" | ">=" | "<=" | "!" | "=";

/** "!0" (not equal), ">100"/"<100" (greater/less than) - product ask,
 * 2026-10-06, for the numeric columns (Сумма/Сумма оплаты/% оплаты).
 * Returns null for a segment that isn't a recognized numeric expression,
 * so the caller falls back to a plain substring match against the
 * formatted display string (preserves the old "type 125, matches
 * 125 000 ₽" behavior for a bare number). */
function parseNumericToken(segment: string): { op: NumericOp; value: number } | null {
  const match = segment.match(/^(>=|<=|>|<|!|=)?\s*(-?\d+(?:[.,]\d+)?)$/);
  if (!match) return null;
  const value = Number(match[2].replace(",", "."));
  if (Number.isNaN(value)) return null;
  return { op: (match[1] as NumericOp) ?? "=", value };
}

function matchesNumericToken(raw: number, token: { op: NumericOp; value: number }): boolean {
  switch (token.op) {
    case ">":
      return raw > token.value;
    case "<":
      return raw < token.value;
    case ">=":
      return raw >= token.value;
    case "<=":
      return raw <= token.value;
    case "!":
      return raw !== token.value;
    default:
      return raw === token.value;
  }
}

type Row = {
  item: WorkOrderListItem;
  documentDate: string;
  closedDate: string;
  number: string;
  docType: string;
  linkedOrder: string;
  vehicle: string;
  customer: string;
  status: string;
  internal: string;
  scheduled: string;
  department: string;
  repairType: string;
  amount: string;
  paidAmount: string;
  paymentPercent: string;
  payback: string;
};

type ColumnKey =
  | "documentDate"
  | "closedDate"
  | "number"
  | "docType"
  | "linkedOrder"
  | "vehicle"
  | "customer"
  | "status"
  | "internal"
  | "scheduled"
  | "department"
  | "repairType"
  | "amount"
  | "paidAmount"
  | "paymentPercent"
  | "payback";

const COLUMNS: { key: ColumnKey; label: string; numeric?: boolean }[] = [
  { key: "documentDate", label: "Дата документа" },
  { key: "closedDate", label: "Дата закрытия" },
  { key: "number", label: "Номер" },
  { key: "docType", label: "Тип" },
  { key: "linkedOrder", label: "Заказ-наряд" },
  { key: "vehicle", label: "Автомобиль" },
  { key: "customer", label: "Контрагент" },
  { key: "status", label: "Статус" },
  { key: "internal", label: "Внутренний" },
  { key: "scheduled", label: "Запланирован" },
  { key: "department", label: "Подразделение" },
  { key: "repairType", label: "Вид ремонта" },
  { key: "amount", label: "Сумма", numeric: true },
  { key: "paidAmount", label: "Сумма оплаты", numeric: true },
  { key: "paymentPercent", label: "% оплаты", numeric: true },
  { key: "payback", label: "Окупаемость", numeric: true },
];

// Columns of the two modes: the work orders list has no "Заказ-наряд" (the one created from a
// request); the requests tab drops closing date/status/internal/scheduled/payment columns.
const WORK_ORDER_COLUMNS = COLUMNS.filter((col) => col.key !== "linkedOrder");
const REQUEST_COLUMN_KEYS: ColumnKey[] = [
  "documentDate",
  "number",
  "docType",
  "linkedOrder",
  "vehicle",
  "customer",
  "department",
  "repairType",
  "amount",
];
const REQUEST_COLUMNS = COLUMNS.filter((col) => REQUEST_COLUMN_KEYS.includes(col.key));

/** The real number behind a numeric column, for operator-based filtering
 * (parseNumericToken above) - as opposed to `row[key]`, which is the
 * already-formatted display string ("125 000 ₽"). A null underlying value
 * counts as 0, same convention matchesPaymentFilter already uses. */
function numericRawValue(item: WorkOrderListItem, key: ColumnKey): number {
  if (key === "amount") return Number(item.amount);
  if (key === "paidAmount") return item.paid_amount === null ? 0 : Number(item.paid_amount);
  if (key === "paymentPercent") return item.payment_percent === null ? 0 : Number(item.payment_percent);
  if (key === "payback") return item.payback_percent == null ? 0 : Number(item.payback_percent);
  return 0;
}

type PersistedFilters = {
  search: string;
  columnFilters: Record<ColumnKey, string>;
  selectedStatuses: string[];
  selectedPayments: string[];
  selectedRepairTypes: string[];
  dateFrom: string;
  dateTo: string;
  closedFrom: string;
  closedTo: string;
  internalFilter: InternalFilter;
  scheduledFilter: ScheduledFilter;
  onlyIndividualCustomer: boolean;
  onlyLosing?: boolean;
  selectedDocTypes?: string[];
};

/** Last 10 digits of a phone in any format ("+7 (999) 000-00-01" ->
 * "9990000001"), "" when there aren't 10 - same normalization as the
 * backend's telephony_calls.client. */
function phoneLast10(value: string | null | undefined): string {
  const digits = (value ?? "").replace(/\D/g, "");
  return digits.length >= 10 ? digits.slice(-10) : "";
}

function formatPhoneForChip(last10: string): string {
  return `+7 ${last10.slice(0, 3)} ${last10.slice(3, 6)}-${last10.slice(6, 8)}-${last10.slice(8, 10)}`;
}

const FILTERS_STORAGE_KEY = "work-orders-filters:v1";
// The requests tab remembers its own filters, separate from the work orders list.
const REQUESTS_FILTERS_STORAGE_KEY = "repair-requests-filters:v1";

// Remembers which row was last opened, so returning to the list (product
// ask, 2026-10-06: "хочу чтобы при возврате на страницу у меня на экране
// был тот заказ-наряд который я открывал") can scroll back to it instead
// of resetting to the top - see the scroll-restore effect in
// WorkOrdersTable below. Session-scoped like the filters above, not tied
// to any one row's own data.
const LAST_OPENED_STORAGE_KEY = "work-orders-last-opened:v1";

function rememberLastOpened(id: string): void {
  try {
    sessionStorage.setItem(LAST_OPENED_STORAGE_KEY, id);
  } catch {
    // Ignore (private browsing, quota) - just won't scroll back to it.
  }
}

function readLastOpened(): string | null {
  try {
    return sessionStorage.getItem(LAST_OPENED_STORAGE_KEY);
  } catch {
    return null;
  }
}

/** So filters survive "open a work order, then go back" - without this,
 * every click into a row and back reset the whole toolbar, since
 * WorkOrdersTable unmounts and remounts fresh on each visit to the list
 * (see lib/work-orders-cache.ts for the same reasoning applied to the
 * loaded data itself). sessionStorage, not state lifted higher up - it
 * needs to survive a full remount, but only for this tab/session, and
 * silently no-ops server-side (SSR) and in a private-browsing tab that
 * blocks it, same as the data cache. */
function readPersistedFilters(storageKey: string): PersistedFilters | null {
  try {
    const raw = sessionStorage.getItem(storageKey);
    return raw ? (JSON.parse(raw) as PersistedFilters) : null;
  } catch {
    return null;
  }
}

function writePersistedFilters(storageKey: string, filters: PersistedFilters): void {
  try {
    sessionStorage.setItem(storageKey, JSON.stringify(filters));
  } catch {
    // Ignore (private browsing, quota) - filters just won't survive a
    // remount this time, same degradation as the data cache.
  }
}

function clearPersistedFilters(storageKey: string): void {
  try {
    sessionStorage.removeItem(storageKey);
  } catch {
    // ignore
  }
}

/** Plain numeric string for spreadsheet paste (no "₽"/"%"/thousands
 * separators) - Excel/Sheets only recognize a pasted cell as a real number
 * when it looks like one, not when it's pre-formatted for display. */
function exportNumber(value: string | null): string {
  if (value === null) return "";
  const n = Number(value);
  return Number.isFinite(n) ? String(n) : "";
}

/** Tab-separated export of the currently visible rows (header + one line
 * per row), for pasting straight into Excel/Sheets as real columns. Dates
 * and text stay exactly as shown on screen (Excel's RU locale reads
 * "dd.mm.yyyy" as a real date); amounts/percent are re-derived from the
 * raw values instead of the display strings, since those carry a "₽"/"%"/
 * thousands separators that would paste as text, not numbers. */
function buildClipboardText(rows: Row[], columns: typeof COLUMNS): string {
  const header = columns.map((col) => col.label).join("\t");
  const cell = (row: Row, key: ColumnKey): string => {
    switch (key) {
      case "amount":
        return exportNumber(row.item.amount);
      case "paidAmount":
        return exportNumber(row.item.paid_amount);
      case "paymentPercent":
        return exportNumber(row.item.payment_percent);
      case "payback":
        return exportNumber(row.item.payback_percent ?? null);
      case "documentDate":
      case "closedDate":
      case "number":
      case "docType":
      case "internal":
      case "scheduled":
        return row[key];
      default:
        return row[key] || "—";
    }
  };
  const lines = rows.map((row) => columns.map((col) => cell(row, col.key)).join("\t"));
  return [header, ...lines].join("\n");
}

/** Shared multi-select checkbox dropdown for Статус/Оплата/Вид ремонта
 * (product ask, 2026-10-06: Оплата and Вид ремонта should work the same
 * way Статус already did, and all three should look the same - label to
 * the left, "Все" shown when nothing's picked, same as a plain <select>
 * would read, instead of the label being the clickable control's own
 * text). */
export function WorkOrdersTable({
  initialStatus,
  initialDateFrom,
  initialDateTo,
  initialClosedFrom,
  initialClosedTo,
  initialDepartment,
  paidFrom,
  paidTo,
  onlyReceivables,
  onlyRevenue,
  budgetRevenue,
  workshopId,
  requestIssues,
  initialOnlyIndividualCustomer,
  initialUnpaid,
  initialPhone,
  conversionFilter,
  requestsMode,
}: {
  /** The "Заявки на ремонт" tab of CRM: only the repair requests, a trimmed set of columns
   * and filters (no type/payment/repair-type/closing-date filters), and the "Заказ-наряд"
   * column with the number of the work order created from the request. */
  requestsMode?: boolean;
  /** Pre-applied filters, e.g. arriving from a click on the dashboard's
   * status chips (/work-orders?status=...&date_from=...&date_to=...) or the
   * revenue stat tile
   * (/work-orders?closed_from=...&closed_to=...&departments=...). Plain
   * strings from the URL's searchParams, not component state shared across
   * pages - just the initial values. */
  initialStatus?: string;
  initialDateFrom?: string;
  initialDateTo?: string;
  initialClosedFrom?: string;
  initialClosedTo?: string;
  initialDepartment?: string;
  /** Restricts to work orders with a real payment in this range (the
   * dashboard's "Оплаты за период" tile) - applied server-side by the
   * fetch itself (see lib/work-orders-cache.ts loadWorkOrdersFiltered),
   * not by filtering an already-loaded `rows` again. Also shown as a
   * banner below. */
  paidFrom?: string;
  paidTo?: string;
  /** Restricts to exactly the work orders behind Cockpit's ДЗ bar (see
   * backend work_order_query_service.list_work_orders's only_receivables) -
   * same server-side-filter treatment as paidFrom/paidTo above, not a
   * client-side re-filter of `rows`. `workshopId` scopes it like Cockpit's
   * own цех filter; omitted means company-wide. */
  onlyReceivables?: boolean;
  /** From the dashboard's Выручка tile: only the orders that make up that
   * figure (server-side, like onlyReceivables). */
  onlyRevenue?: boolean;
  /** From Финансы -> Бюджеты: только ЗН кликнутой ячейки «Выручка факт страховые/основные»
   * (server-side; цех - workshopId, без него - вся компания). */
  budgetRevenue?: BudgetRevenueFilter;
  workshopId?: string;
  /** From the Planner's bell (контроль заявок): only the repair requests of the user's цех
   * whose first/second call to the client is overdue - server-side like onlyReceivables, so the
   * list is fresh (not the 15-minute cache); the overdue rows are painted pink. */
  requestIssues?: boolean;
  /** From Cockpit's "₽" lamp (product ask, 2026-10-17) - seeds the
   * "Физ.лицо" checkbox. Client-side filter, like initialStatus above, not
   * a server-side one like paidFrom/onlyReceivables. */
  initialOnlyIndividualCustomer?: boolean;
  /** From the same lamp - seeds "Оплата" to its two non-full-payment
   * buckets ("нет полной оплаты"). */
  initialUnpaid?: boolean;
  /** From Телефония -> "Конверсия"'s "Открыть ЗН" (product ask,
   * 2026-10-23) - only work orders on this phone number (compared by last
   * 10 digits, any format). Deliberately not persisted: it's a one-off
   * deep link, not one of the user's own remembered filters. */
  initialPhone?: string;
  /** From a conversion donut's "Заказ-нарядов" on Аналитика: restrict to the
   * work orders counted in that figure (resolved by the backend, see
   * /api/telephony/conversion/work-orders). Not persisted - a one-off link. */
  conversionFilter?: {
    includeRequests?: boolean;
    kind: ConversionWorkOrdersKind;
    from: string;
    to: string;
    departments: string;
  };
}) {
  const router = useRouter();
  const columns = requestsMode ? REQUEST_COLUMNS : WORK_ORDER_COLUMNS;
  const gridTemplateColumns = requestsMode ? REQUESTS_GRID_TEMPLATE_COLUMNS : GRID_TEMPLATE_COLUMNS;
  const storageKey = requestsMode ? REQUESTS_FILTERS_STORAGE_KEY : FILTERS_STORAGE_KEY;

  // Loads client-side (not server-rendered) so the unfiltered case can
  // render instantly from lib/work-orders-cache.ts's cache when the
  // dashboard has already prefetched it, instead of every visit paying for
  // a fresh multi-thousand-row fetch. See WorkOrdersPrefetcher.
  const [items, setItems] = useState<WorkOrderListItem[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoadError(null);

    const onProgress = (partialItems: WorkOrderListItem[], partialTotal: number) => {
      if (cancelled) return;
      setItems(partialItems);
      setTotal(partialTotal);
    };

    const hasServerFilter = Boolean(
      paidFrom || paidTo || onlyReceivables || onlyRevenue || budgetRevenue || requestIssues,
    );

    if (!hasServerFilter) {
      const cached = getCachedWorkOrders();
      if (cached) {
        setItems(cached.items);
        setTotal(cached.total);
        setLoading(!cached.complete);
      } else {
        setLoading(true);
      }
    } else {
      setLoading(true);
    }

    const task = hasServerFilter
      ? loadWorkOrdersFiltered(
          {
            paidFrom,
            paidTo,
            onlyReceivables,
            onlyRevenue,
            budgetRevenue,
            workshopId,
            onlyRequestIssues: requestIssues,
          },
          onProgress,
        )
      : loadWorkOrdersCached(onProgress);

    task
      .then((result) => {
        if (cancelled) return;
        setItems(result.items);
        setTotal(result.total);
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setLoadError(err instanceof Error ? err.message : "Unknown error");
        setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [paidFrom, paidTo, onlyReceivables, onlyRevenue, budgetRevenue, workshopId, requestIssues]);

  // A link with real filter params (e.g. a dashboard status chip or the
  // revenue tile) always wins for this visit; otherwise restore whatever
  // was last set, from sessionStorage (see readPersistedFilters above) -
  // recomputed fresh each render, but only the very first render's result
  // is ever used, since every field below only reads it inside a lazy
  // useState initializer.
  const hasUrlFilters = Boolean(
    initialStatus ||
      initialDateFrom ||
      initialDateTo ||
      initialClosedFrom ||
      initialClosedTo ||
      initialOnlyIndividualCustomer ||
      initialUnpaid ||
      initialPhone ||
      requestIssues ||
      budgetRevenue ||
      conversionFilter,
  );
  // "Открыть ЗН" of a phone (Конверсия): all its documents, work orders AND repair requests.
  const onlyPhoneLink = Boolean(initialPhone) && !conversionFilter && !initialStatus;
  const persisted = hasUrlFilters ? null : readPersistedFilters(storageKey);

  const [search, setSearch] = useState(() => persisted?.search ?? "");
  const [columnFilters, setColumnFilters] = useState<Record<ColumnKey, string>>(() => ({
    documentDate: persisted?.columnFilters.documentDate ?? "",
    closedDate: persisted?.columnFilters.closedDate ?? "",
    number: persisted?.columnFilters.number ?? "",
    docType: "",
    linkedOrder: persisted?.columnFilters.linkedOrder ?? "",
    vehicle: persisted?.columnFilters.vehicle ?? "",
    customer: persisted?.columnFilters.customer ?? "",
    status: "",
    internal: "",
    scheduled: "",
    department: initialDepartment ?? persisted?.columnFilters.department ?? "",
    // Вид ремонта has its own checkbox dropdown (below), same as Статус -
    // see the comment on selectedStatuses.
    repairType: "",
    amount: persisted?.columnFilters.amount ?? "",
    paidAmount: persisted?.columnFilters.paidAmount ?? "",
    paymentPercent: persisted?.columnFilters.paymentPercent ?? "",
    payback: persisted?.columnFilters.payback ?? "",
  }));
  // Status/Вид ремонта/Оплата each get their own checkbox dropdown (below)
  // instead of the generic per-column text filter every other column
  // gets - a free-text substring match makes little sense against a small
  // fixed set of values.
  const [selectedStatuses, setSelectedStatuses] = useState<string[]>(
    () => (initialStatus ? [initialStatus] : persisted?.selectedStatuses ?? []),
  );
  const [selectedPayments, setSelectedPayments] = useState<string[]>(
    () =>
      // The two non-"Полная оплата" buckets = "нет полной оплаты" (product
      // ask, 2026-10-17, from Cockpit's "₽" lamp).
      initialUnpaid ? PAYMENT_BUCKETS.slice(1) : persisted?.selectedPayments ?? [],
  );
  const [selectedRepairTypes, setSelectedRepairTypes] = useState<string[]>(
    () => persisted?.selectedRepairTypes ?? [],
  );
  const [dateFrom, setDateFrom] = useState(() => initialDateFrom ?? persisted?.dateFrom ?? "");
  const [dateTo, setDateTo] = useState(() => initialDateTo ?? persisted?.dateTo ?? "");
  const [closedFrom, setClosedFrom] = useState(
    () => initialClosedFrom ?? persisted?.closedFrom ?? "",
  );
  const [closedTo, setClosedTo] = useState(() => initialClosedTo ?? persisted?.closedTo ?? "");
  const [internalFilter, setInternalFilter] = useState<InternalFilter>(
    () => persisted?.internalFilter ?? "all",
  );
  const [scheduledFilter, setScheduledFilter] = useState<ScheduledFilter>(
    () => persisted?.scheduledFilter ?? "all",
  );
  // A link from a dashboard figure/status chip is about work orders - repair requests
  // (not part of any figure) stay hidden there; the bare list shows both.
  const [selectedDocTypes, setSelectedDocTypes] = useState<string[]>(
    () =>
      requestsMode
        ? []
        : persisted?.selectedDocTypes ??
      (requestIssues || conversionFilter?.kind.endsWith("_requests")
        ? [DOC_TYPE_LABELS.repair_request]
        : hasUrlFilters && !onlyPhoneLink
          ? [DOC_TYPE_LABELS.work_order]
          : []),
  );
  const [onlyIndividualCustomer, setOnlyIndividualCustomer] = useState(
    () => initialOnlyIndividualCustomer ?? persisted?.onlyIndividualCustomer ?? false,
  );
  // «Минусовые машины»: закрытые ЗН, где время в цеху больше оплаченных нормочасов (жёлтые строки).
  const [onlyLosing, setOnlyLosing] = useState(() => persisted?.onlyLosing ?? false);
  // Last 10 digits of the phone to restrict to ("" = no restriction).
  const [phoneFilter, setPhoneFilter] = useState(() => phoneLast10(initialPhone));

  // The work orders of a conversion donut, fetched once: null while loading.
  const [conversionActive, setConversionActive] = useState(Boolean(conversionFilter));
  const [conversionIds, setConversionIds] = useState<Set<string> | null>(null);
  const conversionKind = conversionFilter?.kind;
  const conversionFrom = conversionFilter?.from;
  const conversionTo = conversionFilter?.to;
  const conversionDepartments = conversionFilter?.departments;
  const conversionIncludeRequests = conversionFilter?.includeRequests;
  useEffect(() => {
    if (!conversionKind || !conversionFrom || !conversionTo) return;
    let cancelled = false;
    const query = new URLSearchParams({
      kind: conversionKind,
      start_date: conversionFrom,
      end_date: conversionTo,
    });
    if (conversionDepartments) query.set("departments", conversionDepartments);
    if (conversionIncludeRequests) query.set("include_requests", "true");
    fetch(`/api/telephony/conversion/work-orders?${query.toString()}`)
      .then((res) => (res.ok ? res.json() : Promise.reject(new Error(String(res.status)))))
      .then((data: { work_order_ids: string[] }) => {
        if (!cancelled) setConversionIds(new Set(data.work_order_ids));
      })
      .catch(() => {
        if (!cancelled) setConversionIds(new Set());
      });
    return () => {
      cancelled = true;
    };
  }, [conversionKind, conversionFrom, conversionTo, conversionDepartments, conversionIncludeRequests]);

  useEffect(() => {
    writePersistedFilters(storageKey, {
      search,
      columnFilters,
      selectedStatuses,
      selectedPayments,
      selectedRepairTypes,
      dateFrom,
      dateTo,
      closedFrom,
      closedTo,
      internalFilter,
      scheduledFilter,
      onlyIndividualCustomer,
      onlyLosing,
      selectedDocTypes,
    });
  }, [
    search,
    columnFilters,
    selectedStatuses,
    selectedPayments,
    selectedRepairTypes,
    dateFrom,
    dateTo,
    closedFrom,
    closedTo,
    internalFilter,
    scheduledFilter,
    onlyIndividualCustomer,
    onlyLosing,
    selectedDocTypes,
    storageKey,
  ]);

  const resetFilters = () => {
    setSearch("");
    setColumnFilters({
      documentDate: "",
      closedDate: "",
      number: "",
      docType: "",
      linkedOrder: "",
      vehicle: "",
      customer: "",
      status: "",
      internal: "",
      scheduled: "",
      department: "",
      repairType: "",
      amount: "",
      paidAmount: "",
      paymentPercent: "",
      payback: "",
    });
    setSelectedStatuses([]);
    setSelectedPayments([]);
    setSelectedRepairTypes([]);
    setDateFrom("");
    setDateTo("");
    setClosedFrom("");
    setClosedTo("");
    setInternalFilter("all");
    setScheduledFilter("all");
    setSelectedDocTypes([]);
    setOnlyIndividualCustomer(false);
    setOnlyLosing(false);
    setPhoneFilter("");
    setConversionActive(false);
    clearPersistedFilters(storageKey);
  };

  // The requests tab shows nothing but repair requests (the "Тип" filter is gone there).
  const visibleItems = useMemo(
    () => (requestsMode ? items.filter((item) => item.doc_type === "repair_request") : items),
    [items, requestsMode],
  );

  const rows: Row[] = useMemo(
    () =>
      visibleItems.map((item) => ({
        item,
        documentDate: formatDateOrDash(item.document_date),
        closedDate: formatDateOrDash(item.closed_date),
        number: item.external_number,
        docType: item.doc_type === "repair_request" ? "Заявка на ремонт" : "Заказ-наряд",
        linkedOrder: item.linked_work_orders ?? "",
        vehicle: item.vehicle_description ?? "",
        customer: item.customer_name ?? "",
        status: item.status ?? "",
        internal: item.is_internal ? "Да" : "Нет",
        scheduled: item.is_scheduled ? "Да" : "Нет",
        department: item.department ?? "",
        repairType: item.repair_type ?? "",
        amount: formatAmount(item.amount),
        paidAmount: formatAmountOrDash(item.paid_amount),
        paymentPercent: formatPercentOrDash(item.payment_percent),
        payback: formatPaybackOrDash(item.payback_percent),
      })),
    [visibleItems],
  );

  // Distinct status values actually present in the data - never a
  // hardcoded list of statuses (see ARCHITECTURE.md).
  const availableStatuses = useMemo(() => {
    const values = new Set<string>();
    for (const item of items) {
      if (item.status) values.add(item.status);
    }
    return Array.from(values).sort((a, b) => a.localeCompare(b, "ru"));
  }, [items]);

  const toggleStatus = (status: string) => {
    setSelectedStatuses((prev) =>
      prev.includes(status) ? prev.filter((value) => value !== status) : [...prev, status],
    );
  };

  // Distinct repair-type values actually present in the data - same
  // never-hardcode rule as availableStatuses above.
  const availableRepairTypes = useMemo(() => {
    const values = new Set<string>();
    for (const item of items) {
      if (item.repair_type) values.add(item.repair_type);
    }
    return Array.from(values).sort((a, b) => a.localeCompare(b, "ru"));
  }, [items]);

  const togglePayment = (bucket: string) => {
    setSelectedPayments((prev) =>
      prev.includes(bucket) ? prev.filter((value) => value !== bucket) : [...prev, bucket],
    );
  };

  const toggleDocType = (value: string) => {
    setSelectedDocTypes((prev) =>
      prev.includes(value) ? prev.filter((v) => v !== value) : [...prev, value],
    );
  };

  const toggleRepairType = (value: string) => {
    setSelectedRepairTypes((prev) =>
      prev.includes(value) ? prev.filter((v) => v !== value) : [...prev, value],
    );
  };

  const filteredRows = useMemo(() => {
    const query = search.trim().toLowerCase();

    return rows.filter((row) => {
      if (query) {
        const haystack = columns
          .map((col) => row[col.key])
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(query)) return false;
      }

      for (const { key, numeric } of columns) {
        const segments = splitFilterSegments(columnFilters[key]);
        if (segments.length === 0) continue;
        const matched = segments.some((segment) => {
          if (numeric) {
            const token = parseNumericToken(segment);
            if (token) return matchesNumericToken(numericRawValue(row.item, key), token);
          }
          return row[key].toLowerCase().includes(segment.toLowerCase());
        });
        if (!matched) return false;
      }

      // No status/вид ремонта checked = show all (same "empty = all" rule
      // used by the department filter on the dashboard).
      if (selectedStatuses.length > 0 && !selectedStatuses.includes(row.item.status ?? "")) {
        return false;
      }
      if (
        selectedRepairTypes.length > 0 &&
        !selectedRepairTypes.includes(row.item.repair_type ?? "")
      ) {
        return false;
      }

      if (!isWithinDateRange(row.item.document_date, dateFrom, dateTo)) return false;
      if (!isWithinDateRange(row.item.closed_date, closedFrom, closedTo)) return false;
      if (!matchesPaymentFilter(row.item.payment_percent, row.item.amount, selectedPayments)) return false;
      if (
        selectedDocTypes.length > 0 &&
        !selectedDocTypes.includes(DOC_TYPE_LABELS[row.item.doc_type ?? "work_order"])
      ) {
        return false;
      }
      // A repair request has no payments - it never belongs to an "Оплата" bucket.
      if (selectedPayments.length > 0 && row.item.doc_type === "repair_request") return false;
      if (!matchesInternalFilter(row.item.is_internal, internalFilter)) return false;
      if (!matchesScheduledFilter(row.item.is_scheduled, scheduledFilter)) return false;
      if (!matchesIndividualCustomerFilter(row.item.is_individual_customer, onlyIndividualCustomer)) {
        return false;
      }
      if (onlyLosing && !row.item.is_losing) return false;
      if (phoneFilter && phoneLast10(row.item.phone) !== phoneFilter) return false;
      if (conversionActive && (conversionIds === null || !conversionIds.has(row.item.id))) {
        return false;
      }

      return true;
    });
  }, [
    rows,
    columns,
    search,
    columnFilters,
    selectedStatuses,
    selectedPayments,
    selectedRepairTypes,
    dateFrom,
    dateTo,
    closedFrom,
    closedTo,
    internalFilter,
    scheduledFilter,
    selectedDocTypes,
    onlyIndividualCustomer,
    onlyLosing,
    phoneFilter,
    conversionActive,
    conversionIds,
  ]);

  // Recomputes with filteredRows - the whole point is that it tracks
  // whatever's currently visible, not the unfiltered total.
  // Repair requests are an estimate, not revenue - left out of the sums.
  const filteredAmount = useMemo(
    () =>
      filteredRows.reduce(
        (sum, row) => (row.item.doc_type === "repair_request" ? sum : sum + Number(row.item.amount)),
        0,
      ),
    [filteredRows],
  );
  // The sum of the "Оплачено" column over the same visible rows (an order
  // with no payment data counts as 0).
  const filteredPaid = useMemo(
    () => filteredRows.reduce((sum, row) => sum + Number(row.item.paid_amount ?? 0), 0),
    [filteredRows],
  );

  const [copyState, setCopyState] = useState<"idle" | "copied" | "error">("idle");

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(buildClipboardText(filteredRows, columns));
      setCopyState("copied");
    } catch {
      setCopyState("error");
    }
    setTimeout(() => setCopyState("idle"), 2000);
  };

  // Only the ~20-30 rows actually in view get mounted in the DOM - with
  // several thousand work orders (and growing), rendering every row at
  // once was what made the page sluggish. Filtering itself is untouched
  // (still runs over the full `rows` array above) - this only changes how
  // the *result* gets rendered. Row height is measured dynamically
  // (measureElement), not fixed, since a long "Автомобиль"/"Контрагент"
  // value can wrap to two lines.
  const scrollRef = useRef<HTMLDivElement>(null);
  const rowVirtualizer = useVirtualizer({
    count: filteredRows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 46,
    overscan: 12,
    // The measured heights are cached per key: by index (the default) a filter that
    // drops rows (e.g. only work orders, no requests) handed the old rows' heights to
    // different ones - gaps and overlapping text. By the order's id they follow the row.
    getItemKey: (index) => filteredRows[index]?.item.id ?? index,
  });

  // Scrolls back to whatever row was last opened (see
  // rememberLastOpened/readLastOpened above) - once per mount only
  // (WorkOrdersTable remounts fresh on every visit to the list, per the
  // comment on readPersistedFilters), so a filter the user types
  // afterward doesn't keep yanking the scroll position back here.
  const scrolledToLastOpenedRef = useRef(false);
  useEffect(() => {
    if (scrolledToLastOpenedRef.current) return;
    if (loading || filteredRows.length === 0) return;
    scrolledToLastOpenedRef.current = true;
    const lastOpenedId = readLastOpened();
    if (!lastOpenedId) return;
    const index = filteredRows.findIndex((row) => row.item.id === lastOpenedId);
    if (index >= 0) rowVirtualizer.scrollToIndex(index, { align: "center" });
  }, [loading, filteredRows, rowVirtualizer]);

  // Opening a row remembers it (scroll-restore effect above) and carries
  // the current URL's own query string along as `from`, so the detail
  // page's "← К списку заказ-нарядов" link can return to this exact
  // filtered/scoped view (e.g. Cockpit's ДЗ drill-down, a dashboard status
  // chip) instead of a bare /work-orders - product ask, 2026-10-06: "стоит
  // мне там поставить какой-то фильтр и все сбивается" after opening a
  // row and coming back from Cockpit's ДЗ link.
  const openRow = (id: string) => {
    rememberLastOpened(id);
    const back = typeof window !== "undefined" ? window.location.search : "";
    router.push(`/work-orders/${id}${back ? `?from=${encodeURIComponent(back)}` : ""}`);
  };

  if (loadError) {
    return (
      <div className="wide-page">
        <div className="card" style={{ borderColor: "var(--down)" }}>
          <p>Не удалось загрузить данные: {loadError}</p>
        </div>
      </div>
    );
  }

  if (loading && items.length === 0) {
    return (
      <div className="wide-page">
        <p className="table-empty">Загрузка заказ-нарядов…</p>
      </div>
    );
  }

  return (
    <div className="wide-page">
      {(paidFrom || paidTo) && (
        <p className="chart-subtitle">
          Показаны заказ-наряды с оплатами за период {paidFrom || "…"} – {paidTo || "…"}
        </p>
      )}
      {onlyRevenue && (
        <p className="chart-subtitle">
          Показаны заказ-наряды, формирующие выручку за период (без гарантийных и виртуальных)
        </p>
      )}
      {budgetRevenue && (
        <p className="chart-subtitle">
          Показаны заказ-наряды, формирующие «{BUDGET_REVENUE_TITLES[budgetRevenue.kind]}»
          {budgetRevenue.fund === "bonus" ? " бонусного фонда (страховые - внутренние ЗН)" : ""}
          за {MONTH_NAMES[budgetRevenue.month - 1]} {budgetRevenue.year}
          {budgetRevenue.yearTo && budgetRevenue.monthTo
            ? ` – ${MONTH_NAMES[budgetRevenue.monthTo - 1]} ${budgetRevenue.yearTo}`
            : ""}
          {workshopId ? " по выбранному цеху" : ", вся компания"}
        </p>
      )}
      {onlyReceivables && (
        <p className="chart-subtitle">
          Показаны заказ-наряды, формирующие ДЗ: по счетам без полной оплаты и закрытые без счетов и
          оплат
        </p>
      )}

      <div className="toolbar">
        {!requestsMode && (
          <MultiSelectDropdown
            label="Тип документа"
            options={DOC_TYPE_OPTIONS}
            selected={selectedDocTypes}
            onToggle={toggleDocType}
            onClear={() => setSelectedDocTypes([])}
            emptyMessage="Нет данных"
          />
        )}

        {!requestsMode && (
          <MultiSelectDropdown
            label="Оплата"
            options={[...PAYMENT_BUCKETS]}
            selected={selectedPayments}
            onToggle={togglePayment}
            onClear={() => setSelectedPayments([])}
            emptyMessage="Нет данных по оплате"
          />
        )}

        <MultiSelectDropdown
          label="Статус"
          options={availableStatuses}
          selected={selectedStatuses}
          onToggle={toggleStatus}
          onClear={() => setSelectedStatuses([])}
          emptyMessage="Нет данных по статусам"
        />

        {!requestsMode && (
          <MultiSelectDropdown
            label="Вид ремонта"
            options={availableRepairTypes}
            selected={selectedRepairTypes}
            onToggle={toggleRepairType}
            onClear={() => setSelectedRepairTypes([])}
            emptyMessage="Нет данных по видам ремонта"
          />
        )}

        <div className="period-filter">
          <span className="period-filter-label">Дата документа</span>
          <label>
            С
            <DateInput value={dateFrom} onChange={setDateFrom} ariaLabel="Дата документа с" />
          </label>
          <label>
            По
            <DateInput value={dateTo} onChange={setDateTo} ariaLabel="Дата документа по" />
          </label>
        </div>

        {!requestsMode && (
          <div className="period-filter">
            <span className="period-filter-label">Дата закрытия</span>
            <label>
              С
              <DateInput value={closedFrom} onChange={setClosedFrom} ariaLabel="Дата закрытия с" />
            </label>
            <label>
              По
              <DateInput value={closedTo} onChange={setClosedTo} ariaLabel="Дата закрытия по" />
            </label>
          </div>
        )}

        {requestIssues && (
          <span className="phone-filter-chip">
            Заявки с просроченным звонком: {loading ? "загрузка…" : total ?? 0}
            <button
              type="button"
              className="phone-filter-chip-clear"
              onClick={() => router.push("/work-orders")}
              aria-label="Показать все заказ-наряды и заявки"
            >
              ×
            </button>
          </span>
        )}

        {conversionActive && conversionFilter && (
          <span className="phone-filter-chip">
            {CONVERSION_KIND_LABELS[conversionFilter.kind]}:{" "}
            {conversionIds === null ? "загрузка…" : `${conversionIds.size} заказ-нарядов`}
            <button
              type="button"
              className="phone-filter-chip-clear"
              onClick={() => setConversionActive(false)}
              aria-label="Снять фильтр конверсии"
            >
              ×
            </button>
          </span>
        )}

        {phoneFilter && (
          <span className="phone-filter-chip">
            Телефон: {formatPhoneForChip(phoneFilter)}
            <button
              type="button"
              className="phone-filter-chip-clear"
              onClick={() => setPhoneFilter("")}
              aria-label="Снять фильтр по телефону"
            >
              ×
            </button>
          </span>
        )}

        <label className="individual-customer-filter">
          <input
            type="checkbox"
            checked={onlyIndividualCustomer}
            onChange={(event) => setOnlyIndividualCustomer(event.target.checked)}
          />
          Физ.лицо
        </label>

        {!requestsMode && (
          <label
            className="individual-customer-filter"
            title="Закрытые заказ-наряды, у которых время машины в цеху по камере больше оплаченных нормочасов (окупаемость ниже 100%)"
          >
            <input
              type="checkbox"
              checked={onlyLosing}
              onChange={(event) => setOnlyLosing(event.target.checked)}
            />
            Минусовые машины
          </label>
        )}

        <button type="button" className="filters-reset" onClick={resetFilters}>
          Сбросить
        </button>
      </div>

      <input
        type="search"
        className="search-input"
        placeholder="Поиск по всем полям (номер, ВИН, контрагент, статус, подразделение, сумма...)"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        aria-label="Поиск по всем полям"
      />

      <div className="table-meta">
        <span>
          Показано {filteredRows.length} из {visibleItems.length}
          {total !== null && items.length < total ? ` (загружаем ещё, всего ${total})…` : ""}
        </span>
        {!requestsMode && (
          <>
            <span className="table-meta-total">Сумма: {formatAmount(filteredAmount)}</span>
            <span className="table-meta-total">Оплачено: {formatAmount(filteredPaid)}</span>
          </>
        )}
        <button type="button" className="copy-button" onClick={handleCopy}>
          {copyState === "copied" ? "Скопировано ✓" : copyState === "error" ? "Не удалось скопировать" : "Скопировать"}
        </button>
      </div>

      <div
        className="vt-wrap"
        ref={scrollRef}
        role="table"
        aria-label={requestsMode ? "Заявки на ремонт" : "Заказ-наряды"}
      >
        <div className="vt-header" role="rowgroup">
          <div className="vt-row" role="row" style={{ gridTemplateColumns }}>
            {columns.map((col) => (
              <div
                key={col.key}
                role="columnheader"
                className={col.numeric ? "vt-cell vt-cell--num" : "vt-cell"}
              >
                {col.label}
              </div>
            ))}
          </div>
          <div
            className="vt-row filter-row"
            role="row"
            style={{ gridTemplateColumns }}
          >
            {columns.map((col) =>
              col.key === "status" || col.key === "repairType" || col.key === "docType" ? (
                <div key={col.key} className="vt-cell" role="columnheader" />
              ) : col.key === "internal" ? (
                <div key={col.key} className="vt-cell" role="columnheader">
                  <select
                    value={internalFilter}
                    onChange={(event) => setInternalFilter(event.target.value as InternalFilter)}
                    aria-label="Фильтр по полю Внутренний"
                  >
                    <option value="all">Все</option>
                    <option value="internal">Внутр.</option>
                    <option value="external">Внешн.</option>
                  </select>
                </div>
              ) : col.key === "scheduled" ? (
                <div key={col.key} className="vt-cell" role="columnheader">
                  <select
                    value={scheduledFilter}
                    onChange={(event) => setScheduledFilter(event.target.value as ScheduledFilter)}
                    aria-label="Фильтр по полю Запланирован"
                  >
                    <option value="all">Все</option>
                    <option value="yes">Да</option>
                    <option value="no">Нет</option>
                  </select>
                </div>
              ) : (
                <div
                  key={col.key}
                  role="columnheader"
                  className={col.numeric ? "vt-cell vt-cell--num" : "vt-cell"}
                >
                  <input
                    type="text"
                    value={columnFilters[col.key]}
                    onChange={(event) =>
                      setColumnFilters((prev) => ({ ...prev, [col.key]: event.target.value }))
                    }
                    placeholder="Фильтр"
                    title={
                      col.numeric
                        ? "Через запятую: несколько значений ИЛИ. Можно >100, <100, !0"
                        : "Через запятую: несколько значений ИЛИ"
                    }
                    aria-label={`Фильтр по полю ${col.label}`}
                  />
                </div>
              ),
            )}
          </div>
        </div>

        {filteredRows.length === 0 ? (
          <p className="table-empty">Ничего не найдено.</p>
        ) : (
          <div
            className="vt-body"
            role="rowgroup"
            style={{ height: rowVirtualizer.getTotalSize() }}
          >
            {rowVirtualizer.getVirtualItems().map((virtualRow) => {
              const row = filteredRows[virtualRow.index];
              return (
                <div
                  key={row.item.id}
                  data-index={virtualRow.index}
                  ref={rowVirtualizer.measureElement}
                  className={
                    row.item.request_issue
                      ? "vt-row vt-row--body vt-row--request-issue"
                      : row.item.is_losing
                        ? "vt-row vt-row--body vt-row--losing"
                        : isUnpaidClosedIndividual(row.item)
                        ? "vt-row vt-row--body vt-row--unpaid-individual"
                        : row.item.doc_type === "repair_request" && row.item.linked_work_orders
                        ? "vt-row vt-row--body vt-row--request-linked"
                        : "vt-row vt-row--body"
                  }
                  role="row"
                  tabIndex={0}
                  style={{
                    gridTemplateColumns,
                    transform: `translateY(${virtualRow.start}px)`,
                  }}
                  onDoubleClick={() => openRow(row.item.id)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      openRow(row.item.id);
                    }
                  }}
                >
                  <div className="vt-cell" role="gridcell">
                    {row.documentDate}
                  </div>
                  {!requestsMode && (
                    <div className="vt-cell" role="gridcell">
                      {row.closedDate}
                    </div>
                  )}
                  <div className="vt-cell" role="gridcell">
                    {row.item.has_comment && (
                      <svg
                        className="vt-comment-icon"
                        viewBox="0 0 16 16"
                        role="img"
                        aria-label="Есть комментарий"
                      >
                        <title>Есть комментарий</title>
                        <path
                          d="M3 1.5h7l3 3v10a.5.5 0 0 1-.5.5h-9a.5.5 0 0 1-.5-.5v-12a.5.5 0 0 1 .5-.5Z"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="1.1"
                          strokeLinejoin="round"
                        />
                        <path d="M10 1.5v2.5a.5.5 0 0 0 .5.5H13" fill="none" stroke="currentColor" strokeWidth="1.1" strokeLinejoin="round" />
                        <path d="M5 8.2h6M5 10.8h4" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" />
                      </svg>
                    )}
                    {row.item.closed_without_payment && (
                      <span
                        className="vt-closed-without-payment-icon"
                        role="img"
                        aria-label="Закрыт без оплат"
                        title="Закрыт без оплат"
                      >
                        ₽
                      </span>
                    )}
                    {row.item.doc_type !== "repair_request" && (
                      <RecommendationLamp workOrderId={row.item.id} state={row.item.recommendation_state} compact />
                    )}
                    {row.number}
                  </div>
                  <div
                    className="vt-cell"
                    role="gridcell"
                    title={
                      row.item.doc_type === "repair_request"
                        ? row.item.linked_work_orders
                          ? `Заявка на ремонт. Заказ-наряд создан: ${row.item.linked_work_orders}`
                          : "Заявка на ремонт. Заказ-наряд пока не создан"
                        : "Заказ-наряд"
                    }
                  >
                    {row.docType}
                    {row.item.request_issue && (
                      <span className="vt-request-issue-note">
                        {row.item.request_issue === "first" ? "просрочен 1-й звонок" : "просрочен 2-й звонок"}
                      </span>
                    )}
                    {row.item.request_disqualified && (
                      <span className="vt-request-disqualified-note">дисквалифицирована</span>
                    )}
                  </div>
                  {requestsMode && (
                    <div className="vt-cell" role="gridcell">
                      {row.linkedOrder || "—"}
                    </div>
                  )}
                  <div className="vt-cell" role="gridcell">
                    {row.vehicle || "—"}
                  </div>
                  <div className="vt-cell" role="gridcell">
                    {row.customer || "—"}
                  </div>
                  {!requestsMode && (
                    <>
                      <div className="vt-cell" role="gridcell">
                        {row.status || "—"}
                      </div>
                      <div className="vt-cell" role="gridcell">
                        {row.internal}
                      </div>
                      <div className="vt-cell" role="gridcell">
                        {row.scheduled}
                      </div>
                    </>
                  )}
                  <div className="vt-cell" role="gridcell">
                    {row.department || "—"}
                  </div>
                  <div className="vt-cell" role="gridcell">
                    {row.repairType || "—"}
                  </div>
                  <div className="vt-cell vt-cell--num" role="gridcell">
                    {row.amount}
                  </div>
                  {!requestsMode && (
                    <>
                      <div className="vt-cell vt-cell--num" role="gridcell">
                        {row.paidAmount}
                      </div>
                      <div className="vt-cell vt-cell--num" role="gridcell">
                        {row.paymentPercent}
                      </div>
                      <div
                        className="vt-cell vt-cell--num"
                        role="gridcell"
                        title={
                          row.item.shop_hours != null
                            ? `В цеху ${row.item.shop_hours} ч, оплачено нормочасов ${row.item.norm_hours}`
                            : "Нет данных видеоконтроля"
                        }
                      >
                        {row.payback}
                      </div>
                    </>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
