"""Provider-agnostic call statistics, computed from our own telephony_calls
table (models.call_record.CallRecord) rather than from a live provider
connection - the point of the "universal stats page" the operator asked
for: this module doesn't know or care that today's only provider is Zeon
(see services/zeon_client.py, which is where any provider-specific shape
gets normalized away before a row ever reaches this module).

The missed-call outcome analysis (`_analyze_missed`) and the day summary
(`compute_day_stats`) are a faithful port of Zeon_AI/stats.py's
`analyze_missed()`/`build_stats()` - same field names, same thresholds
(SHORT_ABANDON_SEC, SLA_ANSWER_SEC, CALLBACK_WINDOW), same outcome
categories - just reading from our DB instead of calling Zeon's API and
writing a Статистика.json file directly. Recording/transcript fields that
existed in that script (has_record, audio_file, transcript_file,
with_recording) have no source in telephony_calls yet, since that pipeline
is a separate, later piece of this feature (call export + Yandex
SpeechKit), so they're left at their empty/False defaults here.

compute_source_summary() is new: a per-source (models.phone_source.PhoneSource)
rollup across a date range, built from the same analyze_missed() outcome
categories, for Settings -> IP-телефония's "Итог по каждому источнику"
table.
"""

from __future__ import annotations

import re
import statistics
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.call_record import (
    CALL_TYPE_IN,
    CALL_TYPE_OUT,
    WORKSHOP_SOURCE_MANUAL,
    CallRecord,
)
from app.models.employee import Employee
from app.models.phone_source import GROUP_OTHER, SOURCE_GROUPS, PhoneSource
from app.services import call_recording_service, call_workshop_service

CALLBACK_WINDOW = timedelta(hours=24)
SHORT_ABANDON_SEC = 5
SLA_ANSWER_SEC = 20

# Same reasoning as zeon_client._MSK: Russia has used a flat UTC+3 with no
# DST since 2014, so this is a plain fixed-offset round trip, not a real
# timezone lookup.
_MSK = timezone(timedelta(hours=3))


def _msk_naive_to_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=_MSK).astimezone(UTC)


def _utc_to_msk_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(_MSK).replace(tzinfo=None)


@dataclass
class _Rec:
    """Mirrors Zeon_AI/stats.py's `Rec` - a normalized call as seen by the
    stats calculations - but built from a CallRecord row instead of a raw
    Zeon API dict."""

    id: str
    call_id: uuid.UUID  # the real CallRecord.id - see LineCallEvent's own field
    has_recording: bool
    time: datetime  # naive Moscow-local, like stats.py's Rec.time
    type: str
    client: str
    operator: str
    line: str  # stats.py's Rec.dst
    lost: list[str]
    wait: int
    talk: int
    # Raw Zeon destination (see models.call_record.CallRecord.dst) - unlike
    # `line` above (only meaningful for IN, resolved against phone_sources
    # for source-summary grouping), this is set for every call type and
    # used here only for the drill-down's own "Куда звонили" column (see
    # list_line_calls) - the client's dialed line/number for IN, or the
    # number we dialed out to for OUT/callback rows.
    dst: str | None
    # YandexGPT's short free-text call summary (see
    # models.call_record.CallRecord.topic_tag) and the transcript it was
    # read from - both null until services/call_transcription_relay.py gets
    # to this call, or always null for one with no real talk time to
    # transcribe.
    topic_tag: str | None
    transcript_text: str | None
    # SpeechKit's own raw, pre-adaptation transcript (see
    # models.call_record.CallRecord.transcript_text_raw) - kept alongside
    # the adapted transcript_text above purely so the two can be compared.
    transcript_text_raw: str | None
    # YandexGPT's QA review (see models.call_record.CallRecord.quality_score/
    # quality_review) - independent of topic_tag above, both null until
    # services/call_transcription_relay.py gets to this call.
    quality_score: int | None
    quality_review: str | None
    # See models.call_record.CallRecord.workshop_id/services/
    # call_workshop_service.py - null if nothing in workshop_phone_mappings
    # matched this call (or it hasn't been computed yet). Resolved to a
    # display label at the API layer (see endpoints/telephony.py's own
    # _workshop_label_map), not here - this module doesn't otherwise know
    # about models.workshop.Workshop.
    workshop_id: uuid.UUID | None
    # «Целевой» звонок (models.call_record.CallRecord.is_target) - только такие идут в конверсию;
    # workshop_manual - цех выставлен вручную.
    is_target: bool = False
    workshop_manual: bool = False

    @property
    def answered(self) -> bool:
        return self.talk > 0


def _row_to_rec(row: CallRecord) -> _Rec:
    return _Rec(
        id=row.external_id,
        call_id=row.id,
        has_recording=call_recording_service.recording_link(row) is not None,
        time=_utc_to_msk_naive(row.occurred_at),
        type=row.call_type,
        client=row.client or "",
        operator=row.operator or "",
        line=row.line or "",
        lost=list(row.rang_not_answered or []),
        wait=row.wait_sec,
        talk=row.talk_sec,
        dst=row.dst,
        topic_tag=row.topic_tag,
        transcript_text=row.transcript_text,
        transcript_text_raw=row.transcript_text_raw,
        quality_score=row.quality_score,
        quality_review=row.quality_review,
        workshop_id=row.workshop_id,
        is_target=row.is_target,
        workshop_manual=row.workshop_source == WORKSHOP_SOURCE_MANUAL,
    )


def _num_stats(values: list[int | float]) -> dict:
    if not values:
        return {"count": 0}
    vs = sorted(values)
    p90 = vs[min(len(vs) - 1, int(round(0.9 * (len(vs) - 1))))]
    return {
        "count": len(vs),
        "sum": round(sum(vs), 1),
        "avg": round(statistics.mean(vs), 1),
        "median": round(statistics.median(vs), 1),
        "p90": round(p90, 1),
        "max": round(vs[-1], 1),
    }


def _pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


