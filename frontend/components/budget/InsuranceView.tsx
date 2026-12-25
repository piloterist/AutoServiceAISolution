"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { InsuranceReport, InsuranceSheet } from "@/lib/backend-api";

function formatCell(value: string | number | null, format: string | null): string {
  if (value === null || value === undefined || value === "") return "";
  if (format === "date" && typeof value === "string") {
    const [y, m, d] = value.split("-");
    return y && m && d ? `${d}.${m}.${y}` : value;
  }
  if ((format === "number" || format === "money") && typeof value === "number") {
    return value.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  return String(value);
}

const isNumericFormat = (format: string | null) => format === "number" || format === "money" || format === "int";
const isNumeric = isNumericFormat;

/** Колонки с номером заказ-наряда (на вкладке это ссылки на карточку ЗН). */
const LINK_HEADERS = new Set(["Заказ-наряд", "Внешний заказ-наряд", "Номер заказ-наряда", "Номер заказ наряда"]);

/** Состояние вкладки переживает переход в карточку ЗН и «назад» (sessionStorage): лист, фильтры,
 * выбранная строка и положение прокрутки. */
const STATE_KEY = "insurance-view-state:v1";
const BACK_HREF = "/budget?tab=insurance";

type SavedState = {
  active: string;
  filters: Record<string, string[]>;
  selected: string | null;
  innerScroll: number;
  windowScroll: number;
};

function readSavedState(): SavedState | null {
  try {
    const raw = window.sessionStorage.getItem(STATE_KEY);
    return raw ? (JSON.parse(raw) as SavedState) : null;
  } catch {
    return null;
  }
}

/** Фильтр колонки: значения через запятую (ИЛИ). Для чисел - ещё >100, <100, >=, <=, !0, =5 (число
 * без знака ищется как часть отображаемого значения: «125» найдёт «125 000,00»). Для текста и дат -
 * часть строки без учёта регистра. */
type NumToken = { op: ">" | "<" | ">=" | "<=" | "!" | "="; value: number };

function parseNumToken(segment: string): NumToken | null {
  const m = segment.match(/^(>=|<=|>|<|!|=)\s*(-?\d+(?:[.,]\d+)?)$/);
  if (!m) return null;
  const value = Number(m[2].replace(",", "."));
  return Number.isNaN(value) ? null : { op: m[1] as NumToken["op"], value };
}

function matchesNum(raw: number, tok: NumToken): boolean {
  switch (tok.op) {
    case ">":
      return raw > tok.value;
    case "<":
      return raw < tok.value;
    case ">=":
      return raw >= tok.value;
    case "<=":
      return raw <= tok.value;
    case "!":
      return Math.abs(raw - tok.value) > 0.004;
    default:
      return Math.abs(raw - tok.value) <= 0.004;
  }
}

function matchesFilter(raw: string, value: string | number | null, format: string | null): boolean {
  const segments = raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  if (segments.length === 0) return true;
  const shown = formatCell(value, format).toLowerCase();
  const numeric = isNumericFormat(format);
  const num = typeof value === "number" ? value : value === null || value === "" ? 0 : Number(value);
  return segments.some((seg) => {
    if (numeric) {
      const tok = parseNumToken(seg);
      if (tok) return matchesNum(Number.isNaN(num) ? 0 : num, tok);
    }
    return shown.includes(seg.toLowerCase());
  });
}

const cellClass = (format: string | null, value: string | number | null) => {
  if (isNumeric(format)) return "insurance-num";
  if (format === "date") {
    // несколько дат через запятую (счета/поступления) - переносим по датам, одну дату не рвём
    return typeof value === "string" && value.includes(",") ? "insurance-multi" : "insurance-date";
  }
  return undefined;
};

/** Финансы -> Страховые (product ask, 2026-12-24): аналитический отчёт по страховым ЗН, который
 * раньше собирала Excel-программа «Свод по страховым ЗН». Считается онлайн по данным ESP (backend
 * services/insurance_report_service.py), подзакладки - листы отчёта. */
export function InsuranceView() {
  const [report, setReport] = useState<InsuranceReport | null>(null);
  const [active, setActive] = useState<string>("svod");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filters, setFilters] = useState<Record<string, string[]>>({});
  const [selected, setSelected] = useState<string | null>(null);
  const [hydrated, setHydrated] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const pendingScroll = useRef<{ inner: number; win: number } | null>(null);
  const stateRef = useRef<{ active: string; filters: Record<string, string[]>; selected: string | null }>({
    active,
    filters,
    selected,
  });
  stateRef.current = { active, filters, selected };

  const persist = useCallback((override?: Partial<SavedState>) => {
    try {
      const current = stateRef.current;
      const state: SavedState = {
        ...current,
        innerScroll: scrollRef.current?.scrollTop ?? 0,
        windowScroll: window.scrollY,
        ...override,
      };
      window.sessionStorage.setItem(STATE_KEY, JSON.stringify(state));
    } catch {
      /* хранилище недоступно - состояние просто не сохранится */
    }
  }, []);

  // Восстановление после возврата из карточки ЗН.
  useEffect(() => {
    const saved = readSavedState();
    if (saved) {
      setActive(saved.active);
      setFilters(saved.filters ?? {});
      setSelected(saved.selected);
      pendingScroll.current = { inner: saved.innerScroll ?? 0, win: saved.windowScroll ?? 0 };
    }
    setHydrated(true);
  }, []);

  useEffect(() => {
    if (hydrated) persist();
  }, [hydrated, active, filters, selected, persist]);

  const load = useCallback((fresh: boolean) => {
    setLoading(true);
    setError(null);
    fetch(`/api/insurance/report${fresh ? "?fresh=true" : ""}`, { cache: "no-store" })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        setReport((await res.json()) as InsuranceReport);
      })
      .catch(() => setError("Не удалось построить отчёт"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => load(false), [load]);

  const sheet: InsuranceSheet | undefined = report?.sheets.find((s) => s.key === active) ?? report?.sheets[0];
  const sheetFilters = useMemo(() => (sheet ? (filters[sheet.key] ?? []) : []), [filters, sheet]);
  const visibleRows = useMemo(() => {
    if (!sheet) return [];
    const indexed = sheet.rows.map((row, index) => ({ row, index }));
    const active = sheetFilters.some((f) => f && f.trim());
    if (!active) return indexed;
    return indexed.filter(({ row }) =>
      row.every((value, col) => matchesFilter(sheetFilters[col] ?? "", value, sheet.formats[col])),
    );
  }, [sheet, sheetFilters]);
  // Итоги по числовым колонкам (суммы; «int» - годы/направления - не суммируем) по видимым строкам.
  const totals = useMemo(() => {
    if (!sheet) return [] as (number | null)[];
    return sheet.formats.map((format, col) => {
      if (format !== "number" && format !== "money") return null;
      let sum = 0;
      for (const { row } of visibleRows) {
        const v = row[col];
        if (typeof v === "number") sum += v;
      }
      return Math.round(sum * 100) / 100;
    });
  }, [sheet, visibleRows]);
  const setFilter = (col: number, value: string) => {
    if (!sheet) return;
    setFilters((prev) => {
      const next = [...(prev[sheet.key] ?? [])];
      next[col] = value;
      return { ...prev, [sheet.key]: next };
    });
  };
  // Прокрутка возвращается, когда отчёт загружен и строки уже отрисованы.
  useEffect(() => {
    const pending = pendingScroll.current;
    if (!pending || loading || !sheet) return;
    pendingScroll.current = null;
    requestAnimationFrame(() => {
      if (scrollRef.current) scrollRef.current.scrollTop = pending.inner;
      window.scrollTo(0, pending.win);
    });
  }, [loading, sheet]);
  const orderIds = report?.order_ids;
  const linkCols = useMemo(
    () => new Set((sheet?.headers ?? []).flatMap((h, col) => (LINK_HEADERS.has(h) ? [col] : []))),
    [sheet],
  );
  const builtAt = report ? new Date(report.built_at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }) : null;

  return (
    <div className="card budget-card">
      <div className="budget-toolbar">
        <span className="admin-hint">
          Отчёт считается по данным ESP{builtAt ? `, обновлён в ${builtAt}` : ""}
        </span>
        {loading && <span className="admin-hint">Загрузка…</span>}
        <span className="admin-form-actions-spacer" />
        <button type="button" className="admin-btn" onClick={() => load(true)} disabled={loading}>
          Обновить
        </button>
        <a className="admin-btn" href="/api/insurance/download">
          Скачать в Excel
        </a>
      </div>

      {error && <p className="admin-form-error">{error}</p>}

      {report && (
        <>
          <div className="admin-tabs insurance-subtabs">
            {report.sheets.map((s) => (
              <button
                key={s.key}
                type="button"
                className={s.key === sheet?.key ? "admin-tab admin-tab--on" : "admin-tab"}
                onClick={() => setActive(s.key)}
                title={s.description}
              >
                {s.title} <span className="insurance-count">{s.rows.length}</span>
              </button>
            ))}
          </div>

          {sheet && (
            <>
              <p className="admin-hint">
                {sheet.description}
                {visibleRows.length !== sheet.rows.length ? ` Показано ${visibleRows.length} из ${sheet.rows.length}.` : ""}
                {sheetFilters.some((f) => f && f.trim()) && (
                  <>
                    {" "}
                    <button type="button" className="admin-btn" onClick={() => setFilters((p) => ({ ...p, [sheet.key]: [] }))}>
                      Сбросить фильтры
                    </button>
                  </>
                )}
              </p>
              {sheet.rows.length === 0 ? (
                <p className="admin-hint">На этом листе сейчас нет строк.</p>
              ) : (
                <div
                  className="insurance-scroll"
                  ref={scrollRef}
                  onScroll={() => persist()}
                >
                  <table className="budget-table insurance-table">
                    <thead>
                      <tr>
                        {sheet.headers.map((h, col) => (
                          <th key={h}>
                            <div>{h}</div>
                            <input
                              type="text"
                              className="insurance-filter"
                              value={sheetFilters[col] ?? ""}
                              onChange={(event) => setFilter(col, event.target.value)}
                              placeholder="Фильтр"
                              title={
                                isNumericFormat(sheet.formats[col])
                                  ? "Через запятую: несколько значений ИЛИ. Можно >100, <100, >=, <=, !0, =5"
                                  : "Через запятую: несколько значений ИЛИ"
                              }
                              aria-label={`Фильтр по полю ${h}`}
                            />
                            <div className="insurance-total">
                              {totals[col] !== null && totals[col] !== undefined
                                ? formatCell(totals[col], "number")
                                : col === 0
                                  ? `Итого, строк: ${visibleRows.length}`
                                  : "\u00a0"}
                            </div>
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {visibleRows.map(({ row, index }) => {
                        const rowKey = `${sheet.key}:${index}`;
                        const classes = [
                          sheet.row_colors ? `insurance-row--${sheet.row_colors[index]}` : "",
                          selected === rowKey ? "insurance-row--selected" : "",
                        ]
                          .filter(Boolean)
                          .join(" ");
                        return (
                          <tr
                            key={index}
                            className={classes || undefined}
                            onClick={() => setSelected((prev) => (prev === rowKey ? null : rowKey))}
                          >
                            {row.map((value, col) => {
                              const orderId =
                                linkCols.has(col) && typeof value === "string" ? orderIds?.[value] : undefined;
                              return (
                                <td key={col} className={cellClass(sheet.formats[col], value)}>
                                  {orderId ? (
                                    <Link
                                      href={`/work-orders/${orderId}?back=${encodeURIComponent(BACK_HREF)}`}
                                      className="insurance-link"
                                      onClick={(event) => {
                                        event.stopPropagation();
                                        setSelected(rowKey);
                                        persist({ selected: rowKey });
                                      }}
                                    >
                                      {value}
                                    </Link>
                                  ) : (
                                    formatCell(value, sheet.formats[col])
                                  )}
                                </td>
                              );
                            })}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
