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

/** Номер для Telegram: только цифры, 8XXXXXXXXXX и 10 цифр -> 7XXXXXXXXXX; пусто, если на номер не похоже. */
function telegramPhone(raw: string | null | undefined): string | null {
  const digits = (raw ?? "").replace(/\D/g, "");
  if (digits.length === 11 && (digits.startsWith("7") || digits.startsWith("8"))) return `7${digits.slice(1)}`;
  if (digits.length === 10) return `7${digits}`;
  return digits.length >= 11 && digits.length <= 15 ? digits : null;
}

/** Скачивает файл через временную ссылку (браузер сохранит его в «Загрузки»). */
function downloadFile(url: string) {
  const link = document.createElement("a");
  link.href = url;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

function WhatsAppIcon() {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" style={{ verticalAlign: "-3px" }}>
      <circle cx="12" cy="12" r="12" fill="#25d366" />
      <path
        fill="#fff"
        d="M12 5.2a6.8 6.8 0 0 0-5.8 10.3L5.3 18.8l3.4-.9A6.8 6.8 0 1 0 12 5.2zm3.7 9.6c-.2.5-1 .9-1.4 1-.4 0-.8.2-2.7-.6-2.3-1-3.7-3.3-3.8-3.5-.1-.1-.9-1.2-.9-2.3 0-1.1.6-1.6.8-1.9.2-.2.4-.3.6-.3h.4c.1 0 .3 0 .5.4.2.5.7 1.7.7 1.8.1.1.1.3 0 .4l-.3.5-.4.4c-.1.1-.3.3-.1.5.2.3.7 1.1 1.5 1.8 1 .9 1.8 1.1 2 1.2.3.1.4.1.5-.1l.7-.8c.2-.2.3-.2.5-.1l1.6.8c.2.1.4.2.4.3 0 .2 0 .7-.3 1.2z"
      />
    </svg>
  );
}

