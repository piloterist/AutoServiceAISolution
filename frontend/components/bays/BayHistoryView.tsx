"use client";

import { MechanicCommentButton } from "@/components/MechanicComments";
import { MechanicVideoButton } from "@/components/MechanicVideos";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import type { BayHistoryItem } from "@/lib/backend-api";
import { baysClient, eventSnapshotUrl } from "@/lib/bays-client";

const SHOP_TZ = "Europe/Moscow";

// YYYY-MM-DD в часовом поясе цеха (sv-SE даёт именно такой формат).
function shopDate(offsetDays = 0): string {
  return new Date(Date.now() + offsetDays * 86_400_000).toLocaleDateString("sv-SE", { timeZone: SHOP_TZ });
}

function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString("ru-RU", {
    timeZone: SHOP_TZ,
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatDuration(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return "меньше минуты";
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours === 0) return `${rest} мин`;
  return rest === 0 ? `${hours} ч` : `${hours} ч ${rest} мин`;
}

type Lightbox = { src: string; caption: string } | null;

/** Камера прочитала не то (у перекупщиков машины без номеров) или ошиблась в знаках: оператор
 * вводит верный номер или отмечает «Без номера». Заказ-наряд такой машины привязывают в записи
 * планировщика. */
function PlateFix({ item, onSaved }: { item: BayHistoryItem; onSaved: (updated: BayHistoryItem) => void }) {
  const [open, setOpen] = useState(false);
  const [plate, setPlate] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async (noPlate: boolean) => {
    if (!noPlate && !plate.trim()) {
      setError("Введите номер или нажмите «Без номера»");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      onSaved(await baysClient.correctPlate(item.id, { plate: plate.trim(), noPlate }));
      setOpen(false);
      setPlate("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось сохранить");
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <button type="button" className="admin-btn" style={{ marginTop: 6 }} onClick={() => setOpen(true)}>
        Исправить номер
      </button>
    );
  }
  return (
    <div style={{ marginTop: 6, display: "grid", gap: 6 }}>
      <input
        value={plate}
        onChange={(e) => setPlate(e.target.value)}
        placeholder="Например, А123ВС777"
        maxLength={20}
        autoFocus
        disabled={busy}
        onKeyDown={(e) => e.key === "Enter" && void save(false)}
      />
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        <button type="button" className="admin-btn" disabled={busy} onClick={() => void save(false)}>
          Сохранить
        </button>
        <button type="button" className="admin-btn" disabled={busy} onClick={() => void save(true)}>
          Без номера
        </button>
        <button type="button" className="admin-btn" disabled={busy} onClick={() => setOpen(false)}>
          Отмена
        </button>
      </div>
      {error && <div className="bay-error">{error}</div>}
    </div>
  );
}

/** «Отменить выезд»: у последней записи бокса есть выезд, а машина на самом деле стоит (номер закрыли,
 * подняли на подъёмник): выезд и его фото удаляются, бокс остаётся занятым этой машиной. */
function CancelExit({ item, onDone }: { item: BayHistoryItem; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const cancel = async () => {
    if (!window.confirm("Удалить выезд и его фото? Бокс останется занятым этой машиной.")) return;
    setBusy(true);
    setError(null);
    try {
      await baysClient.cancelExit(item.id);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось отменить выезд");
      setBusy(false);
    }
  };

  return (
    <div style={{ marginTop: 6 }}>
      <button type="button" className="admin-btn" disabled={busy} onClick={() => void cancel()}>
        Отменить выезд
      </button>
      {error && <div className="bay-error">{error}</div>}
    </div>
  );
}

/** «Удалить заезд» (только Админ): заезд ложный (камера увидела человека вместо машины). */
function DeleteStay({ item, onDone }: { item: BayHistoryItem; onDone: (id: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const remove = async () => {
    if (!window.confirm("Удалить заезд вместе с фото въезда и выезда? Это нельзя отменить.")) return;
    setBusy(true);
    setError(null);
    try {
      await baysClient.deleteStay(item.id);
      onDone(item.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось удалить заезд");
      setBusy(false);
    }
  };

  return (
    <div style={{ marginTop: 6 }}>
      <button type="button" className="admin-btn" disabled={busy} onClick={() => void remove()}>
        Удалить заезд
      </button>
      {error && <div className="bay-error">{error}</div>}
    </div>
  );
}

function Photo({
  label,
  event,
  emptyText,
  onOpen,
  note,
}: {
  label: string;
  event: BayHistoryItem["entry"];
  emptyText: string;
  onOpen: (lightbox: Lightbox) => void;
  /** Пояснение к подписи (например, кадр взят у другой машины). */
  note?: string;
}) {
  const caption = event ? `${label}${note ? ` (${note})` : ""}: ${formatDateTime(event.occurred_at)}` : label;
  return (
    <figure className="bay-pane bay-hist-photo">
      <figcaption className="bay-pane-label">{event ? caption : label}</figcaption>
      <div className="bay-viewer">
        {event?.has_snapshot ? (
          <button
            type="button"
            className="bay-viewer-img"
            onClick={() => onOpen({ src: eventSnapshotUrl(event.id), caption: `${caption}, ${event.plate ?? "номер не распознан"}` })}
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={eventSnapshotUrl(event.id)} alt={caption} loading="lazy" />
          </button>
        ) : (
          <div className={`bay-viewer-empty${event?.source === "manual" ? " bay-viewer-manual" : ""}`}>
            {event?.source === "manual" ? (
              <>
                <strong>Ручное событие</strong>
                <span>
                  {event.created_by_name ?? "—"}, {event.created_at ? formatDateTime(event.created_at) : "—"}
                </span>
              </>
            ) : event ? (
              "Нет кадра"
            ) : (
              emptyText
            )}
          </div>
        )}
      </div>
    </figure>
  );
}

/** История заездов бокса по дням (product ask, 2026-11-04): широкие полосы от свежих к
 * старым, фильтр по датам (по умолчанию сегодня), в каждой - фото въезда и выезда с датой
 * и временем, номер, время в боксе и заказ-наряд, привязанный в момент въезда. */
export function BayHistoryView({
  bayId,
  bayName,
  jobId = null,
  orderId = null,
  orderNumber = null,
  initialDate,
  focusEventId = null,
  fromErrors = false,
  isAdmin = false,
  canArchive = false,
}: {
  /** Админу доступна кнопка «Удалить заезд». */
  isAdmin?: boolean;
  /** Есть право «Видеоархив»: у заезда кнопка «▶ Архив» (запись камеры с этого момента). */
  canArchive?: boolean;
  bayId: string | null;
  bayName: string | null;
  /** Заезды одной записи планировщика (кнопка «Фото» в записи): без выбора дат. */
  jobId?: string | null;
  /** Заезды одного заказ-наряда (кнопка «Фото» в карточке ЗН): без выбора дат. */
  orderId?: string | null;
  orderNumber?: string | null;
  /** Из листа «Ошибки»: открыть день, в который случилась ошибка (по умолчанию - сегодня). */
  initialDate?: string;
  /** Из листа «Ошибки»: заезд (событие въезда), который подсветить и показать. */
  focusEventId?: string | null;
  /** Из листа «Ошибки»: кнопка «назад» ведёт к листу ошибок. */
  fromErrors?: boolean;
}) {
  // Заезды записи планировщика или заказ-наряда: без выбора дат, за любые дни.
  const byRef = Boolean(jobId || orderId);
  const [dateFrom, setDateFrom] = useState(initialDate ?? shopDate());
  const [dateTo, setDateTo] = useState(initialDate ?? shopDate());
  const [items, setItems] = useState<BayHistoryItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lightbox, setLightbox] = useState<Lightbox>(null);

  const load = useCallback(async () => {
    if (!byRef && (!dateFrom || !dateTo || dateTo < dateFrom)) return;
    try {
      const params = jobId
        ? { jobId }
        : orderId
          ? { orderId }
          : { dateFrom, dateTo, bayId: bayId ?? undefined };
      setItems((await baysClient.history(params)).items);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось загрузить историю");
    }
  }, [dateFrom, dateTo, bayId, jobId, orderId, byRef]);

  useEffect(() => {
    setItems(null);
    void load();
  }, [load]);

  // Пришли из ошибки: прокрутить к её заезду, как только список загрузился.
  const focusedRef = useRef(false);
  useEffect(() => {
    if (!focusEventId || !items || focusedRef.current) return;
    const target = items.find((item) => item.entry?.id === focusEventId);
    if (!target) return;
    focusedRef.current = true;
    document.getElementById(`bay-hist-${target.id}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [items, focusEventId]);

  useEffect(() => {
    if (!lightbox) return;
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && setLightbox(null);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [lightbox]);

  // «Отменить выезд» - у самой новой записи каждого бокса, если она закрыта выездом (список идёт
  // от новых к старым) и просматривается период до сегодняшнего дня; остальное проверяет сервер.
  const cancellable = new Set<string>();
  if (items && !byRef && dateTo >= shopDate()) {
    const seen = new Set<string>();
    for (const item of items) {
      if (seen.has(item.bay_id)) continue;
      seen.add(item.bay_id);
      if (item.ended_at && item.exit && !item.exit_inferred) cancellable.add(item.id);
    }
  }

  const setRange = (from: string, to: string) => {
    setDateFrom(from);
    setDateTo(to);
  };

  return (
    <div className="bays-page">
      <div className="bays-toolbar card">
        {byRef ? (
          // Пришли из записи планировщика или карточки ЗН: возвращаем туда же, где были.
          <button type="button" className="admin-btn" onClick={() => window.history.back()}>
            ← Назад
          </button>
        ) : fromErrors ? (
          <Link href="/errors" className="admin-btn">
            ← К листу ошибок
          </Link>
        ) : (
          <Link href="/bays" className="admin-btn">
            ← Боксы
          </Link>
        )}
        <h1 className="planner-title">
          {jobId
            ? "Фото заезда по записи планировщика"
            : orderId
              ? `Заезды по заказ-наряду${orderNumber ? ` ${orderNumber}` : ""}`
              : `История${bayName ? `: ${bayName}` : ""}`}
        </h1>
        {!byRef && (
        <div className="bay-hist-filters">
          <label>
            С{" "}
            <input type="date" value={dateFrom} max={dateTo} onChange={(e) => setDateFrom(e.target.value)} />
          </label>
          <label>
            по{" "}
            <input type="date" value={dateTo} min={dateFrom} onChange={(e) => setDateTo(e.target.value)} />
          </label>
          <button type="button" className="admin-btn" onClick={() => setRange(shopDate(), shopDate())}>
            Сегодня
          </button>
          <button type="button" className="admin-btn" onClick={() => setRange(shopDate(-1), shopDate(-1))}>
            Вчера
          </button>
          <button type="button" className="admin-btn" onClick={() => setRange(shopDate(-6), shopDate())}>
            7 дней
          </button>
        </div>
        )}
      </div>

      {error && (
        <div className="card" style={{ borderColor: "var(--down)" }}>
          <p>{error}</p>
        </div>
      )}

      {items === null && !error && <div className="card">Загрузка…</div>}
      {items && items.length === 0 && (
        <div className="card">{jobId
            ? "У этой записи нет заездов видеоконтроля."
            : orderId
              ? "У этого заказ-наряда нет заездов видеоконтроля."
              : "За выбранные дни заездов не было."}</div>
      )}

      {items?.map((item) => (
        <section
          key={item.id}
          id={`bay-hist-${item.id}`}
          className={
            focusEventId && item.entry?.id === focusEventId ? "card bay-hist-row bay-hist-row--focus" : "card bay-hist-row"
          }
        >
          <div className="bay-hist-info">
            <span className="bay-plate">{item.plate ?? (item.no_plate ? "без номера" : "номер не распознан")}</span>
            {!bayId && <div className="settings-description">{item.bay_name}</div>}
            <div className="bay-hist-fact">
              <span className="settings-description">В боксе</span>
              <strong>
                {formatDuration(item.duration_seconds)}
                {item.ended_at ? "" : " (ещё в боксе)"}
              </strong>
            </div>
            <div className="bay-hist-fact">
              <span className="settings-description">Заказ-наряд</span>
              {item.work_order_id ? (
                <Link href={`/work-orders/${item.work_order_id}`} className="bay-link">
                  {item.work_order_number}
                </Link>
              ) : (
                <span>не привязан</span>
              )}
            </div>
            {canArchive && (
              <Link
                href={`/bays/archive?bay=${item.bay_id}&name=${encodeURIComponent(item.bay_name)}&at=${Math.floor(Date.parse(item.started_at) / 1000) - 30}`}
                className="admin-btn"
                title="Запись камеры за 30 секунд до въезда"
              >
                ▶ Видео
              </Link>
            )}
            {item.review_status === "needs_review" && <div className="bay-error">Нужна проверка номера</div>}
            {item.no_plate && !item.work_order_id && (
              <div className="settings-description">Заказ-наряд привяжите в записи планировщика</div>
            )}
            <div style={{ marginTop: 6, display: "flex", gap: 6, flexWrap: "wrap" }}>
              <MechanicCommentButton occupancyId={item.id} />
              <MechanicVideoButton occupancyId={item.id} />
            </div>
            {cancellable.has(item.id) && <CancelExit item={item} onDone={() => void load()} />}
            <PlateFix
              item={item}
              onSaved={(updated) => setItems((prev) => prev && prev.map((x) => (x.id === updated.id ? updated : x)))}
            />
            {isAdmin && (
              <DeleteStay item={item} onDone={(id) => setItems((prev) => prev && prev.filter((x) => x.id !== id))} />
            )}
          </div>
          <Photo label="Въезд" event={item.entry} emptyText="Нет данных" onOpen={setLightbox} />
          <Photo
            label="Выезд"
            event={item.exit}
            emptyText="Ещё в боксе"
            onOpen={setLightbox}
            note={item.exit_inferred ? "кадр въезда следующей машины" : undefined}
          />
        </section>
      ))}

      {lightbox && (
        <div className="bay-lightbox" role="dialog" aria-modal="true" onClick={() => setLightbox(null)}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={lightbox.src} alt={lightbox.caption} />
          <div className="bay-lightbox-caption">{lightbox.caption}</div>
        </div>
      )}
    </div>
  );
}
