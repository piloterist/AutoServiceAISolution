"use client";

import { useEffect, useState } from "react";

import type { RecommendationItem, WorkOrderRecommendations } from "@/lib/backend-api";

const STATUS_LABEL: Record<RecommendationItem["status"], string> = {
  actual: "Актуальна",
  done: "Выполнена",
  refused: "Отклонена",
  stale: "Устарела",
};

const FILTERS: { key: RecommendationItem["status"]; label: string }[] = [
  { key: "actual", label: "Актуальные" },
  { key: "done", label: "Выполнены" },
  { key: "refused", label: "Отклонены" },
  { key: "stale", label: "Устарели" },
];

const money = (value: string | null | undefined) =>
  value === null || value === undefined ? "—" : Number(value).toLocaleString("ru-RU", { maximumFractionDigits: 2 });
const day = (iso: string | null) => (iso ? iso.split("-").reverse().join(".") : "—");

/** Загружает рекомендации автомобиля заказ-наряда (когда enabled). */
export function useRecommendations(workOrderId: string, enabled: boolean) {
  const [data, setData] = useState<WorkOrderRecommendations | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!enabled) return;
    setData(null);
    setError(null);
    fetch(`/api/work-orders/${workOrderId}/recommendations`, { cache: "no-store" })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
        setData(body as WorkOrderRecommendations);
      })
      .catch((err: Error) => setError(err.message || "Не удалось загрузить рекомендации"));
  }, [enabled, workOrderId]);
  return { data, error };
}

/** Список рекомендаций с галками-фильтрами по статусу и итогами по актуальным. */
export function RecommendationsPanel({
  data,
  error,
}: {
  data: WorkOrderRecommendations | null;
  error: string | null;
}) {
  const [shown, setShown] = useState<Set<RecommendationItem["status"]>>(new Set(["actual"]));
  const items = (data?.items ?? []).filter((item) => shown.has(item.status));
  const toggle = (key: RecommendationItem["status"]) =>
    setShown((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  return (
    <>
      {error && <p className="admin-form-error">{error}</p>}
      {!data && !error && <p className="admin-hint">Загрузка…</p>}
      {data && (
        <>
          <div className="rec-filters">
            {FILTERS.map((filter) => (
              <label key={filter.key} className="rec-filter">
                <input type="checkbox" checked={shown.has(filter.key)} onChange={() => toggle(filter.key)} />
                {filter.label} ({data.items.filter((item) => item.status === filter.key).length})
              </label>
            ))}
          </div>
          <div className="rec-table-wrap">
            <table className="data-table rec-table">
              <thead>
                <tr>
                  <th className="rec-col-name">Наименование</th>
                  <th className="num rec-col-fit">Кол-во</th>
                  <th className="num rec-col-fit">Цена</th>
                  <th className="num rec-col-fit">Сумма</th>
                  <th className="rec-col-fit">Дата</th>
                  <th className="rec-col-fit">Актуально по</th>
                  <th className="rec-col-fit">Критичность</th>
                  <th className="num rec-col-fit">Ущерб</th>
                  <th className="rec-col-fit">Автор</th>
                  <th className="rec-col-fit">Статус</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => {
                  const quantity = Number(item.quantity ?? 0);
                  const price = item.amount !== null && quantity > 0 ? String(Number(item.amount) / quantity) : null;
                  return (
                    <tr key={item.id} className={`rec-row rec-row--${item.status}`}>
                      <td className="rec-col-name">
                        {item.item_name || "—"}
                        {item.comment && <div className="rec-comment">{item.comment}</div>}
                        {item.refusal_reason && <div className="rec-comment">Отказ: {item.refusal_reason}</div>}
                        {item.status === "done" && item.work_order_number && (
                          <div className="rec-comment">Выполнена в ЗН {item.work_order_number}</div>
                        )}
                      </td>
                      <td className="num">{item.quantity !== null ? Number(item.quantity).toLocaleString("ru-RU") : "—"}</td>
                      <td className="num">{money(price)}</td>
                      <td className="num">{money(item.amount)}</td>
                      <td>{day(item.period)}</td>
                      <td>{day(item.actual_until)}</td>
                      <td>{item.criticality || "—"}</td>
                      <td className="num">{Number(item.damage ?? 0) === 0 ? "—" : money(item.damage)}</td>
                      <td>{item.author || "—"}</td>
                      <td>{STATUS_LABEL[item.status]}</td>
                    </tr>
                  );
                })}
                {items.length === 0 && (
                  <tr>
                    <td colSpan={10} className="table-empty">
                      Нет записей по выбранным фильтрам.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          <div className="rec-totals">
            <span>Итого по актуальным:</span>
            <span>работы {money(data.totals.work)} ₽</span>
            <span>запчасти {money(data.totals.part)} ₽</span>
            <strong>всего {money(data.totals.total)} ₽</strong>
          </div>
        </>
      )}
    </>
  );
}
