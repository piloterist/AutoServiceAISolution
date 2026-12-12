"""Тест исходящего видео: камеры (RTSP) -> сегменты без перекодирования -> Яндекс.Диск.

Зачем: понять, какой исходящий канал и какая нагрузка на компьютер нужны, если видео со всех камер
сервиса отдавать наружу сплошным потоком (например, чтобы смотреть живое видео с локального
сервера). Параллельно с этим тестом должен работать журнал нагрузки (resource_monitor.py): он
пишет загрузку процессора и скорость отдачи сети (net_sent_mbps) - по ним и считаем.

Что делает:
1. Замеряет «чистую» скорость отдачи на Диск (заливка тестового файла).
2. Для каждой камеры запускает ffmpeg: `-c copy` режет поток на сегменты по --segment-sec секунд
   (перекодирования нет - нагрузка на процессор минимальна, как у потоковой ретрансляции).
3. Каждый готовый сегмент заливает на Диск (папка --folder/<дата>/<камера>/) и считает: размер,
   время заливки, скорость, задержку (сколько прошло от конца сегмента до окончания заливки).
4. Заливка «успевает», если задержка не растёт. Сегменты старше --keep-remote-sec удаляются с Диска
   (скользящее окно), чтобы Диск не переполнился: час видео с 5 камер - десятки гигабайт.
5. Журнал: ..\\logs\\video-test\\video_upload_<время>.csv и итог в конце (и в summary_<время>.txt).

Запуск (из C:\\ESP-Camera\\app; токен Диска - в переменной YADISK_TOKEN, ее ставит Run-VideoTest.ps1):

    ..\\python\\python.exe video_upload_test.py --minutes 20
    ..\\python\\python.exe video_upload_test.py --cameras cam1,cam2 --minutes 10
    ..\\python\\python.exe video_upload_test.py --dry-run --minutes 2    # без Диска: только запись сегментов

Остановить раньше: Ctrl+C (ffmpeg завершится, оставшиеся сегменты зальются).
Видео содержит клиентов и автомобили: папка на Диске приватная, сегменты удаляются через несколько
минут; пароль камеры не пишется ни в журнал, ни на Диск.
"""

import argparse
import csv
import os
import queue
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
import tomllib
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import httpx

APP = Path(__file__).resolve().parent
ROOT = APP.parent
BAYS = APP / "bays.toml"
LOG_DIR = ROOT / "logs" / "video-test"
TMP_DIR = ROOT / "video-test-tmp"
API = "https://cloud-api.yandex.net/v1/disk"
KEYRING_SERVICE = "vigi-c440-rtsp"
SEGMENT_NAME = "seg_%Y%m%d_%H%M%S.ts"
SEGMENT_RE = re.compile(r"seg_(\d{8})_(\d{6})\.ts$")


