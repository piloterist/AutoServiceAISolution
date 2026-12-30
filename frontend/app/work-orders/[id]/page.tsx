import Link from "next/link";
import { notFound } from "next/navigation";

import { WorkOrderClosedWithoutPayment } from "@/components/WorkOrderClosedWithoutPayment";
import { RequestControlCard } from "@/components/RequestControlCard";
import { RecommendationLamp } from "@/components/RecommendationLamp";
import { MechanicCommentsCard } from "@/components/MechanicComments";
import { WorkOrderComment } from "@/components/WorkOrderComment";
import { WorkOrderLineTabs } from "@/components/WorkOrderLineTabs";
import { ROLE_ADMIN } from "@/lib/auth";
import { getWorkOrder, roleHasFlag } from "@/lib/backend-api";
import { getCurrentUser } from "@/lib/session";

// Must never be statically prerendered: if the backend happens to be
// reachable at build time, Next.js could otherwise freeze this page with
// build-time data that never updates after deploy until the next rebuild.
export const dynamic = "force-dynamic";

function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString("ru-RU", {
    timeZone: "Europe/Moscow",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
}

function formatAmount(amount: string | null): string {
  if (amount === null) return "—";
  return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 }).format(Number(amount)) + " ₽";
}

function formatPercent(percent: string | null): string {
  if (percent === null || Number(percent) === 0) return "—";
  return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(Number(percent)) + "%";
}

/** Часы с камеры; прочерк у ЗН без видеоконтроля (нет и времени в цеху). */
function formatHours(hours: string | null | undefined, requireShop?: string | null): string {
  if (hours === null || hours === undefined) return "—";
  if (requireShop !== undefined && requireShop === null) return "—";
  return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(Number(hours)) + " ч";
}

function formatPayback(percent: string | null | undefined): string {
  if (percent === null || percent === undefined) return "—";
  return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 }).format(Number(percent)) + "%";
}

