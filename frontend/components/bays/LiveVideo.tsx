"use client";

import Hls from "hls.js";
import { useEffect, useRef, useState } from "react";

const WATCH_EVERY_MS = 5_000; // «я смотрю»: узел держит видео включённым, пока приходят такие сигналы
const GIVE_UP_AFTER_MS = 60_000;

type Status = "connecting" | "playing" | "failed";

/** Живое видео бокса: узел присылает сегменты HLS через бэкенд (см. services/live_relay.py), здесь
 * они проигрываются. Пока плеер на странице, раз в 5 секунд уходит «я смотрю»; убрали плеер - узел
 * через ~30 секунд останавливает ffmpeg. */
export function LivePlayer({ bayId }: { bayId: string }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [status, setStatus] = useState<Status>("connecting");
  // Браузер разрешает автозапуск только без звука: звук включается кнопкой.
  const [muted, setMuted] = useState(true);
  // false - узел сообщил, что в потоке камеры звука нет (тип потока в камере не «Видео и аудио»).
  const [hasAudio, setHasAudio] = useState<boolean | null>(null);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const src = `/api/bays/${bayId}/live/index.m3u8`;
    const openedAt = Date.now();
    let hls: Hls | null = null;
    let started = false;
    let stopped = false;

    const start = () => {
      started = true;
      if (Hls.isSupported()) {
        hls = new Hls({ liveSyncDurationCount: 2, liveMaxLatencyDurationCount: 6, maxBufferLength: 10 });
        hls.on(Hls.Events.ERROR, (_event, data) => {
          if (!data.fatal || stopped) return;
          // Поток оборвался (узел перезапустил ffmpeg, сеть): начинаем заново, когда видео вернётся.
          hls?.destroy();
          hls = null;
          started = false;
          setStatus("connecting");
        });
        hls.loadSource(src);
        hls.attachMedia(video);
      } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
        video.src = src; // Safari играет HLS сам
      } else {
        setStatus("failed");
        return;
      }
      void video.play().catch(() => undefined);
    };

    const watch = async () => {
      try {
        const res = await fetch(`/api/bays/${bayId}/live/watch`, { method: "POST" });
        if (stopped) return;
        const body = (await res.json()) as { ready?: boolean; audio?: boolean | null };
        if (body.ready) setHasAudio(body.audio ?? null);
        if (body.ready && !started) start();
      } catch {
        // сеть мигнула: следующий сигнал через 5 секунд
      }
      if (!stopped && !started && Date.now() - openedAt > GIVE_UP_AFTER_MS) setStatus("failed");
    };

    void watch();
    const timer = setInterval(() => void watch(), WATCH_EVERY_MS);
    return () => {
      stopped = true;
      clearInterval(timer);
      hls?.destroy();
    };
  }, [bayId]);

  return (
    <div className="bay-live-screen">
      <video
        ref={videoRef}
        muted
        onVolumeChange={(e) => setMuted(e.currentTarget.muted)}
        autoPlay
        playsInline
        onPlaying={() => setStatus("playing")}
        onWaiting={() => setStatus((s) => (s === "failed" ? s : "connecting"))}
      />
      {status !== "playing" && (
        <div className="bay-live-note">
          {status === "failed"
            ? "Камера не отвечает. Проверьте, что узел на площадке работает, и обновите страницу."
            : "Подключаем камеру… обычно 10–20 секунд"}
        </div>
      )}
      {status === "playing" && hasAudio === false && (
        <div className="bay-live-noaudio">В потоке камеры нет звука</div>
      )}
      <button
        type="button"
        className="admin-btn bay-live-sound"
        onClick={() => {
          const video = videoRef.current;
          if (video) video.muted = !video.muted;
          setMuted(!muted);
        }}
      >
        {muted ? "🔇 Включить звук" : "🔊 Выключить звук"}
      </button>
    </div>
  );
}

/** Живое видео одного бокса в окне (кнопка LIVE на плитке бокса). */
export function LiveVideo({ bayId, title, onClose }: { bayId: string; title: string; onClose: () => void }) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="bay-lightbox bay-live" role="dialog" aria-modal="true" onClick={onClose}>
      <div className="bay-live-box" onClick={(e) => e.stopPropagation()}>
        <div className="bay-live-head">
          <span className="bay-live-badge">LIVE</span>
          <strong>{title}</strong>
          <button type="button" className="admin-btn" onClick={onClose}>
            Закрыть
          </button>
        </div>
        <LivePlayer bayId={bayId} />
        <div className="bay-live-foot">
          Задержка около 5–8 секунд. Видео и звук не записываются. Звук - со встроенного микрофона камеры.
        </div>
      </div>
    </div>
  );
}
