"""Живое видео бокса: узел на площадке присылает сегменты HLS, браузер их проигрывает.

Видео не пишется на диск и не попадает в базу: последние несколько секунд каждой камеры лежат в
памяти процесса. Узел шлёт видео, только пока кто-то смотрит (страница раз в несколько секунд
подтверждает «я смотрю», узел раз в несколько секунд спрашивает, какие камеры нужны). Нет зрителей
- узел останавливает ffmpeg, а сервер забывает сегменты.

Состояние живёт в одном процессе. Если бэкенд когда-нибудь запустят в нескольких экземплярах,
зрителя и узел нужно будет вести на один и тот же (см. DEPLOYMENT.md).
"""

import threading
import time
from collections import deque
from dataclasses import dataclass

WATCH_TTL_SEC = 30.0  # столько секунд после последнего «я смотрю» камера считается нужной
KEEP_SEGMENTS = 12  # сколько последних сегментов хранить на камеру
MAX_SEGMENT_BYTES = 8 * 1024 * 1024  # сегмент больше - ошибка узла или не тот поток
STALE_SEGMENT_SEC = 20.0  # свежий сегмент старше этого - поток считается остановленным
PLAYLIST_WINDOW = 6  # сколько последних сегментов отдавать плееру


@dataclass
class Segment:
    seq: int
    duration: float
    data: bytes
    received: float
    discontinuity: bool = False
    audio: bool | None = None  # есть ли звук в потоке (None - узел не сказал)


class LiveRelay:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._watching: dict[str, float] = {}  # camera_code -> время последнего «я смотрю»
        self._segments: dict[str, deque[Segment]] = {}
        self._next_seq: dict[str, int] = {}

    # ---- зрители -------------------------------------------------------------

    def watch(self, camera_code: str, now: float | None = None) -> None:
        with self._lock:
            self._watching[camera_code] = now if now is not None else time.monotonic()

    def wanted(self, now: float | None = None) -> list[str]:
        """Коды камер, которые кто-то смотрит; остальные забываем вместе с их сегментами."""
        now = now if now is not None else time.monotonic()
        with self._lock:
            for code in [c for c, t in self._watching.items() if now - t > WATCH_TTL_SEC]:
                del self._watching[code]
                self._segments.pop(code, None)
            return sorted(self._watching)

    # ---- сегменты от узла -------------------------------------------------------

    def add_segment(
        self,
        camera_code: str,
        data: bytes,
        duration: float,
        *,
        discontinuity: bool = False,
        audio: bool | None = None,
        now: float | None = None,
    ) -> int | None:
        """Кладёт сегмент; None, если камеру никто не смотрит (узел ещё не остановился)."""
        now = now if now is not None else time.monotonic()
        with self._lock:
            seen = self._watching.get(camera_code)
            if seen is None or now - seen > WATCH_TTL_SEC:
                return None
            seq = self._next_seq.get(camera_code, 0)
            self._next_seq[camera_code] = seq + 1
            queue = self._segments.setdefault(camera_code, deque(maxlen=KEEP_SEGMENTS))
            queue.append(Segment(seq, duration, data, now, discontinuity, audio))
            return seq

    def ready(self, camera_code: str, now: float | None = None) -> bool:
        """Есть свежее видео: плеер может начинать."""
        now = now if now is not None else time.monotonic()
        with self._lock:
            queue = self._segments.get(camera_code)
            return bool(queue) and now - queue[-1].received <= STALE_SEGMENT_SEC

    def audio(self, camera_code: str) -> bool | None:
        """Есть ли звук в последнем присланном сегменте; None - сегментов нет или узел не сказал."""
        with self._lock:
            queue = self._segments.get(camera_code)
            return queue[-1].audio if queue else None

    def segment(self, camera_code: str, seq: int) -> bytes | None:
        with self._lock:
            for item in self._segments.get(camera_code, ()):
                if item.seq == seq:
                    return item.data
        return None

    def playlist(self, camera_code: str, now: float | None = None) -> str | None:
        """Живой плейлист HLS (последние PLAYLIST_WINDOW сегментов); None - видео пока нет."""
        if not self.ready(camera_code, now):
            return None
        with self._lock:
            items = list(self._segments[camera_code])[-PLAYLIST_WINDOW:]
        target = max(1, int(max(item.duration for item in items) + 0.999))
        lines = [
            "#EXTM3U",
            "#EXT-X-VERSION:3",
            f"#EXT-X-TARGETDURATION:{target}",
            f"#EXT-X-MEDIA-SEQUENCE:{items[0].seq}",
        ]
        for item in items:
            if item.discontinuity:
                lines.append("#EXT-X-DISCONTINUITY")
            lines.append(f"#EXTINF:{item.duration:.3f},")
            lines.append(f"seg/{item.seq}.ts")
        return "\n".join(lines) + "\n"

    def reset(self) -> None:
        with self._lock:
            self._watching.clear()
            self._segments.clear()
            self._next_seq.clear()


relay = LiveRelay()
