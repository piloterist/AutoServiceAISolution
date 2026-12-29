"use client";

import { useEffect, useRef, useState } from "react";

import { CameraCapture } from "@/components/mobile/CameraCapture";

type PlateResult = {
  plate: string | null;
  confidence: number;
  reliable: boolean;
  work_order: { work_order_id: string; work_order_number: string; plate: string } | null;
  method?: string | null;
  elapsed_ms?: number | null;
};

const MAX_SIDE = 960; // запасной путь (обычная съёмка): фото сжимаем, с телефона оно бывает 5-10 МБ

/** Загружает фото в <img>: так и Safari (iOS), и Chrome (Android) сами учитывают поворот из EXIF. */
function loadImage(file: File): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const image = new Image();
    image.onload = () => {
      URL.revokeObjectURL(url);
      resolve(image);
    };
    image.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("Не удалось открыть фото"));
    };
    image.src = url;
  });
}

/** Уменьшает фото до MAX_SIDE по длинной стороне и перекодирует в JPEG. Не вышло - исходный файл. */
async function shrink(file: File): Promise<Blob> {
  try {
    const image = await loadImage(file);
    const scale = Math.min(1, MAX_SIDE / Math.max(image.naturalWidth, image.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(image.naturalWidth * scale);
    canvas.height = Math.round(image.naturalHeight * scale);
    canvas.getContext("2d")?.drawImage(image, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.8));
    if (blob) return blob;
  } catch {
    /* ниже - исходный файл */
  }
  return file;
}

const seconds = (ms: number) => (ms / 1000).toFixed(1).replace(".", ",");
const duration = (ms: number) => (ms < 1000 ? `${Math.max(1, Math.round(ms))} мс` : `${seconds(ms)} с`);

export function MobilePlateForm() {
  const [plate, setPlate] = useState("");
  const [result, setResult] = useState<PlateResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [timing, setTiming] = useState<string | null>(null);
  // Что открыто поверх главного экрана.
  const [camera, setCamera] = useState<"photo" | "video" | null>(null);
  const [commentOpen, setCommentOpen] = useState(false);
  const [draft, setDraft] = useState("");
  // Введённое (пока только в памяти страницы - дальше ничего никуда не отправляется).
  const [comment, setComment] = useState("");
  const [video, setVideo] = useState<{ blob: Blob; seconds: number } | null>(null);
  // Итог последнего «Сохранить» (остаётся на экране после сброса формы).
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // Встроенная камера недоступна (нет https/разрешения) - откроется обычная съёмка телефона.
  const [fallbackPhoto, setFallbackPhoto] = useState(false);
  const [fallbackVideo, setFallbackVideo] = useState(false);
  const photoInput = useRef<HTMLInputElement>(null);
  const videoInput = useRef<HTMLInputElement>(null);
  // Номер, подставленный из фото: по нему ЗН уже найден, повторный поиск по вводу не нужен.
  const fromPhoto = useRef<string | null>(null);
  // Номер запроса на распознавание: ответ на отменённый снимок игнорируем.
  const requestId = useRef(0);
  const startedAt = useRef(0);

  // Поиск ЗН по набранному вручную номеру (с небольшой задержкой после последнего символа).
  useEffect(() => {
    const value = plate.trim();
    if (fromPhoto.current === value) return;
    setResult(null);
    setNote(null);
    setTiming(null);
    if (value.length < 6) return;
    const timer = setTimeout(async () => {
      try {
        const res = await fetch(`/api/mobile/plate?plate=${encodeURIComponent(value)}`, { cache: "no-store" });
        const body = await res.json();
        if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
        setError(null);
        setResult(body as PlateResult);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Не удалось найти заказ-наряд");
      }
    }, 600);
    return () => clearTimeout(timer);
  }, [plate]);

  const applyReading = (data: PlateResult, clientMs: number) => {
    setBusy(false);
    if (!data.plate) {
      setNote("Номер на фото не найден. Снимите ещё раз крупнее или введите номер вручную.");
      return;
    }
    fromPhoto.current = data.plate;
    setPlate(data.plate);
    setResult(data);
    setSaveMessage(null);
    if (!data.reliable) setNote("Номер прочитан неуверенно - проверьте цифры и буквы.");
    setTiming(
      `Распознано за ${duration(clientMs)}` +
        (data.elapsed_ms != null ? ` (на сервере ${duration(data.elapsed_ms)})` : ""),
    );
  };

  const recognize = async (blob: Blob, tight: boolean) => {
    const id = ++requestId.current;
    startedAt.current = Date.now();
    setBusy(true);
    setError(null);
    setNote(null);
    setTiming(null);
    try {
      const res = await fetch(`/api/mobile/plate${tight ? "?tight=1" : ""}`, {
        method: "POST",
        headers: { "Content-Type": blob.type || "image/jpeg" },
        body: blob,
      });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
      if (id === requestId.current) applyReading(body as PlateResult, Date.now() - startedAt.current);
    } catch (err) {
      if (id !== requestId.current) return;
      setBusy(false);
      setError(err instanceof Error ? err.message : "Не удалось прочитать номер");
    }
  };

  // Запасной путь: обычная съёмка телефона (весь кадр, на сервере ищется рамка номера).
  const onPhotoFile = async (file: File | undefined) => {
    if (!file) return;
    setResult(null);
    await recognize(await shrink(file), false);
    if (photoInput.current) photoInput.current.value = "";
  };

  const onVideoFile = (file: File | undefined) => {
    if (!file) return;
    setVideo({ blob: file, seconds: 0 });
    setSaveMessage(null);
    if (videoInput.current) videoInput.current.value = "";
  };

  const openPhoto = () => {
    setSaveMessage(null);
    if (fallbackPhoto) photoInput.current?.click();
    else setCamera("photo");
  };

  const openVideo = () => {
    if (fallbackVideo) videoInput.current?.click();
    else setCamera("video");
  };

  const cancelAll = () => {
    requestId.current++;
    fromPhoto.current = null;
    setPlate("");
    setResult(null);
    setBusy(false);
    setError(null);
    setNote(null);
    setTiming(null);
    setComment("");
    setDraft("");
    setVideo(null);
    setSaveMessage(null);
    setSaveError(null);
  };

  const save = async () => {
    setSaveError(null);
    if (!comment.trim()) {
      setSaveError("Нечего сохранять: добавьте комментарий.");
      return;
    }
    setSaving(true);
    try {
      const res = await fetch("/api/mobile/comment", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plate: plate.trim(), text: comment.trim() }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(body.detail ?? body.error ?? `HTTP ${res.status}`);
      const parts = [
        body.linked_work_order ? `ЗН ${body.work_order_number}` : null,
        body.linked_job ? "запись планировщика" : null,
        body.linked_stay ? "заезд" : null,
      ].filter(Boolean);
      const message = `Комментарий сохранён: ${parts.length ? parts.join(", ") : "по номеру (ЗН, записи и заезда пока нет)"}.`;
      cancelAll();
      setSaveMessage(message);
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "Не удалось сохранить");
    } finally {
      setSaving(false);
    }
  };

  const hasPlate = plate.trim().length >= 6;

  return (
    <div className="card mobile-card">
      <label className="mobile-label" htmlFor="mobile-plate">
        Гос. номер
      </label>
      <div className="mobile-plate-row">
        <input
          id="mobile-plate"
          className="mobile-plate-input"
          value={plate}
          autoCapitalize="characters"
          autoComplete="off"
          autoCorrect="off"
          spellCheck={false}
          placeholder="А123ВС77"
          onChange={(event) => {
            fromPhoto.current = null;
            setSaveMessage(null);
            setPlate(event.target.value.toUpperCase());
          }}
        />
        <button
          type="button"
          className="mobile-camera-btn"
          aria-label="Сфотографировать номер"
          disabled={busy}
          onClick={openPhoto}
        >
          {busy ? (
            "…"
          ) : (
            <svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path d="M4 8h3l1.5-2h7L17 8h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z" />
              <circle cx="12" cy="13" r="3.5" />
            </svg>
          )}
        </button>
        <input
          ref={photoInput}
          type="file"
          accept="image/*"
          capture="environment"
          hidden
          onChange={(event) => onPhotoFile(event.target.files?.[0])}
        />
        <input
          ref={videoInput}
          type="file"
          accept="video/*"
          capture="environment"
          hidden
          onChange={(event) => onVideoFile(event.target.files?.[0])}
        />
      </div>

      {saveMessage && <p className="mobile-saved">{saveMessage}</p>}
      {busy && <p className="mobile-hint">Читаю номер…</p>}
      {error && <p className="admin-form-error">{error}</p>}
      {note && <p className="mobile-hint mobile-hint--warn">{note}</p>}

      {(result || hasPlate) && !busy && (
        <div className="mobile-result">
          <div className="mobile-label">Заказ-наряд</div>
          {result?.work_order ? (
            <div className="mobile-wo-number">{result.work_order.work_order_number}</div>
          ) : result ? (
            <div className="mobile-wo-none">Открытый заказ-наряд по этому номеру не найден</div>
          ) : null}
          {timing && <div className="mobile-timing">{timing}</div>}
        </div>
      )}

      {hasPlate && !busy && (
        <div className="mobile-actions">
          <button type="button" className="mobile-action mobile-action--wide" onClick={openVideo}>
            {video ? `Видео ✓${video.seconds ? ` (${video.seconds} с)` : ""}` : "Видео"}
          </button>
          <button
            type="button"
            className="mobile-action mobile-action--wide"
            onClick={() => {
              setDraft(comment);
              setCommentOpen(true);
            }}
          >
            {comment ? "Комментарий ✓" : "Комментарий"}
          </button>
          <button
            type="button"
            className="mobile-action mobile-action--primary"
            disabled={saving}
            onClick={() => void save()}
          >
            {saving ? "Сохраняю…" : "Сохранить"}
          </button>
          <button type="button" className="mobile-action" onClick={cancelAll}>
            Отмена
          </button>
          {saveError && <p className="admin-form-error mobile-actions-note">{saveError}</p>}
          {video && <p className="mobile-hint mobile-actions-note">Видео пока остаётся на телефоне и не отправляется.</p>}
        </div>
      )}

      {camera && (
        <CameraCapture
          mode={camera}
          onShutter={(crop) => recognize(crop, true)}
          onAccept={() => setCamera(null)}
          onReject={() => {
            requestId.current++;
            setBusy(false);
          }}
          onVideo={(blob, secs) => {
            setVideo({ blob, seconds: secs });
            setSaveMessage(null);
            setCamera(null);
          }}
          onClose={() => {
            if (camera === "photo") {
              requestId.current++;
              setBusy(false);
            }
            setCamera(null);
          }}
          onUnavailable={(reason) => {
            if (camera === "photo") setFallbackPhoto(true);
            else setFallbackVideo(true);
            setCamera(null);
            setNote(`${reason}. Нажмите кнопку ещё раз - откроется обычная съёмка телефона.`);
          }}
        />
      )}

      {commentOpen && (
        <div className="mobile-comment">
          <textarea
            className="mobile-comment-text"
            value={draft}
            autoFocus
            placeholder="Комментарий"
            onChange={(event) => setDraft(event.target.value)}
          />
          <div className="mobile-comment-buttons">
            <button
              type="button"
              className="mobile-action mobile-action--primary"
              onClick={() => {
                setComment(draft.trim());
                setSaveMessage(null);
                setCommentOpen(false);
              }}
            >
              Сохранить
            </button>
            <button type="button" className="mobile-action" onClick={() => setCommentOpen(false)}>
              Отмена
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
