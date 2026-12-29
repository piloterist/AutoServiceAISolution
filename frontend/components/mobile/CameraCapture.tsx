"use client";

import { useEffect, useRef, useState } from "react";

// Номер на фото: рамка «номер сюда» - ширина 86% кадра, пропорции 3,6:1 (OCR по ней читает без детектора, если номер занимает почти всю рамку). Телефон вырезает по ней
// кадр и отправляет только вырезку (десятки КБ вместо мегабайт) - серверу не нужен детектор.
const GUIDE_WIDTH = 0.86;
const GUIDE_ASPECT = 3.6;
const CROP_MAX_WIDTH = 640;

type Props = {
  mode: "photo" | "video";
  /** Затвор нажат: вырезка по рамке (родитель сразу начинает распознавание). */
  onShutter?: (crop: Blob) => void;
  /** Галочка после снимка. */
  onAccept?: () => void;
  /** Крестик после снимка - снять заново. */
  onReject?: () => void;
  /** Галочка после видео. */
  onVideo?: (blob: Blob, seconds: number) => void;
  onClose: () => void;
  /** Камера недоступна на этой странице (нет https/разрешения) - родитель предложит обычный снимок. */
  onUnavailable: (reason: string) => void;
};

function pickMimeType(): string | undefined {
  if (typeof MediaRecorder === "undefined") return undefined;
  const candidates = [
    "video/mp4;codecs=avc1.42E01E,mp4a.40.2",
    "video/mp4",
    "video/webm;codecs=vp9,opus",
    "video/webm;codecs=vp8,opus",
    "video/webm",
  ];
  return candidates.find((type) => MediaRecorder.isTypeSupported(type));
}

