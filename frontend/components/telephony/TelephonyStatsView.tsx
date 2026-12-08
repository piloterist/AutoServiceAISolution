"use client";

import { Fragment, useEffect, useMemo, useState } from "react";

import { DateInput } from "@/components/DateInput";
import { AdminModal } from "@/components/settings/AdminModal";
import { TargetCell, WorkshopCell } from "@/components/telephony/CallEditCells";
import { CallRecordingPlayer } from "@/components/telephony/CallRecordingPlayer";
import { PutOnControlButton } from "@/components/telephony/PutOnControlButton";
import type {
  ClientCallHistoryResponse,
  LineCallEvent,
  SourceSummaryResponse,
  SourceSummaryRow,
} from "@/lib/backend-api";
import {
  getClientCallHistoryClient,
  getLineCallsClient,
  getSourceSummaryClient,
} from "@/lib/telephony-client";

function pctBadgeClass(pct: number | null): string {
  if (pct === null) return "telephony-badge telephony-badge--ok";
  if (pct <= 15) return "telephony-badge telephony-badge--ok";
  if (pct <= 35) return "telephony-badge telephony-badge--warn";
  return "telephony-badge telephony-badge--down";
}

function formatPct(pct: number | null): string {
  return pct === null ? "—" : `${pct.toFixed(0)}%`;
}

function sumTotals(rows: SourceSummaryRow[]) {
  const totals = rows.reduce(
    (acc, row) => ({
      inbound_total: acc.inbound_total + row.inbound_total,
      answered: acc.answered + row.answered,
      missed: acc.missed + row.missed,
      unique_missed_callers: acc.unique_missed_callers + row.unique_missed_callers,
      outcome_called_back_reached: acc.outcome_called_back_reached + row.outcome_called_back_reached,
      outcome_called_back_not_reached: acc.outcome_called_back_not_reached + row.outcome_called_back_not_reached,
      outcome_client_called_back: acc.outcome_client_called_back + row.outcome_client_called_back,
      outcome_no_reaction: acc.outcome_no_reaction + row.outcome_no_reaction,
    }),
    {
      inbound_total: 0,
      answered: 0,
      missed: 0,
      unique_missed_callers: 0,
      outcome_called_back_reached: 0,
      outcome_called_back_not_reached: 0,
      outcome_client_called_back: 0,
      outcome_no_reaction: 0,
    },
  );
  const missedPct = totals.inbound_total ? (totals.missed / totals.inbound_total) * 100 : null;
  const reachedPct = totals.unique_missed_callers
    ? ((totals.unique_missed_callers - totals.outcome_no_reaction) / totals.unique_missed_callers) * 100
    : null;
  return { ...totals, missedPct, reachedPct };
}

export function formatClient(client: string | null): string {
  if (!client) return "—";
  // "9991234567" -> "+7 999 123-45-67" - Zeon's own normalized-to-10-digits
  // shape (see backend services/zeon_client.py), always exactly 10 digits.
  if (client.length === 10) {
    return `+7 ${client.slice(0, 3)} ${client.slice(3, 6)}-${client.slice(6, 8)}-${client.slice(8, 10)}`;
  }
  return client;
}

// Same shape as formatClient above, but for a raw value that isn't
// guaranteed to be an exactly-10-digit phone (CallRecord.dst, and the
// phone half of a workshop_phone_mappings pair) - an advertising line code
// like "pan2" or "0005348" has no 10/11-digit phone shape at all and is
// returned unchanged, same as "если звонил на рекламную линию, то просто
// линию" calls for.
function formatPhoneOrLine(value: string): string {
  const digits = value.replace(/\D/g, "");
  if (digits.length === 10) {
    return `+7 ${digits.slice(0, 3)} ${digits.slice(3, 6)}-${digits.slice(6, 8)}-${digits.slice(8, 10)}`;
  }
  if (digits.length === 11 && (digits[0] === "7" || digits[0] === "8")) {
    return formatPhoneOrLine(digits.slice(1));
  }
  return value;
}

