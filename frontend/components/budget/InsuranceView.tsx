"use client";

import { useCallback, useEffect, useState } from "react";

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

const isNumeric = (format: string | null) => format === "number" || format === "money" || format === "int";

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
              <p className="admin-hint">{sheet.description}</p>
              {sheet.rows.length === 0 ? (
                <p className="admin-hint">На этом листе сейчас нет строк.</p>
              ) : (
                <div className="insurance-scroll">
                  <table className="budget-table insurance-table">
                    <thead>
                      <tr>
                        {sheet.headers.map((h) => (
                          <th key={h}>{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {sheet.rows.map((row, index) => (
                        <tr
                          key={index}
                          className={sheet.row_colors ? `insurance-row--${sheet.row_colors[index]}` : undefined}
                        >
                          {row.map((value, col) => (
                            <td key={col} className={cellClass(sheet.formats[col], value)}>
                              {formatCell(value, sheet.formats[col])}
                            </td>
                          ))}
                        </tr>
                      ))}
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