export function CameraCapture({ mode, onShutter, onAccept, onReject, onVideo, onClose, onUnavailable }: Props) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const startedAt = useRef(0);
  const [ready, setReady] = useState(false);
  const [phase, setPhase] = useState<"live" | "recording" | "review">("live");
  const [seconds, setSeconds] = useState(0);
  const [recorded, setRecorded] = useState<{ url: string; blob: Blob; seconds: number } | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (!navigator.mediaDevices?.getUserMedia) {
        onUnavailable("Камера в браузере недоступна (нужно открыть сайт по https)");
        return;
      }
      const video = { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } };
      let stream: MediaStream | null = null;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video, audio: mode === "video" });
      } catch {
        try {
          stream = await navigator.mediaDevices.getUserMedia({ video, audio: false });
        } catch {
          onUnavailable("Нет доступа к камере - разрешите её в настройках браузера");
          return;
        }
      }
      if (cancelled) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      const element = videoRef.current;
      if (element) {
        element.srcObject = stream;
        await element.play().catch(() => undefined);
        setReady(true);
      }
    })();
    return () => {
      cancelled = true;
      streamRef.current?.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  useEffect(() => {
    if (phase !== "recording") return;
    const timer = setInterval(() => setSeconds(Math.floor((Date.now() - startedAt.current) / 1000)), 250);
    return () => clearInterval(timer);
  }, [phase]);

  useEffect(
    () => () => {
      if (recorded) URL.revokeObjectURL(recorded.url);
    },
    [recorded],
  );

  const shutter = () => {
    const video = videoRef.current;
    const stage = stageRef.current;
    if (!video || !stage || !video.videoWidth) return;
    video.pause();
    setPhase("review");
    // Рамка задана в координатах экрана (видео показано с object-fit: cover) - переводим в пиксели кадра.
    const box = stage.getBoundingClientRect();
    const scale = Math.max(box.width / video.videoWidth, box.height / video.videoHeight);
    const offsetX = (video.videoWidth * scale - box.width) / 2;
    const offsetY = (video.videoHeight * scale - box.height) / 2;
    const guideW = box.width * GUIDE_WIDTH;
    const guideH = guideW / GUIDE_ASPECT;
    const sx = Math.max(0, (box.width / 2 - guideW / 2 + offsetX) / scale);
    const sy = Math.max(0, (box.height / 2 - guideH / 2 + offsetY) / scale);
    const sw = Math.min(video.videoWidth - sx, guideW / scale);
    const sh = Math.min(video.videoHeight - sy, guideH / scale);
    const outW = Math.min(CROP_MAX_WIDTH, Math.round(sw));
    const canvas = document.createElement("canvas");
    canvas.width = outW;
    canvas.height = Math.round((outW * sh) / sw);
    canvas.getContext("2d")?.drawImage(video, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
    canvas.toBlob((blob) => blob && onShutter?.(blob), "image/jpeg", 0.9);
  };

  const retake = () => {
    onReject?.();
    setPhase("live");
    videoRef.current?.play().catch(() => undefined);
  };

  const startRecording = () => {
    const stream = streamRef.current;
    if (!stream || typeof MediaRecorder === "undefined") {
      onUnavailable("Запись видео в этом браузере не поддерживается");
      return;
    }
    chunksRef.current = [];
    const mimeType = pickMimeType();
    const recorder = new MediaRecorder(stream, {
      ...(mimeType ? { mimeType } : {}),
      videoBitsPerSecond: 2_500_000,
    });
    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) chunksRef.current.push(event.data);
    };
    recorder.onstop = () => {
      const type = recorder.mimeType || mimeType || "video/mp4";
      const blob = new Blob(chunksRef.current, { type });
      const duration = Math.max(1, Math.round((Date.now() - startedAt.current) / 1000));
      setRecorded({ url: URL.createObjectURL(blob), blob, seconds: duration });
      setPhase("review");
    };
    recorderRef.current = recorder;
    startedAt.current = Date.now();
    setSeconds(0);
    recorder.start(1000);
    setPhase("recording");
  };

  const stopRecording = () => recorderRef.current?.stop();

  const discardVideo = () => {
    setRecorded(null);
    setPhase("live");
    videoRef.current?.play().catch(() => undefined);
  };

  const clock = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

  return (
    <div className="cam-overlay">
      <div className="cam-topbar">
        <button type="button" className="cam-close" aria-label="Закрыть камеру" onClick={onClose}>
          ✕
        </button>
        {phase === "recording" && <span className="cam-timer">● {clock}</span>}
      </div>

      <div className="cam-stage" ref={stageRef}>
        <video
          ref={videoRef}
          className="cam-video"
          playsInline
          muted
          autoPlay
          style={{ visibility: recorded ? "hidden" : "visible" }}
        />
        {mode === "photo" && <div className="cam-guide" />}
        {mode === "photo" && phase === "live" && ready && <div className="cam-hint">Номер - на всю ширину рамки</div>}
        {recorded && <video className="cam-video cam-review-video" src={recorded.url} controls playsInline />}
        {!ready && <div className="cam-hint">Включаю камеру…</div>}
      </div>

      <div className="cam-controls">
        {mode === "photo" && phase === "live" && (
          <button type="button" className="cam-shutter" aria-label="Сделать снимок" disabled={!ready} onClick={shutter} />
        )}
        {mode === "video" && phase === "live" && (
          <button
            type="button"
            className="cam-record"
            aria-label="Начать запись"
            disabled={!ready}
            onClick={startRecording}
          />
        )}
        {mode === "video" && phase === "recording" && (
          <button type="button" className="cam-record cam-record--on" aria-label="Остановить запись" onClick={stopRecording} />
        )}
        {phase === "review" && (
          <div className="cam-review-buttons">
            <button
              type="button"
              className="cam-round cam-round--no"
              aria-label="Снять заново"
              onClick={mode === "photo" ? retake : discardVideo}
            >
              ✕
            </button>
            <button
              type="button"
              className="cam-round cam-round--yes"
              aria-label="Принять"
              onClick={() => {
                if (mode === "photo") onAccept?.();
                else if (recorded) onVideo?.(recorded.blob, recorded.seconds);
              }}
            >
              ✓
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