// "Куда звонили" - the line/number the client dialed (dst), with its
// paired добавочный in parens when Settings -> IP-телефония's "Цех —
// Телефон — Добавочный" table has one (dst_extension) - an advertising
// line with no specific добавочный configured, or dst with nothing in
// that table matching at all, just shows the raw line/number alone.
export function calledLineCell(event: LineCallEvent): string {
  if (!event.dst) return "—";
  const base = formatPhoneOrLine(event.dst);
  return event.dst_extension ? `${base} (${event.dst_extension})` : base;
}

// "Кто ответил" - the extension that picked up, with its paired phone
// number in parens when that same mapping table has one (answered_phone) -
// an extension with no phone configured for it just shows the добавочный
// alone, same as calledLineCell's own fallback.
export function answeredByCell(event: LineCallEvent): string {
  if (!event.operator) return "—";
  return event.answered_phone
    ? `${formatPhoneOrLine(event.answered_phone)} (${event.operator})`
    : event.operator;
}

export function formatEventTime(time: string): string {
  // "YYYY-MM-DD HH:MM:SS" -> "ДД.ММ ЧЧ:ММ:СС"
  const [datePart, timePart] = time.split(" ");
  const [year, month, day] = datePart.split("-");
  return `${day}.${month} ${timePart}`;
}

// Every role can land on either side of "answered" - a client's own
// recall can go unanswered just as easily as the original call (they got
// missed twice in a row), and our own callback can fail to connect too.
// Label and color follow `answered`, not just the role, so a second miss
// reads as a miss instead of quietly looking like a resolved contact.
const OUTCOME_LABELS: Record<NonNullable<LineCallEvent["outcome"]>, string> = {
  called_back_reached: "перезвонили, дозвонились",
  called_back_not_reached: "перезвонили, не дозвонились",
  client_called_back: "клиент перезвонил сам",
  no_reaction: "без реакции",
};

export function eventLabel(event: LineCallEvent): string {
  if (event.role === "incoming") {
    if (event.answered) return "Входящий";
    // Outcome only comes with the phone-number history search.
    return event.outcome
      ? `Входящий (пропущен) — ${OUTCOME_LABELS[event.outcome]}`
      : "Входящий (пропущен)";
  }
  if (event.role === "outgoing") return event.answered ? "Исходящий" : "Исходящий (не дозвонились)";
  if (event.role === "callback") return event.answered ? "Наш перезвон" : "Наш перезвон (не дозвонились)";
  return event.answered ? "Клиент перезвонил" : "Клиент перезвонил (пропущен)";
}

// YandexGPT's short free-text call summary (see backend
// services/call_transcription_relay.py / models.call_record.CallRecord.
// topic_tag) - a plain label, not a quality signal (distinct from the
// ok/warn/down semantics pctBadgeClass above uses). Only ever called with a
// non-null tag - see the `event.topic_tag &&` guard at the call site, which
// renders nothing at all until the call has been summarized.
export const TOPIC_UNDETERMINED = "Тема не определена";

export function topicBadgeClass(tag: string): string {
  if (tag === TOPIC_UNDETERMINED) return "telephony-topic-badge telephony-topic-badge--unknown";
  return "telephony-topic-badge telephony-topic-badge--summary";
}

// YandexGPT's QA rating (see TelephonySettings.assess_quality_enabled) -
// banded the same way as the written methodology (9-10 / 7-8 / 4-6 / 1-3).
export function scoreBadgeClass(score: number): string {
  if (score >= 9) return "telephony-badge telephony-badge--ok";
  if (score >= 7) return "telephony-badge telephony-badge--ok";
  if (score >= 4) return "telephony-badge telephony-badge--warn";
  return "telephony-badge telephony-badge--down";
}

export function eventRowClass(event: LineCallEvent): string {
  if (!event.answered) return "telephony-event-row telephony-event-row--missed";
  if (event.role !== "incoming") return "telephony-event-row telephony-event-row--callback";
  return "telephony-event-row";
}

type EventSortKey = "time" | "client";

/** Sorting by "Номер" groups every event for the same number together, but
 * always keeps them chronological *within* a number (regardless of sort
 * direction) - the point of that sort is reading one number's whole
 * history in call order, not reversing it too. */