def log(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


# ---- Яндекс.Диск ----------------------------------------------------------------------------


class DiskError(Exception):
    pass


class YaDisk:
    """Минимальный клиент REST API Диска: папки, заливка, удаление."""

    def __init__(self, token: str, transport: httpx.BaseTransport | None = None) -> None:
        self.client = httpx.Client(
            headers={"Authorization": f"OAuth {token}", "Accept": "application/json"},
            timeout=httpx.Timeout(60.0, read=300.0, write=300.0),
            transport=transport,
        )
        self._folders: set[str] = set()
        self._lock = threading.Lock()

    def ensure_folder(self, path: str) -> None:
        parts = [p for p in path.split("/") if p]
        current = ""
        for part in parts:
            current += "/" + part
            with self._lock:
                if current in self._folders:
                    continue
            response = self.client.put(f"{API}/resources", params={"path": current})
            if response.status_code not in (201, 409):  # 409 - уже есть
                raise DiskError(f"создание папки {current}: HTTP {response.status_code} {response.text[:120]}")
            with self._lock:
                self._folders.add(current)

    def upload(self, local: Path, remote: str) -> int:
        """Заливает файл, возвращает число байт."""
        link = self.client.get(f"{API}/resources/upload", params={"path": remote, "overwrite": "true"})
        if link.status_code != 200:
            raise DiskError(f"ссылка для {remote}: HTTP {link.status_code} {link.text[:120]}")
        size = local.stat().st_size
        with open(local, "rb") as f:
            put = self.client.put(link.json()["href"], content=f)
        if put.status_code not in (200, 201, 202):
            raise DiskError(f"заливка {remote}: HTTP {put.status_code} {put.text[:120]}")
        return size

    def delete(self, remote: str) -> None:
        response = self.client.delete(f"{API}/resources", params={"path": remote, "permanently": "true"})
        if response.status_code not in (200, 202, 204, 404):
            raise DiskError(f"удаление {remote}: HTTP {response.status_code} {response.text[:120]}")

    def free_gb(self) -> float | None:
        try:
            info = self.client.get(API).json()
            return (info["total_space"] - info["used_space"]) / 1e9
        except (httpx.HTTPError, KeyError, ValueError):
            return None


class LocalDisk:
    """--dry-run: «Диск» - обычная папка; сеть не используется (проверка записи сегментов)."""

    def __init__(self, base: Path) -> None:
        self.base = base

    def ensure_folder(self, path: str) -> None:
        (self.base / path.strip("/")).mkdir(parents=True, exist_ok=True)

    def upload(self, local: Path, remote: str) -> int:
        target = self.base / remote.strip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local, target)
        return local.stat().st_size

    def delete(self, remote: str) -> None:
        (self.base / remote.strip("/")).unlink(missing_ok=True)

    def free_gb(self) -> float | None:
        return shutil.disk_usage(self.base).free / 1e9


def measure_uplink(disk, folder: str, megabytes: int) -> float | None:
    """Чистая скорость отдачи на Диск, Мбит/с: заливка случайного файла."""
    probe = TMP_DIR / "_uplink_probe.bin"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_bytes(os.urandom(megabytes * 1024 * 1024))
    remote = f"{folder}/_uplink_probe.bin"
    try:
        disk.ensure_folder(folder)
        started = time.monotonic()
        size = disk.upload(probe, remote)
        seconds = time.monotonic() - started
        disk.delete(remote)
        return size * 8 / 1e6 / seconds if seconds > 0 else None
    except (DiskError, httpx.HTTPError, OSError) as exc:
        log(f"замер скорости отдачи не удался: {type(exc).__name__}: {exc}")
        return None
    finally:
        probe.unlink(missing_ok=True)


# ---- камеры ---------------------------------------------------------------------------------


def load_cameras(selected: list[str] | None) -> list[dict]:
    with open(BAYS, "rb") as f:
        cameras = [c for c in tomllib.load(f).get("camera", []) if c.get("ip")]
    if selected:
        cameras = [c for c in cameras if c["id"] in selected]
    return cameras


def camera_password(user: str) -> str:
    password = os.environ.get("CAMERA_PASSWORD")
    if password:
        return password
    import keyring

    stored = keyring.get_password(KEYRING_SERVICE, user)
    if not stored:
        raise SystemExit(f"Пароль камеры для {user} не найден (хранилище Windows, служба {KEYRING_SERVICE})")
    return stored


def rtsp_url(camera: dict, password: str, stream: str | None) -> str:
    path = stream or camera.get("stream_path", "/stream1")
    user = quote(camera.get("user", "admin"), safe="")
    return f"rtsp://{user}:{quote(password, safe='')}@{camera['ip']}:{camera.get('rtsp_port', 554)}{path}"


def find_ffmpeg(explicit: str | None) -> str:
    candidates = [explicit, shutil.which("ffmpeg"), str(ROOT / "tools" / "ffmpeg" / "ffmpeg.exe")]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
        if candidate and shutil.which(candidate):
            return candidate
    raise SystemExit(
        "ffmpeg не найден. Запустите Run-VideoTest.ps1 (он скачает ffmpeg) или укажите --ffmpeg <путь>."
    )


def segment_end(path: Path, segment_sec: int) -> float:
    """Время (epoch) конца сегмента: начало по имени файла + длительность."""
    match = SEGMENT_RE.search(path.name)
    if not match:
        return path.stat().st_mtime
    started = datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S")
    return started.timestamp() + segment_sec


