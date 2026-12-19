"""Живое видео для страницы «Боксы»: узел режет второй поток камеры на сегменты HLS и шлёт их на сервер.

Работает только пока кто-то смотрит: site_node раз в несколько секунд спрашивает у бэкенда, какие
камеры нужны (`/api/v1/bays/live/wanted`), и вызывает LiveManager.update(коды). Для каждой нужной
камеры запускается свой ffmpeg:

    rtsp /stream2 (H.264) -> -c copy -> сегменты по ~1-2 с (.ts) -> POST на бэкенд

Видео не перекодируется (процессор не нагружается); звук камеры (G.711) переводится в AAC - это
копейки процессора. Если камера отдаёт H.265 - браузеры его не играют:
тогда ffmpeg перезапускается с перекодированием в H.264 (меньше кадр, умеренная нагрузка).
Основной поток /stream1 (детектор номеров) не трогается: камера отдаёт второй поток отдельным
соединением.

Нет ffmpeg - живое видео не работает, остальное - да. Ищем: переменная ESP_FFMPEG, tools\\ffmpeg\\
ffmpeg.exe рядом с приложением (так его ставит пакет записи клипов), PATH, WinGet.
"""

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx
from stream_check import build_url, find_ffmpeg, get_password

DEFAULT_LIVE_PATH = "/stream2"
SEGMENT_SEC = 1
UPLOAD_TIMEOUT = 10.0
POLL_PLAYLIST_SEC = 0.4
START_GRACE_SEC = 20.0  # столько ждём первый сегмент, потом считаем запуск неудачным
RESTART_PAUSE_SEC = 5.0
MAX_UPLOAD_BACKLOG = 4  # отстаём больше - пропускаем старые сегменты, видео должно быть «живым»
TRANSCODE_ARGS = [
    "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
    "-vf", "scale=-2:576", "-b:v", "900k", "-maxrate", "1200k", "-bufsize", "1800k",
    "-g", "25", "-sc_threshold", "0",
]  # fmt: skip
_EXTINF = re.compile(r"#EXTINF:([\d.]+)")
_AUDIO_STREAM = re.compile(r"Stream #0:\d+.*?: Audio: (\w+)")


def locate_ffmpeg(app_dir: Path) -> str | None:
    explicit = os.environ.get("ESP_FFMPEG")
    if explicit and Path(explicit).exists():
        return explicit
    for local in (app_dir.parent / "tools" / "ffmpeg" / "ffmpeg.exe", app_dir / "tools" / "ffmpeg" / "ffmpeg.exe"):
        if local.exists():
            return str(local)
    return find_ffmpeg()


def parse_playlist(text: str) -> list[tuple[str, float]]:
    """Сегменты локального плейлиста ffmpeg: [(имя файла, длительность)] по порядку."""
    result: list[tuple[str, float]] = []
    duration: float | None = None
    for line in text.splitlines():
        line = line.strip()
        match = _EXTINF.match(line)
        if match:
            duration = float(match.group(1))
        elif line and not line.startswith("#") and duration is not None:
            result.append((line, duration))
            duration = None
    return result


