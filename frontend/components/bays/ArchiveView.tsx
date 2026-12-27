"use client";

import Hls from "hls.js";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

// Видеоархив бокса (product ask, 2026-12-27): запись второго потока камеры лежит на узле, сервер
// приносит её по запросу (см. backend services/archive_relay.py). Здесь: день, шкала времени с метками
// заездов, плеер с настоящим временем поверх кадра, сохранение клипов.

const MSK = "Europe/Moscow";
const DAY_AXIS_FROM = 8 * 3600; // шкала по умолчанию 08:00-22:00 (расширяется, если запись шире)
const DAY_AXIS_TO = 22 * 3600;

type Marker = {
  stay_id: string;
  plate: string | null;
  work_order_number: string | null;
  started_at: string;
  ended_at: string | null;
};
type Overview = {
  online: boolean;
  error?: string | null;
  days: string[];
  ranges: [number, number][];
  markers: Marker[];
};
type Clip = {
  id: string;
  title: string;
  started_at: string;
  ended_at: string;
  status: "pending" | "done" | "failed";
  size_bytes: number | null;
  error: string | null;
  created_by_name: string | null;
  created_at: string;
};
type Seg = { epoch: number; dur: number; offset: number };
type Source = { kind: "day" } | { kind: "clip"; clip: Clip };

function mskDay(date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: MSK }).format(date);
}

function dayStartEpoch(day: string): number {
  return Math.floor(Date.parse(`${day}T00:00:00+03:00`) / 1000);
}

function fmtTime(epoch: number): string {
  return new Date(epoch * 1000).toLocaleTimeString("ru-RU", { timeZone: MSK, hour12: false });
}

function fmtShort(epoch: number): string {
  return fmtTime(epoch).slice(0, 5);
}

