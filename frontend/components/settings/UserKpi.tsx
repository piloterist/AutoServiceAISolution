"use client";

import { Fragment, useEffect, useMemo, useState } from "react";

import { DateInput } from "@/components/DateInput";
import { CallRecordingPlayer } from "@/components/telephony/CallRecordingPlayer";
import type { KpiCallRow, KpiReport, KpiSourceOption } from "@/lib/backend-api";
import { todayMsk } from "@/lib/money";

import { AdminModal } from "./AdminModal";

export type KpiValue = {
  lines: string[];
  minutes: string; // минуты на перезвон, текст поля
  control: boolean;
};

export const DEFAULT_CALLBACK_MINUTES = "120";

function formatPhone(phone: string | null): string {
  if (!phone) return "—";
  return phone.length === 10
    ? `+7 ${phone.slice(0, 3)} ${phone.slice(3, 6)}-${phone.slice(6, 8)}-${phone.slice(8, 10)}`
    : phone;
}

/** "2026-12-07 10:05:03" -> "07.12.2026 10:05:03". */
function formatTime(time: string): string {
  const [date, clock] = time.split(" ");
  const [y, m, d] = date.split("-");
  return `${d}.${m}.${y} ${clock}`;
}

function formatMinutes(minutes: number): string {
  const total = Math.round(minutes);
  if (total < 60) return `${total} мин`;
  const hours = Math.floor(total / 60);
  return `${hours} ч ${String(total % 60).padStart(2, "0")} мин`;
}

function statusText(row: KpiCallRow): string {
  if (row.callback_status === "called_back") return "Был перезвон";
  if (row.callback_status === "no_reply") return "Остался без ответа";
  return "";
}

function callbackText(row: KpiCallRow): string {
  if (row.callback_status !== "called_back" || row.callback_minutes === null) return "";
  const how = row.callback_by === "client" ? " (клиент перезвонил сам)" : "";
  return `${formatMinutes(row.callback_minutes)}${how}`;
}

function answeredBy(row: KpiCallRow): string {
  if (!row.operator) return "";
  return row.answered_phone ? `${row.operator} (${row.answered_phone})` : row.operator;
}

function dialed(row: KpiCallRow): string {
  if (!row.dst) return "";
  return row.dst_extension ? `${row.dst} (доб. ${row.dst_extension})` : row.dst;
}

const COPY_HEADERS = [
  "Дата и время",
  "Источник",
  "Клиент",
  "Куда звонили",
  "Кто ответил",
  "Не ответили (доб.)",
  "Ожидание, с",
  "Разговор, с",
  "Цех",
  "Статус",
  "Перезвон через",
  "Тема",
  "Оценка",
  "Расшифровка",
];

/** Таблица для вставки в Excel: поля через табуляцию, переводы строк внутри поля убраны. */
export function reportToTsv(rows: KpiCallRow[]): string {
  const clean = (value: string | number | null | undefined) =>
    String(value ?? "")
      .replace(/[\t\r\n]+/g, " ")
      .trim();
  const lines = [COPY_HEADERS.join("\t")];
  for (const row of rows) {
    lines.push(
      [
        formatTime(row.time),
        row.source_name ?? "",
        formatPhone(row.client ?? null),
        dialed(row),
        answeredBy(row),
        row.rang_not_answered.join(", "),
        row.wait_sec,
        row.talk_sec,
        row.workshop_label ?? "",
        statusText(row),
        callbackText(row),
        row.topic_tag ?? "",
        row.quality_score ?? "",
        row.transcript_text ?? "",
      ]
        .map(clean)
        .join("\t"),
    );
  }
  return lines.join("\n");
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  }
}