class LiveStream(threading.Thread):
    """Один ffmpeg + отправка его сегментов для одной камеры; останавливается через stop()."""

    def __init__(
        self,
        camera: dict,
        ffmpeg: str,
        client_factory: Callable[[], httpx.Client],
        log: Callable[[str], None],
        mirror_factory: Callable[[], httpx.Client] | None = None,
    ):
        super().__init__(name=f"live-{camera['id']}", daemon=True)
        self.camera = camera
        self.ffmpeg = ffmpeg
        self.client_factory = client_factory
        # Двойная запись: те же сегменты ещё и в локальное зеркало, пока там кто-то смотрит.
        self.mirror_factory = mirror_factory
        self.to_cloud = True
        self.to_mirror = False
        self.log = log
        self.stop_event = threading.Event()
        self.transcode = bool(camera.get("live_transcode", False))
        self._hevc = False
        self._in_input = True  # разбор вывода ffmpeg: пока идут описания входных потоков
        self._audio_codec: str | None = None  # кодек звука в потоке камеры (None - звука нет)
        self._reported = False
        self._proc: subprocess.Popen | None = None

    def stop(self) -> None:
        self.stop_event.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.kill()

    def _url(self) -> str:
        cam = self.camera
        path = cam.get("live_stream_path") or DEFAULT_LIVE_PATH
        return build_url(
            cam["ip"], str(cam["rtsp_port"]), cam["user"], get_password(cam["user"]), path, mask=False
        )

    def _command(self, workdir: Path) -> list[str]:
        codec = TRANSCODE_ARGS if self.transcode else ["-c:v", "copy"]
        return [
            self.ffmpeg, "-hide_banner", "-loglevel", "info", "-nostdin",
            "-rtsp_transport", "tcp", "-i", self._url(),
            "-map", "0:v:0", "-map", "0:a:0?", *codec, *self._audio_args(),
            "-f", "hls", "-hls_time", str(SEGMENT_SEC), "-hls_list_size", "6",
            "-hls_flags", "delete_segments+omit_endlist+independent_segments",
            "-hls_segment_filename", str(workdir / "seg_%05d.ts"), str(workdir / "index.m3u8"),
        ]  # fmt: skip

    def _audio_args(self) -> list[str]:
        """Звук камеры (встроенный микрофон, G.711): браузеры его не играют, поэтому в AAC. Если у
        потока звука нет (в камере выключен) - `-map 0:a:0?` его просто пропускает. Выключить:
        live_audio = false у камеры в bays.toml."""
        if not self.camera.get("live_audio", True):
            return ["-an"]
        return ["-c:a", "aac", "-ar", "16000", "-ac", "1", "-b:a", "32k"]

    def _scan_line(self, line: str) -> None:
        """Из вывода ffmpeg: есть ли в потоке камеры звук (по описанию входных потоков)."""
        if self._in_input:
            match = _AUDIO_STREAM.search(line)
            if match:
                self._audio_codec = match.group(1)
            if line.startswith("Output #0"):
                self._in_input = False
                if not self._reported:
                    self._reported = True
                    code = self.camera["id"]
                    if not self.camera.get("live_audio", True):
                        note = "звук выключен настройкой live_audio"
                    elif self._audio_codec:
                        note = f"звук есть ({self._audio_codec})"
                    else:
                        note = (
                            "в потоке камеры ЗВУКА НЕТ - в настройках камеры у этого потока "
                            "выберите тип «Видео и аудио»"
                        )
                    self.log(f"{code}: живое видео: {note}")

    def _watch_stderr(self, proc: subprocess.Popen) -> None:
        for raw in proc.stderr or ():
            line = raw.decode("utf-8", "replace")
            self._scan_line(line)
            if "Video: hevc" in line or "Video: h265" in line:
                self._hevc = True
                proc.kill()  # браузер H.265 не сыграет: перезапуск с перекодированием

    def run(self) -> None:
        code = self.camera["id"]
        first = True
        while not self.stop_event.is_set():
            workdir = Path(tempfile.mkdtemp(prefix=f"esp-live-{code}-"))
            try:
                self._run_once(workdir, first)
            except Exception as exc:  # noqa: BLE001 - поток живого видео не должен падать молча
                self.log(f"{code}: живое видео: {type(exc).__name__}: {exc}")
            finally:
                shutil.rmtree(workdir, ignore_errors=True)
            if self._hevc and not self.transcode:
                self.transcode = True
                self.log(f"{code}: второй поток в H.265 - живое видео с перекодированием в H.264")
                continue
            first = False
            self.stop_event.wait(RESTART_PAUSE_SEC)

    def _run_once(self, workdir: Path, first: bool) -> None:
        code = self.camera["id"]
        self._in_input, self._audio_codec = True, None  # новый запуск ffmpeg - разбор заново
        proc = subprocess.Popen(
            self._command(workdir), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
        self._proc = proc
        threading.Thread(target=self._watch_stderr, args=(proc,), daemon=True).start()
        started = time.monotonic()
        sent: set[str] = set()
        discontinuity = True  # первый сегмент после (пере)запуска ffmpeg - разрыв для плеера
        mirror_discontinuity = True
        got_any = False
        mirror_client = self.mirror_factory() if self.mirror_factory is not None else None
        try:
            with self.client_factory() as client:
                while not self.stop_event.is_set() and proc.poll() is None:
                    time.sleep(POLL_PLAYLIST_SEC)
                    try:
                        text = (workdir / "index.m3u8").read_text(encoding="utf-8")
                    except OSError:
                        text = ""
                    fresh = [(n, d) for n, d in parse_playlist(text) if n not in sent]
                    if len(fresh) > MAX_UPLOAD_BACKLOG:  # отстали: старое не нужно
                        sent.update(n for n, _ in fresh[:-MAX_UPLOAD_BACKLOG])
                        fresh = fresh[-MAX_UPLOAD_BACKLOG:]
                        discontinuity = True
                    for name, duration in fresh:
                        sent.add(name)
                        try:
                            data = (workdir / name).read_bytes()
                        except OSError:
                            continue
                        ok = False
                        if self.to_cloud:
                            ok = self._upload(client, code, data, duration, discontinuity)
                            discontinuity = not ok
                        else:
                            discontinuity = True  # облако снова попросит видео - начнём с разрыва
                        if mirror_client is not None and self.to_mirror:
                            sent_mirror = self._upload(mirror_client, code, data, duration, mirror_discontinuity)
                            mirror_discontinuity = not sent_mirror
                            ok = ok or sent_mirror
                        else:
                            mirror_discontinuity = True
                        got_any = got_any or ok
                    if not got_any and time.monotonic() - started > START_GRACE_SEC:
                        self.log(f"{code}: камера не отдала второй поток за {START_GRACE_SEC:.0f} с (путь {self.camera.get('live_stream_path') or DEFAULT_LIVE_PATH})")
                        break
        finally:
            if mirror_client is not None:
                mirror_client.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)
        if first and got_any:
            self.log(f"{code}: живое видео пошло")

    def _upload(self, client: httpx.Client, code: str, data: bytes, duration: float, discontinuity: bool) -> bool:
        try:
            response = client.post(
                f"/api/v1/bays/live/segments/{code}",
                params={
                    "duration": f"{duration:.3f}",
                    "discontinuity": "true" if discontinuity else "false",
                    "audio": "true" if self._audio_codec and self.camera.get("live_audio", True) else "false",
                },
                content=data,
                headers={"Content-Type": "video/mp2t"},
                timeout=UPLOAD_TIMEOUT,
            )
            response.raise_for_status()
            return True
        except (httpx.HTTPError, OSError):
            return False


