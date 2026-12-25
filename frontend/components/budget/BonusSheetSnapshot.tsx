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

// Ширина отдельных колонок в окне расчёта (классы задаются в globals.css).
function colClass(header: string): string | undefined {
  if (header === "Месяц") return "bonus-col-month";
  if (header === "Дата закрытия заказ-наряда") return "bonus-col-narrow bonus-col-date";
  if (header === "Сумма внешнего заказ наряда" || header === "Сумма внутренних заказ наряда") return "bonus-col-narrow";
  return undefined;
}

/** Лист, замороженный в версии расчёта бонуса («Прибыльность» на момент расчёта): только чтение.
 * Строки расчётного месяца подсвечены, по умолчанию показаны только они (можно показать весь лист). */
export function BonusSheetSnapshot({
  sheet,
  year,
  monthName,
  excluded = [],
  onToggle,
}: {
  sheet: BonusCalcSheet;
  year: number;
  monthName: string;
  /** Исключённые из расчёта блоки (серые строки). */
  excluded?: number[];
  /** Есть - галка «Исключить» работает (форма «Рассчитать»); нет - только показ (версия расчёта). */
  onToggle?: (block: number) => void;
}) {
  const [onlyPeriod, setOnlyPeriod] = useState(true);
  const hasOutside = sheet.block_ids.some((id) => id === null);
  // Колонка «Направление» в окне расчёта не нужна.
  const hiddenCols = new Set(sheet.headers.map((h, i) => ((h === "Направление" || h === "Тип заказ наряда") ? i : -1)).filter((i) => i >= 0));
  // По одной строке на каждую машину - первая строка блока, в которой стоят цифры; строки внутренних ЗН
  // блока не выводятся. Остальные строки листа (вне расчётного месяца) показываются целиком.
  const rows = useMemo(
    () =>
      sheet.rows
        .map((row, index) => ({
          row,
          index,
          inPeriod: sheet.block_ids[index] !== null,
          first: sheet.block_ids[index] !== null && (index === 0 || sheet.block_ids[index - 1] !== sheet.block_ids[index]),
        }))
        .filter((r) => (r.inPeriod ? r.first : hasOutside && !onlyPeriod)),
    [sheet, onlyPeriod, hasOutside],
  );
  const built = new Date(sheet.built_at).toLocaleString("ru-RU", { timeZone: "Europe/Moscow" });

  return (
    <div className="bonus-sheet">
      <div className="bonus-sheet-head">
        <strong>
          {sheet.title} на момент расчёта ({built})
        </strong>
        {hasOutside && (
          <label className="settings-checkbox">
            <input type="checkbox" checked={onlyPeriod} onChange={(e) => setOnlyPeriod(e.target.checked)} />
            Только {monthName} {year}
          </label>
        )}
        <span className="admin-hint">
          Машин: {rows.filter((r) => r.inPeriod).length}
        </span>
      </div>
      <div className="insurance-scroll bonus-sheet-scroll">
        <table className="budget-table insurance-table">
          <thead>
            <tr>
              <th className="bonus-exclude-col">Исключить</th>
              {sheet.headers.map((h, col) => (hiddenCols.has(col) ? null : <th key={col} className={colClass(h)}>{h}</th>))}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ row, index, inPeriod }) => (
              <tr
                key={index}
                className={[
                  sheet.row_colors ? `insurance-row--${sheet.row_colors[index]}` : "",
                  inPeriod && hasOutside && !onlyPeriod ? "insurance-row--selected" : "",
                  sheet.block_ids[index] !== null && excluded.includes(sheet.block_ids[index] as number)
                    ? "bonus-row--excluded"
                    : "",
                ]
                  .filter(Boolean)
                  .join(" ")}
              >
                <td className="bonus-exclude-col">
                  {sheet.block_ids[index] !== null && (
                    <input
                      type="checkbox"
                      checked={excluded.includes(sheet.block_ids[index] as number)}
                      disabled={!onToggle}
                      onChange={() => onToggle?.(sheet.block_ids[index] as number)}
                      aria-label="Исключить из расчёта"
                    />
                  )}
                </td>
                {row.map((value, col) => {
                  if (hiddenCols.has(col)) return null;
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