/** Группа полей «KPI» в карточке пользователя. */
export function KpiFields({
  value,
  onChange,
  onOpenReport,
}: {
  value: KpiValue;
  onChange: (next: KpiValue) => void;
  onOpenReport: () => void;
}) {
  const [sources, setSources] = useState<KpiSourceOption[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/admin/kpi-sources")
      .then(async (res) => {
        const body = (await res.json()) as { sources?: KpiSourceOption[]; error?: string };
        if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
        if (!cancelled) setSources(body.sources ?? []);
      })
      .catch((err) => !cancelled && setLoadError(err instanceof Error ? err.message : "Не удалось загрузить источники"));
    return () => {
      cancelled = true;
    };
  }, []);

  const groups = useMemo(() => {
    const map = new Map<string, KpiSourceOption[]>();
    for (const source of sources ?? []) {
      map.set(source.group_name, [...(map.get(source.group_name) ?? []), source]);
    }
    return [...map.entries()];
  }, [sources]);

  const names = new Map((sources ?? []).map((s) => [s.line_code, s.name]));
  const toggle = (code: string) =>
    onChange({
      ...value,
      lines: value.lines.includes(code) ? value.lines.filter((c) => c !== code) : [...value.lines, code],
    });
  const summary =
    value.lines.length === 0
      ? "Не выбраны"
      : value.lines.length <= 2
        ? value.lines.map((c) => names.get(c) ?? c).join(", ")
        : `Выбрано: ${value.lines.length}`;

  return (
    <fieldset className="kpi-fields">
      <legend>KPI</legend>
      <div className="admin-form-grid admin-form-grid--3">
        <div className="admin-form-field kpi-sources-field">
          <label htmlFor="user-kpi-sources">Источники звонков</label>
          <details className="kpi-sources">
            <summary id="user-kpi-sources">{summary}</summary>
            <div className="kpi-sources-list">
              {loadError && <p className="admin-form-error">{loadError}</p>}
              {sources === null && !loadError && <p className="admin-hint">Загрузка…</p>}
              {groups.map(([group, items]) => (
                <div key={group} className="kpi-sources-group">
                  <div className="kpi-sources-group-title">{group}</div>
                  {items.map((source) => (
                    <label key={source.line_code} className="kpi-source-item">
                      <input
                        type="checkbox"
                        checked={value.lines.includes(source.line_code)}
                        onChange={() => toggle(source.line_code)}
                      />
                      {source.name}
                    </label>
                  ))}
                </div>
              ))}
            </div>
          </details>
        </div>
        <div className="admin-form-field">
          <label htmlFor="user-kpi-minutes">
            Время на перезвон <span className="admin-hint">(минут)</span>
          </label>
          <input
            id="user-kpi-minutes"
            type="number"
            min={1}
            max={10080}
            value={value.minutes}
            onChange={(e) => onChange({ ...value, minutes: e.target.value })}
          />
        </div>
        <div className="admin-form-field kpi-control-field">
          <label className="kpi-control-label">
            <input
              type="checkbox"
              checked={value.control}
              onChange={(e) => onChange({ ...value, control: e.target.checked })}
            />
            Контролировать звонки
          </label>
          <button type="button" className="admin-btn" onClick={onOpenReport}>
            Отчет по KPI
          </button>
        </div>
      </div>
    </fieldset>
  );
}

/** «Отчет по KPI»: выбор периода -> «Сформировать» открывает отчёт. */
export function KpiPeriodDialog({
  lines,
  minutes,
  onReport,
  onClose,
}: {
  lines: string[];
  minutes: number;
  onReport: (report: KpiReport) => void;
  onClose: () => void;
}) {
  const [from, setFrom] = useState(todayMsk());
  const [to, setTo] = useState(todayMsk());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const generate = async () => {
    if (!from || !to) return setError("Укажите даты");
    if (to < from) return setError("Дата «по» не может быть раньше даты «с»");
    setBusy(true);
    setError(null);
    try {
      const params = new URLSearchParams({
        start_date: from,
        end_date: to,
        lines: lines.join(","),
        callback_minutes: String(minutes),
      });
      const res = await fetch(`/api/admin/kpi-report?${params}`);
      const body = (await res.json()) as KpiReport & { error?: string };
      if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
      onReport(body);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось сформировать отчёт");
    } finally {
      setBusy(false);
    }
  };

  return (
    <AdminModal open title="Отчет по KPI" onClose={() => !busy && onClose()}>
      <div className="kpi-period">
        <label>
          С <DateInput value={from} onChange={setFrom} ariaLabel="Период с" className="telephony-date-input" />
        </label>
        <label>
          По <DateInput value={to} onChange={setTo} ariaLabel="Период по" className="telephony-date-input" />
        </label>
      </div>
      {error && <p className="admin-form-error">{error}</p>}
      <div className="admin-form-actions">
        <span className="admin-form-actions-spacer" />
        <button type="button" className="admin-btn admin-btn-primary" disabled={busy} onClick={() => void generate()}>
          {busy ? "Формирую…" : "Сформировать"}
        </button>
        <button type="button" className="admin-btn" disabled={busy} onClick={onClose}>
          Отмена
        </button>
      </div>
    </AdminModal>
  );
}

