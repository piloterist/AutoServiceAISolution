// Browser-side cache for the (unfiltered) work orders list, shared between
// WorkOrdersPrefetcher (mounted on the dashboard, starts loading in the
// background while the operator is looking at the dashboard) and
// WorkOrdersTable (renders from this cache instantly if it's already there
// by the time the operator navigates to /work-orders). Not imported by any
// Server Component - both callers are "use client".
import type { WorkOrderListItem } from "@/lib/backend-api";
import type { BudgetRevenueKind } from "@/lib/budget-revenue";

// Bump this suffix whenever WorkOrderListItem gains a field a cached row
// might be missing - product incident, 2026-10-20: a stale v1 cache (any
// tab/session that had already fetched the list before the
// is_individual_customer field shipped) left that field `undefined` on
// every cached row, which made the new "Физ.лицо" checkbox filter out
// EVERY row (matchesIndividualCustomerFilter(undefined, true) is falsy,
// same as false) - not just miss the new pink highlight, but look fully
// broken. A plain browser "clear cache" doesn't touch sessionStorage, so
// this was invisible to the usual troubleshooting steps; bumping the key
// here invalidates every existing cache outright on this deploy, instead
// of relying on every affected session to clear site data manually.
const CACHE_KEY = "work-orders-cache:v4";
// Long enough to survive a normal dashboard-then-work-orders click, short
// enough that a stale list can't linger unnoticed for the rest of a long
// session after a new 1C export lands.
const CACHE_TTL_MS = 15 * 60 * 1000;
// Fetched in pages instead of one 50,000-row request - the same "don't do
// it all in one shot" reasoning as process_work_order_import's CHUNK_SIZE
// on the backend (see the 2026-09-17 incident): lets a caller render/cache
// the freshest rows as soon as they arrive instead of waiting on the whole
// list, and bounds each individual request.
const PAGE_SIZE = 10_000;

type CacheEntry = {
  items: WorkOrderListItem[];
  total: number;
  /** false while a page fetch is still in flight for this entry - a
   * caller shouldn't treat item.length < total as "capped", just "still
   * loading the rest". */
  complete: boolean;
  fetchedAt: number;
};

let memoryCache: CacheEntry | null = null;
let inFlight: Promise<CacheEntry> | null = null;

function isFresh(entry: CacheEntry): boolean {
  return Date.now() - entry.fetchedAt < CACHE_TTL_MS;
}

function readSessionCache(): CacheEntry | null {
  try {
    const raw = sessionStorage.getItem(CACHE_KEY);
    return raw ? (JSON.parse(raw) as CacheEntry) : null;
  } catch {
    return null;
  }
}

function writeSessionCache(entry: CacheEntry): void {
  try {
    sessionStorage.setItem(CACHE_KEY, JSON.stringify(entry));
  } catch {
    // sessionStorage can throw (private browsing, quota exceeded) - the
    // in-memory cache still covers this tab for the rest of its lifetime,
    // so a failed write here is safe to ignore.
  }
}

/** Whatever's cached right now (possibly still loading - see `complete`),
 * or null if there's nothing fresh. Synchronous, safe to call on render. */
export function getCachedWorkOrders(): CacheEntry | null {
  if (memoryCache && isFresh(memoryCache)) return memoryCache;
  const fromSession = readSessionCache();
  if (fromSession && isFresh(fromSession)) {
    memoryCache = fromSession;
    return fromSession;
  }
  return null;
}

/** Ячейка Бюджета «Выручка факт страховые/основные» (kind) за месяц - что показать на листе ЗН. */
// yearTo/monthTo - последний месяц периода (столбец ИТОГО); без них - один месяц.
export type BudgetRevenueFilter = {
  kind: BudgetRevenueKind;
  year: number;
  month: number;
  yearTo?: number;
  monthTo?: number;
  // Лист «Бонусный фонд» (внутренние ЗН вместо внешних); без него - «Бюджеты».
  fund?: "bonus";
  // «Вся компания» при скрытых подразделениях: только эти цеха (без него - все цеха).
  workshopIds?: string[];
};

/** Fetches work orders page by page, newest to oldest (the backend already
 * orders by document_date desc - see work_order_query_service.
 * list_work_orders), until it has all of them - no fixed cap, so this can
 * never silently truncate the list the way a single hardcoded `limit` once
 * did (see the 2026-09-17 5000-row truncation fix). Calls onProgress after
 * every page. */
