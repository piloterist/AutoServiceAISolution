"use client";

import { useMemo, useState } from "react";

import type { BonusCalcSheet } from "@/lib/backend-api";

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

/** Лист, замороженный в версии расчёта бонуса («Прибыльность» на момент расчёта): только чтение.
 * Строки расчётного месяца подсвечены, по умолчанию показаны только они (можно показать весь лист). */
export function BonusSheetSnapshot({
  sheet,
  year,
  monthName,
}: {
  sheet: BonusCalcSheet;
  year: number;
  monthName: string;
}) {
  const [onlyPeriod, setOnlyPeriod] = useState(true);
  const yearCol = sheet.headers.indexOf("Год");
  const monthCol = sheet.headers.indexOf("Месяц");
  const rows = useMemo(
    () =>
      sheet.rows
        .map((row, index) => ({ row, index, inPeriod: row[yearCol] === year && row[monthCol] === monthName }))
        .filter((r) => !onlyPeriod || r.inPeriod),
    [sheet, onlyPeriod, yearCol, monthCol, year, monthName],
  );
  const built = new Date(sheet.built_at).toLocaleString("ru-RU", { timeZone: "Europe/Moscow" });

  return (
    <div className="bonus-sheet">
      <div className="bonus-sheet-head">
        <strong>
          {sheet.title} на момент расчёта ({built})
        </strong>
        <label className="settings-checkbox">
          <input type="checkbox" checked={onlyPeriod} onChange={(e) => setOnlyPeriod(e.target.checked)} />
          Только {monthName} {year}
        </label>
        <span className="admin-hint">
          Строк: {rows.length} из {sheet.rows.length}
        </span>
      </div>
      <div className="insurance-scroll">
        <table className="budget-table insurance-table">
          <thead>
            <tr>
              {sheet.headers.map((h, col) => (
                <th key={col}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ row, index, inPeriod }) => (
              <tr
                key={index}
                className={[
                  sheet.row_colors ? `insurance-row--${sheet.row_colors[index]}` : "",
                  inPeriod && !onlyPeriod ? "insurance-row--selected" : "",
                ]
                  .filter(Boolean)
                  .join(" ")}
              >
                {row.map((value, col) => {
                  const format = sheet.formats[col];
                  const numeric = format === "number" || format === "money" || format === "int";
                  return (
                    <td key={col} className={numeric ? "insurance-num" : undefined}>
                      {formatCell(value, format)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