function fmtDateTime(epoch: number): string {
  const date = new Date(epoch * 1000).toLocaleDateString("ru-RU", {
    timeZone: MSK,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
  return `${date} ${fmtTime(epoch)}`;
}

function parsePlaylist(text: string): Seg[] {
  const segs: Seg[] = [];
  let duration = 0;
  let offset = 0;
  for (const line of text.split("\n")) {
    if (line.startsWith("#EXTINF:")) {
      duration = Number(line.slice(8).split(",")[0]);
    } else if (line.startsWith("seg/")) {
      const epoch = Number(line.slice(4).replace(".ts", ""));
      segs.push({ epoch, dur: duration, offset });
      offset += duration;
    }
  }
  return segs;
}

/** Секунда настоящего времени -> секунда видео (в разрыве записи - начало следующего куска). */
function wallToMedia(segs: Seg[], wall: number): number | null {
  if (segs.length === 0) return null;
  for (const seg of segs) {
    if (wall < seg.epoch) return seg.offset;
    if (wall < seg.epoch + seg.dur) return seg.offset + (wall - seg.epoch);
  }
  const last = segs[segs.length - 1];
  return last.offset + last.dur - 0.5;
}

function mediaToWall(segs: Seg[], media: number): number | null {
  if (segs.length === 0) return null;
  let found = segs[0];
  for (const seg of segs) {
    if (seg.offset <= media) found = seg;
    else break;
  }
  return found.epoch + Math.min(media - found.offset, found.dur);
}

function fmtSize(bytes: number | null): string {
  if (!bytes) return "—";
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} МБ` : `${Math.round(bytes / 1024)} КБ`;
}

export function ArchiveView({
  bayId,
  bayName,
  initialEpoch,
  isAdmin,
}: {
  bayId: string;
  bayName: string | null;
  /** Открыть на этом моменте (секунды Unix), например из истории заездов. */
  initialEpoch: number | null;
  isAdmin: boolean;
}) {
  const initialDay = initialEpoch ? mskDay(new Date(initialEpoch * 1000)) : mskDay();
  const [day, setDay] = useState(initialDay);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [source, setSource] = useState<Source>({ kind: "day" });
  const [segs, setSegs] = useState<Seg[]>([]);
  const [playerNote, setPlayerNote] = useState<string | null>("Загружаем…");
  const [now, setNow] = useState<number | null>(null);
  const [rate, setRate] = useState(1);
  const [clips, setClips] = useState<Clip[]>([]);
  const [clipFrom, setClipFrom] = useState<number | null>(null);
  const [clipTo, setClipTo] = useState<number | null>(null);
  const [clipTitle, setClipTitle] = useState("");
  const [clipMessage, setClipMessage] = useState<string | null>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const hlsRef = useRef<Hls | null>(null);
  const segsRef = useRef<Seg[]>([]);
  const pendingSeek = useRef<number | null>(initialEpoch);

  // ---- обзор дня: куски записи, метки заездов ----
  useEffect(() => {
    let cancelled = false;
    setOverview(null);
    setOverviewError(null);
    fetch(`/api/bays/${bayId}/archive/overview?date=${day}`)
      .then(async (res) => {
        if (!res.ok) throw new Error(res.status === 403 ? "Нет права на видеоархив" : `Ошибка ${res.status}`);
        return (await res.json()) as Overview;
      })
      .then((data) => !cancelled && setOverview(data))
      .catch((err: unknown) => !cancelled && setOverviewError(err instanceof Error ? err.message : "Ошибка"));
    return () => {
      cancelled = true;
    };
  }, [bayId, day]);

  // ---- клипы ----
  const loadClips = useCallback(async () => {
    try {
      const res = await fetch(`/api/bays/${bayId}/archive/clips`);
      if (res.ok) setClips(((await res.json()) as { items: Clip[] }).items);
    } catch {
      // сеть мигнула: следующий опрос
    }
  }, [bayId]);
  useEffect(() => {
    void loadClips();
  }, [loadClips]);
  const hasPending = clips.some((clip) => clip.status === "pending");
  useEffect(() => {
    if (!hasPending) return;
    const timer = setInterval(() => void loadClips(), 4000);
    return () => clearInterval(timer);
  }, [hasPending, loadClips]);

  // ---- плеер ----
  const playlistUrl = useMemo(
    () =>
      source.kind === "clip"
        ? `/api/bays/${bayId}/archive/clips/${source.clip.id}/playlist.m3u8`
        : `/api/bays/${bayId}/archive/playlist.m3u8?date=${day}`,
    [bayId, day, source],
  );
  const hasRecording = source.kind === "clip" || (overview?.ranges.length ?? 0) > 0;

  useEffect(() => {
    const video = videoRef.current;
    if (!video || (source.kind === "day" && overview !== null && !hasRecording)) {
      setPlayerNote(overview !== null && !hasRecording ? "За этот день записи нет" : "Загружаем…");
      return;
    }
    if (source.kind === "day" && overview === null) return;
    let cancelled = false;
    setPlayerNote("Загружаем запись с узла камер…");
    hlsRef.current?.destroy();
    hlsRef.current = null;
    setSegs([]);
    segsRef.current = [];
    fetch(playlistUrl)
      .then(async (res) => {
        if (!res.ok) throw new Error(res.status === 404 ? "Записи нет или узел камер не отвечает" : `Ошибка ${res.status}`);
        return res.text();
      })
      .then((text) => {
        if (cancelled) return;
        const parsed = parsePlaylist(text);
        setSegs(parsed);
        segsRef.current = parsed;
        if (!Hls.isSupported()) {
          setPlayerNote("Браузер не поддерживает воспроизведение");
          return;
        }
        const hls = new Hls({ maxBufferLength: 40, backBufferLength: 60 });
        hlsRef.current = hls;
        hls.on(Hls.Events.MANIFEST_PARSED, () => {
          const target = pendingSeek.current ?? parsed[0]?.epoch ?? null;
          pendingSeek.current = null;
          const media = target === null ? null : wallToMedia(parsed, target);
          if (media !== null) video.currentTime = media;
          void video.play().catch(() => undefined);
        });
        hls.on(Hls.Events.ERROR, (_e, data) => {
          if (data.fatal) setPlayerNote("Не удалось получить видео с узла камер. Повторите позже.");
        });
        hls.loadSource(playlistUrl);
        hls.attachMedia(video);
      })
      .catch((err: unknown) => !cancelled && setPlayerNote(err instanceof Error ? err.message : "Ошибка"));
    return () => {
      cancelled = true;
      hlsRef.current?.destroy();
      hlsRef.current = null;
    };
  }, [playlistUrl, source.kind, hasRecording, overview]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (videoRef.current) videoRef.current.playbackRate = rate;
  }, [rate, segs]);

  const onTimeUpdate = () => {
    const video = videoRef.current;
    if (!video) return;
    const wall = mediaToWall(segsRef.current, video.currentTime);
    if (wall !== null) setNow(Math.floor(wall));
  };

  const seekWall = useCallback((wall: number) => {
    const video = videoRef.current;
    const media = wallToMedia(segsRef.current, wall);
    if (!video || media === null) return;
    video.currentTime = media;
    void video.play().catch(() => undefined);
  }, []);

  const step = (seconds: number) => {
    const video = videoRef.current;
    if (video) video.currentTime = Math.max(0, video.currentTime + seconds);
  };

  // ---- шкала времени ----
  const dayStart = dayStartEpoch(day);
  const ranges = overview?.ranges ?? [];
  const axisFrom = Math.min(dayStart + DAY_AXIS_FROM, ...ranges.map((r) => Math.floor(r[0] / 3600) * 3600));
  const axisTo = Math.max(dayStart + DAY_AXIS_TO, ...ranges.map((r) => Math.ceil(r[1] / 3600) * 3600));
  const axisSpan = axisTo - axisFrom;
  const pct = (epoch: number) => `${Math.min(Math.max(((epoch - axisFrom) / axisSpan) * 100, 0), 100)}%`;
  const ticks: number[] = [];
  for (let t = axisFrom; t <= axisTo; t += 3600) ticks.push(t);

  const onTimelineClick = (event: React.MouseEvent<HTMLDivElement>) => {
    if (source.kind !== "day") return;
    const box = event.currentTarget.getBoundingClientRect();
    seekWall(axisFrom + ((event.clientX - box.left) / box.width) * axisSpan);
  };

  const jumpToMarker = (marker: Marker) => {
    if (source.kind !== "day") setSource({ kind: "day" });
    const at = Math.floor(Date.parse(marker.started_at) / 1000) - 15;
    if (source.kind !== "day") pendingSeek.current = at;
    else seekWall(at);
  };

  // ---- клипы: выбор отрезка и сохранение ----
  const canSaveClip = clipFrom !== null && clipTo !== null && clipTo > clipFrom && source.kind === "day";
  const saveClip = async () => {
    if (!canSaveClip || clipFrom === null || clipTo === null) return;
    setClipMessage("Сохраняем…");
    const res = await fetch(`/api/bays/${bayId}/archive/clips`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: clipTitle,
        started_at: new Date(clipFrom * 1000).toISOString(),
        ended_at: new Date(clipTo * 1000).toISOString(),
      }),
    });
    if (res.ok) {
      setClipMessage("Клип сохраняется на узле — появится в списке ниже.");
      setClipFrom(null);
      setClipTo(null);
      setClipTitle("");
      void loadClips();
    } else {
      const body = (await res.json().catch(() => ({}))) as { error?: string };
      setClipMessage(body.error?.replace(/^Backend request failed: \d+ /, "") ?? `Ошибка ${res.status}`);
    }
  };
  const deleteClip = async (clip: Clip) => {
    if (!window.confirm(`Удалить клип «${clip.title}» с узла? Это нельзя отменить.`)) return;
    await fetch(`/api/bays/${bayId}/archive/clips/${clip.id}`, { method: "DELETE" });
    if (source.kind === "clip" && source.clip.id === clip.id) setSource({ kind: "day" });
    void loadClips();
  };

  const days = Array.from(new Set([mskDay(), day, ...(overview?.days ?? [])])).sort().reverse();
  const shiftDay = (delta: number) => {
    const next = mskDay(new Date((dayStartEpoch(day) + delta * 86400 + 12 * 3600) * 1000));
    setDay(next);
    setSource({ kind: "day" });
  };

  return (
    <div className="bays-page">
      <div className="bays-toolbar card">
        <Link href="/bays" className="admin-btn">
          ← Боксы
        </Link>
        <h1 className="planner-title">Архив{bayName ? `: ${bayName}` : ""}</h1>
        <div className="bay-hist-filters">
          <button type="button" className="admin-btn" onClick={() => shiftDay(-1)}>
            ←
          </button>
          <select
            value={day}
            onChange={(e) => {
              setDay(e.target.value);
              setSource({ kind: "day" });
            }}
            aria-label="День"
          >
            {days.map((d) => (
              <option key={d} value={d}>
                {d.split("-").reverse().join(".")}
              </option>
            ))}
          </select>
          <button type="button" className="admin-btn" onClick={() => shiftDay(1)} disabled={day >= mskDay()}>
            →
          </button>
          <Link href={`/bays/history?bay=${bayId}&name=${encodeURIComponent(bayName ?? "")}`} className="admin-btn">
            История
          </Link>
        </div>
      </div>

      {overviewError && (
        <div className="card" style={{ borderColor: "var(--down)" }}>
          {overviewError}
        </div>
      )}
      {overview && !overview.online && (
        <div className="card" style={{ borderColor: "var(--down)" }}>
          Узел камер не отвечает: {overview.error ?? "нет связи"}. Запись хранится на ПК узла; когда он включится,
          архив снова откроется.
        </div>
      )}

      <div className="card archive-card">
        <div className="archive-screen">
          <video ref={videoRef} controls playsInline onTimeUpdate={onTimeUpdate} />
          {now !== null && <div className="archive-clock">{fmtDateTime(now)}</div>}
          {source.kind === "clip" && <div className="archive-clipbadge">Клип: {source.clip.title}</div>}
          {segs.length === 0 && playerNote && <div className="archive-note">{playerNote}</div>}
        </div>

        <div className="archive-controls">
          <button type="button" className="admin-btn" onClick={() => step(-10)}>
            −10 с
          </button>
          <button type="button" className="admin-btn" onClick={() => step(10)}>
            +10 с
          </button>
          {[1, 2, 4].map((value) => (
            <button
              key={value}
              type="button"
              className={rate === value ? "admin-btn archive-rate archive-rate--on" : "admin-btn archive-rate"}
              onClick={() => setRate(value)}
            >
              ×{value}
            </button>
          ))}
          {source.kind === "clip" && (
            <button type="button" className="admin-btn" onClick={() => setSource({ kind: "day" })}>
              К записи дня
            </button>
          )}
        </div>

        {source.kind === "day" && (
          <>
            <div
              className="archive-timeline"
              onClick={onTimelineClick}
              role="slider"
              aria-label="Шкала времени"
              aria-valuenow={now ?? undefined}
            >
              {ticks.map((t) => (
                <span key={t} className="archive-tick" style={{ left: pct(t) }}>
                  <i>{fmtShort(t)}</i>
                </span>
              ))}
              {ranges.map(([from, to]) => (
                <span
                  key={`${from}-${to}`}
                  className="archive-range"
                  style={{ left: pct(from), width: `calc(${pct(to)} - ${pct(from)})` }}
                />
              ))}
              {clipFrom !== null && (
                <span
                  className="archive-clipsel"
                  style={{ left: pct(clipFrom), width: `calc(${pct(clipTo ?? clipFrom)} - ${pct(clipFrom)})` }}
                />
              )}
              {overview?.markers.map((marker) => {
                const at = Date.parse(marker.started_at) / 1000;
                return (
                  <button
                    key={marker.stay_id}
                    type="button"
                    className="archive-marker"
                    style={{ left: pct(at) }}
                    title={`Заезд ${fmtShort(at)}${marker.ended_at ? `–${fmtShort(Date.parse(marker.ended_at) / 1000)}` : ""} · ${marker.plate ?? "без номера"}${marker.work_order_number ? ` · ЗН ${marker.work_order_number}` : ""}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      jumpToMarker(marker);
                    }}
                  />
                );
              })}
              {now !== null && <span className="archive-playhead" style={{ left: pct(now) }} />}
            </div>
            <div className="archive-legend">
              <span className="archive-legend-range" /> есть запись · <span className="archive-legend-marker" /> заезд
              (нажмите — видео за 15 секунд до въезда) · нажмите на шкалу — перейти к времени
            </div>

            <div className="archive-clip-tool">
              <strong>Сохранить клип</strong>
              <button type="button" className="admin-btn" disabled={now === null} onClick={() => now !== null && setClipFrom(now)}>
                Начало: {clipFrom !== null ? fmtTime(clipFrom) : "здесь"}
              </button>
              <button type="button" className="admin-btn" disabled={now === null} onClick={() => now !== null && setClipTo(now)}>
                Конец: {clipTo !== null ? fmtTime(clipTo) : "здесь"}
              </button>
              <input
                type="text"
                value={clipTitle}
                onChange={(e) => setClipTitle(e.target.value)}
                placeholder="Название (например, спор по ЗН)"
                maxLength={200}
              />
              <button type="button" className="admin-btn" disabled={!canSaveClip} onClick={() => void saveClip()}>
                Сохранить клип
              </button>
              {clipMessage && <span className="archive-clip-msg">{clipMessage}</span>}
            </div>
          </>
        )}
      </div>

      <div className="card">
        <h2 className="planner-title">Сохранённые клипы</h2>
        <p className="settings-description">
          Клипы хранятся на узле отдельно и не стираются через 10 дней вместе с архивом.
        </p>
        {clips.length === 0 ? (
          <p>Пока нет сохранённых клипов.</p>
        ) : (
          <table className="admin-data-table">
            <thead>
              <tr>
                <th>Название</th>
                <th>Отрезок</th>
                <th>Размер</th>
                <th>Сохранил</th>
                <th>Состояние</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {clips.map((clip) => (
                <tr key={clip.id}>
                  <td>{clip.title}</td>
                  <td>
                    {fmtDateTime(Date.parse(clip.started_at) / 1000)} – {fmtTime(Date.parse(clip.ended_at) / 1000)}
                  </td>
                  <td>{fmtSize(clip.size_bytes)}</td>
                  <td>{clip.created_by_name ?? "—"}</td>
                  <td>{clip.status === "done" ? "Готов" : clip.status === "pending" ? "Сохраняется…" : `Ошибка: ${clip.error ?? ""}`}</td>
                  <td className="archive-clip-actions">
                    {clip.status === "done" && (
                      <button type="button" className="admin-btn" onClick={() => setSource({ kind: "clip", clip })}>
                        ▶ Смотреть
                      </button>
                    )}
                    {isAdmin && (
                      <button type="button" className="admin-btn" onClick={() => void deleteClip(clip)}>
                        Удалить
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
