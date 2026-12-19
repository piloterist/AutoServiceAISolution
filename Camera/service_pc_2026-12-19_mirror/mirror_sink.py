"""Двойная запись узла: всё, что можно слать сразу в два места, идёт и в облако, и в локальное зеркало.

Включается переменными в .env узла (без них модуль ничего не делает, узел работает как раньше):
  ESP_LOCAL_STORAGE_DIR    - папка локального хранилища (C:\\ESP\\storage): кадры событий пишутся туда
                             сразу после доставки события в облако, под тем же путём, что на Яндекс.Диске
                             (Bays/<бокс>/<событие>.jpg);
  ESP_MIRROR_BACKEND_URL   - адрес локального бэкенда зеркала (http://localhost:8000);
  ESP_MIRROR_API_TOKEN     - его токен: свежий кадр бокса и живое видео идут туда напрямую.

Любой сбой здесь только пишется в журнал, но никогда не мешает основной отправке в облако.
"""

import base64
import os
import tempfile
import time
from pathlib import Path

import httpx

ERROR_LOG_EVERY_SEC = 600.0  # не засорять журнал, если зеркало выключено


class MirrorSink:
    def __init__(self, log=print, environ=None):
        env = os.environ if environ is None else environ
        self.log = log
        storage = (env.get("ESP_LOCAL_STORAGE_DIR") or "").strip()
        self.storage_dir = Path(storage) if storage else None
        self.url = (env.get("ESP_MIRROR_BACKEND_URL") or "").strip().rstrip("/") or None
        self.token = (env.get("ESP_MIRROR_API_TOKEN") or "").strip() or None
        self._last_error = 0.0

    @property
    def backend_enabled(self) -> bool:
        return bool(self.url and self.token)

    def client(self, timeout: float = 5.0) -> httpx.Client:
        """Клиент к локальному зеркалу (trust_env=False: системные прокси не нужны для localhost)."""
        return httpx.Client(
            base_url=self.url, headers={"Authorization": f"Bearer {self.token}"}, timeout=timeout, trust_env=False
        )

    def _warn(self, text: str) -> None:
        now = time.monotonic()
        if now - self._last_error >= ERROR_LOG_EVERY_SEC:
            self._last_error = now
            self.log(text)

    def save_snapshot(self, bay_id: str, event_id: str, snapshot_base64: str | None) -> bool:
        """Кадр события -> <хранилище>/Bays/<бокс>/<событие>.jpg (как путь на Яндекс.Диске). Уже лежащий
        файл не трогаем. False - не записан (хранилище не задано, нет кадра, сбой диска)."""
        if self.storage_dir is None or not snapshot_base64 or not bay_id or not event_id:
            return False
        target = self.storage_dir / "Bays" / str(bay_id) / f"{event_id}.jpg"
        try:
            if target.exists():
                return True
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".part-")
            with os.fdopen(fd, "wb") as handle:
                handle.write(base64.b64decode(snapshot_base64))
            os.replace(tmp_name, target)
        except (OSError, ValueError) as exc:
            self._warn(f"локальное хранилище: кадр {event_id} не записан ({type(exc).__name__}: {exc})")
            return False
        return True

    def post_heartbeat(self, camera_code: str, camera_ok: bool) -> None:
        """Сигнал «узел жив» - и в зеркало: его база обновляется раз в 10 минут, и без этого страница
        зеркала показывала бы устаревшее «узел не на связи»."""
        if not self.backend_enabled or not camera_code:
            return
        try:
            with self.client() as client:
                client.post(
                    "/api/v1/bays/heartbeat", json={"camera_code": camera_code, "camera_ok": camera_ok}
                ).raise_for_status()
        except (httpx.HTTPError, OSError) as exc:
            self._warn(f"зеркало: сигнал узла не отправлен ({type(exc).__name__})")

    def post_latest_frame(self, bay_id: str, jpeg: bytes) -> None:
        """Свежий кадр бокса - и в зеркало (там страница «Боксы» показывает его без задержки)."""
        if not self.backend_enabled or not bay_id:
            return
        try:
            with self.client() as client:
                client.post(
                    f"/api/v1/bays/{bay_id}/latest-frame",
                    json={"snapshot_base64": base64.b64encode(jpeg).decode()},
                ).raise_for_status()
        except (httpx.HTTPError, OSError) as exc:
            self._warn(f"зеркало: свежий кадр не отправлен ({type(exc).__name__})")