async function fetchAllWorkOrders(
  params: {
    paidFrom?: string;
    paidTo?: string;
    onlyReceivables?: boolean;
    onlyRevenue?: boolean;
    budgetRevenue?: BudgetRevenueFilter;
    workshopId?: string;
    includeRequests?: boolean;
    onlyRequestIssues?: boolean;
  },
  onProgress?: (items: WorkOrderListItem[], total: number) => void,
): Promise<{ items: WorkOrderListItem[]; total: number }> {
  let items: WorkOrderListItem[] = [];
  let total = 0;
  let offset = 0;

  for (;;) {
    const query = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
    if (params.paidFrom) query.set("paid_from", params.paidFrom);
    if (params.paidTo) query.set("paid_to", params.paidTo);
    if (params.onlyReceivables) query.set("only_receivables", "true");
    if (params.onlyRevenue) query.set("only_revenue", "true");
    if (params.budgetRevenue) {
      query.set("budget_revenue", params.budgetRevenue.kind);
      query.set("budget_year", String(params.budgetRevenue.year));
      query.set("budget_month", String(params.budgetRevenue.month));
      if (params.budgetRevenue.fund) query.set("budget_fund", params.budgetRevenue.fund);
      if (params.budgetRevenue.yearTo && params.budgetRevenue.monthTo) {
        query.set("budget_year_to", String(params.budgetRevenue.yearTo));
        query.set("budget_month_to", String(params.budgetRevenue.monthTo));
      }
      if (params.budgetRevenue.workshopIds?.length) {
        query.set("workshop_ids", params.budgetRevenue.workshopIds.join(","));
      }
    }
    if (params.workshopId) query.set("workshop_id", params.workshopId);
    if (params.includeRequests) query.set("include_requests", "true");
    if (params.onlyRequestIssues) query.set("only_request_issues", "true");

    const res = await fetch(`/api/work-orders?${query.toString()}`);
    if (!res.ok) throw new Error(`Не удалось загрузить заказ-наряды (${res.status})`);
    const page = (await res.json()) as { items: WorkOrderListItem[]; total: number };

    items = items.concat(page.items);
    total = page.total;
    onProgress?.(items, total);

    offset += page.items.length;
    if (page.items.length === 0 || offset >= total) break;
  }

  return { items, total };
}

/** The cached/prefetchable path - unfiltered list only (no paid_from/
 * paid_to). That's the one navigated to over and over (dashboard -> work
 * orders), so it's the one worth caching; a paid_from/paid_to click-through
 * from a dashboard tile is a one-off and always fetches fresh (see
 * loadWorkOrdersFiltered). Concurrent callers (the prefetcher and the work
 * orders page itself, if the operator navigates before the prefetch
 * finishes) share the same in-flight request instead of racing duplicate
 * fetches. */
export function loadWorkOrdersCached(
  onProgress?: (items: WorkOrderListItem[], total: number) => void,
): Promise<CacheEntry> {
  const cached = getCachedWorkOrders();
  if (cached?.complete) {
    onProgress?.(cached.items, cached.total);
    return Promise.resolve(cached);
  }

  if (inFlight) return inFlight;

  // The unfiltered list also carries the repair requests (Заявки на ремонт).
  inFlight = fetchAllWorkOrders({ includeRequests: true }, onProgress)
    .then(({ items, total }) => {
      const entry: CacheEntry = { items, total, complete: true, fetchedAt: Date.now() };
      memoryCache = entry;
      writeSessionCache(entry);
      return entry;
    })
    .finally(() => {
      inFlight = null;
    });

  return inFlight;
}

/** Clears the cached list (both the in-memory copy and sessionStorage) so
 * the next visit to /work-orders refetches instead of serving a snapshot
 * taken before the edit - product ask, 2026-10-07: saving a comment on a
 * work order's own detail card didn't show up on the list's new comment
 * icon (has_comment) for up to CACHE_TTL_MS after returning to it, since
 * the list is deliberately cached for instant loading and nothing told it
 * this one row's data had just changed. Called after any edit made
 * through the app's own UI (currently just WorkOrderComment.tsx) - 1C
 * import changes don't need this, they only ever show up on a fresh visit
 * anyway (a new day/session), not the same one the edit was made in. */
export function invalidateWorkOrdersCache(): void {
  memoryCache = null;
  try {
    sessionStorage.removeItem(CACHE_KEY);
  } catch {
    // Already gone/inaccessible (private browsing) - nothing to clear.
  }
}

/** Always fetches fresh - see loadWorkOrdersCached's doc comment for why
 * a paid_from/paid_to (or only_receivables) view doesn't go through the
 * cache. */
export function loadWorkOrdersFiltered(
  params: {
    paidFrom?: string;
    paidTo?: string;
    onlyReceivables?: boolean;
    onlyRevenue?: boolean;
    budgetRevenue?: BudgetRevenueFilter;
    workshopId?: string;
    onlyRequestIssues?: boolean;
  },
  onProgress?: (items: WorkOrderListItem[], total: number) => void,
): Promise<{ items: WorkOrderListItem[]; total: number }> {
  return fetchAllWorkOrders(params, onProgress);
}
