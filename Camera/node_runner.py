"""Надзиратель узла: запускает site_node.py без окна, пишет журнал и перезапускает при падении.

Его запускает Планировщик заданий Windows при входе пользователя (см. installer/install.ps1):

    pythonw.exe node_runner.py

Что делает:
- держит узел (site_node.py) запущенным: упал или завис процесс - поднимает заново с нарастающей
  паузой (5, 10 ... 60 секунд), пауза сбрасывается, если узел проработал больше двух минут;
- пишет всё, что печатает узел, в ..\\logs\\node.log (ротация: 10 файлов по 5 МБ);
- каждые 30 секунд обновляет ..\\logs\\heartbeat.json - по нему «Состояние» понимает, жив ли узел;
- не даёт запустить вторую копию (локальный порт-замок).
Остановка: создать файл ..\\logs\\stop.flag (его удалит сам надзиратель) или завершить процесс.
"""

import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP = Path(__file__).resolve().parent
LOGS = APP.parent / "logs"
HEARTBEAT = LOGS / "heartbeat.json"
STOP_FLAG = LOGS / "stop.flag"
LOCK_PORT = 47231  # локальный порт-замок: вторая копия надзирателя не стартует
HEARTBEAT_SECONDS = 30
STABLE_SECONDS = 120
MAX_PAUSE_SECONDS = 60

log = logging.getLogger("node")


def setup_logging() -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        LOGS / "node.log", maxBytes=5 * 1024 * 1024, backupCount=10, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.setLevel(logging.INFO)
    log.addHandler(handler)


def take_lock() -> socket.socket | None:
    lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        lock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        lock.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        return None
    lock.listen(1)
    return lock


def console_python() -> str:
    """pythonw.exe -> python.exe рядом с ним: дочерний процесс печатает в канал, окна нет."""
    exe = Path(sys.executable)
    candidate = exe.with_name("python.exe")
    return str(candidate if candidate.exists() else exe)


class Heartbeat(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.started_at = datetime.now().isoformat(timespec="seconds")
        self.child_pid: int | None = None
        self.restarts = 0

    def run(self) -> None:
        while True:
            self.write()
            time.sleep(HEARTBEAT_SECONDS)

    def write(self) -> None:
        data = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "runner_pid": os.getpid(),
            "child_pid": self.child_pid,
            "runner_started_at": self.started_at,
            "restarts": self.restarts,
        }
        temp = HEARTBEAT.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(data), encoding="utf-8")
            temp.replace(HEARTBEAT)
        except OSError:
            pass  # журнал и так расскажет; сбой записи не должен ронять надзирателя


def pump_output(proc: subprocess.Popen) -> None:
    assert proc.stdout is not None
    for line in proc.stdout:
        text = line.rstrip()
        if text:
            log.info(text)


def stop_requested() -> bool:
    if STOP_FLAG.exists():
        try:
            STOP_FLAG.unlink()
        except OSError:
            pass
        return True
    return False


def main() -> int:
    setup_logging()
    lock = take_lock()
    if lock is None:
        log.info("надзиратель уже запущен, эта копия выходит")
        return 0
    try:
        STOP_FLAG.unlink()  # остаток прошлой остановки не должен гасить новый запуск
    except OSError:
        pass

    heartbeat = Heartbeat()
    heartbeat.start()
    try:  # журнал нагрузки ПК (для расчёта сервера под больше камер); сбой не мешает узлу
        from resource_monitor import start_monitor

        start_monitor(lambda: heartbeat.child_pid, log.info)
    except Exception as exc:  # noqa: BLE001
        log.info("журнал нагрузки не запущен: %s: %s", type(exc).__name__, exc)
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONUTF8="1")
    command = [console_python(), "-u", str(APP / "site_node.py")]
    failures = 0
    log.info("надзиратель запущен, python: %s", command[0])

    while True:
        started = time.monotonic()
        proc = subprocess.Popen(
            command,
            cwd=APP,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        heartbeat.child_pid = proc.pid
        heartbeat.write()
        log.info("узел запущен, pid %s", proc.pid)
        threading.Thread(target=pump_output, args=(proc,), daemon=True).start()

        while proc.poll() is None:
            if stop_requested():
                log.info("запрошена остановка, завершаю узел")
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return 0
            time.sleep(1)

        ran = time.monotonic() - started
        failures = 0 if ran > STABLE_SECONDS else failures + 1
        pause = min(MAX_PAUSE_SECONDS, 5 * max(failures, 1))
        heartbeat.restarts += 1
        heartbeat.child_pid = None
        log.info("узел остановился (код %s) через %.0f с, перезапуск через %s с", proc.returncode, ran, pause)
        for _ in range(pause):
            if stop_requested():
                return 0
            time.sleep(1)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001 - надзиратель обязан записать причину и выйти
        setup_logging()
        log.exception("надзиратель упал")
        sys.exit(1)