function sortEvents(events: LineCallEvent[], sortKey: EventSortKey, sortDir: "asc" | "desc"): LineCallEvent[] {
  const dir = sortDir === "asc" ? 1 : -1;
  return [...events].sort((a, b) => {
    if (sortKey === "client") {
      const byClient = (a.client ?? "").localeCompare(b.client ?? "") * dir;
      if (byClient !== 0) return byClient;
      return a.time.localeCompare(b.time);
    }
    return a.time.localeCompare(b.time) * dir;
  });
}

/** A call's full transcript + QA review in a modal - shared by every call
 * table here (see CallEventsTable and ConversionView). Opened explicitly by
 * clicking a call's own topic cell - a hover-only tooltip wasn't
 * discoverable enough (per product feedback, 2026-10-02: "как в интерфейсе
 * посмотреть весь текст расшифровки... ты куда-то вывел это?"). Shown
 * whenever a transcript exists at all, even before it's been classified
 * into a topic tag (or when classification is switched off entirely). */
export function TranscriptModal({
  event,
  onClose,
}: {
  event: LineCallEvent | null;
  onClose: () => void;
}) {
  return (
    <AdminModal
      open={event !== null}
      title={
        event
          ? `Расшифровка · ${formatClient(event.client)} · ${formatEventTime(event.time)}`
          : "Расшифровка"
      }
      onClose={onClose}
      closeOnBackdropClick
      wide
    >
      {event?.topic_tag && (
        <p className="settings-description">
          Тема: <span className={topicBadgeClass(event.topic_tag)}>{event.topic_tag}</span>
        </p>
      )}
      {event?.quality_score !== null && event?.quality_score !== undefined && (
        <div className="settings-description">
          <p>
            Оценка:{" "}
            <span className={scoreBadgeClass(event.quality_score)}>{event.quality_score}/10</span>
          </p>
          {event.quality_review && <p>{event.quality_review}</p>}
        </div>
      )}
      <p className="telephony-transcript-text">{event?.transcript_text}</p>
      {event?.transcript_text_raw && event.transcript_text_raw !== event.transcript_text && (
        <details className="telephony-transcript-raw">
          <summary>Исходная расшифровка (до обработки YandexGPT)</summary>
          <p className="telephony-transcript-text">{event.transcript_text_raw}</p>
        </details>
      )}
    </AdminModal>
  );
}

/** A call's topic cell: the topic badge, which opens the transcript when
 * there is one. */
export function TopicCell({
  event,
  onOpenTranscript,
}: {
  event: LineCallEvent;
  onOpenTranscript: (event: LineCallEvent) => void;
}) {
  if (event.transcript_text) {
    return (
      <button
        type="button"
        className="telephony-topic-cell-btn"
        onClick={() => onOpenTranscript(event)}
        title="Показать расшифровку"
      >
        {event.topic_tag ? (
          <span className={topicBadgeClass(event.topic_tag)}>{event.topic_tag}</span>
        ) : (
          <span className="telephony-topic-badge telephony-topic-badge--unknown">Расшифровка</span>
        )}
      </button>
    );
  }
  return event.topic_tag ? (
    <span className={topicBadgeClass(event.topic_tag)}>{event.topic_tag}</span>
  ) : null;
}

/** The call table shared by the per-source drill-down (LineCallsPanel), the
 * phone-number history search and the expanded rows of "Конверсия" -
 * `showSource` adds the "Источник" column. */