export default async function WorkOrderDetailPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  /** Carries the list page's own current query string (set by
   * WorkOrdersTable's openRow) - so the back link below returns to the
   * exact filtered/scoped view the user came from (e.g. Cockpit's ДЗ
   * drill-down's ?only_receivables=1&workshop_id=..., a dashboard status
   * chip's ?status=...) instead of resetting to a bare /work-orders
   * (product ask, 2026-10-06). */
  searchParams: Promise<{ from?: string; back?: string }>;
}) {
  const { id } = await params;
  const { from, back } = await searchParams;
  // `back` is a full in-app path (e.g. Финансы -> Дебиторская задолженность);
  // only same-site paths are accepted. `from` is the work-orders list's own
  // query string.
  const safeBack = back && back.startsWith("/") && !back.startsWith("//") ? back : null;
  const backHref = safeBack ?? (from ? `/work-orders${from}` : "/work-orders");
  const backLabel = safeBack?.includes("tab=insurance")
    ? "← К отчёту «Страховые»"
    : safeBack?.startsWith("/budget")
    ? "← К дебиторской задолженности"
    : safeBack?.startsWith("/telephony")
      ? "← Назад к доске задач"
      : safeBack?.startsWith("/work-orders/")
        ? "← Назад к заявке на ремонт"
        : "← К списку заказ-нарядов";
  const user = await getCurrentUser();
  const isAdmin = user?.role === ROLE_ADMIN;
  // «Внести оплату» (право «Ручная оплата ЗН» из «Права доступа»); у заявок на ремонт оплат нет.
  const canManualPayment = user ? await roleHasFlag(user.role, "manual_payments") : false;

  let workOrder;
  let error: string | null = null;
  let missing = false;

  try {
    workOrder = await getWorkOrder(id);
  } catch (err) {
    const message = err instanceof Error ? err.message : "Unknown error";
    if (message.includes("404")) {
      missing = true;
    } else {
      error = message;
    }
  }

  if (missing) {
    notFound();
  }

  return (
    <div className="wide-page">
      <p className="detail-back">
        <Link href={backHref}>{backLabel}</Link>
      </p>

      {error && (
        <div className="card" style={{ borderColor: "var(--down)" }}>
          <p>Не удалось загрузить данные: {error}</p>
        </div>
      )}

      {workOrder && (
        <>
          <div className="detail-title-row">
            <h1>
              {workOrder.doc_type === "repair_request" ? "Заявка на ремонт" : "Заказ-наряд"}{" "}
              {workOrder.external_number}
            </h1>
            {workOrder.doc_type !== "repair_request" && (
              <RecommendationLamp workOrderId={workOrder.id} state={workOrder.recommendation_state} inCard />
            )}
            {(workOrder.linked_work_order_refs ?? []).map((linked) => (
              <Link
                key={linked.id}
                // The work order's back link returns to this request (and its list view).
                href={`/work-orders/${linked.id}?back=${encodeURIComponent(
                  `/work-orders/${workOrder.id}${from ? `?from=${encodeURIComponent(from)}` : ""}`,
                )}`}
                className="admin-btn admin-btn-primary"
              >
                Перейти к заказ-наряду {linked.external_number}
              </Link>
            ))}
            {workOrder.planner_record && (
              <Link
                href={`/planner?workshop=${workOrder.planner_record.workshop_id}&zn=${encodeURIComponent(workOrder.external_number)}&date=${workOrder.planner_record.date}`}
                className="admin-btn admin-btn-primary"
              >
                Перейти к записи
              </Link>
            )}
          </div>

          <div className="card detail-header">
            <div className="detail-field">
              <span className="detail-label">Дата создания</span>
              <span>{workOrder.created_date ? formatDate(workOrder.created_date) : "—"}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Контрагент</span>
              <span>{workOrder.customer_name || "—"}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Телефон</span>
              <span>{workOrder.phone || "—"}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Организация</span>
              <span>{workOrder.organization || "—"}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Плательщик</span>
              <span>{workOrder.payer_name || "—"}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Автомобиль</span>
              <span>{workOrder.vehicle_description || "—"}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Статус</span>
              <span>{workOrder.status || "—"}</span>
            </div>
            {workOrder.doc_type === "repair_request" && (
              <div className="detail-field">
                <span className="detail-label">Заказ-наряд по заявке</span>
                <span>{workOrder.linked_work_orders || "ещё не создан"}</span>
              </div>
            )}
            <div className="detail-field">
              <span className="detail-label">Подразделение</span>
              <span>{workOrder.department || "—"}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Вид ремонта</span>
              <span>{workOrder.repair_type || "—"}</span>
            </div>
            {workOrder.doc_type !== "repair_request" && (
              <div className="detail-field">
                <span className="detail-label">Внутренний</span>
                <span>{workOrder.is_internal ? "Да" : "Нет"}</span>
              </div>
            )}
            <div className="detail-field">
              <span className="detail-label">VIN</span>
              <span>{workOrder.vin || "—"}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Сумма</span>
              <span>{formatAmount(workOrder.amount)}</span>
            </div>
            {workOrder.doc_type !== "repair_request" && (
              <>
            <div className="detail-field">
              <span className="detail-label">% оплаты</span>
              <span>{formatPercent(workOrder.payment_percent)}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Оплачено</span>
              <span>{formatAmount(workOrder.paid_amount)}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Остаток долга</span>
              <span>{formatAmount(workOrder.debt_amount)}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Время в цеху (камера)</span>
              <span>
                {formatHours(workOrder.shop_hours)}
                {workOrder.shop_hours != null && (
                  <>
                    {" "}
                    <Link
                      className="admin-btn"
                      href={`/bays/history?order=${workOrder.id}&number=${encodeURIComponent(workOrder.external_number)}`}
                      title="Все заезды этого заказ-наряда: фото въезда и выезда"
                    >
                      Фото
                    </Link>
                  </>
                )}
              </span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Нормочасы (оплачено)</span>
              <span>{formatHours(workOrder.norm_hours, workOrder.shop_hours)}</span>
            </div>
            <div className="detail-field">
              <span className="detail-label">Окупаемость</span>
              <span className={workOrder.is_losing ? "payback-losing" : undefined}>
                {formatPayback(workOrder.payback_percent)}
              </span>
            </div>
            <WorkOrderClosedWithoutPayment
              workOrderId={workOrder.id}
              initialValue={workOrder.closed_without_payment}
              canEdit={isAdmin}
            />
              </>
            )}
          </div>

          {workOrder.doc_type === "repair_request" && <RequestControlCard requestId={workOrder.id} phone={workOrder.phone} />}

          <div className="work-order-comments-row">
            <WorkOrderComment workOrderId={workOrder.id} initialComment={workOrder.comment} />
            <MechanicCommentsCard workOrderId={workOrder.id} phone={workOrder.phone} />
          </div>

          <div className="card">
            <WorkOrderLineTabs
              workOrderId={workOrder.id}
              canManualPayment={canManualPayment && workOrder.doc_type !== "repair_request"}
              labor={workOrder.labor}
              executors={workOrder.executors}
              parts={workOrder.parts}
              statusHistory={workOrder.status_history}
              paymentEvents={workOrder.payment_events}
              invoices={workOrder.invoices}
              recommendationState={workOrder.recommendation_state}
            />
          </div>
        </>
      )}
    </div>
  );
}
