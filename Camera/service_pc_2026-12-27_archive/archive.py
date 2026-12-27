"""Видеоархив: запись второго потока камер на диск узла и ответы серверу (product ask, 2026-12-27).

Что делает (включается секцией [archive] в bays.toml, по умолчанию выключено):

1. Для каждой камеры ffmpeg пишет второй поток (/stream2) БЕЗ перекодирования и БЕЗ звука сегментами
   по ~10 секунд: <папка>\\<камера>\\<ГГГГ-ММ-ДД>\\<ЧЧММСС>.ts (время узла). Пишется только в окне
   from-to (по умолчанию 08:00-22:00), вне окна ffmpeg не запускается. Если камера отдаёт H.265
   (браузер его не играет) - ffmpeg перезапускается с перекодированием в H.264.
2. Раз в несколько минут стирается всё старше keep_days дней, а если папка выросла больше max_gb -
   самое старое. Папка клипов (<папка>\\clips) не очищается никогда.
3. Узел раз в секунду спрашивает сервер, не смотрит ли кто архив, и отвечает: какие дни есть, куски
   записи дня, плейлист HLS за отрезок, нужный сегмент, «сохрани клип» (копия сегментов в папку клипов).

В облако запись сама не уходит: сервер просит только то, что смотрят.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

import httpx

SEGMENT_SEC = 10
MAX_SEGMENT_GAP = 15.0  # между началами соседних сегментов больше - разрыв записи
CLEAN_EVERY_SEC = 600
POLL_SEC = 1.0
RESTART_PAUSE_SEC = 10.0
START_GRACE_SEC = 30.0
HEVC_MARKERS = ("Video: hevc", "Video: h265")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SEG = re.compile(r"^(\d{2})(\d{2})(\d{2})\.ts$")


@dataclass
class ArchiveConfig:
    enabled: bool = False
    directory: Path = Path("archive")
    start: dtime = dtime(8, 0)
    end: dtime = dtime(22, 0)
    keep_days: int = 10
    max_gb: float = 300.0
    stream_path: str = "/stream2"

    @classmethod
    def from_toml(cls, section: dict, base: Path) -> ArchiveConfig:
        def clock(value: str, default: dtime) -> dtime:
            try:
                hours, minutes = str(value).split(":")
                return dtime(int(hours), int(minutes))
            except ValueError:
                return default

        directory = Path(section.get("dir", "archive"))
        return cls(
            enabled=bool(section.get("enabled", False)),
            directory=directory if directory.is_absolute() else base / directory,
            start=clock(section.get("from", "08:00"), dtime(8, 0)),
            end=clock(section.get("to", "22:00"), dtime(22, 0)),
            keep_days=int(section.get("keep_days", 10)),
            max_gb=float(section.get("max_gb", 300)),
            stream_path=str(section.get("stream_path", "/stream2")),
        )

    @property
    def clips_dir(self) -> Path:
        return self.directory / "clips"


# ---- время и файлы ----------------------------------------------------------------------------


def in_window(moment: datetime, start: dtime, end: dtime) -> bool:
    return start <= moment.time() < end


def segment_epoch(day: str, name: str) -> int | None:
    """Файл <ЧЧММСС>.ts в папке дня -> секунды Unix (по времени узла); не сегмент - None."""
    match = _SEG.match(name)
    if not match or not _DAY.match(day):
        return None
    hours, minutes, seconds = (int(part) for part in match.groups())
    try:
        moment = datetime.fromisoformat(day).replace(hour=hours, minute=minutes, second=seconds)
    except ValueError:
        return None
    return int(moment.timestamp())


def segment_path(camera_dir: Path, epoch: int) -> Path:
    moment = datetime.fromtimestamp(epoch)
    return camera_dir / moment.strftime("%Y-%m-%d") / moment.strftime("%H%M%S.ts")


def list_segments(camera_dir: Path, first_day: date, last_day: date) -> list[tuple[int, Path]]:
    """Сегменты за дни [first_day, last_day] по возрастанию времени."""
    found: list[tuple[int, Path]] = []
    day = first_day
    while day <= last_day:
        folder = camera_dir / day.isoformat()
        if folder.is_dir():
            for entry in os.scandir(folder):
                epoch = segment_epoch(day.isoformat(), entry.name)
                if epoch is not None:
                    found.append((epoch, Path(entry.path)))
        day += timedelta(days=1)
    found.sort()
    return found


def durations(epochs: list[int]) -> list[tuple[int, float, bool]]:
    """[(начало, длительность, разрыв_перед_ним)]: длительность - до начала следующего; после
    разрыва записи (дальше MAX_SEGMENT_GAP) сегмент считается обычным и перед ним ставится метка."""
    result: list[tuple[int, float, bool]] = []
    for index, epoch in enumerate(epochs):
        following = epochs[index + 1] - epoch if index + 1 < len(epochs) else None
        gap_before = index == 0 or epoch - epochs[index - 1] > MAX_SEGMENT_GAP
        if following is None or following > MAX_SEGMENT_GAP:
            duration = float(SEGMENT_SEC)
        else:
            duration = float(following)
        result.append((epoch, duration, gap_before))
    return result


def select_range(segments: list[tuple[int, Path]], first: int, last: int) -> list[tuple[int, Path]]:
    """Сегменты, которые пересекают отрезок [first, last): сегмент, начавшийся чуть раньше, но
    захвативший начало отрезка, тоже нужен (плеер начнёт с него)."""
    timing = {epoch: duration for epoch, duration, _ in durations([e for e, _ in segments])}
    return [(e, p) for e, p in segments if e + timing[e] > first and e < last]


def ranges_of(epochs: list[int]) -> list[tuple[int, int]]:
    """Непрерывные куски записи: [(начало, конец)] в секундах Unix."""
    result: list[tuple[int, int]] = []
    for epoch, duration, gap_before in durations(epochs):
        if gap_before or not result:
            result.append((epoch, epoch + int(round(duration))))
        else:
            result[-1] = (result[-1][0], epoch + int(round(duration)))
    return result


def build_playlist(epochs: list[int]) -> str:
    """Плейлист HLS (VOD) из сегментов; adress сегмента - seg/<секунды>.ts (относительно плейлиста)."""
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{int(MAX_SEGMENT_GAP) + 1}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:VOD",
    ]
    for index, (epoch, duration, gap_before) in enumerate(durations(epochs)):
        if gap_before:
            if index:
                lines.append("#EXT-X-DISCONTINUITY")
            stamp = datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="milliseconds")
            lines.append(f"#EXT-X-PROGRAM-DATE-TIME:{stamp}")
        lines.append(f"#EXTINF:{duration:.3f},")
        lines.append(f"seg/{epoch}.ts")
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


# ---- запись ---------------------------------------------------------------------------------------


class Recorder(threading.Thread):
    """Один ffmpeg на камеру: пишет сегменты, пока идёт окно записи."""

    def __init__(
        self,
        camera: dict,
        config: ArchiveConfig,
        ffmpeg: str,
        log: Callable[[str], None],
        input_args: list[str] | None = None,
    ):
        super().__init__(name=f"archive-{camera['id']}", daemon=True)
        self.camera = camera
        self.config = config
        self.ffmpeg = ffmpeg
        self.log = log
        self.input_args = input_args  # для проверок: свой источник вместо RTSP камеры
        self.stop_event = threading.Event()
        self.camera_dir = config.directory / camera["id"]
        self.transcode = bool(camera.get("live_transcode", False))
        self._hevc = False
        self._proc: subprocess.Popen | None = None

    def stop(self) -> None:
        self.stop_event.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.kill()

    def _input(self) -> list[str]:
        if self.input_args is not None:
            return self.input_args
        from stream_check import build_url, get_password  # тяжёлые модули - только когда нужны

        cam = self.camera
        path = cam.get("archive_stream_path") or self.config.stream_path
        url = build_url(
            cam["ip"], str(cam["rtsp_port"]), cam["user"], get_password(cam["user"]), path, mask=False
        )
        return ["-rtsp_transport", "tcp", "-i", url]

    def command(self) -> list[str]:
        from live_stream import TRANSCODE_ARGS  # параметры перекодирования те же, что у живого видео

        codec = TRANSCODE_ARGS if self.transcode else ["-c:v", "copy"]
        pattern = (self.camera_dir / "%Y-%m-%d" / "%H%M%S.ts").as_posix()  # слэши: так ffmpeg на Windows создаёт папки
        return [
            self.ffmpeg, "-hide_banner", "-loglevel", "info", "-nostdin",
            *self._input(), "-map", "0:v:0", *codec, "-an",
            "-f", "segment", "-segment_time", str(SEGMENT_SEC), "-segment_atclocktime", "1",
            "-segment_format", "mpegts", "-strftime", "1", "-strftime_mkdir", "1", pattern,
        ]  # fmt: skip

    def _watch_stderr(self, proc: subprocess.Popen) -> None:
        for raw in proc.stderr or ():
            line = raw.decode("utf-8", "replace")
            if any(marker in line for marker in HEVC_MARKERS) and not self.transcode:
                self._hevc = True
                proc.kill()  # браузер H.265 не сыграет: перезапуск с перекодированием

    def run(self) -> None:
        code = self.camera["id"]
        while not self.stop_event.is_set():
            if not in_window(datetime.now(), self.config.start, self.config.end):
                self.stop_event.wait(30)
                continue
            try:
                self._run_once()
            except Exception as exc:  # noqa: BLE001 - запись не должна падать молча и насовсем
                self.log(f"{code}: архив: {type(exc).__name__}: {exc}")
            if self._hevc and not self.transcode:
                self.transcode = True
                self.log(f"{code}: архив: поток в H.265 - запись с перекодированием в H.264")
                continue
            self.stop_event.wait(RESTART_PAUSE_SEC)

    def _run_once(self) -> None:
        code = self.camera["id"]
        # ffmpeg не создаёт папку дня для самого первого сегмента: готовим сегодня и завтра сами.
        for offset in (0, 1):
            day = date.today() + timedelta(days=offset)
            (self.camera_dir / day.isoformat()).mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(
            self.command(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
        self._proc = proc
        threading.Thread(target=self._watch_stderr, args=(proc,), daemon=True).start()
        started = time.monotonic()
        self.log(f"{code}: архив: запись пошла")
        try:
            while not self.stop_event.is_set() and proc.poll() is None:
                if not in_window(datetime.now(), self.config.start, self.config.end):
                    self.log(f"{code}: архив: окно записи закончилось")
                    break
                time.sleep(2)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
        if time.monotonic() - started < START_GRACE_SEC and not self._hevc:
            self.log(f"{code}: архив: камера не отдала поток (запись остановилась сразу)")


def clean_archive(config: ArchiveConfig, camera_ids: list[str], today: date | None = None) -> int:
    """Удаляет записи старше keep_days и самое старое сверх max_gb. Папку клипов не трогает.
    Возвращает число удалённых файлов."""
    today = today or date.today()
    removed = 0
    oldest_kept = today - timedelta(days=config.keep_days)
    for camera_id in camera_ids:
        camera_dir = config.directory / camera_id
        if not camera_dir.is_dir():
            continue
        for folder in camera_dir.iterdir():
            if folder.is_dir() and _DAY.match(folder.name) and date.fromisoformat(folder.name) < oldest_kept:
                removed += sum(1 for _ in folder.glob("*.ts"))
                shutil.rmtree(folder, ignore_errors=True)
    limit = int(config.max_gb * 1024**3)
    files: list[tuple[int, Path, int]] = []
    total = 0
    for camera_id in camera_ids:
        camera_dir = config.directory / camera_id
        if not camera_dir.is_dir():
            continue
        for folder in camera_dir.iterdir():
            if not (folder.is_dir() and _DAY.match(folder.name)):
                continue
            for entry in os.scandir(folder):
                epoch = segment_epoch(folder.name, entry.name)
                if epoch is not None:
                    size = entry.stat().st_size
                    files.append((epoch, Path(entry.path), size))
                    total += size
    if total > limit:
        files.sort()
        target = int(limit * 0.95)
        for _, path, size in files:
            if total <= target:
                break
            try:
                path.unlink()
            except OSError:
                continue
            total -= size
            removed += 1
    return removed


# ---- ответы серверу -------------------------------------------------------------------------


class ArchiveService(threading.Thread):
    """Опрашивает сервер и отвечает на запросы просмотра и сохранения клипов."""

    def __init__(
        self,
        cameras: dict[str, dict],
        config: ArchiveConfig,
        client_factory: Callable[[], httpx.Client],
        log: Callable[[str], None],
    ):
        super().__init__(name="archive-service", daemon=True)
        self.cameras = cameras
        self.config = config
        self.client_factory = client_factory
        self.log = log
        self.stop_event = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="archive-req")

    def stop(self) -> None:
        self.stop_event.set()

    # --- обработчики запросов (чистые функции от запроса к ответу) ---

    def camera_dir(self, camera_code: str) -> Path:
        return self.config.directory / camera_code

    def days(self, camera_code: str) -> dict:
        folder = self.camera_dir(camera_code)
        names = (
            sorted(
                (p.name for p in folder.iterdir() if p.is_dir() and _DAY.match(p.name)), reverse=True
            )
            if folder.is_dir()
            else []
        )
        return {"days": [name for name in names if any((folder / name).glob("*.ts"))]}

    def overview(self, camera_code: str, day: str) -> dict:
        when = date.fromisoformat(day)
        epochs = [e for e, _ in list_segments(self.camera_dir(camera_code), when, when)]
        return {"ranges": [list(r) for r in ranges_of(epochs)]}

    def clip_folder(self, clip_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", clip_id):
            raise ValueError("некорректный номер клипа")
        return self.config.clips_dir / clip_id

    def playlist(self, camera_code: str, params: dict) -> dict:
        clip = params.get("clip")
        if clip:
            folder = self.clip_folder(str(clip))
            epochs = sorted(int(p.stem) for p in folder.glob("*.ts") if p.stem.isdigit())
        else:
            first, last = int(params["from_ts"]), int(params["to_ts"])
            segments = list_segments(
                self.camera_dir(camera_code),
                datetime.fromtimestamp(first).date(),
                datetime.fromtimestamp(last).date(),
            )
            epochs = [e for e, _ in select_range(segments, first, last)]
        if not epochs:
            raise FileNotFoundError("в этом отрезке записи нет")
        return {"text": build_playlist(epochs)}

    def segment_file(self, camera_code: str, params: dict) -> Path:
        name = str(params["name"])
        if not name.isdigit():
            raise ValueError("некорректный сегмент")
        clip = params.get("clip")
        path = (
            self.clip_folder(str(clip)) / f"{name}.ts"
            if clip
            else segment_path(self.camera_dir(camera_code), int(name))
        )
        if not path.is_file():
            raise FileNotFoundError("сегмента нет на диске")
        return path

    def save_clip(self, camera_code: str, params: dict) -> dict:
        """Копия сегментов отрезка в папку клипов (её очистка архива не трогает)."""
        first, last = int(params["from_ts"]), int(params["to_ts"])
        segments = select_range(
            list_segments(
                self.camera_dir(camera_code),
                datetime.fromtimestamp(first).date(),
                datetime.fromtimestamp(last).date(),
            ),
            first,
            last,
        )
        if not segments:
            raise FileNotFoundError("в этом отрезке записи нет")
        folder = self.clip_folder(str(params["clip_id"]))
        folder.mkdir(parents=True, exist_ok=True)
        size = 0
        for epoch, path in segments:
            target = folder / f"{epoch}.ts"
            shutil.copyfile(path, target)
            size += target.stat().st_size
        return {"size_bytes": size, "segments": len(segments)}

    def delete_clip(self, params: dict) -> dict:
        shutil.rmtree(self.clip_folder(str(params["clip_id"])), ignore_errors=True)
        return {}

    # --- обмен с сервером ---

    def handle(self, client: httpx.Client, request: dict) -> None:
        request_id, kind = request["id"], request["kind"]
        code, params = request["camera_code"], request.get("params") or {}
        try:
            if kind == "days":
                result = self.days(code)
            elif kind == "overview":
                result = self.overview(code, str(params["date"]))
            elif kind == "playlist":
                result = self.playlist(code, params)
            elif kind == "segment":
                data = self.segment_file(code, params).read_bytes()
                client.post(
                    f"/api/v1/bays/archive/requests/{request_id}/segment",
                    content=data,
                    headers={"Content-Type": "video/mp2t"},
                    timeout=60.0,
                ).raise_for_status()
                return
            elif kind == "clip_save":
                result = self.save_clip(code, params)
                self.log(f"{code}: архив: клип сохранён ({result['segments']} сегм., {result['size_bytes'] // 1024} КБ)")
            elif kind == "clip_delete":
                result = self.delete_clip(params)
            else:
                raise ValueError(f"неизвестный запрос {kind}")
            body = {"ok": True, "result": result}
        except Exception as exc:  # noqa: BLE001 - ответ «не вышло» важнее, чем упавший поток
            body = {"ok": False, "error": str(exc)[:300] or type(exc).__name__}
        client.post(f"/api/v1/bays/archive/requests/{request_id}/result", json=body).raise_for_status()

    def _safe_handle(self, request: dict) -> None:
        try:
            with self.client_factory() as client:
                self.handle(client, request)
        except (httpx.HTTPError, OSError) as exc:
            self.log(f"архив: не удалось ответить на запрос {request.get('kind')}: {exc}")

    def run(self) -> None:
        failures = 0
        with self.client_factory() as client:
            while not self.stop_event.is_set():
                try:
                    response = client.get("/api/v1/bays/archive/pending")
                    response.raise_for_status()
                    for request in response.json()["requests"]:
                        if request["camera_code"] in self.cameras:
                            self.pool.submit(self._safe_handle, request)
                    if failures:
                        self.log("архив: связь с сервером восстановлена")
                        failures = 0
                except (httpx.HTTPError, OSError, ValueError) as exc:
                    failures += 1
                    if failures in (1, 30) or failures % 600 == 0:
                        self.log(f"архив: нет связи с сервером: {exc}")
                self.stop_event.wait(POLL_SEC)


class ArchiveManager:
    """Всё вместе: рекордеры камер, очистка, ответы серверу."""

    def __init__(
        self,
        config: ArchiveConfig,
        cameras: dict[str, dict],
        ffmpeg: str,
        client_factory: Callable[[], httpx.Client],
        log: Callable[[str], None],
    ):
        self.config = config
        self.log = log
        self.camera_ids = [c for c, cam in cameras.items() if cam.get("archive", True)]
        self.recorders = [Recorder(cameras[c], config, ffmpeg, log) for c in self.camera_ids]
        self.service = ArchiveService(
            {c: cameras[c] for c in self.camera_ids}, config, client_factory, log
        )
        self.stop_event = threading.Event()

    def _clean_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                removed = clean_archive(self.config, self.camera_ids)
                if removed:
                    self.log(f"архив: удалено старых сегментов: {removed}")
            except OSError as exc:
                self.log(f"архив: очистка не удалась: {exc}")
            self.stop_event.wait(CLEAN_EVERY_SEC)

    def start(self) -> None:
        self.config.directory.mkdir(parents=True, exist_ok=True)
        self.config.clips_dir.mkdir(parents=True, exist_ok=True)
        self.log(
            f"архив: запись {self.config.start:%H:%M}-{self.config.end:%H:%M}, камеры "
            f"{', '.join(self.camera_ids)}, папка {self.config.directory}, "
            f"хранить {self.config.keep_days} дн. и не больше {self.config.max_gb:g} ГБ"
        )
        for recorder in self.recorders:
            recorder.start()
        threading.Thread(target=self._clean_loop, name="archive-clean", daemon=True).start()
        self.service.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.service.stop()
        for recorder in self.recorders:
            recorder.stop()


def start_archive(
    section: dict,
    cameras: dict[str, dict],
    app_dir: Path,
    client_factory: Callable[[], httpx.Client],
    log: Callable[[str], None],
) -> ArchiveManager | None:
    """Запускает архив, если он включён в bays.toml ([archive] enabled = true)."""
    config = ArchiveConfig.from_toml(section, app_dir)
    if not config.enabled:
        return None
    from live_stream import locate_ffmpeg

    ffmpeg = locate_ffmpeg(app_dir)
    if ffmpeg is None:
        log("архив: ffmpeg не найден (положите ffmpeg.exe в tools\\ffmpeg или задайте ESP_FFMPEG) - запись выключена")
        return None
    manager = ArchiveManager(config, cameras, ffmpeg, client_factory, log)
    manager.start()
    return manager
