"use client";

import { useEffect, useRef, useState } from "react";

type PlateResult = {
  plate: string | null;
  confidence: number;
  reliable: boolean;
  work_order: { work_order_id: string; work_order_number: string; plate: string } | null;
};

const MAX_SIDE = 960; // перед отправкой фото сжимаем (с телефона оно бывает 5-10 МБ): номер снимают вплотную и крупно

/** Загружает фото в <img>: так и Safari (iOS), и Chrome (Android) сами учитывают поворот из EXIF
 * (createImageBitmap с параметрами в старом Safari не поддерживается). */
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

/** Уменьшает фото до MAX_SIDE по длинной стороне и перекодирует в JPEG. Не вышло (редкий браузер) -
 * отправляем исходный файл как есть: сервер сам его уменьшит. */
async function shrink(file: File): Promise<Blob> {
  try {
    const image = await loadImage(file);
    const width = image.naturalWidth;
    const height = image.naturalHeight;
    const scale = Math.min(1, MAX_SIDE / Math.max(width, height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    canvas.getContext("2d")?.drawImage(image, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.8));
    if (blob) return blob;
  } catch {
    /* ниже - исходный файл */
  }
  return file;
}

export function MobilePlateForm() {
  const [plate, setPlate] = useState("");
  const [result, setResult] = useState<PlateResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  // Номер, подставленный из фото: по нему ЗН уже найден, повторный поиск по вводу не нужен.
  const fromPhoto = useRef<string | null>(null);

  // Поиск ЗН по набранному вручную номеру (с небольшой задержкой после последнего символа).
  useEffect(() => {
    const value = plate.trim();
    if (fromPhoto.current === value) return;
    setResult(null);
    setNote(null);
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

  const onPhoto = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    setError(null);
    setNote(null);
    setResult(null);
    try {
      const blob = await shrink(file);
      const res = await fetch("/api/mobile/plate", {
        method: "POST",
        headers: { "Content-Type": blob.type || "image/jpeg" },
        body: blob,
      });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
      const data = body as PlateResult;
      if (!data.plate) {
        setNote("Номер на фото не найден. Снимите ближе и ровнее или введите номер вручную.");
        return;
      }
      fromPhoto.current = data.plate;
      setPlate(data.plate);
      setResult(data);
      if (!data.reliable) setNote("Номер прочитан неуверенно - проверьте цифры и буквы.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось прочитать номер");
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  };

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
            setPlate(event.target.value.toUpperCase());
          }}
        />
        <button
          type="button"
          className="mobile-camera-btn"
          aria-label="Сфотографировать номер"
          disabled={busy}
          onClick={() => fileInput.current?.click()}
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
          ref={fileInput}
          type="file"
          accept="image/*"
          capture="environment"
          hidden
          onChange={(event) => onPhoto(event.target.files?.[0])}
        />
      </div>

      {busy && <p className="mobile-hint">Читаю номер…</p>}
      {error && <p className="admin-form-error">{error}</p>}
      {note && <p className="mobile-hint mobile-hint--warn">{note}</p>}

      {result && (
        <div className="mobile-result">
          <div className="mobile-label">Заказ-наряд</div>
          {result.work_order ? (
            <div className="mobile-wo-number">{result.work_order.work_order_number}</div>
          ) : (
            <div className="mobile-wo-none">Открытый заказ-наряд по этому номеру не найден</div>
          )}
        </div>
      )}
    </div>
  );
}
