"""Видеоархив: запросы браузера к узлу камер (product ask, 2026-12-27).

Запись камер лежит на ПК узла (сегменты по ~10 секунд, 10 дней), в облако она не заливается. Когда
пользователь смотрит архив, бэкенд кладёт запросы в очередь («дай плейлист за день», «дай сегмент»,
«сохрани клип»), узел раз в секунду забирает их, отвечает, а бэкенд ждёт ответа и отдаёт его
браузеру. Принесённые сегменты хранятся в кэше (последние несколько сотен МБ), поэтому повторный
просмотр и перемотка назад быстрые; следующие сегменты подкачиваются заранее.

Состояние живёт в одном процессе - как и у живого видео (services/live_relay.py).
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field

REQUEST_TTL_SEC = 90.0  # запрос, которого никто не забрал/не ответил за это время, пропадает
CACHE_MAX_BYTES = 300 * 1024 * 1024
PLAYLIST_TTL_SEC = 20.0
PREFETCH_SEGMENTS = 6
NODE_SEEN_TTL_SEC = 15.0  # узел считается на связи, если опрашивал очередь не раньше

KIND_DAYS = "days"
KIND_OVERVIEW = "overview"
KIND_PLAYLIST = "playlist"
KIND_SEGMENT = "segment"
KIND_CLIP_SAVE = "clip_save"
KIND_CLIP_DELETE = "clip_delete"


@dataclass
class ArchiveRequest:
    camera_code: str
    kind: str
    params: dict
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created: float = field(default_factory=time.monotonic)
    taken: bool = False
    done: threading.Event = field(default_factory=threading.Event)
    ok: bool = False
    result: dict | None = None
    data: bytes | None = None
    error: str | None = None


class ArchiveRelay:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: dict[str, ArchiveRequest] = {}
        self._cache: OrderedDict[tuple, bytes] = OrderedDict()
        self._cache_bytes = 0
        self._playlists: dict[tuple, tuple[float, str, list[str]]] = {}
        self._inflight: dict[tuple, ArchiveRequest] = {}
        self._node_seen = 0.0

    # ---- узел --------------------------------------------------------------------------

    def pending(self, now: float | None = None) -> list[ArchiveRequest]:
        """Запросы, которые узел ещё не забирал (помечаются забранными)."""
        now = now if now is not None else time.monotonic()
        with self._lock:
            self._node_seen = now
            for request_id in [
                key for key, r in self._requests.items() if now - r.created > REQUEST_TTL_SEC
            ]:
                request = self._requests.pop(request_id)
                request.error = "узел не ответил вовремя"
                request.done.set()
            fresh = [r for r in self._requests.values() if not r.taken]
            for request in fresh:
                request.taken = True
            return fresh

    def complete(
        self,
        request_id: str,
        *,
        ok: bool,
        result: dict | None = None,
        data: bytes | None = None,
        error: str | None = None,
    ) -> ArchiveRequest | None:
        """Ответ узла; возвращает запрос (чтобы вызвавший мог обновить, например, запись клипа)."""
        with self._lock:
            request = self._requests.pop(request_id, None)
        if request is None:
            return None
        request.ok, request.result, request.data, request.error = ok, result, data, error
        if ok and request.kind == KIND_SEGMENT and data is not None:
            self._cache_put(self._segment_key(request.camera_code, request.params), data)
        request.done.set()
        return request

    def node_online(self, now: float | None = None) -> bool:
        now = now if now is not None else time.monotonic()
        with self._lock:
            return now - self._node_seen < NODE_SEEN_TTL_SEC

    # ---- браузер -----------------------------------------------------------------------

    def submit(self, camera_code: str, kind: str, params: dict | None = None) -> ArchiveRequest:
        request = ArchiveRequest(camera_code=camera_code, kind=kind, params=params or {})
        with self._lock:
            self._requests[request.id] = request
        return request

    def ask(
        self, camera_code: str, kind: str, params: dict | None = None, timeout: float = 20.0
    ) -> ArchiveRequest:
        """Запрос узлу и ожидание ответа (ok=False и error - узел не ответил или отказал)."""
        request = self.submit(camera_code, kind, params)
        if not request.done.wait(timeout):
            with self._lock:
                self._requests.pop(request.id, None)
            request.error = request.error or "узел камер не ответил (выключен или нет связи)"
        return request

    # ---- плейлисты и сегменты --------------------------------------------------------------

    @staticmethod
    def _segment_key(camera_code: str, params: dict) -> tuple:
        return (camera_code, params.get("clip") or "", str(params.get("name")))

    def playlist(self, camera_code: str, params: dict, now: float | None = None) -> str | None:
        """Плейлист (текст HLS) от узла; одинаковый запрос в течение PLAYLIST_TTL_SEC - из кэша."""
        now = now if now is not None else time.monotonic()
        key = (camera_code, tuple(sorted((k, str(v)) for k, v in params.items())))
        with self._lock:
            cached = self._playlists.get(key)
            if cached is not None and now - cached[0] < PLAYLIST_TTL_SEC:
                return cached[1]
        request = self.ask(camera_code, KIND_PLAYLIST, params, timeout=25.0)
        if not request.ok or not request.result:
            return None
        text = str(request.result.get("text", ""))
        names = [
            line.rsplit("/", 1)[-1].removesuffix(".ts")
            for line in text.splitlines()
            if line and not line.startswith("#")
        ]
        with self._lock:
            self._playlists[key] = (now, text, names)
            for old in [k for k, v in self._playlists.items() if now - v[0] > 600]:
                del self._playlists[old]
        return text

    def _playlist_names(self, camera_code: str, clip: str) -> list[list[str]]:
        with self._lock:
            return [
                value[2]
                for key, value in self._playlists.items()
                if key[0] == camera_code and dict(key[1]).get("clip", "") == clip
            ]

    def segment(
        self, camera_code: str, name: str, clip: str = "", timeout: float = 30.0
    ) -> bytes | None:
        """Сегмент: из кэша или от узла; заодно заказываются следующие за ним по плейлисту."""
        params = {"name": name, "clip": clip}
        key = self._segment_key(camera_code, params)
        data = self._cache_get(key)
        self._prefetch(camera_code, name, clip)
        if data is not None:
            return data
        request = self._inflight_request(camera_code, key, params)
        if not request.done.wait(timeout):
            return None
        return self._cache_get(key) if request.ok else None

    def _inflight_request(self, camera_code: str, key: tuple, params: dict) -> ArchiveRequest:
        with self._lock:
            existing = self._inflight.get(key)
            if existing is not None and not existing.done.is_set():
                return existing
        request = self.submit(camera_code, KIND_SEGMENT, params)
        with self._lock:
            self._inflight[key] = request
        return request

    def _prefetch(self, camera_code: str, name: str, clip: str) -> None:
        for names in self._playlist_names(camera_code, clip):
            if name not in names:
                continue
            start = names.index(name) + 1
            for upcoming in names[start : start + PREFETCH_SEGMENTS]:
                params = {"name": upcoming, "clip": clip}
                key = self._segment_key(camera_code, params)
                if self._cache_get(key, touch=False) is None:
                    self._inflight_request(camera_code, key, params)
            return

    # ---- кэш сегментов ---------------------------------------------------------------------

    def _cache_get(self, key: tuple, touch: bool = True) -> bytes | None:
        with self._lock:
            data = self._cache.get(key)
            if data is not None and touch:
                self._cache.move_to_end(key)
            return data

    def _cache_put(self, key: tuple, data: bytes) -> None:
        with self._lock:
            old = self._cache.pop(key, None)
            if old is not None:
                self._cache_bytes -= len(old)
            self._cache[key] = data
            self._cache_bytes += len(data)
            while self._cache_bytes > CACHE_MAX_BYTES and self._cache:
                _, dropped = self._cache.popitem(last=False)
                self._cache_bytes -= len(dropped)
            for done_key in [k for k, r in self._inflight.items() if r.done.is_set()]:
                if done_key != key:
                    del self._inflight[done_key]


relay = ArchiveRelay()