function TelegramIcon() {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" style={{ verticalAlign: "-3px" }}>
      <circle cx="12" cy="12" r="12" fill="#27a7e7" />
      <path
        fill="#fff"
        d="M5.4 11.8l11.6-4.5c.5-.2 1 .1.8.9l-2 9.3c-.1.7-.5.8-1 .5l-3-2.2-1.5 1.4c-.2.2-.3.3-.6.3l.2-3.1 5.6-5c.2-.2 0-.3-.3-.1l-6.9 4.3-3-.9c-.6-.2-.6-.6.1-.9z"
      />
    </svg>
  );
}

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
export function MechanicVideoButton({
  workOrderId,
  workshopJobId,
  occupancyId,
  phone,
}: Ref & { phone?: string | null }) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<MechanicVideo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [playing, setPlaying] = useState<MechanicVideo | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [hint, setHint] = useState<string | null>(null);
  const [helperMissing, setHelperMissing] = useState(false);
  const [helperApp, setHelperApp] = useState<"telegram" | "whatsapp">("telegram");
  const key = query({ workOrderId, workshopJobId, occupancyId });

  useEffect(() => {
    if (!open) return;
    setItems(null);
    setError(null);
    setSelected(new Set());
    setHint(null);
    setHelperMissing(false);
    fetch(`/api/mechanic-videos?${key}`, { cache: "no-store" })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail ?? body.error ?? `HTTP ${res.status}`);
        setItems(body as MechanicVideo[]);
      })
      .catch((err: Error) => setError(err.message || "Не удалось загрузить видео"));
  }, [open, key]);

  const chosen = (items ?? []).filter((item) => selected.has(item.id));
  const toggle = (id: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const saveChosen = () => {
    chosen.forEach((item, index) =>
      setTimeout(() => downloadFile(`/api/mechanic-videos/${item.id}/stream?download=true`), index * 400),
    );
    setHint(`Скачивается файлов: ${chosen.length} (папка «Загрузки»).`);
  };

  const askPhone = (): string | null => {
    const known = telegramPhone(phone);
    if (known) return known;
    const typed = telegramPhone(window.prompt("Телефон клиента для Telegram (в ЗН/записи его нет):") ?? "");
    if (!typed) setHint("Телефон клиента не указан - чат Telegram не открыт.");
    return typed;
  };

  // Без помощника: скачиваем выбранное и открываем чат - файлы остаётся перетащить из «Загрузок».
  const sendManually = (app: "telegram" | "whatsapp" = "telegram") => {
    const number = askPhone();
    if (!number) return;
    saveChosen();
    setTimeout(
      () => downloadFile(app === "whatsapp" ? `whatsapp://send?phone=${number}` : `tg://resolve?phone=${number}`),
      chosen.length * 400 + 300,
    );
    setHelperMissing(false);
    setHint(
      `Файлы (${chosen.length}) скачиваются, открывается чат ${app === "whatsapp" ? "WhatsApp" : "Telegram"} с +${number}. ` +
        "Перетащите файлы из «Загрузок» в окно чата.",
    );
  };

  // С помощником ESP Send: он скачивает видео, кладёт их в буфер обмена и открывает чат - остаётся Ctrl+V.
  const sendToMessenger = async (app: "telegram" | "whatsapp") => {
    const appName = app === "whatsapp" ? "WhatsApp" : "Telegram";
    setHelperApp(app);
    const number = askPhone();
    if (!number) return;
    setHint("Готовлю видео…");
    setHelperMissing(false);
    try {
      const res = await fetch("/api/mechanic-videos/share", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids: chosen.map((item) => item.id) }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(body.detail ?? body.error ?? `HTTP ${res.status}`);
      downloadFile(`espsend://open?m=${encodeURIComponent(body.manifest_url)}&phone=${number}&app=${app}`);
      setHint(
        `Открывается чат ${appName} с +${number}, видео (${chosen.length}) копируются в буфер: в чате нажмите Ctrl+V и Enter.`,
      );
      // Окно браузера не потеряло фокус - помощник, скорее всего, не установлен.
      setTimeout(() => {
        if (document.hasFocus()) setHelperMissing(true);
      }, 3000);
    } catch (err) {
      setHint(err instanceof Error ? err.message : "Не удалось подготовить видео");
    }
  };

  const close = () => {
    setPlaying(null);
    setSelected(new Set());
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
              <div key={item.id} className={selected.has(item.id) ? "mech-video-item mech-video-item--on" : "mech-video-item"}>
                <label className="mech-video-check" title="Выбрать">
                  <input type="checkbox" checked={selected.has(item.id)} onChange={() => toggle(item.id)} />
                </label>
                <button type="button" className="mech-video-card" onClick={() => setPlaying(item)}>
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
              </div>
            ))}
          </div>
        )}
        {hint && <p className="admin-hint mech-video-hint">{hint}</p>}
        {helperMissing && (
          <p className="admin-hint mech-video-hint">
            Ничего не открылось? Помощник ESP Send на этом компьютере не установлен:{" "}
            <a href="/ESP-Send.zip">скачать установщик</a> (распаковать и запустить Install-ESP-Send.bat, один раз). Пока
            можно <button type="button" className="mech-link-btn" onClick={() => sendManually(helperApp)}>
              скачать файлы и открыть чат
            </button>.
          </p>
        )}
        <div className="admin-form-actions">
          {items && items.length > 0 && (
            <>
              <button
                type="button"
                className="admin-btn"
                onClick={() => setSelected(selected.size === items.length ? new Set() : new Set(items.map((i) => i.id)))}
              >
                {selected.size === items.length ? "Снять выбор" : "Выбрать все"}
              </button>
              <button type="button" className="admin-btn" disabled={chosen.length === 0} onClick={saveChosen}>
                Скачать{chosen.length ? ` (${chosen.length})` : ""}
              </button>
              <button
                type="button"
                className="admin-btn"
                disabled={chosen.length === 0}
                onClick={() => void sendToMessenger("telegram")}
                title="Открыть чат Telegram с клиентом и положить выбранные видео в буфер обмена (Ctrl+V)"
              >
                <TelegramIcon /> Telegram
              </button>
              <button
                type="button"
                className="admin-btn"
                disabled={chosen.length === 0}
                onClick={() => void sendToMessenger("whatsapp")}
                title="Открыть чат WhatsApp с клиентом и положить выбранные видео в буфер обмена (Ctrl+V)"
              >
                <WhatsAppIcon /> WhatsApp
              </button>
            </>
          )}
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