@dataclass
class MissedClient:
    client: str
    first_missed: datetime
    missed_attempts: list[_Rec] = field(default_factory=list)
    outcome: str = "no_reaction"
    first_callback: _Rec | None = None
    reached_callback: _Rec | None = None
    client_recall: _Rec | None = None
    had_answered_before: bool = False


def _analyze_missed(period_recs: list[_Rec], later_recs: list[_Rec]) -> list[MissedClient]:
    """Unique missed clients within `period_recs` and their outcome within
    CALLBACK_WINDOW of their first miss - `later_recs` extends the lookup
    window past the end of the reporting period so a miss near the edge
    still gets its real outcome. Ported from stats.py::analyze_missed."""
    all_recs = sorted(period_recs + later_recs, key=lambda r: r.time)
    by_client: dict[str, list[_Rec]] = defaultdict(list)
    for r in all_recs:
        if r.client:
            by_client[r.client].append(r)

    result: dict[str, MissedClient] = {}
    for r in sorted(period_recs, key=lambda r: r.time):
        if r.type == "IN" and not r.answered and r.client:
            mc = result.get(r.client)
            if mc is None:
                mc = result[r.client] = MissedClient(r.client, r.time)
                mc.had_answered_before = any(
                    x.type == "IN"
                    and x.answered
                    and x.time < r.time
                    and x.time.date() == r.time.date()
                    for x in by_client[r.client]
                )
            mc.missed_attempts.append(r)

    for mc in result.values():
        window_end = mc.first_missed + CALLBACK_WINDOW
        after = [x for x in by_client[mc.client] if mc.first_missed < x.time <= window_end]
        outs = [x for x in after if x.type == "OUT"]
        recalls = [x for x in after if x.type == "IN" and x.answered]
        mc.first_callback = outs[0] if outs else None
        mc.reached_callback = next((x for x in outs if x.answered), None)
        mc.client_recall = recalls[0] if recalls else None
        if mc.reached_callback:
            mc.outcome = "called_back_reached"
        elif outs:
            mc.outcome = "called_back_not_reached"
        elif recalls:
            mc.outcome = "client_called_back"
    return sorted(result.values(), key=lambda m: m.first_missed)


def parse_operator_names(value: str | None) -> dict[str, str]:
    """ "302:Алексей,303:Мария" -> {"302": "Алексей", "303": "Мария"} - the
    format TelephonySettings.operator_names is stored in."""
    names: dict[str, str] = {}
    for part in (value or "").split(","):
        if ":" in part:
            ext, name = part.split(":", 1)
            if ext.strip() and name.strip():
                names[ext.strip()] = name.strip()
    return names


def _normalize_phone(value: str | None) -> str:
    """Last 10 digits - same convention as CallRecord.client (see
    services/zeon_client.py's own _norm_phone)."""
    digits = re.sub(r"\D", "", value or "")
    return digits[-10:] if len(digits) >= 10 else digits


def _excluded_phones(db: Session) -> set[str]:
    """Any phone number belonging to a known employee (Settings ->
    Сотрудники, models.employee.Employee.phone) is dropped from every bit
    of telephony reporting entirely - replaces the old standalone
    "Исключения" table (per product feedback, 2026-09-30: "исключаем
    телефоны из недозвонов из этой таблицы [Сотрудники] вместо той что
    удаляем" - staff calling/being called by each other internally showing
    up as "missed calls" was the actual original problem). Employee.phone
    is stored as typed (any format), so normalized here the same way
    CallRecord.client already is at import time."""
    raw_phones = db.scalars(select(Employee.phone).where(Employee.phone.is_not(None)))
    normalized = {_normalize_phone(p) for p in raw_phones}
    normalized.discard("")
    return normalized


def _fetch_recs(
    db: Session, start_utc: datetime, end_utc: datetime, excluded: set[str]
) -> list[_Rec]:
    conditions = [CallRecord.occurred_at >= start_utc, CallRecord.occurred_at < end_utc]
    if excluded:
        # NULL NOT IN (...) evaluates to NULL (row dropped) in plain SQL -
        # explicitly keeping client IS NULL rows avoids silently excluding
        # every call with no caller ID the moment any exclusion exists.
        conditions.append(or_(CallRecord.client.is_(None), CallRecord.client.notin_(excluded)))
    rows = db.scalars(select(CallRecord).where(*conditions)).all()
    return [_row_to_rec(r) for r in rows]


def _period_and_tail_recs(
    db: Session, start_day: date, end_day: date
) -> tuple[list[_Rec], list[_Rec]]:
    period_start_utc = _msk_naive_to_utc(datetime.combine(start_day, time.min))
    period_end_utc = _msk_naive_to_utc(datetime.combine(end_day + timedelta(days=1), time.min))
    now_utc = datetime.now(UTC)

    excluded = _excluded_phones(db)
    period_recs = _fetch_recs(db, period_start_utc, period_end_utc, excluded)
    tail_end_utc = min(period_end_utc + CALLBACK_WINDOW, now_utc)
    later_recs = (
        _fetch_recs(db, period_end_utc, tail_end_utc, excluded)
        if tail_end_utc > period_end_utc
        else []
    )
    return period_recs, later_recs