# ---- работа по одной камере -----------------------------------------------------------------


class CameraWorker(threading.Thread):
    def __init__(self, camera, url, args, disk, writer, writer_lock, stats, stop_event, ffmpeg):
        super().__init__(name=camera["id"], daemon=True)
        self.camera, self.url, self.args = camera, url, args
        self.disk, self.writer, self.writer_lock = disk, writer, writer_lock
        self.stats, self.stop_event, self.ffmpeg = stats, stop_event, ffmpeg
        self.dir = TMP_DIR / camera["id"]
        self.proc: subprocess.Popen | None = None
        self.remote_queue: queue.Queue = queue.Queue()  # (когда удалить, путь на Диске)
        self.uploaded: set[str] = set()

    def _start_ffmpeg(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            self.ffmpeg, "-hide_banner", "-loglevel", "warning",
            "-rtsp_transport", "tcp", "-i", self.url,
            "-map", "0:v:0", "-c", "copy",
            "-f", "segment", "-segment_time", str(self.args.segment_sec),
            "-segment_format", "mpegts", "-reset_timestamps", "1", "-strftime", "1",
            str(self.dir / SEGMENT_NAME),
        ]  # fmt: skip
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
        log(f"{self.camera['id']}: ffmpeg запущен, сегменты по {self.args.segment_sec} с")

    def _ready_segments(self, final: bool) -> list[Path]:
        files = sorted(self.dir.glob("seg_*.ts"))
        if not files:
            return []
        # Последний файл ещё пишется, пока ffmpeg жив.
        alive = self.proc is not None and self.proc.poll() is None
        return files if (final or not alive) else files[:-1]

    def _upload(self, path: Path) -> None:
        day = datetime.now().strftime("%Y-%m-%d")
        remote_dir = f"{self.args.folder}/{day}/{self.camera['id']}"
        remote = f"{remote_dir}/{path.name}"
        started = time.monotonic()
        status, error, size = "ok", "", path.stat().st_size
        try:
            self.disk.ensure_folder(remote_dir)
            size = self.disk.upload(path, remote)
            self.remote_queue.put((time.time() + self.args.keep_remote_sec, remote))
        except (DiskError, httpx.HTTPError, OSError) as exc:
            status, error = "error", f"{type(exc).__name__}: {exc}"[:200]
        seconds = time.monotonic() - started
        lag = max(0.0, time.time() - segment_end(path, self.args.segment_sec))
        row = {
            "ts": datetime.now().isoformat(timespec="seconds"), "camera": self.camera["id"], "file": path.name,
            "bytes": size, "seg_sec": self.args.segment_sec, "upload_sec": round(seconds, 2),
            "mbps_up": round(size * 8 / 1e6 / seconds, 2) if seconds > 0 else "",
            "stream_mbps": round(size * 8 / 1e6 / self.args.segment_sec, 2),
            "lag_sec": round(lag, 1), "status": status, "error": error,
        }  # fmt: skip
        with self.writer_lock:
            self.writer.writerow(row)
            self.stats.append(row)
        if status == "ok":
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass  # файл ещё занят (остановка): уберём вместе с папкой камеры
        else:
            log(f"{self.camera['id']}: ошибка заливки {path.name}: {error}")
            time.sleep(2)

    def _cleanup_remote(self, force: bool = False) -> None:
        while not self.remote_queue.empty():
            due, remote = self.remote_queue.queue[0]
            if not force and due > time.time():
                break
            self.remote_queue.get()
            try:
                self.disk.delete(remote)
            except (DiskError, httpx.HTTPError, OSError) as exc:
                log(f"{self.camera['id']}: не удалось удалить {remote}: {exc}")

    def run(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)
        self._start_ffmpeg()
        try:
            while True:
                stopping = self.stop_event.is_set()
                if stopping and self.proc and self.proc.poll() is None:
                    self.proc.terminate()
                    try:
                        self.proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        self.proc.kill()
                if self.proc and self.proc.poll() is not None and not stopping:
                    err = (self.proc.stderr.read() or b"").decode("utf-8", "replace").strip()[-200:] if self.proc.stderr else ""
                    log(f"{self.camera['id']}: ffmpeg завершился (код {self.proc.returncode}) {err}; перезапуск через 5 с")
                    time.sleep(5)
                    self._start_ffmpeg()
                for path in self._ready_segments(final=stopping):
                    if path.name not in self.uploaded:
                        self._upload(path)
                        self.uploaded.add(path.name)
                self._cleanup_remote()
                if stopping:
                    break
                time.sleep(1)
        finally:
            self._cleanup_remote(force=True)
            shutil.rmtree(self.dir, ignore_errors=True)  # на занятых файлах Windows молча пропускает


