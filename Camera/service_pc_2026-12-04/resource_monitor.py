"""Журнал нагрузки компьютера узла: процессор, память, диск, сеть, видеокарта и сам узел.

Нужен, чтобы по реальным цифрам рассчитать сервер под больше камер: сколько ядер и памяти
съедает узел при N камерах и когда бывают пики. Работает сам внутри надзирателя (node_runner.py)
и пишет раз в 10 секунд строку в ..\\logs\\resources\\resources-ГГГГ-ММ-ДД.csv (файл на день,
хранится 60 дней, места занимает ~2-3 МБ в сутки).

Отдельно (если надзиратель не запущен, например на серверном ПК для пробы):

    python resource_monitor.py                 # писать журнал в этом окне, Ctrl+C - стоп
    python resource_monitor.py --report        # итоги по всем накопленным дням
    python resource_monitor.py --report --days 3
    python resource_monitor.py --every 5       # писать раз в 5 секунд

Итоги (--report) печатаются на экран и сохраняются в ..\\logs\\resources\\report.txt: среднее,
95-й процентиль и максимум по процессору и памяти (всего и только узла), нагрузка по часам суток
и прикидка на 4, 8, 12 камер с запасом 40%. Если psutil не установлен, журнал не пишется (узел
от этого не страдает).
"""

import argparse
import contextlib
import csv
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean

APP = Path(__file__).resolve().parent
LOG_DIR = APP.parent / "logs" / "resources"
BAYS_TOML = APP / "bays.toml"
KEEP_DAYS = 60
DEFAULT_EVERY_SEC = 10.0
NODE_MARKERS = (
    "site_node.py",
    "watcher.py",
)  # по ним узнаём процессы узла, если pid не передан

COLUMNS = [
    "ts",
    "cameras",  # сколько камер под наблюдением (detect = true в bays.toml)
    "cpu_total_pct",  # загрузка всего процессора, %
    "cpu_max_core_pct",  # самое загруженное ядро, %
    "node_cores",  # сколько ядер занимает узел (1.0 = одно ядро целиком)
    "node_rss_mb",  # память узла, МБ
    "node_threads",
    "ram_used_mb",
    "ram_pct",
    "swap_pct",
    "disk_read_mbps",
    "disk_write_mbps",
    "net_sent_mbps",
    "net_recv_mbps",
    "gpu_util_pct",  # пусто, если видеокарты NVIDIA нет
    "gpu_mem_mb",
]


def _psutil():
    try:
        import psutil

        return psutil
    except ImportError:
        return None


def count_cameras() -> int:
    try:
        with open(BAYS_TOML, "rb") as f:
            cameras = tomllib.load(f).get("camera", [])
        return sum(1 for c in cameras if c.get("detect", True))
    except (OSError, tomllib.TOMLDecodeError):
        return 0


def read_gpu() -> tuple[str, str]:
    """Загрузка и память первой видеокарты NVIDIA; пустые строки, если её нет."""
    if not shutil.which("nvidia-smi"):
        return "", ""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip().splitlines()  # fmt: skip
        util, mem = [part.strip() for part in out[0].split(",")[:2]]
        return util, mem
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return "", ""


def machine_info(psutil) -> dict:
    return {
        "recorded_at": datetime.now().isoformat(timespec="seconds"),
        "computer": platform.node(),
        "os": f"{platform.system()} {platform.release()} {platform.version()}",
        "cpu": platform.processor(),
        "cores_physical": psutil.cpu_count(logical=False),
        "cores_logical": psutil.cpu_count(logical=True),
        "ram_total_mb": round(psutil.virtual_memory().total / 1048576),
        "python": sys.version.split()[0],
    }