class LiveManager:
    """Держит по одному LiveStream на нужную камеру; update() вызывают раз в несколько секунд."""

    def __init__(
        self,
        cameras: dict[str, dict],
        app_dir: Path,
        client_factory: Callable[[], httpx.Client],
        log: Callable[[str], None],
        mirror_factory: Callable[[], httpx.Client] | None = None,
    ):
        self.mirror_factory = mirror_factory
        self.cameras = cameras
        self.client_factory = client_factory
        self.log = log
        self.ffmpeg = locate_ffmpeg(app_dir)
        self.streams: dict[str, LiveStream] = {}
        self._warned = False

    def update(self, wanted_cloud: list[str], wanted_mirror: list[str] | None = None) -> None:
        """wanted_cloud - камеры, которые смотрят на рабочем сайте; wanted_mirror - на локальном зеркале.
        ffmpeg идёт, пока нужна хотя бы одной стороне, сегменты уходят только тем, кому нужны."""
        wanted_mirror = wanted_mirror or []
        wanted = list(dict.fromkeys([*wanted_cloud, *wanted_mirror]))
        if wanted and self.ffmpeg is None:
            if not self._warned:
                self._warned = True
                self.log("живое видео: ffmpeg не найден (положите ffmpeg.exe в tools\\ffmpeg или задайте ESP_FFMPEG)")
            return
        for code in list(self.streams):
            stream = self.streams[code]
            if code not in wanted or not stream.is_alive():
                stream.stop()
                del self.streams[code]
                if code not in wanted:
                    self.log(f"{code}: живое видео остановлено (никто не смотрит)")
        for code in wanted:
            camera = self.cameras.get(code)
            if camera is None or code in self.streams or self.ffmpeg is None:
                continue
            stream = LiveStream(camera, self.ffmpeg, self.client_factory, self.log, self.mirror_factory)
            self.streams[code] = stream
            self.log(f"{code}: живое видео запускается")
            stream.start()
        for code, stream in self.streams.items():
            stream.to_cloud = code in wanted_cloud
            stream.to_mirror = code in wanted_mirror

    def stop_all(self) -> None:
        for stream in self.streams.values():
            stream.stop()
        self.streams.clear()
