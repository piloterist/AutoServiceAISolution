"use client";

import { useEffect, useState } from "react";

import { AdminModal } from "@/components/settings/AdminModal";

type MechanicVideo = {
  id: string;
  plate: string;
  author_name: string;
  seconds: number;
  size_bytes: number;
  mime_type: string;
  has_thumbnail: boolean;
  created_at: string;
};

type Ref = { workOrderId?: string; workshopJobId?: string; occupancyId?: string };

function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString("ru-RU", {
    timeZone: "Europe/Moscow",
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function query(ref: Ref): string {
  const params = new URLSearchParams();
  if (ref.workOrderId) params.set("work_order_id", ref.workOrderId);
  if (ref.workshopJobId) params.set("workshop_job_id", ref.workshopJobId);
  if (ref.occupancyId) params.set("occupancy_id", ref.occupancyId);
  return params.toString();
}

/** Кнопка «Видео механика»: окно с миниатюрами видео, нажатие открывает видео на просмотр. */
export function MechanicVideoButton({ workOrderId, workshopJobId, occupancyId }: Ref) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<MechanicVideo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [playing, setPlaying] = useState<MechanicVideo | null>(null);
  const key = query({ workOrderId, workshopJobId, occupancyId });

  useEffect(() => {
    if (!open) return;
    setItems(null);
    setError(null);
    fetch(`/api/mechanic-videos?${key}`, { cache: "no-store" })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail ?? body.error ?? `HTTP ${res.status}`);
        setItems(body as MechanicVideo[]);
      })
      .catch((err: Error) => setError(err.message || "Не удалось загрузить видео"));
  }, [open, key]);

  const close = () => {
    setPlaying(null);
    setOpen(false);
  };

  return (
    <>
      <button type="button" className="admin-btn" onClick={() => setOpen(true)}>
        Видео механика
      </button>
      <AdminModal open={open} wide title="Видео механика" onClose={close}>
        {error && <p className="admin-form-error">{error}</p>}
        {!items && !error && <p className="admin-hint">Загрузка…</p>}
        {items && items.length === 0 && <p className="admin-hint">Видео механика нет.</p>}
        {items && items.length > 0 && (
          <div className="mech-video-grid">
            {items.map((item) => (
              <button key={item.id} type="button" className="mech-video-card" onClick={() => setPlaying(item)}>
                <span className="mech-video-thumb">
                  {item.has_thumbnail ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={`/api/mechanic-videos/${item.id}/thumbnail`} alt="" loading="lazy" />
                  ) : (
                    <span className="mech-video-noimg">▶</span>
                  )}
                  <span className="mech-video-play" aria-hidden="true">
                    ▶
                  </span>
                  <span className="mech-video-length">{clock(item.seconds)}</span>
                </span>
                <span className="mech-video-meta">
                  {formatDateTime(item.created_at)} · {item.author_name}
                </span>
              </button>
            ))}
          </div>
        )}
        <div className="admin-form-actions">
          <span className="admin-form-actions-spacer" />
          <button type="button" className="admin-btn" onClick={close}>
            Закрыть
          </button>
        </div>
        {playing && (
          <div className="mech-video-player" role="dialog" aria-modal="true" onClick={() => setPlaying(null)}>
            <div className="mech-video-player-box" onClick={(event) => event.stopPropagation()}>
              <video
                key={playing.id}
                src={`/api/mechanic-videos/${playing.id}/stream`}
                controls
                autoPlay
                playsInline
                preload="metadata"
              />
              <div className="mech-video-player-bar">
                <span>
                  {formatDateTime(playing.created_at)} · {playing.author_name} · {playing.plate}
                </span>
                <button type="button" className="admin-btn" onClick={() => setPlaying(null)}>
                  Закрыть
                </button>
              </div>
            </div>
          </div>
        )}
      </AdminModal>
    </>
  );
}