class ResourceMonitor(threading.Thread):
    def __init__(
        self, get_node_pid=None, every: float = DEFAULT_EVERY_SEC, log=print
    ) -> None:
        super().__init__(name="resource-monitor", daemon=True)
        self.get_node_pid = get_node_pid
        self.every = every
        self.log = log
        self.stop_event = threading.Event()
        self._procs: dict[
            int, object
        ] = {}  # pid -> psutil.Process (для cpu_percent между замерами)
        self._last_io = None
        self._last_net = None
        self._last_t = None

    # --- процессы узла -----------------------------------------------------------------------
    def _node_processes(self, psutil) -> list:
        root_pid = self.get_node_pid() if self.get_node_pid else None
        found = []
        try:
            if root_pid:
                root = psutil.Process(root_pid)
                found = [root, *root.children(recursive=True)]
            else:  # запущено отдельно: ищем python с site_node.py в командной строке
                for proc in psutil.process_iter(["cmdline"]):
                    cmd = " ".join(proc.info.get("cmdline") or [])
                    if any(marker in cmd for marker in NODE_MARKERS):
                        found.append(proc)
        except psutil.Error:
            return []
        return found

    def _node_usage(self, psutil) -> tuple[float, float, int]:
        cores, rss, threads = 0.0, 0.0, 0
        alive = {}
        for proc in self._node_processes(psutil):
            try:
                known = self._procs.get(proc.pid)
                if known is None:
                    proc.cpu_percent(
                        None
                    )  # первый вызов - только запомнить точку отсчёта
                    alive[proc.pid] = proc
                    continue
                cores += known.cpu_percent(None) / 100.0
                rss += known.memory_info().rss
                threads += known.num_threads()
                alive[proc.pid] = known
            except psutil.Error:
                continue
        self._procs = alive
        return cores, rss / 1048576, threads

    # --- один замер --------------------------------------------------------------------------
    def sample(self, psutil) -> dict:
        now = time.monotonic()
        per_core = psutil.cpu_percent(percpu=True)
        cores, node_rss, node_threads = self._node_usage(psutil)
        memory, swap = psutil.virtual_memory(), psutil.swap_memory()
        row = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "cameras": count_cameras(),
            "cpu_total_pct": round(mean(per_core), 1) if per_core else "",
            "cpu_max_core_pct": round(max(per_core), 1) if per_core else "",
            "node_cores": round(cores, 2),
            "node_rss_mb": round(node_rss),
            "node_threads": node_threads,
            "ram_used_mb": round((memory.total - memory.available) / 1048576),
            "ram_pct": round(memory.percent, 1),
            "swap_pct": round(swap.percent, 1),
        }
        disk = net = None
        with contextlib.suppress(Exception):  # на части систем счётчиков нет
            disk, net = psutil.disk_io_counters(), psutil.net_io_counters()
        elapsed = (now - self._last_t) if self._last_t else None
        if elapsed and disk and net and self._last_io and self._last_net:
            mb = 1048576 * elapsed
            row["disk_read_mbps"] = round(
                (disk.read_bytes - self._last_io.read_bytes) / mb, 2
            )
            row["disk_write_mbps"] = round(
                (disk.write_bytes - self._last_io.write_bytes) / mb, 2
            )
            row["net_sent_mbps"] = round(
                (net.bytes_sent - self._last_net.bytes_sent) / mb, 2
            )
            row["net_recv_mbps"] = round(
                (net.bytes_recv - self._last_net.bytes_recv) / mb, 2
            )
        self._last_io, self._last_net, self._last_t = disk, net, now
        row["gpu_util_pct"], row["gpu_mem_mb"] = read_gpu()
        return row

    # --- файл ---------------------------------------------------------------------------------
    @staticmethod
    def _purge_old() -> None:
        limit = datetime.now() - timedelta(days=KEEP_DAYS)
        for path in LOG_DIR.glob("resources-*.csv"):
            try:
                if datetime.fromtimestamp(path.stat().st_mtime) < limit:
                    path.unlink()
            except OSError:
                pass

    def _append(self, row: dict) -> None:
        path = LOG_DIR / f"resources-{datetime.now():%Y-%m-%d}.csv"
        new = not path.exists()
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            if new:
                writer.writeheader()
            writer.writerow(row)

    def run(self) -> None:
        psutil = _psutil()
        if psutil is None:
            self.log(
                "журнал нагрузки не пишется: не установлен psutil (pip install psutil)"
            )
            return
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            (LOG_DIR / "machine.json").write_text(
                json.dumps(machine_info(psutil), ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
            self._purge_old()
        except OSError as exc:
            self.log(f"журнал нагрузки не пишется: {exc}")
            return
        psutil.cpu_percent(percpu=True)  # точка отсчёта
        self.log(f"журнал нагрузки: {LOG_DIR} (раз в {self.every:g} с)")
        last_purge = time.monotonic()
        while not self.stop_event.wait(self.every):
            try:
                self._append(self.sample(psutil))
                if time.monotonic() - last_purge > 86400:
                    self._purge_old()
                    last_purge = time.monotonic()
            except Exception as exc:  # noqa: BLE001 - журнал нагрузки не должен ронять узел
                self.log(f"замер нагрузки не удался: {type(exc).__name__}: {exc}")


def start_monitor(get_node_pid=None, log=print) -> ResourceMonitor | None:
    """Для надзирателя: запускает журнал в фоне; выключить - переменная ESP_RESOURCE_LOG=0."""
    if os.environ.get("ESP_RESOURCE_LOG", "1") == "0":
        return None
    monitor = ResourceMonitor(get_node_pid=get_node_pid, log=log)
    monitor.start()
    return monitor


# ---- итоги -------------------------------------------------------------------------------------


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def _num(row: dict, key: str):
    try:
        return float(row[key])
    except (KeyError, TypeError, ValueError):
        return None


def load_rows(
    days: int | None, since: str | None = None, until: str | None = None
) -> list[dict]:
    limit = (datetime.now() - timedelta(days=days)).date() if days else None
    rows = []
    for path in sorted(LOG_DIR.glob("resources-*.csv")):
        try:
            day = datetime.strptime(
                path.stem.removeprefix("resources-"), "%Y-%m-%d"
            ).date()
        except ValueError:
            continue
        if limit and day < limit:
            continue
        with open(path, newline="", encoding="utf-8") as f:
            rows.extend(csv.DictReader(f))
    if since:  # "2026-12-04 11:30": сравниваем ISO-строки
        rows = [r for r in rows if r["ts"] >= since.replace(" ", "T")]
    if until:
        rows = [r for r in rows if r["ts"] <= until.replace(" ", "T")]
    return rows


def _stats(rows: list[dict], key: str) -> str:
    values = [v for v in (_num(r, key) for r in rows) if v is not None]
    if not values:
        return "нет данных"
    return f"среднее {mean(values):.1f}, 95% {_percentile(values, 0.95):.1f}, максимум {max(values):.1f}"


def build_report(rows: list[dict]) -> str:
    if not rows:
        return "В журнале нет замеров. Запустите узел (или python resource_monitor.py) и подождите."
    info = {}
    try:
        info = json.loads((LOG_DIR / "machine.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    out = [f"ИТОГИ НАГРУЗКИ: {rows[0]['ts']} - {rows[-1]['ts']}, замеров {len(rows)}"]
    if info:
        out.append(
            f"Компьютер: {info.get('computer')}, {info.get('cpu')}, ядер {info.get('cores_physical')}"
            f" ({info.get('cores_logical')} потоков), память {info.get('ram_total_mb')} МБ,"
            f" {info.get('os')}"
        )
    out += [
        "",
        "Весь компьютер",
        f"  процессор, % : {_stats(rows, 'cpu_total_pct')}",
        f"  самое загруженное ядро, % : {_stats(rows, 'cpu_max_core_pct')}",
        f"  память занято, МБ : {_stats(rows, 'ram_used_mb')}",
        f"  память занято, % : {_stats(rows, 'ram_pct')}",
        f"  подкачка, % : {_stats(rows, 'swap_pct')}",
        f"  сеть принято, МБ/с : {_stats(rows, 'net_recv_mbps')}",
        f"  сеть отдано, МБ/с (x8 = Мбит/с) : {_stats(rows, 'net_sent_mbps')}",
        f"  диск запись, МБ/с : {_stats(rows, 'disk_write_mbps')}",
        f"  видеокарта, % : {_stats(rows, 'gpu_util_pct')}",
        "",
        "Только узел камер",
        f"  занимает ядер : {_stats(rows, 'node_cores')}",
        f"  память, МБ : {_stats(rows, 'node_rss_mb')}",
        "",
        "По числу камер (узел, ядер и память на камеру)",
    ]
    by_cameras = defaultdict(list)
    for row in rows:
        cameras = int(_num(row, "cameras") or 0)
        by_cameras[cameras].append(row)
    per_camera_cores, per_camera_ram = 0.0, 0.0
    for cameras in sorted(by_cameras):
        group = by_cameras[cameras]
        cores = [v for v in (_num(r, "node_cores") for r in group) if v is not None]
        ram = [v for v in (_num(r, "node_rss_mb") for r in group) if v is not None]
        if not cores or cameras == 0:
            out.append(
                f"  камер {cameras}: замеров {len(group)} (на камеру не считаем)"
            )
            continue
        p95_cores, p95_ram = _percentile(cores, 0.95), _percentile(ram, 0.95)
        out.append(
            f"  камер {cameras}: замеров {len(group)}, ядер среднее {mean(cores):.2f}, 95% {p95_cores:.2f}; "
            f"память 95% {p95_ram:.0f} МБ; на камеру {p95_cores / cameras:.2f} ядра, {p95_ram / cameras:.0f} МБ"
        )
        per_camera_cores = max(per_camera_cores, p95_cores / cameras)
        per_camera_ram = max(per_camera_ram, p95_ram / cameras)

    out += ["", "Нагрузка узла по часам суток (ядер: среднее / 95%)"]
    by_hour = defaultdict(list)
    for row in rows:
        value = _num(row, "node_cores")
        if value is not None:
            by_hour[row["ts"][11:13]].append(value)
    for hour in sorted(by_hour):
        out.append(
            f"  {hour}:00  {mean(by_hour[hour]):.2f} / {_percentile(by_hour[hour], 0.95):.2f}"
        )

    if per_camera_cores:
        out += [
            "",
            "Прикидка на будущее (по худшему замеру на камеру, запас 40%; остальные программы на ПК не считаются)",
        ]
        for target in (4, 8, 12, 16):
            cores = per_camera_cores * target * 1.4
            ram = per_camera_ram * target * 1.4
            out.append(
                f"  {target:>2} камер: ~{cores:.1f} ядра процессора под узел, ~{ram / 1024:.1f} ГБ памяти под узел"
            )
        out.append(
            "  Сверху нужны ядра и память под Windows, антивирус и другие программы (обычно 2 ядра и 4 ГБ)."
        )
        out.append(
            "  Если видеокарты NVIDIA нет, считает процессор: это уже учтено выше."
        )
    return "\n".join(out)


def main() -> int:
    if sys.stdout is not None:  # под pythonw окна нет
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--report", action="store_true", help="показать итоги накопленного журнала"
    )
    parser.add_argument(
        "--days", type=int, default=None, help="только последние N суток"
    )
    parser.add_argument(
        "--since", default=None, help='с момента, например "2026-12-04 11:30"'
    )
    parser.add_argument(
        "--until", default=None, help='по момент, например "2026-12-04 12:00"'
    )
    parser.add_argument(
        "--every", type=float, default=DEFAULT_EVERY_SEC, help="секунд между замерами"
    )
    args = parser.parse_args()
    if args.report:
        text = build_report(load_rows(args.days, args.since, args.until))
        print(text)
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            (LOG_DIR / "report.txt").write_text(text + "\n", encoding="utf-8")
            print(f"\nСохранено: {LOG_DIR / 'report.txt'}")
        except OSError:
            pass
        return 0
    if _psutil() is None:
        print("Не установлен psutil: pip install psutil")
        return 1
    monitor = ResourceMonitor(every=args.every)
    monitor.start()
    print("Журнал нагрузки пишется. Ctrl+C - остановить.")
    try:
        while monitor.is_alive():
            time.sleep(1)
    except KeyboardInterrupt:
        monitor.stop_event.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
