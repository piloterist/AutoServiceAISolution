"use client";

import { useEffect, useState } from "react";

import { MechanicVideoButton } from "@/components/MechanicVideos";
import { AdminModal } from "@/components/settings/AdminModal";

export type MechanicComment = {
  id: string;
  plate: string;
  text: string;
  author_name: string;
  created_at: string;
};

type Ref = { workOrderId?: string; workshopJobId?: string; occupancyId?: string };

function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString("ru-RU", {
    timeZone: "Europe/Moscow",
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function query(ref: Ref): string {
  const params = new URLSearchParams();
  if (ref.workOrderId) params.set("work_order_id", ref.workOrderId);
  if (ref.workshopJobId) params.set("workshop_job_id", ref.workshopJobId);
  if (ref.occupancyId) params.set("occupancy_id", ref.occupancyId);
  return params.toString();
}

function useMechanicComments(ref: Ref, enabled = true) {
  const [items, setItems] = useState<MechanicComment[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = query(ref);
  useEffect(() => {
    if (!enabled) return;
    setItems(null);
    setError(null);
    fetch(`/api/mechanic-comments?${key}`, { cache: "no-store" })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail ?? body.error ?? `HTTP ${res.status}`);
        setItems(body as MechanicComment[]);
      })
      .catch((err: Error) => setError(err.message || "Не удалось загрузить комментарии"));
  }, [key, enabled]);
  return { items, error };
}

function CommentList({ items, error }: { items: MechanicComment[] | null; error: string | null }) {
  if (error) return <p className="admin-form-error">{error}</p>;
  if (!items) return <p className="admin-hint">Загрузка…</p>;
  if (items.length === 0) return <p className="admin-hint">Комментариев механика нет.</p>;
  return (
    <ul className="mech-comments">
      {items.map((item) => (
        <li key={item.id} className="mech-comment">
          <div className="mech-comment-meta">
            {formatDateTime(item.created_at)} · {item.author_name} · {item.plate}
          </div>
          <div className="mech-comment-text">{item.text}</div>
        </li>
      ))}
    </ul>
  );
}

/** Правая половина блока комментариев карточки ЗН: что механик написал через ESP Mobile. */
export function MechanicCommentsCard({ workOrderId, phone }: { workOrderId: string; phone?: string | null }) {
  const { items, error } = useMechanicComments({ workOrderId });
  return (
    <div className="card">
      <div className="mech-card-head">
        <h2 className="chart-title">Комментарий механика</h2>
        <MechanicVideoButton workOrderId={workOrderId} phone={phone} />
      </div>
      <CommentList items={items} error={error} />
    </div>
  );
}

/** Кнопка «Комментарий механика» (запись планировщика / заезд): открывает окно со списком. */
export function MechanicCommentButton({ workshopJobId, occupancyId }: { workshopJobId?: string; occupancyId?: string }) {
  const [open, setOpen] = useState(false);
  const { items, error } = useMechanicComments({ workshopJobId, occupancyId }, open);
  return (
    <>
      <button type="button" className="admin-btn" onClick={() => setOpen(true)}>
        Комментарий механика
      </button>
      <AdminModal open={open} title="Комментарий механика" onClose={() => setOpen(false)}>
        <CommentList items={items} error={error} />
        <div className="admin-form-actions">
          <span className="admin-form-actions-spacer" />
          <button type="button" className="admin-btn" onClick={() => setOpen(false)}>
            Закрыть
          </button>
        </div>
      </AdminModal>
    </>
  );
}