def _build_by_operator(
    period_recs: list[_Rec],
    outbound: list[_Rec],
    inbound: list[_Rec],
    ans_in: list[_Rec],
    callback_ids: dict[str, MissedClient],
    known_operators: Iterable[str],
    operator_names: Mapping[str, str],
) -> list[dict]:
    ops: set[str] = set(known_operators)
    for r in period_recs:
        if r.operator and r.type in ("IN", "OUT"):
            ops.add(r.operator)
        ops.update(r.lost)
    ops.discard("")

    by_operator = []
    for op in sorted(ops, key=lambda x: (not x.isdigit(), x.zfill(6))):
        o_in = [r for r in ans_in if r.operator == op]
        o_out = [r for r in outbound if r.operator == op]
        rang = [r for r in inbound if op in r.lost]
        rang_lost = [r for r in rang if not r.answered]
        o_cb = [r for r in o_out if r.id in callback_ids]
        activity = sorted(r.time for r in o_in + o_out)
        by_operator.append(
            {
                "operator": op,
                "name": operator_names.get(op),
                "inbound_answered": len(o_in),
                "inbound_answered_share_pct": _pct(len(o_in), len(ans_in)),
                "inbound_talk_sec": _num_stats([r.talk for r in o_in]),
                "inbound_wait_before_answer_sec": _num_stats([r.wait for r in o_in]),
                "rang_not_answered": len(rang),
                "rang_not_answered_answered_by_colleague": len(rang) - len(rang_lost),
                "rang_not_answered_lost": len(rang_lost),
                "pickup_rate_pct": _pct(len(o_in), len(o_in) + len(rang)),
                "outbound_total": len(o_out),
                "outbound_answered": sum(1 for r in o_out if r.answered),
                "outbound_talk_sec": _num_stats([r.talk for r in o_out if r.answered]),
                "callbacks_to_missed": len(o_cb),
                "callbacks_to_missed_reached": sum(1 for r in o_cb if r.answered),
                "total_talk_sec": sum(r.talk for r in o_in) + sum(r.talk for r in o_out),
                "first_call": activity[0].strftime("%H:%M:%S") if activity else None,
                "last_call": activity[-1].strftime("%H:%M:%S") if activity else None,
                "in_points_list": op in set(known_operators),
            }
        )
    return by_operator