/** Отчёт: входящие по источникам пользователя; красные строки - без перезвона или он позже нормы. */
export function KpiReportDialog({ report, onClose }: { report: KpiReport; onClose: () => void }) {
  const [shown, setShown] = useState<Set<string>>(new Set());
  const [copied, setCopied] = useState<"ok" | "fail" | null>(null);

  const toggle = (id: string) =>
    setShown((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const copy = async () => {
    setCopied((await copyText(reportToTsv(report.rows))) ? "ok" : "fail");
    setTimeout(() => setCopied(null), 3000);
  };

  return (
    <AdminModal open wide title="Отчет по KPI" onClose={onClose}>
      <div className="kpi-report">
        <div className="kpi-report-top">
          <p className="kpi-report-summary">
            Период {report.start_date} — {report.end_date} · норма перезвона {report.callback_limit_minutes} мин ·
            входящих: <strong>{report.total}</strong>, принято: {report.answered}, пропущено: {report.missed} (был
            перезвон: {report.called_back}, позже нормы: <strong>{report.late}</strong>, без ответа:{" "}
            <strong>{report.no_reply}</strong>)
          </p>
          <div className="kpi-report-actions">
            <button type="button" className="admin-btn admin-btn-primary" onClick={() => void copy()}>
              Скопировать
            </button>
            {copied === "ok" && <span className="admin-hint">Скопировано - вставьте в Excel</span>}
            {copied === "fail" && <span className="admin-form-error">Не удалось скопировать</span>}
            <button type="button" className="admin-btn" onClick={onClose}>
              Закрыть
            </button>
          </div>
        </div>
        <div className="kpi-report-table-wrap">
          <table className="data-table kpi-report-table">
            <thead>
              <tr>
                <th>Дата и время</th>
                <th>Источник</th>
                <th>Клиент</th>
                <th>Куда звонили</th>
                <th>Кто ответил</th>
                <th>Не ответили</th>
                <th>Ожид., с</th>
                <th>Разг., с</th>
                <th>Цех</th>
                <th>Статус</th>
                <th>Перезвон через</th>
                <th>Тема</th>
                <th>Оценка</th>
                <th>Запись</th>
                <th>Расшифровка</th>
              </tr>
            </thead>
            <tbody>
              {report.rows.map((row) => (
                <Fragment key={row.call_id}>
                  <tr className={row.violation ? "kpi-row kpi-row--bad" : "kpi-row"}>
                    <td className="num">{formatTime(row.time)}</td>
                    <td>{row.source_name ?? "—"}</td>
                    <td className="num">{formatPhone(row.client)}</td>
                    <td>{dialed(row) || "—"}</td>
                    <td>{answeredBy(row) || "—"}</td>
                    <td>{row.rang_not_answered.length ? row.rang_not_answered.join(", ") : "—"}</td>
                    <td className="num">{row.wait_sec}</td>
                    <td className="num">{row.talk_sec}</td>
                    <td>{row.workshop_label ?? "—"}</td>
                    <td>{statusText(row) || "—"}</td>
                    <td>{callbackText(row) || "—"}</td>
                    <td>{row.topic_tag ?? "—"}</td>
                    <td className="num">
                      {row.quality_score !== null ? `${row.quality_score}/10` : "—"}
                    </td>
                    <td>
                      <CallRecordingPlayer callId={row.call_id} hasRecording={row.has_recording} />
                    </td>
                    <td>
                      {row.transcript_text ? (
                        <button type="button" className="admin-btn kpi-transcript-btn" onClick={() => toggle(row.call_id)}>
                          {shown.has(row.call_id) ? "Скрыть" : "Показать"}
                        </button>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                  {shown.has(row.call_id) && row.transcript_text && (
                    <tr className={row.violation ? "kpi-row kpi-row--bad" : "kpi-row"}>
                      <td colSpan={15} className="kpi-transcript">
                        {row.transcript_text}
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
              {report.rows.length === 0 && (
                <tr>
                  <td colSpan={15} className="admin-empty-row">
                    Входящих звонков по выбранным источникам за период нет
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </AdminModal>
  );
}
