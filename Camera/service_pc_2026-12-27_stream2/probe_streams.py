"""Замер потоков камер: пишет по SECONDS секунд основного (/stream1) и второго (/stream2) потока
КАЖДОЙ камеры из bays.toml без перекодирования, во временную папку, и печатает кодек, разрешение,
кадры/с, размер и Мбит/с. Нужно, чтобы посчитать место под запись второго потока для просмотра
инцидентов (окно 08-22). Ничего не отправляет и не меняет; пароль не печатается.

Запуск из C:\\ESP-Camera\\app (через Run-ProbeStreams.bat):  ..\\python\\python.exe probe_streams.py [секунд]
"""

import json
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import video_upload_test as vut

SECONDS = int(sys.argv[1]) if len(sys.argv) > 1 else 60
STREAMS = ("/stream1", "/stream2")


def probe(ffmpeg: str, path: Path) -> dict:
    ffprobe = str(Path(ffmpeg).with_name("ffprobe.exe"))
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=codec_name,width,height,avg_frame_rate", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=30,
        ).stdout
        return json.loads(out)["streams"][0]
    except Exception:  # noqa: BLE001 - ffprobe может отсутствовать: тогда без кодека
        return {}


def record(ffmpeg, camera, password, stream, folder, results):
    url = vut.rtsp_url(camera, password, stream)
    target = folder / f"{camera['id']}_{stream.strip('/')}.mp4"
    try:
        subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", url,
             "-map", "0:v:0", "-c", "copy", "-an", "-t", str(SECONDS), str(target)],
            capture_output=True, timeout=SECONDS + 40,
        )
    except subprocess.TimeoutExpired:
        pass
    size = target.stat().st_size if target.exists() else 0
    results.append((camera["id"], stream, size, probe(ffmpeg, target) if size else {}))


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ffmpeg = vut.find_ffmpeg(None)
    cameras = vut.load_cameras(None)
    folder = Path(tempfile.mkdtemp(prefix="probe_streams_"))
    users: dict[str, str] = {}
    results: list = []
    threads = []
    for camera in cameras:
        user = camera.get("user", "admin")
        users.setdefault(user, vut.camera_password(user))
        for stream in STREAMS:
            thread = threading.Thread(
                target=record, args=(ffmpeg, camera, users[user], stream, folder, results)
            )
            thread.start()
            threads.append(thread)
    for thread in threads:
        thread.join()
    print(f"\nЗамер по {SECONDS} с, без перекодирования:")
    print(f"{'камера':7} {'поток':8} {'кодек':6} {'размер':>10} {'fps':>5} {'Мбит/с':>7}  МБ/час")
    for cam, stream, size, info in sorted(results):
        mbps = size * 8 / SECONDS / 1e6
        fps = info.get("avg_frame_rate", "?")
        try:
            a, b = fps.split("/")
            fps = f"{int(a) / int(b):.0f}"
        except Exception:  # noqa: BLE001
            pass
        res = f"{info.get('width', '?')}x{info.get('height', '?')}"
        print(f"{cam:7} {stream:8} {info.get('codec_name', '?'):6} {res:>10} {fps:>5} {mbps:7.2f}  {mbps / 8 * 3600:.0f}"
              + ("  НЕТ ДАННЫХ" if not size else ""))
    shutil.rmtree(folder, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