export function CallEventsTable({
  events,
  showSource = false,
  defaultSortDir = "asc",
  showControl = true,
}: {
  events: LineCallEvent[];
  showSource?: boolean;
  defaultSortDir?: "asc" | "desc";
  /** The "На контроль" button next to play; off in the lead window (it is already on the board). */
  showControl?: boolean;
}) {
  const [sortKey, setSortKey] = useState<EventSortKey>("time");
  const [sortDir, setSortDir] = useState<"asc" | "desc">(defaultSortDir);
  const [transcriptEvent, setTranscriptEvent] = useState<LineCallEvent | null>(null);

  const toggleSort = (key: EventSortKey) => {
    if (key === sortKey) {
      setSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir("asc");
    }
  };

  const sorted = sortEvents(events, sortKey, sortDir);
  const sortArrow = (key: EventSortKey) => (key === sortKey ? (sortDir === "asc" ? " ▲" : " ▼") : "");

  return (
    <>
      <table className="data-table telephony-events-table">
        <thead>
          <tr>
            <th>
              <button type="button" className="telephony-sort-btn" onClick={() => toggleSort("time")}>
                Время{sortArrow("time")}
              </button>
            </th>
            <th>Событие</th>
            <th>
              <button type="button" className="telephony-sort-btn" onClick={() => toggleSort("client")}>
                Номер{sortArrow("client")}
              </button>
            </th>
            {showSource && <th>Источник</th>}
            <th>Куда звонили</th>
            <th>Кто ответил</th>
            <th className="call-workshop-col">Цех</th>
            <th className="telephony-num">Ожидание</th>
            <th className="telephony-num">Разговор</th>
            <th>Тема</th>
            <th title="Целевой звонок: учитывается в конверсии">Целевой</th>
            <th>Оценка</th>
            <th>Запись</th>
          </tr>
        </thead>
        <tbody>
          {sorted.map((event, index) => (
            <tr key={`${event.time}-${index}`} className={eventRowClass(event)}>
              <td>{formatEventTime(event.time)}</td>
              <td>{eventLabel(event)}</td>
              <td>{formatClient(event.client)}</td>
              {showSource && <td>{event.source_name ?? "—"}</td>}
              <td>{calledLineCell(event)}</td>
              <td>{answeredByCell(event)}</td>
              <td className="call-workshop-col">
                <WorkshopCell event={event} />
              </td>
              <td className="telephony-num">{event.wait_sec} с</td>
              <td className="telephony-num">{event.answered ? `${event.talk_sec} с` : "—"}</td>
              <td>
                <TopicCell event={event} onOpenTranscript={setTranscriptEvent} />
              </td>
              <td>
                <TargetCell event={event} />
              </td>
              <td>
                {event.quality_score !== null ? (
                  <button
                    type="button"
                    className="telephony-topic-cell-btn"
                    onClick={() => setTranscriptEvent(event)}
                    title="Показать разбор звонка"
                  >
                    <span className={scoreBadgeClass(event.quality_score)}>{event.quality_score}/10</span>
                  </button>
                ) : (
                  "—"
                )}
              </td>
              <td>
                <span className="call-actions">
                  <CallRecordingPlayer callId={event.call_id} hasRecording={event.has_recording} />
                  {showControl && (
                    <PutOnControlButton
                      callId={event.call_id}
                      client={event.client}
                      callWorkshopId={event.workshop_id}
                    />
                  )}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <TranscriptModal event={transcriptEvent} onClose={() => setTranscriptEvent(null)} />
    </>
  );
}

function LineCallsPanel({
  lineCode,
  startDate,
  endDate,
}: {
  lineCode: string;
  startDate: string;
  endDate: string;
}) {
  const [state, setState] = useState<"loading" | "error" | "ready">("loading");
  const [events, setEvents] = useState<LineCallEvent[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setState("loading");
    getLineCallsClient({ lineCode, startDate, endDate })
      .then((result) => {
        if (cancelled) return;
        setEvents(result.events);
        setState("ready");
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "Не удалось загрузить звонки");
        setState("error");
      });
    return () => {
      cancelled = true;
    };
  }, [lineCode, startDate, endDate]);

  if (state === "loading") return <p className="telephony-events-status">Загрузка…</p>;
  if (state === "error") return <p className="admin-form-error">{error}</p>;
  if (events.length === 0) return <p className="telephony-events-status">Звонков не найдено</p>;

  return <CallEventsTable events={events} />;
}

export function TelephonyStatsView({
  initialSummary,
  historyPhones,
  historySince,
}: {
  initialSummary: SourceSummaryResponse;
  // Deep link from a repair request ("Все звонки"): history of these numbers (comma-separated)
  // narrowed to the calls after `historySince` ("YYYY-MM-DD HH:MM:SS", Moscow-local).
  historyPhones?: string;
  historySince?: string;
}) {
  const [summary, setSummary] = useState(initialSummary);
  const [startDate, setStartDate] = useState(initialSummary.start_date);
  const [endDate, setEndDate] = useState(initialSummary.end_date);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expandedLine, setExpandedLine] = useState<string | null>(null);

  // "Показать историю звонков" - search by a (partial) phone number.
  const [phoneQuery, setPhoneQuery] = useState("");
  const [history, setHistory] = useState<ClientCallHistoryResponse | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [sinceFilter, setSinceFilter] = useState<string | null>(null);

  // Переход по «Все звонки» из заявки: сразу показываем историю по её номерам после даты заявки.
  useEffect(() => {
    const phones = (historyPhones ?? "").split(",").map((p) => p.trim()).filter(Boolean);
    if (phones.length === 0) return;
    let cancelled = false;
    setPhoneQuery(phones.join(", "));
    setSinceFilter(historySince ?? null);
    setHistoryLoading(true);
    void Promise.all(phones.map((phone) => getClientCallHistoryClient(phone)))
      .then((parts) => {
        if (cancelled) return;
        const events = new Map<string, LineCallEvent>();
        for (const part of parts) for (const event of part.events) events.set(event.call_id, event);
        const merged = [...events.values()].filter((event) => !historySince || event.time >= historySince);
        setHistory({
          query: phones.join(", "),
          truncated: parts.some((part) => part.truncated),
          events: merged,
        });
      })
      .catch((err) => {
        if (!cancelled) setHistoryError(err instanceof Error ? err.message : "Не удалось загрузить историю звонков");
      })
      .finally(() => {
        if (!cancelled) setHistoryLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [historyPhones, historySince]);

  const loadHistory = async () => {
    const query = phoneQuery.trim();
    if (!query) return;
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      setSinceFilter(null); // ручной поиск - без ограничения по дате заявки
      setHistory(await getClientCallHistoryClient(query));
    } catch (err) {
      setHistory(null);
      setHistoryError(err instanceof Error ? err.message : "Не удалось загрузить историю звонков");
    } finally {
      setHistoryLoading(false);
    }
  };

  const closeHistory = () => {
    setHistory(null);
    setHistoryError(null);
    setSinceFilter(null);
  };

  const load = async () => {
    setLoading(true);
    setError(null);
    setExpandedLine(null);
    try {
      const result = await getSourceSummaryClient({ startDate, endDate });
      setSummary(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось загрузить данные");
    } finally {
      setLoading(false);
    }
  };

  const totals = useMemo(() => sumTotals(summary.rows), [summary.rows]);

  return (
    <div className="card">
      <div className="telephony-filter-bar">
        <label className="telephony-filter-label">
          С
          <DateInput value={startDate} onChange={setStartDate} ariaLabel="Период с" className="telephony-date-input" />
        </label>
        <label className="telephony-filter-label">
          По
          <DateInput value={endDate} onChange={setEndDate} ariaLabel="Период по" className="telephony-date-input" />
        </label>
        <button type="button" className="admin-btn admin-btn-primary telephony-filter-btn" onClick={load} disabled={loading}>
          {loading ? "Загрузка…" : "Показать"}
        </button>

        <form
          className="telephony-history-search"
          onSubmit={(event) => {
            event.preventDefault();
            void loadHistory();
          }}
        >
          <input
            type="search"
            className="telephony-history-input"
            placeholder="Номер или часть номера"
            value={phoneQuery}
            onChange={(event) => setPhoneQuery(event.target.value)}
            aria-label="Номер телефона для истории звонков"
          />
          <button
            type="submit"
            className="admin-btn admin-btn-primary telephony-filter-btn"
            disabled={historyLoading || !phoneQuery.trim()}
          >
            {historyLoading ? "Загрузка…" : "Показать историю звонков"}
          </button>
        </form>
      </div>

      {error && <p className="admin-form-error">{error}</p>}

      {historyError && <p className="admin-form-error">{historyError}</p>}

      {history && (
        <section className="telephony-history">
          <div className="telephony-history-head">
            <h2 className="chart-title">
              История звонков по номеру «{history.query}»
              {sinceFilter ? ` после ${formatEventTime(sinceFilter)} (создание заявки)` : ""}: {history.events.length}
            </h2>
            <button type="button" className="admin-btn" onClick={closeHistory}>
              Закрыть
            </button>
          </div>
          {history.events.length === 0 ? (
            <p className="telephony-events-status">Звонков с таким номером не найдено</p>
          ) : (
            <CallEventsTable events={history.events} showSource defaultSortDir="desc" />
          )}
          {history.truncated && (
            <p className="settings-description">
              Показаны последние {history.events.length} звонков, более ранние скрыты — уточните номер.
            </p>
          )}
        </section>
      )}

      <h2 className="chart-title">
        Итог по каждому источнику: {summary.start_date} — {summary.end_date}
      </h2>

      <table className="data-table telephony-summary-table">
        <thead>
          <tr>
            <th>Источник</th>
            <th className="telephony-num">Входящих</th>
            <th className="telephony-num">Отвечено</th>
            <th className="telephony-num">Пропущено</th>
            <th className="telephony-num">% пропуска</th>
            <th className="telephony-num">Перезвонили, дозвонились</th>
            <th className="telephony-num">Перезвонили, не дозвонились</th>
            <th className="telephony-num">Клиент перезвонил сам</th>
            <th className="telephony-num">Без реакции</th>
            <th className="telephony-num">% перезвона</th>
          </tr>
        </thead>
        <tbody>
          {summary.rows.map((row) => {
            const isExpanded = expandedLine === row.line_code;
            return (
              <Fragment key={row.line_code}>
                <tr
                  className={isExpanded ? "telephony-source-row telephony-source-row--open" : "telephony-source-row"}
                  onClick={() => setExpandedLine(isExpanded ? null : row.line_code)}
                >
                  <td>
                    <span className="telephony-expand-icon">{isExpanded ? "▾" : "▸"}</span>
                    <span className="telephony-source-name">{row.name}</span>
                    {row.caption && <span className="telephony-source-caption">{row.caption}</span>}
                  </td>
                  <td className="telephony-num">{row.inbound_total}</td>
                  <td className="telephony-num">{row.answered}</td>
                  <td className="telephony-num">{row.missed}</td>
                  <td className="telephony-num">
                    <span className={pctBadgeClass(row.missed_pct)}>{formatPct(row.missed_pct)}</span>
                  </td>
                  <td className="telephony-num">{row.outcome_called_back_reached}</td>
                  <td className="telephony-num">{row.outcome_called_back_not_reached}</td>
                  <td className="telephony-num">{row.outcome_client_called_back}</td>
                  <td className="telephony-num">{row.outcome_no_reaction}</td>
                  <td className="telephony-num">{formatPct(row.reached_pct)}</td>
                </tr>
                {isExpanded && (
                  <tr className="telephony-events-row">
                    <td colSpan={10}>
                      <LineCallsPanel lineCode={row.line_code} startDate={summary.start_date} endDate={summary.end_date} />
                    </td>
                  </tr>
                )}
              </Fragment>
            );
          })}
          {summary.rows.length === 0 && (
            <tr>
              <td colSpan={10} className="admin-empty-row">
                Звонков за выбранный период нет
              </td>
            </tr>
          )}
          {summary.rows.length > 0 && (
            <tr className="telephony-totals-row">
              <td>Все источники</td>
              <td className="telephony-num">{totals.inbound_total}</td>
              <td className="telephony-num">{totals.answered}</td>
              <td className="telephony-num">{totals.missed}</td>
              <td className="telephony-num">
                <span className={pctBadgeClass(totals.missedPct)}>{formatPct(totals.missedPct)}</span>
              </td>
              <td className="telephony-num">{totals.outcome_called_back_reached}</td>
              <td className="telephony-num">{totals.outcome_called_back_not_reached}</td>
              <td className="telephony-num">{totals.outcome_client_called_back}</td>
              <td className="telephony-num">{totals.outcome_no_reaction}</td>
              <td className="telephony-num">{formatPct(totals.reachedPct)}</td>
            </tr>
          )}
        </tbody>
      </table>

      <p className="settings-description">
        Таблица показывает только входящие звонки — у исходящих нет своей линии/источника в Zeon,
        поэтому число импортированных звонков за период будет больше суммы «Входящих» здесь (в него
        входят и наши исходящие). «% пропуска» — доля входящих звонков на источник, оставшихся без
        ответа. «% перезвона» — доля уникальных пропустивших клиентов, с которыми в итоге связались
        (мы перезвонили и дозвонились, либо клиент перезвонил сам и ему ответили) в течение 24 часов
        с момента пропуска. Нажмите на строку источника, чтобы увидеть список звонков по времени.
      </p>
    </div>
  );
}
