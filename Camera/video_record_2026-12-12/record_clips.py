"""Запись реальных заездов и выездов с камер боксов - для подбора порогов распознавания.

Зачем: пороги узла (размер номера в пикселях, число кадров, выезд «вдаль») подбирались на другом
месте, а не в боксах. Чтобы подогнать их по-настоящему, нужны живые записи именно этих камер в
момент заезда, выезда и спорных ситуаций.

Что делает (узел камер при этом не трогается и не перезапускается):
1. Для каждой камеры запускает ffmpeg: основной поток режется на короткие сегменты БЕЗ
   перекодирования (нагрузка на процессор минимальна). Сегменты хранятся во временной папке
   и сами стираются: старше --keep-min минут, и не больше --max-gb гигабайт на всё.
2. Читает журнал узла (logs\node.log) и берёт только ЧИСТЫЕ события: въезд или выезд, у
   которых номер прочитан надёжно (известен правильный ответ - по нему подбираются пороги), и в
   окне клипа нет чужих событий (другая машина выехала или заехала, «выезд отменился», номер
   нашли позже). Выезд берётся, только если номер совпадает с машиной, которая заехала.
   С ключом --all-events пишет всё подряд.
3. На каждое событие вырезает клип: --before секунд до и --after секунд после (без
   перекодирования) и кладёт в папку клипов рядом с описанием события (.txt).
4. Если задан токен Яндекс.Диска (YADISK_TOKEN), клипы ещё и заливаются на Диск, в папку
   /esp-video-clips/<дата>/ - чтобы не копировать их с ПК вручную.

Запуск (из C:\\ESP-Camera\\app; обычно через Run-RecordClips.ps1):

    ..\\python\\python.exe record_clips.py --hours 72
    ..\\python\\python.exe record_clips.py --cameras cam2,cam4 --hours 8
    ..\\python\\python.exe record_clips.py --dry-run      # без камер: только показать события из журнала

Остановить: Ctrl+C. Видео содержит клиентов и автомобили: папка на Диске приватная, пароль камеры
не пишется ни в журнал, ни в клипы.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import video_upload_test as vut

APP = vut.APP
ROOT = vut.ROOT
NODE_LOG = ROOT / "logs" / "node.log"
TMP_DIR = ROOT / "video-record-tmp"
CLIPS_DIR = ROOT / "video-clips"
LOG_TS = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ")

# Строки журнала узла, которые считаем событиями. kind идёт в имя файла клипа.
EVENT_PATTERNS = (
    ("entry", re.compile(r"(cam\d+): entry_confirmed номер (\S+)")),
    ("exit", re.compile(r"(cam\d+): exit_confirmed номер (\S+)")),
    ("plate_found", re.compile(r"(cam\d+): plate_found номер (\S+)")),
    # Машина двинулась на выезд, но осталась: частая причина ложных выездов.
    ("leaving_cancelled", re.compile(r"(cam\d+): состояние LEAVING -> (PARKED)")),
    # Узел запустился, а в боксе уже стоит машина: её номер нужен, чтобы проверить выезд.
    ("started", re.compile(r"(cam\d+): трекер бокса запущен, бокс занят (\S+)")),
)


@dataclass
class Event:
    camera: str
    kind: str
    plate: str  # "None" - номер не прочитан
    at: datetime
    line: str = ""
    reliable: bool = False  # узел пометил чтение номера как надёжное


@dataclass
class Clip:
    camera: str
    start: datetime
    end: datetime
    events: list[Event] = field(default_factory=list)


def log(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


# ---- события из журнала узла -----------------------------------------------------------------


def parse_events(lines, cameras: set[str] | None = None) -> list[Event]:
    """Все события журнала (в том числе служебные: запуск трекера, «выезд отменился»)."""
    events = []
    for line in lines:
        stamp = LOG_TS.match(line)
        if not stamp:
            continue
        for kind, pattern in EVENT_PATTERNS:
            found = pattern.search(line)
            if found and (not cameras or found.group(1) in cameras):
                at = datetime.strptime(stamp.group(1), "%Y-%m-%d %H:%M:%S")
                plate = found.group(2) if kind != "leaving_cancelled" else "-"
                reliable = "надёжно: True" in line
                events.append(Event(found.group(1), kind, plate, at, line.strip(), reliable))
                break
    return events


# Что считается чужим в клипе: любое другое событие камеры в окне клипа (другая машина
# въехала или выехала, машина дёрнулась на выезд и осталась, номер нашли позже).
FOREIGN_KINDS = ("entry", "exit", "plate_found", "leaving_cancelled")


def _same_plate(first: str, second: str) -> bool:
    a, b = first[:6], second[:6]
    return len(a) == len(b) == 6 and sum(x == y for x, y in zip(a, b, strict=True)) >= 5


def plate_before(history: list[Event], event: Event) -> str | None:
    """Номер машины, которая стояла в боксе перед этим событием (по последнему въезду или запуску)."""
    known = [
        e for e in history
        if e.camera == event.camera and e.at < event.at
        and ((e.kind == "entry" and e.reliable) or e.kind == "started")
        and e.plate not in ("None", "-", "")
    ]  # fmt: skip
    return known[-1].plate if known else None


def is_clean(event: Event, history: list[Event], window: tuple[datetime, datetime]) -> bool:
    """Хороший клип для калибровки: номер прочитан надёжно, в окне нет чужих событий, а выезд -
    именно выезд той машины, что заехала (а не фантом или другая машина)."""
    if event.kind not in ("entry", "exit") or not event.reliable:
        return False
    if event.plate in ("None", "-", ""):
        return False
    for other in history:
        if other is event or other.camera != event.camera or other.kind not in FOREIGN_KINDS:
            continue
        if window[0] <= other.at <= window[1]:
            return False
    if event.kind == "exit":
        parked = plate_before(history, event)
        return parked is not None and _same_plate(parked, event.plate)
    return True


def clip_window(event: Event, before: float, after: float) -> tuple[datetime, datetime]:
    return event.at - timedelta(seconds=before), event.at + timedelta(seconds=after)


def is_covered(window: tuple[datetime, datetime], clips: list[Clip], camera: str) -> Clip | None:
    """Окно события целиком внутри уже вырезанного клипа этой камеры: второй клип не нужен."""
    for clip in clips:
        if clip.camera == camera and clip.start <= window[0] and window[1] <= clip.end:
            return clip
    return None


# ---- сегменты и клипы ------------------------------------------------------------------------


def segment_start(path: Path) -> datetime | None:
    match = vut.SEGMENT_RE.search(path.name)
    if not match:
        return None
    return datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S")


def pick_segments(
    files: list[Path], window: tuple[datetime, datetime], segment_sec: int
) -> list[tuple[Path, datetime]]:
    """Сегменты, пересекающие окно, по порядку: [(файл, время начала)]."""
    picked = []
    for path in sorted(files):
        started = segment_start(path)
        if started is None:
            continue
        if started + timedelta(seconds=segment_sec + 2) >= window[0] and started <= window[1]:
            picked.append((path, started))
    return picked


def cut_clip(
    ffmpeg: str, picked: list[tuple[Path, datetime]], window: tuple[datetime, datetime], target: Path
) -> tuple[bool, str]:
    """Склеивает сегменты и вырезает окно без перекодирования. Начало - на ближайшем ключевом
    кадре, то есть может оказаться на пару секунд раньше."""
    if not picked:
        return False, "нет сегментов за это время"
    target.parent.mkdir(parents=True, exist_ok=True)
    listing = target.with_suffix(".list.txt")
    listing.write_text(
        "".join(f"file '{path.as_posix()}'\n" for path, _ in picked), encoding="utf-8"
    )
    offset = max(0.0, (window[0] - picked[0][1]).total_seconds())
    duration = (window[1] - window[0]).total_seconds()
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "concat", "-safe", "0", "-i", str(listing),
        "-ss", f"{offset:.1f}", "-t", f"{duration:.1f}",
        "-c", "copy", "-an", "-movflags", "+faststart", str(target),
    ]  # fmt: skip
    try:
        done = subprocess.run(
            cmd, capture_output=True, text=True, timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
    finally:
        listing.unlink(missing_ok=True)
    if done.returncode != 0 or not target.exists() or target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        return False, (done.stderr or "ffmpeg не создал файл").strip()[-300:]
    return True, ""


def clip_name(event: Event) -> str:
    plate = re.sub(r"[^0-9A-Za-zА-Яа-я]", "", event.plate) or "noplate"
    if event.plate in ("None", "-"):
        plate = "noplate"
    return f"{event.camera}_{event.at:%H%M%S}_{event.kind}_{plate}"


# ---- запись сегментов ------------------------------------------------------------------------


class Recorder(threading.Thread):
    def __init__(self, camera: dict, url: str, ffmpeg: str, segment_sec: int, stop: threading.Event):
        super().__init__(name=camera["id"], daemon=True)
        self.camera, self.url, self.ffmpeg = camera, url, ffmpeg
        self.segment_sec, self.stop_event = segment_sec, stop
        self.dir = TMP_DIR / camera["id"]
        self.proc: subprocess.Popen | None = None

    def _start(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            self.ffmpeg, "-hide_banner", "-loglevel", "warning",
            "-rtsp_transport", "tcp", "-i", self.url,
            "-map", "0:v:0", "-c", "copy",
            "-f", "segment", "-segment_time", str(self.segment_sec),
            "-segment_format", "mpegts", "-reset_timestamps", "1", "-strftime", "1",
            str(self.dir / vut.SEGMENT_NAME),
        ]  # fmt: skip
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
        log(f"{self.camera['id']}: запись запущена, сегменты по {self.segment_sec} с")

    def run(self) -> None:
        self._start()
        while not self.stop_event.wait(5):
            if self.proc is not None and self.proc.poll() is not None:
                error = (self.proc.stderr.read() or b"").decode("utf-8", "replace").strip()[-200:]
                log(f"{self.camera['id']}: ffmpeg завершился (код {self.proc.returncode}) {error}; перезапуск")
                self._start()
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def prune_segments(keep_min: float, max_gb: float) -> None:
    """Старые сегменты стираются; если всё равно больше квоты - стираются самые старые."""
    files = sorted(TMP_DIR.glob("*/seg_*.ts"), key=lambda p: p.stat().st_mtime)
    limit = time.time() - keep_min * 60
    for path in files[:]:
        if path.stat().st_mtime < limit:
            path.unlink(missing_ok=True)
            files.remove(path)
    total = sum(p.stat().st_size for p in files)
    while files and total > max_gb * 1024**3:
        oldest = files.pop(0)
        total -= oldest.stat().st_size
        oldest.unlink(missing_ok=True)


def prune_clips(days: int) -> None:
    limit = time.time() - days * 86400
    for path in CLIPS_DIR.glob("*/*"):
        if path.is_file() and path.stat().st_mtime < limit:
            path.unlink(missing_ok=True)


# ---- главный цикл ----------------------------------------------------------------------------


class LogTail:
    """Новые строки журнала узла с прошлого вызова (журнал ротируется - тогда читаем сначала)."""

    def __init__(self, path: Path, from_start: bool = False) -> None:
        self.path = path
        self.offset = 0 if from_start or not path.exists() else path.stat().st_size

    def read(self) -> list[str]:
        if not self.path.exists():
            return []
        size = self.path.stat().st_size
        if size < self.offset:
            self.offset = 0
        with open(self.path, "rb") as handle:
            handle.seek(self.offset)
            data = handle.read()
        # Берём только законченные строки.
        end = data.rfind(b"\n")
        if end < 0:
            return []
        self.offset += end + 1
        return data[: end + 1].decode("utf-8", "replace").splitlines()


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--cameras", default="", help="например cam2,cam4; по умолчанию все")
    parser.add_argument("--hours", type=float, default=72, help="сколько часов работать (по умолчанию 72 = 3 суток)")
    parser.add_argument("--segment-sec", type=int, default=10)
    parser.add_argument("--before", type=float, default=75, help="секунд клипа ДО события")
    parser.add_argument("--after", type=float, default=25, help="секунд клипа ПОСЛЕ события")
    parser.add_argument("--keep-min", type=float, default=20, help="сколько минут хранить сегменты")
    parser.add_argument("--max-gb", type=float, default=12, help="предел места под сегменты, ГБ")
    parser.add_argument("--clip-days", type=int, default=14, help="сколько дней хранить клипы на ПК")
    parser.add_argument("--node-log", type=Path, default=NODE_LOG)
    parser.add_argument("--stream", default=None, help="путь потока, по умолчанию из bays.toml (основной)")
    parser.add_argument("--ffmpeg", default=None)
    parser.add_argument("--folder", default="/esp-video-clips", help="папка на Яндекс.Диске")
    parser.add_argument(
        "--all-events", action="store_true",
        help="писать всё подряд, и неудачи, и чужие события в окне (по умолчанию только чистые)",
    )  # fmt: skip
    parser.add_argument("--dry-run", action="store_true", help="не писать видео: только события из журнала")
    parser.add_argument("--from-start", action="store_true", help="разобрать журнал с начала (для проверки)")
    args = parser.parse_args()

    selected = [c.strip() for c in args.cameras.split(",") if c.strip()]
    cameras = vut.load_cameras(selected or None)
    camera_ids = {c["id"] for c in cameras}
    if not cameras:
        log("в bays.toml нет камер")
        return 1

    tail = LogTail(args.node_log, from_start=args.from_start)
    if args.dry_run:
        history = parse_events(tail.read(), camera_ids)
        for event in history:
            if event.kind not in ("entry", "exit"):
                continue
            window = clip_window(event, args.before, args.after)
            verdict = "ХОРОШИЙ" if is_clean(event, history, window) else "пропуск"
            log(f"{event.camera} {event.at:%d.%m %H:%M:%S} {event.kind} {event.plate}: {verdict}")
        return 0

    ffmpeg = vut.find_ffmpeg(args.ffmpeg)
    token = os.environ.get("YADISK_TOKEN")
    disk = vut.YaDisk(token) if token else None
    log(f"камеры: {', '.join(sorted(camera_ids))}; клипы: {CLIPS_DIR}; Диск: {'да' if disk else 'нет'}")

    stop = threading.Event()
    users: dict[str, str] = {}
    workers = []
    for camera in cameras:
        user = camera.get("user", "admin")
        if user not in users:
            users[user] = vut.camera_password(user)
        url = vut.rtsp_url(camera, users[user], args.stream)
        workers.append(Recorder(camera, url, ffmpeg, args.segment_sec, stop))
    for worker in workers:
        worker.start()

    pending: list[Event] = []
    history: list[Event] = []  # все события камер за последний час: нужны, чтобы отсеять чужие
    made: list[Clip] = []
    deadline = time.time() + args.hours * 3600
    last_prune = 0.0
    try:
        while time.time() < deadline:
            time.sleep(5)
            new = parse_events(tail.read(), camera_ids)
            history += new
            kinds = FOREIGN_KINDS if args.all_events else ("entry", "exit")
            pending += [e for e in new if e.kind in kinds]
            now = datetime.now()
            history = [e for e in history if now - e.at < timedelta(hours=1)]
            for event in pending[:]:
                window = clip_window(event, args.before, args.after)
                # Ждём, пока допишется сегмент, в котором кончается окно.
                if now < window[1] + timedelta(seconds=args.segment_sec + 5):
                    continue
                pending.remove(event)
                if not args.all_events and not is_clean(event, history, window):
                    log(f"{event.camera}: {event.at:%H:%M:%S} {event.kind} {event.plate} - пропуск (не чистый)")
                    continue
                covered = is_covered(window, made, event.camera)
                if covered is not None:
                    covered.events.append(event)
                    note = covered_note(event)
                    (CLIPS_DIR / f"{event.at:%Y-%m-%d}" / f"{covered_name(covered)}.txt").open(
                        "a", encoding="utf-8"
                    ).write(note)
                    continue
                files = list((TMP_DIR / event.camera).glob("seg_*.ts"))
                picked = pick_segments(files, window, args.segment_sec)
                name = clip_name(event)
                target = CLIPS_DIR / f"{event.at:%Y-%m-%d}" / f"{name}.mp4"
                ok, error = cut_clip(ffmpeg, picked, window, target)
                if not ok:
                    log(f"{event.camera}: клип {name} не вырезан: {error}")
                    continue
                clip = Clip(event.camera, window[0], window[1], [event])
                made.append(clip)
                clip_names[id(clip)] = name
                target.with_suffix(".txt").write_text(covered_note(event, first=True), encoding="utf-8")
                size_mb = target.stat().st_size / 1024**2
                log(f"{event.camera}: клип {target.name} ({size_mb:.1f} МБ)")
                if disk is not None:
                    upload(disk, args.folder, target)
            if time.time() - last_prune > 60:
                prune_segments(args.keep_min, args.max_gb)
                prune_clips(args.clip_days)
                last_prune = time.time()
    except KeyboardInterrupt:
        log("остановка (Ctrl+C)")
    finally:
        stop.set()
        for worker in workers:
            worker.join(15)
        # Оставшиеся сегменты нужны только для клипов; уходим чисто.
        shutil.rmtree(TMP_DIR, ignore_errors=True)
    log(f"готово: клипов вырезано {len(made)}; папка {CLIPS_DIR}")
    return 0


clip_names: dict[int, str] = {}


def covered_name(clip: Clip) -> str:
    return clip_names.get(id(clip), clip_name(clip.events[0]))


def covered_note(event: Event, first: bool = False) -> str:
    prefix = "" if first else "также в этом клипе: "
    return f"{prefix}{event.at:%H:%M:%S} {event.kind} {event.plate}\n  {event.line}\n"


def upload(disk, folder: str, path: Path) -> None:
    remote_dir = f"{folder}/{path.parent.name}"
    try:
        disk.ensure_folder(remote_dir)
        disk.upload(path, f"{remote_dir}/{path.name}")
        note = path.with_suffix(".txt")
        if note.exists():
            disk.upload(note, f"{remote_dir}/{note.name}")
        log(f"{path.name}: залит на Диск ({remote_dir})")
    except Exception as exc:  # noqa: BLE001 - клип остаётся на ПК, пробуем следующий
        log(f"{path.name}: не залит на Диск ({exc.__class__.__name__}); остался на ПК")


if __name__ == "__main__":
    raise SystemExit(main())