# ---- итог -----------------------------------------------------------------------------------


def summarize(rows: list[dict], uplink: float | None, args, started: float) -> str:
    ok = [r for r in rows if r["status"] == "ok"]
    bad = [r for r in rows if r["status"] != "ok"]
    minutes = (time.time() - started) / 60
    out = [f"ИТОГ ТЕСТА ИСХОДЯЩЕГО ВИДЕО ({minutes:.1f} мин, сегменты по {args.segment_sec} с)"]
    if uplink:
        out.append(f"Чистая скорость отдачи на Диск (замер до теста): {uplink:.1f} Мбит/с")
    if not rows:
        return "\n".join(out + ["Сегментов не залито: проверьте камеры и ffmpeg."])
    by_cam: dict[str, list[dict]] = {}
    for r in rows:
        by_cam.setdefault(r["camera"], []).append(r)
    total_bytes = sum(r["bytes"] for r in ok)
    out.append(f"Залито сегментов: {len(ok)}, ошибок: {len(bad)}, объём {total_bytes / 1e6:.0f} МБ")
    stream_mbps = [r["stream_mbps"] for r in ok]
    if stream_mbps:
        per_cam = statistics.median(stream_mbps)
        out.append(f"Битрейт одной камеры: ~{per_cam:.1f} Мбит/с (медиана); все {len(by_cam)} камер вместе: ~{per_cam * len(by_cam):.1f} Мбит/с")
        up = [r["mbps_up"] for r in ok if r["mbps_up"] != ""]
        if up:
            out.append(f"Скорость заливки одного сегмента: медиана {statistics.median(up):.1f}, минимум {min(up):.1f} Мбит/с")
    out.append("")
    out.append("По камерам:  сегментов / ошибок / задержка медиана, макс (с) / задержка в начале и в конце теста")
    verdict_ok = True
    for cam, items in sorted(by_cam.items()):
        lags = [r["lag_sec"] for r in items if r["status"] == "ok"]
        errors = sum(1 for r in items if r["status"] != "ok")
        if lags:
            head = statistics.mean(lags[: max(1, len(lags) // 5)])
            tail = statistics.mean(lags[-max(1, len(lags) // 5):])
            growing = tail > head + 2 * args.segment_sec
            verdict_ok &= not growing
            out.append(f"  {cam}: {len(items)} / {errors} / {statistics.median(lags):.0f}, {max(lags):.0f} / {head:.0f} -> {tail:.0f}" + ("  <-- ЗАДЕРЖКА РАСТЁТ" if growing else ""))
        else:
            out.append(f"  {cam}: {len(items)} / {errors} (ни одной успешной заливки)")
            verdict_ok = False
    out.append("")
    codes = {}
    for r in bad:
        key = re.sub(r"\d{4,}", "N", r["error"])[:80]
        codes[key] = codes.get(key, 0) + 1
    if codes:
        out.append("Ошибки (по типам): " + "; ".join(f"{k} x{v}" for k, v in sorted(codes.items(), key=lambda x: -x[1])[:5]))
    out.append(
        "ВЫВОД: канал успевает (задержка не растёт, ошибок нет)." if verdict_ok and not bad
        else "ВЫВОД: канал/Диск не тянут такой поток без потерь - смотрите задержку и ошибки выше."
    )
    out.append("Нагрузку на процессор и скорость сети за этот период смотрите в журнале resource_monitor (python resource_monitor.py --report).")
    return "\n".join(out)


def main() -> int:
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--cameras", default="", help="коды камер через запятую (по умолчанию все из bays.toml)")
    parser.add_argument("--minutes", type=float, default=20, help="сколько минут гонять (по умолчанию 20)")
    parser.add_argument("--segment-sec", type=int, default=10, help="длина сегмента, с (по умолчанию 10)")
    parser.add_argument("--keep-remote-sec", type=int, default=180, help="сколько секунд хранить сегмент на Диске")
    parser.add_argument("--folder", default="/esp-video-test", help="папка на Диске")
    parser.add_argument("--stream", default=None, help="путь потока, по умолчанию из bays.toml (/stream1)")
    parser.add_argument("--ffmpeg", default=None, help="путь к ffmpeg.exe")
    parser.add_argument("--uplink-mb", type=int, default=16, help="размер файла для замера скорости, МБ (0 - не мерить)")
    parser.add_argument("--dry-run", action="store_true", help="без Диска: сегменты копируются в локальную папку")
    args = parser.parse_args()

    selected = [c.strip() for c in args.cameras.split(",") if c.strip()]
    cameras = load_cameras(selected or None)
    if not cameras:
        raise SystemExit("Нет камер с ip в bays.toml (или не найдены указанные).")
    ffmpeg = find_ffmpeg(args.ffmpeg)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")

    if args.dry_run:
        disk = LocalDisk(TMP_DIR / "_fake_disk")
    else:
        token = os.environ.get("YADISK_TOKEN")
        if not token:
            raise SystemExit("Нет токена Диска: переменная YADISK_TOKEN (её ставит Run-VideoTest.ps1).")
        disk = YaDisk(token)
        free = disk.free_gb()
        if free is not None:
            log(f"Свободно на Диске: {free:.1f} ГБ")

    uplink = measure_uplink(disk, args.folder, args.uplink_mb) if args.uplink_mb > 0 else None
    if uplink:
        log(f"Скорость отдачи на Диск: {uplink:.1f} Мбит/с")

    stop_event = threading.Event()
    stats: list[dict] = []
    csv_path = LOG_DIR / f"video_upload_{stamp}.csv"
    columns = ["ts", "camera", "file", "bytes", "seg_sec", "upload_sec", "mbps_up", "stream_mbps", "lag_sec", "status", "error"]
    started = time.time()
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        lock = threading.Lock()
        workers = []
        for camera in cameras:
            password = camera_password(camera.get("user", "admin"))
            worker = CameraWorker(camera, rtsp_url(camera, password, args.stream), args, disk, writer, lock, stats, stop_event, ffmpeg)
            workers.append(worker)
        log(f"Тест: {len(workers)} камер ({', '.join(c['id'] for c in cameras)}), {args.minutes:g} мин. Журнал: {csv_path}")
        for worker in workers:
            worker.start()
        try:
            deadline = time.time() + args.minutes * 60
            last_print = 0.0
            while time.time() < deadline and any(w.is_alive() for w in workers):
                time.sleep(1)
                if time.time() - last_print > 60:
                    last_print = time.time()
                    recent = [r for r in stats[-len(workers) * 3 :] if r["status"] == "ok"]
                    lag = max((r["lag_sec"] for r in recent), default=0)
                    errs = sum(1 for r in stats if r["status"] != "ok")
                    log(f"идёт: залито {len(stats)} сегментов, ошибок {errs}, макс. задержка {lag:.0f} с")
                    f.flush()
        except KeyboardInterrupt:
            log("остановка по Ctrl+C...")
        stop_event.set()
        for worker in workers:
            worker.join(timeout=120)
        f.flush()

    text = summarize(stats, uplink, args, started)
    print("\n" + text)
    (LOG_DIR / f"summary_{stamp}.txt").write_text(text + "\n", encoding="utf-8")
    log(f"Журнал: {csv_path}")
    shutil.rmtree(TMP_DIR / "_fake_disk", ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