def compute_day_stats(
    db: Session,
    day: date,
    *,
    operator_names: Mapping[str, str] | None = None,
    known_operators: Iterable[str] = (),
) -> dict:
    """One day's stats, same shape as Zeon_AI/stats.py's build_stats()
    output (minus the audio/transcript-derived fields - see module
    docstring)."""
    operator_names = operator_names or {}
    now = datetime.now(_MSK).replace(tzinfo=None)
    day_recs, later_recs = _period_and_tail_recs(db, day, day)

    inbound = [r for r in day_recs if r.type == "IN"]
    outbound = [r for r in day_recs if r.type == "OUT"]
    local = [r for r in day_recs if r.type not in ("IN", "OUT")]
    ans_in = [r for r in inbound if r.answered]
    miss_in = [r for r in inbound if not r.answered]
    short = [r for r in miss_in if r.wait < SHORT_ABANDON_SEC]
    missed = _analyze_missed(day_recs, later_recs)
    outcomes = Counter(m.outcome for m in missed)
    delays = [
        (m.first_callback.time - m.first_missed).total_seconds() / 60
        for m in missed
        if m.first_callback
    ]
    window_complete = now >= datetime.combine(day, datetime.max.time()) + CALLBACK_WINDOW

    callback_ids: dict[str, MissedClient] = {
        m.first_callback.id: m for m in missed if m.first_callback
    }
    callback_ids.update({m.reached_callback.id: m for m in missed if m.reached_callback})

    summary = {
        "records_total": len(day_recs),
        "by_type": dict(Counter(r.type for r in day_recs)),
        "inbound": {
            "total": len(inbound),
            "answered": len(ans_in),
            "missed": len(miss_in),
            "missed_pct": _pct(len(miss_in), len(inbound)),
            "missed_short_abandon": len(short),
            "missed_excluding_short_abandon": len(miss_in) - len(short),
            "unique_callers": len({r.client for r in inbound if r.client}),
            "unique_missed_callers": len(missed),
            "unique_missed_never_answered_that_day": sum(
                1 for m in missed if not m.had_answered_before
            ),
            "sla_share_pct": _pct(sum(1 for r in ans_in if r.wait <= SLA_ANSWER_SEC), len(inbound)),
            "wait_answered_sec": _num_stats([r.wait for r in ans_in]),
            "wait_missed_sec": _num_stats([r.wait for r in miss_in]),
            "talk_sec": _num_stats([r.talk for r in ans_in]),
        },
        "missed_clients_outcome": {
            "called_back_reached": outcomes["called_back_reached"],
            "called_back_not_reached": outcomes["called_back_not_reached"],
            "client_called_back": outcomes["client_called_back"],
            "no_reaction": outcomes["no_reaction"],
            "no_reaction_pct": _pct(outcomes["no_reaction"], len(missed)),
            "callback_delay_min": _num_stats(delays),
        },
        "outbound": {
            "total": len(outbound),
            "answered": sum(1 for r in outbound if r.answered),
            "not_answered": sum(1 for r in outbound if not r.answered),
            "answered_pct": _pct(sum(1 for r in outbound if r.answered), len(outbound)),
            "unique_clients": len({r.client for r in outbound if r.client}),
            "callbacks_to_missed": len({r.id for r in outbound if r.id in callback_ids}),
            "talk_sec": _num_stats([r.talk for r in outbound if r.answered]),
        },
        "internal": {"total": len(local), "answered": sum(1 for r in local if r.answered)},
    }

    by_operator = _build_by_operator(
        day_recs, outbound, inbound, ans_in, callback_ids, known_operators, operator_names
    )

    by_hour = []
    for h in range(24):
        hin = [r for r in inbound if r.time.hour == h]
        hout = [r for r in outbound if r.time.hour == h]
        if not hin and not hout:
            continue
        hans = [r for r in hin if r.answered]
        by_hour.append(
            {
                "hour": h,
                "inbound": len(hin),
                "answered": len(hans),
                "missed": len(hin) - len(hans),
                "missed_short_abandon": sum(
                    1 for r in hin if not r.answered and r.wait < SHORT_ABANDON_SEC
                ),
                "outbound": len(hout),
                "avg_wait_answered_sec": round(statistics.mean(r.wait for r in hans), 1)
                if hans
                else None,
                "operators_active": len({r.operator for r in hans + hout if r.operator}),
            }
        )

    by_line = []
    missed_by_client = {m.client: m for m in missed}
    for line in sorted({r.line for r in inbound}):
        lin = [r for r in inbound if r.line == line]
        lans = [r for r in lin if r.answered]
        lclients = {r.client for r in lin if r.client}
        lmissed = [
            missed_by_client[c]
            for c in lclients
            if c in missed_by_client
            and any(a.line == line for a in missed_by_client[c].missed_attempts)
        ]
        by_line.append(
            {
                "line": line,
                "inbound": len(lin),
                "answered": len(lans),
                "missed": len(lin) - len(lans),
                "missed_pct": _pct(len(lin) - len(lans), len(lin)),
                "unique_callers": len(lclients),
                "unique_missed_callers": len(lmissed),
                "no_reaction": sum(1 for m in lmissed if m.outcome == "no_reaction"),
                "avg_wait_answered_sec": round(statistics.mean(r.wait for r in lans), 1)
                if lans
                else None,
                "talk_sec_total": sum(r.talk for r in lans),
            }
        )
    by_line.sort(key=lambda x: -x["inbound"])

    def ts(dt: datetime | None) -> str | None:
        return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else None

    missed_list = [
        {
            "client": m.client,
            "first_missed_at": ts(m.first_missed),
            "missed_attempts": len(m.missed_attempts),
            "lines": sorted({a.line for a in m.missed_attempts}),
            "rang_operators": sorted({op for a in m.missed_attempts for op in a.lost}),
            "wait_sec": [a.wait for a in m.missed_attempts],
            "short_abandon_only": all(a.wait < SHORT_ABANDON_SEC for a in m.missed_attempts),
            "had_answered_call_earlier_that_day": m.had_answered_before,
            "outcome": m.outcome,
            "first_callback_at": ts(m.first_callback.time) if m.first_callback else None,
            "callback_delay_min": round(
                (m.first_callback.time - m.first_missed).total_seconds() / 60, 1
            )
            if m.first_callback
            else None,
            "callback_operator": m.first_callback.operator if m.first_callback else None,
            "reached_at": ts(m.reached_callback.time) if m.reached_callback else None,
            "reached_by_operator": m.reached_callback.operator if m.reached_callback else None,
            "client_recall_answered_at": ts(m.client_recall.time) if m.client_recall else None,
            "client_recall_operator": m.client_recall.operator if m.client_recall else None,
        }
        for m in missed
    ]

    calls = [
        {
            "id": r.id,
            "time": r.time.strftime("%H:%M:%S"),
            "type": r.type,
            "client": r.client or None,
            "line": r.line if r.type == "IN" else None,
            "operator": r.operator or None,
            "rang_not_answered": r.lost or None,
            "wait_sec": r.wait,
            "talk_sec": r.talk,
            "answered": r.answered,
            "is_callback_to_missed": r.id in callback_ids,
        }
        for r in sorted(day_recs, key=lambda r: r.time)
    ]

    return {
        "meta": {
            "date": day.isoformat(),
            "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "timezone": "Europe/Moscow",
            "callback_window_hours": int(CALLBACK_WINDOW.total_seconds() // 3600),
            "callback_window_complete": window_complete,
            "short_abandon_sec": SHORT_ABANDON_SEC,
            "sla_answer_sec": SLA_ANSWER_SEC,
            "operators_known": sorted(known_operators),
            "operator_names": dict(operator_names),
        },
        "summary": summary,
        "by_operator": by_operator,
        "by_hour": by_hour,
        "by_line": by_line,
        "missed_clients": missed_list,
        "calls": calls,
    }


@dataclass
class SourceSummaryRow:
    line_code: str
    name: str
    caption: str | None
    group_name: str
    sort_order: int
    inbound_total: int
    answered: int
    missed: int
    missed_pct: float | None
    unique_callers: int
    unique_missed_callers: int
    outcome_called_back_reached: int
    outcome_called_back_not_reached: int
    outcome_client_called_back: int
    outcome_no_reaction: int
    reached_pct: float | None  # доля уникальных пропущенных БЕЗ исхода no_reaction


def _unknown_source(line: str) -> PhoneSource:
    src = PhoneSource(
        line_code=line,
        name=f"Неизвестная линия {line}" if line else "Без линии",
        group_name=GROUP_OTHER,
    )
    src.sort_order = 9999
    return src


def compute_source_summary(
    db: Session, start_day: date, end_day: date, phone_sources: Iterable[PhoneSource]
) -> list[SourceSummaryRow]:
    """ "Итог по каждому источнику" - one row per PhoneSource (falling back
    to a synthetic "unknown line" row for any line seen in calls with no
    matching phone_sources entry), aggregated over [start_day, end_day].

    Reuses the exact same missed-call outcome analysis as compute_day_stats
    (_analyze_missed), just run once over the whole range instead of per
    day, with the 24h callback-window tail extending past end_day so misses
    near the end of the range still get their real outcome."""
    period_recs, later_recs = _period_and_tail_recs(db, start_day, end_day)
    inbound = [r for r in period_recs if r.type == "IN"]
    missed = _analyze_missed(period_recs, later_recs)
    missed_by_client = {m.client: m for m in missed}

    sources_by_line = {s.line_code: s for s in phone_sources}
    lines_seen = {r.line for r in inbound if r.line}
    for line in lines_seen:
        sources_by_line.setdefault(line, _unknown_source(line))

    rows: list[SourceSummaryRow] = []
    for line, source in sources_by_line.items():
        lin = [r for r in inbound if r.line == line]
        lans = [r for r in lin if r.answered]
        lclients = {r.client for r in lin if r.client}
        lmissed = [
            missed_by_client[c]
            for c in lclients
            if c in missed_by_client
            and any(a.line == line for a in missed_by_client[c].missed_attempts)
        ]
        outcome_counts = Counter(m.outcome for m in lmissed)
        unique_missed = len(lmissed)
        no_reaction = outcome_counts["no_reaction"]
        rows.append(
            SourceSummaryRow(
                line_code=line,
                name=source.name,
                caption=source.caption,
                group_name=source.group_name,
                sort_order=source.sort_order,
                inbound_total=len(lin),
                answered=len(lans),
                missed=len(lin) - len(lans),
                missed_pct=_pct(len(lin) - len(lans), len(lin)),
                unique_callers=len(lclients),
                unique_missed_callers=unique_missed,
                outcome_called_back_reached=outcome_counts["called_back_reached"],
                outcome_called_back_not_reached=outcome_counts["called_back_not_reached"],
                outcome_client_called_back=outcome_counts["client_called_back"],
                outcome_no_reaction=no_reaction,
                reached_pct=_pct(unique_missed - no_reaction, unique_missed),
            )
        )
    group_order = {g: i for i, g in enumerate(SOURCE_GROUPS)}
    rows.sort(
        key=lambda r: (group_order.get(r.group_name, len(SOURCE_GROUPS)), r.sort_order, r.name)
    )
    return rows


@dataclass
class LineCallEvent:
    call_id: uuid.UUID  # the real CallRecord.id - see endpoints/telephony.py's own PLAY route
    has_recording: bool
    time: str  # "YYYY-MM-DD HH:MM:SS", Moscow-local
    direction: str  # "in" | "out"
    role: str  # "incoming" | "callback" | "client_recall"
    client: str | None
    operator: str | None
    # Extensions that also rang but didn't pick up (Zeon's `lost`, minus
    # whichever extension ended up as `operator`) - together, `operator`
    # (if answered) and this field are every extension the call rang on;
    # both empty means the call never got routed to any extension at all
    # (e.g. abandoned in an IVR before ringing anyone).
    rang_not_answered: list[str]
    answered: bool
    wait_sec: int
    talk_sec: int
    topic_tag: str | None
    transcript_text: str | None
    transcript_text_raw: str | None
    quality_score: int | None
    quality_review: str | None
    workshop_id: uuid.UUID | None
    is_target: bool
    workshop_manual: bool
    # "Куда звонили" / "Кто ответил" columns (product ask, 2026-10-04) - raw
    # dst, the добавочный it unambiguously resolves to (if any), and the
    # phone number that answered the call (see call_workshop_service.
    # phone_extension_index for how that's resolved, dst-context first) -
    # dst_extension/answered_phone are None when nothing resolves (e.g.
    # dst is a pure advertising line, or the mapping table is empty), in
    # which case the caller just shows the raw dst/добавочный alone.
    dst: str | None
    dst_extension: str | None
    answered_phone: str | None
    # Only set by list_client_calls (the phone-number history search): the
    # human name of the advertising line an inbound call came in on, and -
    # for an unanswered inbound call - what happened to it within
    # CALLBACK_WINDOW (same codes as MissedClient.outcome).
    source_name: str | None = None
    outcome: str | None = None


def list_line_calls(
    db: Session, start_day: date, end_day: date, line_code: str
) -> list[LineCallEvent]:
    """Chronological drill-down for one source row on the "Итог по каждому
    источнику" page (expand-a-row): every inbound call on `line_code`
    within [start_day, end_day], and - for each one that was missed -
    every subsequent call involving that same client within the 24h
    callback window (our own callback attempts, and/or the client calling
    back themselves), wherever that follow-up call landed.

    Deliberately not reusing `_analyze_missed`'s MissedClient objects (which
    only keep the *first* callback/recall): the operator asked to see every
    attempt in order, not just the first one."""
    extensions_by_phone, fallback_phone_by_extension = call_workshop_service.phone_extension_index(
        db
    )
    period_recs, later_recs = _period_and_tail_recs(db, start_day, end_day)
    all_recs = period_recs + later_recs
    by_client: dict[str, list[_Rec]] = defaultdict(list)
    for r in all_recs:
        if r.client:
            by_client[r.client].append(r)

    line_in_recs = [r for r in period_recs if r.type == "IN" and r.line == line_code]

    seen_ids: set[str] = set()
    events: list[LineCallEvent] = []

    def add(rec: _Rec, role: str) -> None:
        if rec.id in seen_ids:
            return
        seen_ids.add(rec.id)
        dst_norm = call_workshop_service.normalize_phone_or_line(rec.dst) if rec.dst else None
        operator_norm = rec.operator.strip().lower() if rec.operator else None
        dst_extensions = extensions_by_phone.get(dst_norm, set()) if dst_norm else set()
        dst_extension = next(iter(dst_extensions)) if len(dst_extensions) == 1 else None
        if operator_norm and operator_norm in dst_extensions:
            # The answering добавочный is confirmed configured on THIS
            # call's own dialed line - that line's own number is the
            # answering phone too, unambiguous regardless of whether this
            # добавочный also appears under some other, unrelated phone
            # elsewhere in the table (see phone_extension_index).
            answered_phone = rec.dst
        elif operator_norm:
            answered_phone = fallback_phone_by_extension.get(operator_norm)
        else:
            answered_phone = None
        events.append(
            LineCallEvent(
                call_id=rec.call_id,
                has_recording=rec.has_recording,
                time=rec.time.strftime("%Y-%m-%d %H:%M:%S"),
                direction="in" if rec.type == "IN" else "out",
                role=role,
                client=rec.client or None,
                operator=rec.operator or None,
                rang_not_answered=list(rec.lost),
                answered=rec.answered,
                wait_sec=rec.wait,
                talk_sec=rec.talk,
                topic_tag=rec.topic_tag,
                transcript_text=rec.transcript_text,
                transcript_text_raw=rec.transcript_text_raw,
                quality_score=rec.quality_score,
                quality_review=rec.quality_review,
                workshop_id=rec.workshop_id,
                is_target=rec.is_target,
                workshop_manual=rec.workshop_manual,
                dst=rec.dst,
                dst_extension=dst_extension,
                answered_phone=answered_phone,
            )
        )

    for r in sorted(line_in_recs, key=lambda r: r.time):
        add(r, "incoming")
        if not r.answered and r.client:
            window_end = r.time + CALLBACK_WINDOW
            for x in sorted(by_client[r.client], key=lambda x: x.time):
                if r.time < x.time <= window_end:
                    add(x, "callback" if x.type == "OUT" else "client_recall")

    events.sort(key=lambda e: e.time)
    return events


# ---- История звонков по номеру (поиск на странице Телефония) --------------

MIN_HISTORY_QUERY_DIGITS = 4
MAX_HISTORY_CALLS = 300


def normalize_history_query(value: str | None) -> str:
    """Digits only; a full number typed with a leading 7/8 (+7...) is cut
    to its last 10 digits, same convention as CallRecord.client - anything
    shorter is kept as-is and matched as a substring."""
    digits = re.sub(r"\D", "", value or "")
    if len(digits) >= 11:
        digits = digits[-10:]
    return digits


def list_client_calls(
    db: Session, query: str, phone_sources: Iterable[PhoneSource]
) -> tuple[list[LineCallEvent], bool]:
    """Call history for every client whose number contains `query` (a full
    number or any part of it, >= MIN_HISTORY_QUERY_DIGITS digits): every
    call - inbound, outbound, answered or not - newest first, capped at
    MAX_HISTORY_CALLS (second value = whether the cap cut something off).

    Roles: "incoming" / "outgoing" (our own call-out not tied to a miss) /
    "callback" (our call-out within CALLBACK_WINDOW after a missed inbound)
    / "client_recall" (the client's own answered inbound within the window).
    Each unanswered inbound also gets an `outcome` (same rules as
    _analyze_missed). Unlike the stats tables, employee phones are NOT
    excluded here - the operator asked for this exact number."""
    digits = normalize_history_query(query)
    rows = db.scalars(
        select(CallRecord)
        .where(CallRecord.client.like(f"%{digits}%"))
        .order_by(CallRecord.occurred_at.desc())
        .limit(MAX_HISTORY_CALLS + 1)
    ).all()
    truncated = len(rows) > MAX_HISTORY_CALLS
    recs = sorted((_row_to_rec(r) for r in rows[:MAX_HISTORY_CALLS]), key=lambda r: r.time)

    by_client: dict[str, list[_Rec]] = defaultdict(list)
    for r in recs:
        by_client[r.client].append(r)

    events = build_history_events(db, recs, by_client, phone_sources)
    events.sort(key=lambda e: e.time, reverse=True)
    return events, truncated


def has_earlier_miss(rec: _Rec, by_client: Mapping[str, list[_Rec]]) -> bool:
    """An unanswered inbound call from the same number within
    CALLBACK_WINDOW before `rec` - what makes an outbound call a "перезвон"
    and an answered inbound one a client's own recall."""
    return any(
        x.type == "IN" and not x.answered and rec.time - CALLBACK_WINDOW <= x.time < rec.time
        for x in by_client.get(rec.client, [])
    )


def fetch_conversion_window(
    db: Session, start_day: date, end_day: date
) -> tuple[list[_Rec], list[_Rec], list[_Rec]]:
    """(head, period, tail) calls around [start_day, end_day], employee
    phones excluded: `head` is the CALLBACK_WINDOW before the period (so a
    callback on the first day still sees the miss it answered), `tail` the
    same window after it (so a miss on the last day still gets its
    outcome)."""
    period_start_utc = _msk_naive_to_utc(datetime.combine(start_day, time.min))
    head = _fetch_recs(
        db, period_start_utc - CALLBACK_WINDOW, period_start_utc, _excluded_phones(db)
    )
    period_recs, later_recs = _period_and_tail_recs(db, start_day, end_day)
    return head, period_recs, later_recs


def list_conversion_calls(
    db: Session, start_day: date, end_day: date, phone_sources: Iterable[PhoneSource]
) -> list[LineCallEvent]:
    """Every inbound call within [start_day, end_day] (Moscow days) plus our
    own callbacks to missed ones (an outbound call within CALLBACK_WINDOW
    after an unanswered inbound from the same number), newest first - feeds
    Телефония -> "Конверсия". Employee phones are excluded, same as every
    other stats table. Missed ones also get their `outcome` (see
    build_history_events)."""
    head, period_recs, later_recs = fetch_conversion_window(db, start_day, end_day)
    by_client: dict[str, list[_Rec]] = defaultdict(list)
    for r in head + period_recs + later_recs:
        if r.client:
            by_client[r.client].append(r)
    rows = sorted(
        (
            r
            for r in period_recs
            if r.type == "IN" or (r.type == "OUT" and has_earlier_miss(r, by_client))
        ),
        key=lambda r: r.time,
    )
    events = build_history_events(db, rows, by_client, phone_sources)
    events.sort(key=lambda e: e.time, reverse=True)
    return events


def build_history_events(
    db: Session,
    recs: list[_Rec],
    by_client: Mapping[str, list[_Rec]],
    phone_sources: Iterable[PhoneSource],
) -> list[LineCallEvent]:
    """One LineCallEvent per rec in `recs`, with the role/outcome/source
    fields the phone-number history search and the "Конверсия" tab share.
    `by_client` is every rec (incl. ones outside `recs`, e.g. the 24h tail
    after a period) grouped by client, used to work out callbacks/outcomes."""
    source_names = {src.line_code: src.name for src in phone_sources}
    extensions_by_phone, fallback_phone_by_extension = call_workshop_service.phone_extension_index(
        db
    )

    events: list[LineCallEvent] = []
    for r in recs:
        role = "incoming" if r.type == "IN" else "outgoing"
        outcome: str | None = None
        earlier_miss = has_earlier_miss(r, by_client)
        if r.type == "OUT" and earlier_miss:
            role = "callback"
        elif r.type == "IN" and r.answered and earlier_miss:
            role = "client_recall"
        if r.type == "IN" and not r.answered:
            after = [x for x in by_client[r.client] if r.time < x.time <= r.time + CALLBACK_WINDOW]
            outs = [x for x in after if x.type == "OUT"]
            if any(x.answered for x in outs):
                outcome = "called_back_reached"
            elif outs:
                outcome = "called_back_not_reached"
            elif any(x.type == "IN" and x.answered for x in after):
                outcome = "client_called_back"
            else:
                outcome = "no_reaction"

        dst_norm = call_workshop_service.normalize_phone_or_line(r.dst) if r.dst else None
        operator_norm = r.operator.strip().lower() if r.operator else None
        dst_extensions = extensions_by_phone.get(dst_norm, set()) if dst_norm else set()
        dst_extension = next(iter(dst_extensions)) if len(dst_extensions) == 1 else None
        if operator_norm and operator_norm in dst_extensions:
            answered_phone = r.dst
        elif operator_norm:
            answered_phone = fallback_phone_by_extension.get(operator_norm)
        else:
            answered_phone = None

        source_name = None
        if r.type == "IN":
            source_name = source_names.get(r.line) or _unknown_source(r.line).name

        events.append(
            LineCallEvent(
                call_id=r.call_id,
                has_recording=r.has_recording,
                time=r.time.strftime("%Y-%m-%d %H:%M:%S"),
                direction="in" if r.type == "IN" else "out",
                role=role,
                client=r.client or None,
                operator=r.operator or None,
                rang_not_answered=list(r.lost),
                answered=r.answered,
                wait_sec=r.wait,
                talk_sec=r.talk,
                topic_tag=r.topic_tag,
                transcript_text=r.transcript_text,
                transcript_text_raw=r.transcript_text_raw,
                quality_score=r.quality_score,
                quality_review=r.quality_review,
                workshop_id=r.workshop_id,
                is_target=r.is_target,
                workshop_manual=r.workshop_manual,
                dst=r.dst,
                dst_extension=dst_extension,
                answered_phone=answered_phone,
                source_name=source_name,
                outcome=outcome,
            )
        )

    return events


# ---- KPI по звонкам (Настройки -> Пользователи -> «Отчет по KPI») ----------------------


@dataclass
class KpiSourceOption:
    line_code: str
    name: str
    group_name: str


def kpi_source_options(db: Session, phone_sources: Iterable[PhoneSource]) -> list[KpiSourceOption]:
    """Источники для выпадающего списка KPI - те же, что на листе «Телефония»: справочник
    источников и линии, по которым звонки были, но в справочнике их нет («Неизвестная линия»)."""
    known = {s.line_code for s in phone_sources}
    options = [
        KpiSourceOption(s.line_code, s.name, s.group_name)
        for s in sorted(phone_sources, key=lambda s: (s.group_name, s.sort_order, s.name))
    ]
    lines = db.scalars(
        select(CallRecord.line).where(CallRecord.call_type == CALL_TYPE_IN).distinct()
    ).all()
    for line in sorted(x for x in lines if x and x not in known):
        options.append(KpiSourceOption(line, _unknown_source(line).name, GROUP_OTHER))
    return options


@dataclass
class KpiCallRow:
    event: LineCallEvent
    # Только у пропущенного входящего: called_back (был перезвон) | no_reply (без ответа).
    callback_status: str | None = None
    callback_minutes: float | None = None  # через сколько минут был перезвон
    callback_by: str | None = None  # "us" - мы перезвонили, "client" - клиент дозвонился сам
    violation: bool = False  # нет перезвона или он позже допустимого


@dataclass
class KpiReport:
    rows: list[KpiCallRow]
    callback_limit_minutes: int


def kpi_call_report(
    db: Session,
    start_day: date,
    end_day: date,
    line_codes: Iterable[str],
    callback_limit_minutes: int,
    phone_sources: Iterable[PhoneSource],
) -> KpiReport:
    """Входящие звонки за [start_day, end_day] по выбранным источникам. Пропущенный входящий
    получает статус: был перезвон (наш исходящий звонок этому номеру или ответ на звонок самого
    клиента в течение суток, с указанием через сколько минут) либо «остался без ответа».
    Нарушение - нет перезвона или он позже callback_limit_minutes."""
    lines = {line for line in line_codes if line}
    period_recs, later_recs = _period_and_tail_recs(db, start_day, end_day)
    by_client: dict[str, list[_Rec]] = defaultdict(list)
    for rec in period_recs + later_recs:
        if rec.client:
            by_client[rec.client].append(rec)
    recs = sorted(
        (r for r in period_recs if r.type == "IN" and r.line in lines), key=lambda r: r.time
    )
    events = build_history_events(db, recs, by_client, phone_sources)
    rows: list[KpiCallRow] = []
    for rec, event in zip(recs, events, strict=True):
        row = KpiCallRow(event=event)
        if not rec.answered:
            later = sorted(
                (
                    x
                    for x in by_client.get(rec.client, [])
                    if rec.time < x.time <= rec.time + CALLBACK_WINDOW
                    and (x.type == "OUT" or (x.type == "IN" and x.answered))
                ),
                key=lambda x: x.time,
            )
            if later:
                first = later[0]
                row.callback_status = "called_back"
                row.callback_minutes = round((first.time - rec.time).total_seconds() / 60, 1)
                row.callback_by = "us" if first.type == "OUT" else "client"
                row.violation = row.callback_minutes > callback_limit_minutes
            else:
                row.callback_status = "no_reply"
                row.violation = True
        rows.append(row)
    return KpiReport(rows=rows, callback_limit_minutes=callback_limit_minutes)


# ---- Открытые пропущенные (значок на Планировщике) -------------------------

# A real conversation, not just Zeon's own answered=talk_sec>0 - a call that
# connects and is hung up in 1-2s isn't a resolved contact (per product
# feedback: "важно, чтобы именно дозвонились... хотя бы 5 секунд"). Distinct
# from SHORT_ABANDON_SEC above, which is about how long an *unanswered* call
# rang before the caller gave up, not about a real answered one.
MIN_REAL_TALK_SEC = 5


@dataclass
class OpenMissedCall:
    id: str
    client: str
    line: str | None
    source_label: str | None  # only set for an inbound miss - see below
    direction: str  # "in" | "callback"
    time: str  # "YYYY-MM-DD HH:MM:SS", Moscow-local - same convention as LineCallEvent
    operator: str | None
    # Every row here is unanswered by construction (that's what "open
    # missed" means), so this is always the FULL set of extensions that
    # rang for an inbound miss (Zeon never puts the eventual answerer in
    # `lost`, and there is none here) - empty means the call never got
    # routed to any extension at all. Not meaningful for an outbound
    # callback attempt (direction="callback"), so always [] there -
    # `operator` already says which of our own extensions placed it.
    rang_not_answered: list[str]
    # See models.call_record.CallRecord.workshop_id/services/
    # call_workshop_service.py - resolved to a display label at the API
    # layer (see endpoints/telephony.py's own _workshop_label_map), same as
    # LineCallEvent.workshop_id above. None if nothing in
    # workshop_phone_mappings matched this call, or it hasn't been
    # computed yet.
    workshop_id: uuid.UUID | None


def _missed_badge_window_utc(now: datetime | None = None) -> tuple[datetime, datetime]:
    now = now or datetime.now(UTC)
    today_msk = now.astimezone(_MSK).date()
    start_msk = datetime.combine(today_msk - timedelta(days=1), time.min)
    end_msk = datetime.combine(today_msk + timedelta(days=1), time.min)
    return _msk_naive_to_utc(start_msk), _msk_naive_to_utc(end_msk)


def get_open_missed_calls(db: Session, *, now: datetime | None = None) -> list[OpenMissedCall]:
    """Missed calls from the last 2 Moscow-calendar days (today + yesterday)
    that still have no real callback - feeds the Planner's phone-icon badge
    (see components/planner/PlannerShell.tsx). Deliberately different rules
    from `_analyze_missed` above, which answers a different question (a
    day's missed-caller outcomes for reporting, 24h rolling callback
    window, "answered" = any talk_sec > 0):

    - A rolling 2-day *calendar* window, not a 24h rolling one - a miss
      simply stops appearing once its own day is no longer "today" or
      "yesterday" in Moscow time, regardless of whether it was ever
      resolved (confirmed product decision: "они уйдут по старости").
    - "Reached" requires >= MIN_REAL_TALK_SEC of real talk time, not just
      answered=talk_sec>0.
    - One real contact (either direction, whichever operator) clears EVERY
      still-open miss from that same number in the window, not just the
      one immediately before it (confirmed product decision).
    - A number only appears here at all if THEY called us and we missed it
      at least once in the window - a purely outbound thread (we called a
      number that never called us, and never reached them) is not shown,
      no matter how many attempts (confirmed product decision, 2026-09-29:
      showing that as an alarm is "тупо" - the badge answers "who called us
      and we still haven't reached", not "who did we fail to reach").

    Processes each client's calls in this window in chronological order: a
    real (>=5s) contact clears everything queued so far for that number; an
    unanswered IN call queues as "звонил, не дозвонился"; an unanswered OUT
    call queues as "перезвонили, не дозвонились" - but only for a client
    that has at least one unanswered IN call somewhere in the window (their
    outbound attempts are then shown alongside it as "still trying", not as
    a stand-alone alarm). A briefly-answered call under 5s resolves nothing
    but isn't queued as a fresh miss either, since the provider does
    consider it answered.
    """
    start_utc, end_utc = _missed_badge_window_utc(now)
    excluded = _excluded_phones(db)

    conditions = [
        CallRecord.occurred_at >= start_utc,
        CallRecord.occurred_at < end_utc,
        CallRecord.call_type.in_((CALL_TYPE_IN, CALL_TYPE_OUT)),
        CallRecord.client.is_not(None),
        CallRecord.client != "",
    ]
    if excluded:
        conditions.append(CallRecord.client.notin_(excluded))

    rows = (
        db.execute(
            select(CallRecord)
            .where(*conditions)
            .order_by(CallRecord.client, CallRecord.occurred_at)
        )
        .scalars()
        .all()
    )

    sources_by_line = {s.line_code: s for s in db.execute(select(PhoneSource)).scalars().all()}

    def source_label(line: str | None) -> str | None:
        if not line:
            return None
        source = sources_by_line.get(line)
        return source.name if source else f"Неизвестная линия {line}"

    clients_with_inbound_miss = {
        row.client for row in rows if row.call_type == CALL_TYPE_IN and not row.answered
    }

    open_by_client: dict[str, list[CallRecord]] = {}
    for row in rows:
        if row.client not in clients_with_inbound_miss:
            continue  # never called us - not the badge's concern, see docstring
        bucket = open_by_client.setdefault(row.client, [])
        if row.talk_sec >= MIN_REAL_TALK_SEC:
            bucket.clear()
        elif not row.answered:
            bucket.append(row)
        # answered but talk_sec in [1, MIN_REAL_TALK_SEC) - too short to
        # count as reached or as a fresh miss; simply ignored.

    open_calls = [
        OpenMissedCall(
            id=row.external_id,
            client=row.client or "",
            line=row.line,
            source_label=source_label(row.line) if row.call_type == CALL_TYPE_IN else None,
            direction="in" if row.call_type == CALL_TYPE_IN else "callback",
            time=_utc_to_msk_naive(row.occurred_at).strftime("%Y-%m-%d %H:%M:%S"),
            operator=row.operator or None,
            rang_not_answered=(
                list(row.rang_not_answered or []) if row.call_type == CALL_TYPE_IN else []
            ),
            workshop_id=row.workshop_id,
        )
        for pending in open_by_client.values()
        for row in pending
    ]
    open_calls.sort(key=lambda c: c.time, reverse=True)
    return open_calls
