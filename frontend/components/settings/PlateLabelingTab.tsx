"use client";

// Разметка номеров на кадрах боксов: рамка вокруг номера. Размеченные кадры идут в набор для
// дообучения детектора номеров узла камер (Настройки -> «Разметка номеров», только Админ).
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { PlateFrame, PlateFramesResponse } from "@/lib/backend-api";

type Box = [number, number, number, number];
type Filter = "pending" | "done" | "all";

const REASON: Record<string, string> = {
  hard: "узел номер не нашёл",
  fixed: "номер правили вручную",
  easy: "обычный кадр",
};

const clamp = (value: number) => Math.min(1, Math.max(0, value));

async function call<T>(input: string, init?: RequestInit): Promise<T> {
  const res = await fetch(input, init);
  if (!res.ok) {
    const body = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(typeof body.error === "string" ? body.error : `Request failed: ${res.status}`);
  }
  return res.json() as Promise<T>;
}

function formatTime(iso: string): string {
  return new Date(iso).toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function PlateLabelingTab() {
  const [data, setData] = useState<PlateFramesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("pending");
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [box, setBox] = useState<Box | null>(null);
  const [drag, setDrag] = useState<{ x: number; y: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const imageRef = useRef<HTMLImageElement | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await call<PlateFramesResponse>(`/api/admin/plate-labeling/frames?_=${Date.now()}`, { cache: "no-store" }));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось загрузить кадры");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const visible = useMemo(() => {
    const frames = data?.frames ?? [];
    if (filter === "pending") return frames.filter((f) => f.status === "pending" || f.status === "skipped");
    if (filter === "done") return frames.filter((f) => f.status === "labeled" || f.status === "no_plate");
    return frames;
  }, [data, filter]);

  const index = Math.max(0, visible.findIndex((f) => f.id === currentId));
  const frame: PlateFrame | undefined = visible[index];

  // Смена кадра: рамка - уже поставленная, а если её нет - предложенная детектором.
  useEffect(() => {
    if (!frame) return;
    if (currentId !== frame.id) setCurrentId(frame.id);
    const start = frame.label_box ?? frame.auto_box;
    setBox(start && start.length === 4 ? (start as Box) : null);
    setDrag(null);
  }, [frame?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const go = useCallback(
    (step: number) => {
      if (visible.length === 0) return;
      const next = Math.min(visible.length - 1, Math.max(0, index + step));
      setCurrentId(visible[next].id);
    },
    [visible, index],
  );

  const save = useCallback(
    async (status: PlateFrame["status"], withBox: Box | null = null) => {
      if (!frame || busy) return;
      setBusy(true);
      try {
        const saved = await call<PlateFrame>(`/api/admin/plate-labeling/frames/${frame.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status, box: withBox }),
        });
        // Следующий кадр выбираем по текущему списку ещё до перезагрузки.
        const nextFrame = visible[index + 1] ?? visible[index - 1];
        setData((prev) => {
          if (!prev) return prev;
          const frames = prev.frames.map((f) => (f.id === saved.id ? saved : f));
          const count = (s: string) => frames.filter((f) => f.status === s).length;
          return {
            frames,
            pending: count("pending"),
            labeled: count("labeled"),
            no_plate: count("no_plate"),
            skipped: count("skipped"),
          };
        });
        if (filter !== "all" && nextFrame) setCurrentId(nextFrame.id);
        setError(null);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Не удалось сохранить");
      } finally {
        setBusy(false);
      }
    },
    [frame, busy, visible, index, filter],
  );

  const point = (event: React.PointerEvent): { x: number; y: number } | null => {
    const rect = imageRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0) return null;
    return { x: clamp((event.clientX - rect.left) / rect.width), y: clamp((event.clientY - rect.top) / rect.height) };
  };

  const onDown = (event: React.PointerEvent) => {
    const p = point(event);
    if (!p) return;
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    setDrag(p);
    setBox([p.x, p.y, p.x, p.y]);
  };
  const onMove = (event: React.PointerEvent) => {
    if (!drag) return;
    const p = point(event);
    if (!p) return;
    setBox([Math.min(drag.x, p.x), Math.min(drag.y, p.y), Math.max(drag.x, p.x), Math.max(drag.y, p.y)]);
  };
  const onUp = () => setDrag(null);

  const validBox = box !== null && box[2] - box[0] > 0.005 && box[3] - box[1] > 0.004;

  // Горячие клавиши: Enter - сохранить рамку, N - нет номера, S - пропустить, A - рамка детектора,
  // стрелки - назад/вперёд.
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      const tag = (event.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
      if (event.key === "Enter" && validBox && box) void save("labeled", box);
      else if (event.key === "n" || event.key === "N" || event.key === "т" || event.key === "Т") void save("no_plate");
      else if (event.key === "s" || event.key === "S" || event.key === "ы" || event.key === "Ы") void save("skipped");
      else if (event.key === "ArrowLeft") go(-1);
      else if (event.key === "ArrowRight") go(1);
      else if ((event.key === "a" || event.key === "A" || event.key === "ф" || event.key === "Ф") && frame?.auto_box) {
        setBox(frame.auto_box as Box);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [save, go, validBox, box, frame]);

  if (!data) {
    return <div className="card">{error ?? "Загрузка…"}</div>;
  }

  const total = data.frames.length;
  const done = data.labeled + data.no_plate;

  return (
    <div className="card plabel">
      <div className="admin-toolbar">
        <h2 className="chart-title">Разметка номеров</h2>
        <div className="plabel-stats">
          Размечено {done} из {total} · с рамкой {data.labeled} · без номера {data.no_plate} · пропущено {data.skipped} ·
          осталось {data.pending}
        </div>
      </div>
      <p className="admin-hint">
        Обведите рамкой номерной знак (потяните мышью по кадру). Жёлтая пунктирная рамка - предложение детектора:
        <b> A</b> принять, или обведите заново. <b>Enter</b> - сохранить, <b>N</b> - номера на кадре нет, <b>S</b> -
        пропустить, стрелки - назад/вперёд. Рамка должна плотно обнимать сам знак.
      </p>

      <div className="admin-tabs">
        {(
          [
            ["pending", "Не размечены"],
            ["done", "Размечены"],
            ["all", "Все"],
          ] as [Filter, string][]
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={filter === key ? "admin-tab admin-tab--on" : "admin-tab"}
            onClick={() => setFilter(key)}
          >
            {label}
          </button>
        ))}
      </div>

      {error && <p className="admin-form-error">{error}</p>}

      {!frame ? (
        <p>{filter === "pending" ? "Все кадры размечены." : "Кадров нет."}</p>
      ) : (
        <>
          <div className="plabel-head">
            <span>
              Кадр {index + 1} из {visible.length}
            </span>
            <span>
              {frame.bay_name}, {formatTime(frame.captured_at)}
            </span>
            <span className="plabel-reason">{REASON[frame.reason] ?? frame.reason}</span>
            <span className={`plabel-status plabel-status--${frame.status}`}>
              {{ pending: "не размечен", labeled: "рамка есть", no_plate: "нет номера", skipped: "пропущен" }[frame.status]}
            </span>
          </div>

          <div
            className="plabel-stage"
            onPointerDown={onDown}
            onPointerMove={onMove}
            onPointerUp={onUp}
            onPointerCancel={onUp}
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              ref={imageRef}
              src={`/api/bays/events/${frame.event_id}/snapshot`}
              alt="Кадр бокса"
              draggable={false}
            />
            {frame.auto_box && (
              <div
                className="plabel-box plabel-box--auto"
                style={{
                  left: `${frame.auto_box[0] * 100}%`,
                  top: `${frame.auto_box[1] * 100}%`,
                  width: `${(frame.auto_box[2] - frame.auto_box[0]) * 100}%`,
                  height: `${(frame.auto_box[3] - frame.auto_box[1]) * 100}%`,
                }}
              />
            )}
            {box && (
              <div
                className="plabel-box"
                style={{
                  left: `${box[0] * 100}%`,
                  top: `${box[1] * 100}%`,
                  width: `${(box[2] - box[0]) * 100}%`,
                  height: `${(box[3] - box[1]) * 100}%`,
                }}
              />
            )}
          </div>

          <div className="admin-form-actions plabel-actions">
            <button type="button" className="admin-btn" onClick={() => go(-1)} disabled={index === 0}>
              ← Назад
            </button>
            <button type="button" className="admin-btn" onClick={() => go(1)} disabled={index >= visible.length - 1}>
              Вперёд →
            </button>
            <span className="admin-form-actions-spacer" />
            {frame.auto_box && (
              <button type="button" className="admin-btn" onClick={() => setBox(frame.auto_box as Box)}>
                Рамка детектора (A)
              </button>
            )}
            <button type="button" className="admin-btn" disabled={busy} onClick={() => void save("skipped")}>
              Пропустить (S)
            </button>
            <button type="button" className="admin-btn" disabled={busy} onClick={() => void save("no_plate")}>
              Номера нет (N)
            </button>
            <button
              type="button"
              className="admin-btn admin-btn-primary"
              disabled={busy || !validBox}
              onClick={() => box && void save("labeled", box)}
            >
              Сохранить рамку (Enter)
            </button>
          </div>
        </>
      )}
    </div>
  );
}
