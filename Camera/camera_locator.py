"""Поиск камер в локальной сети по MAC-адресу (справочник «Камеры» в ESP, Настройки).

IP камеры меняется (после сбоя питания, смены настроек роутера), MAC - нет. Узел:
1. забирает у ESP справочник «код камеры - MAC - режим (бокс/ворота)» (GET /api/v1/cameras;
   копия лежит в camera_macs.json, чтобы при старте без связи с ESP узел не остался без
   адресов);
2. при старте и когда камера не открывается дольше ~минуты сканирует подсети компьютера
   (TCP-запрос к каждому адресу заполняет ARP-таблицу), читает `arp -a` и находит IP по MAC;
3. если IP камеры из bays.toml не совпал - подставляет найденный (в памяти и в bays.toml) и
   сообщает ESP текущий IP (POST /api/v1/cameras/report-ip) - он виден в справочнике;
4. если камера из справочника найдена в сети, а блока [[camera]] для неё в bays.toml нет, узел
   сам его дописывает и запускает наблюдение: все настройки (логин, порт, поток, зона поиска
   номера, fps...) копируются с уже работающей камеры того же режима, меняются только код и IP.
   Бокс или ворота - поле «Режим» в справочнике ESP.
"""

from __future__ import annotations

import json
import re
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

PROBE_PORT = 554
PROBE_TIMEOUT = 0.6
PROBE_WORKERS = 64
MAX_SUBNETS = 3
MIN_SCAN_INTERVAL_SEC = 60  # не сканировать чаще: на потере камеры её ждёт каждый наблюдатель

ARP_LINE = re.compile(r"^\s*(\d+\.\d+\.\d+\.\d+)\s+((?:[0-9A-Fa-f]{2}[-:]){5}[0-9A-Fa-f]{2})\b")
IGNORED_MACS = {"00-00-00-00-00-00", "FF-FF-FF-FF-FF-FF"}

# Когда камеру завести не с чего скопировать (в bays.toml ещё нет ни одной).
DEFAULT_CAMERA = {
    "rtsp_port": 554,
    "user": "admin",
    "stream_path": "/stream1",
    "model": "TP-Link VIGI C440 4mm",
    "detect": True,
}
GATE_DEFAULTS = {"mode": "gate", "fps": 6, "detect_roi": [], "gate_line": []}


def normalize_mac(value: str | None) -> str | None:
    """'9ca2f4da22ea' / '9c:a2:...' / '9C-A2-F4-DA-22-EA' -> '9C-A2-F4-DA-22-EA'; None, если не MAC."""
    digits = re.sub(r"[^0-9A-Fa-f]", "", value or "").upper()
    if len(digits) != 12:
        return None
    return "-".join(digits[i : i + 2] for i in range(0, 12, 2))


def parse_arp(text: str) -> dict[str, str]:
    """Вывод `arp -a` -> {MAC: IP}. Строки-заголовки, нулевые и широковещательные MAC пропускаются."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        match = ARP_LINE.match(line)
        if not match:
            continue
        mac = normalize_mac(match.group(2))
        if mac and mac not in IGNORED_MACS and not mac.startswith("01-00-5E"):
            found[mac] = match.group(1)
    return found


def local_scan_hosts(max_subnets: int = MAX_SUBNETS) -> list[str]:
    """Адреса /24-подсетей, в которых у компьютера есть IPv4 (своего адреса нет в списке)."""
    own: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            own.add(info[4][0])
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # ничего не шлёт: только выбирает исходящий адрес
            own.add(probe.getsockname()[0])
    except OSError:
        pass
    usable = sorted(ip for ip in own if not ip.startswith(("127.", "169.254.", "0.")))
    usable.sort(key=lambda ip: (not ip.startswith("192.168."), not ip.startswith("10."), ip))
    hosts: list[str] = []
    seen: set[str] = set()
    for ip in usable:
        prefix = ip.rsplit(".", 1)[0]
        if prefix in seen or len(seen) >= max_subnets:
            continue
        seen.add(prefix)
        hosts.extend(f"{prefix}.{n}" for n in range(1, 255) if f"{prefix}.{n}" != ip)
    return hosts


def probe_hosts(hosts: list[str], port: int = PROBE_PORT, timeout: float = PROBE_TIMEOUT) -> None:
    """TCP-запрос к каждому адресу: даже закрытый порт заставляет Windows спросить MAC (ARP)."""

    def knock(host: str) -> None:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                pass
        except OSError:
            pass

    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as pool:
        list(pool.map(knock, hosts))


def read_arp_table() -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(["arp", "-a"], capture_output=True, creationflags=flags, timeout=15)
    return result.stdout.decode("latin-1", errors="replace")  # MAC и IP - ASCII, кириллица не нужна


def scan_for_macs(wanted: set[str]) -> dict[str, str]:
    """{MAC: IP} для камер из `wanted`, найденных сейчас в локальной сети."""
    probe_hosts(local_scan_hosts())
    table = parse_arp(read_arp_table())
    return {mac: ip for mac, ip in table.items() if mac in wanted}


def set_camera_ip(toml_path: Path, camera_id: str, ip: str) -> bool:
    """Меняет `ip = "..."` в блоке [[camera]] с этим id, остальной файл не трогает.
    True - строка найдена и записана."""
    text = toml_path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    in_camera = False
    block_start = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[["):
            in_camera = stripped == "[[camera]]"
            block_start = index if in_camera else None
        elif stripped.startswith("[") and not stripped.startswith("[["):
            in_camera = False
        if in_camera and re.match(rf'^id\s*=\s*"{re.escape(camera_id)}"\s*(#.*)?$', stripped):
            # ip этого блока: от начала блока до следующего заголовка
            for j in range(block_start or index, len(lines)):
                if j > index and lines[j].lstrip().startswith("["):
                    return False
                if re.match(r'^\s*ip\s*=\s*"[^"]*"', lines[j]):
                    ending = "\r\n" if lines[j].endswith("\r\n") else "\n"
                    lines[j] = re.sub(r'"[^"]*"', f'"{ip}"', lines[j], count=1).rstrip("\r\n") + ending
                    toml_path.write_text("".join(lines), encoding="utf-8")
                    return True
            return False
    return False


# -- автоматическое добавление камеры в bays.toml ---------------------------------------------


def format_toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(format_toml_value(item) for item in value) + "]"
    raise TypeError(f"не умею записывать в TOML: {type(value).__name__}")


def pick_template(cameras: dict[str, dict], mode: str) -> tuple[str | None, dict]:
    """С какой камеры копировать настройки: первая того же режима, иначе любая, иначе шаблон
    по умолчанию. Возвращает (код камеры-образца или None, настройки)."""
    for code, camera in cameras.items():
        if camera.get("mode", "bay") == mode:
            return code, camera
    for code, camera in cameras.items():
        return code, camera
    return None, DEFAULT_CAMERA


def new_camera_from_template(code: str, ip: str, mode: str, template: dict) -> dict:
    """Настройки новой камеры: всё с образца, кроме кода и IP; режим - по справочнику."""
    camera = {"id": code, "ip": ip}
    camera.update({k: v for k, v in template.items() if k not in ("id", "ip")})
    template_mode = template.get("mode", "bay")
    if mode == "gate" and template_mode != "gate":
        camera.update(GATE_DEFAULTS)  # образца-ворот нет: параметры ворот по умолчанию
        camera.pop("plate_zone", None)
    elif mode != "gate" and template_mode == "gate":
        camera.pop("mode", None)
        for key in ("fps", "gate_line", "motion_threshold"):
            camera.pop(key, None)
        camera["detect_roi"] = []
    camera.setdefault("detect", True)
    return camera


def render_camera_block(camera: dict, source: str | None) -> str:
    lines = [
        "",
        "# Добавлено автоматически по справочнику камер ESP (camera_locator.py): "
        + (f"настройки скопированы с {source}." if source else "настройки по умолчанию."),
        "[[camera]]",
        f"id = {format_toml_value(camera['id'])}",
        f"ip = {format_toml_value(camera['ip'])}",
    ]
    for key, value in camera.items():
        if key not in ("id", "ip"):
            lines.append(f"{key} = {format_toml_value(value)}")
    return "\n".join(lines) + "\n"


def append_camera_block(toml_path: Path, camera: dict, source: str | None) -> None:
    text = toml_path.read_text(encoding="utf-8")
    if re.search(rf'^id\s*=\s*"{re.escape(camera["id"])}"', text, re.MULTILINE):
        return  # блок с таким id уже есть (закомментированный образец с «# id» не считается)
    if text and not text.endswith("\n"):
        text += "\n"
    toml_path.write_text(text + render_camera_block(camera, source), encoding="utf-8")


class CameraLocator:
    """Находит IP камер по MAC, держит конфиг узла в актуальном состоянии и заводит новые."""

    def __init__(
        self,
        backend: str,
        headers: dict,
        cameras: dict[str, dict],
        toml_path: Path,
        cache_path: Path,
        log: Callable[[str], None] = print,
    ) -> None:
        self.backend, self.headers = backend, headers
        self.cameras = cameras  # те же словари, что у наблюдателей: правка ip видна сразу
        self.toml_path, self.cache_path, self.log = toml_path, cache_path, log
        self.macs: dict[str, str] = {}  # код камеры -> MAC
        self.modes: dict[str, str] = {}  # код камеры -> "bay" / "gate"
        self.on_new_camera: Callable[[dict], None] | None = None
        self._lock = threading.Lock()
        self._last_scan = 0.0
        self._last_found: dict[str, str] = {}  # MAC -> IP последнего сканирования
        self._missing_logged: set[str] = set()

    # -- справочник MAC -------------------------------------------------------------------

    def refresh_directory(self) -> bool:
        """Забирает справочник у ESP; без связи берёт копию из camera_macs.json."""
        try:
            with httpx.Client(
                base_url=self.backend, headers=self.headers, timeout=20.0, trust_env=False
            ) as client:
                response = client.get("/api/v1/cameras")
                response.raise_for_status()
                rows = response.json()
            self.macs = {row["code"]: row["mac"] for row in rows if normalize_mac(row["mac"])}
            self.modes = {row["code"]: row.get("mode") or "bay" for row in rows}
            try:
                self.cache_path.write_text(
                    json.dumps({"macs": self.macs, "modes": self.modes}), encoding="utf-8"
                )
            except OSError:
                pass
            return True
        except (httpx.HTTPError, OSError, ValueError, KeyError) as exc:
            if not self.macs:
                try:
                    cached = json.loads(self.cache_path.read_text(encoding="utf-8"))
                    self.macs, self.modes = cached["macs"], cached.get("modes", {})
                except (OSError, ValueError, KeyError, TypeError):
                    self.macs, self.modes = {}, {}
            self.log(
                f"справочник камер не получен ({type(exc).__name__}), беру сохранённый: {len(self.macs)}"
            )
            return False

    # -- поиск -----------------------------------------------------------------------------

    def _scan(self, force: bool) -> dict[str, str]:
        """Сканирует сеть (не чаще раза в минуту, если не force); {MAC: IP} найденных камер.
        Вызывать под self._lock."""
        wanted = {normalize_mac(mac) for mac in self.macs.values()} - {None}
        if not wanted:
            return {}
        if not force and time.monotonic() - self._last_scan < MIN_SCAN_INTERVAL_SEC:
            return self._last_found
        try:
            self._last_found = scan_for_macs(wanted)  # type: ignore[arg-type]
        except (OSError, subprocess.SubprocessError) as exc:
            self.log(f"поиск камер по MAC не удался: {type(exc).__name__}: {exc}")
            self._last_found = {}
        self._last_scan = time.monotonic()
        return self._last_found

    def locate(self, camera: dict, *, force: bool = False) -> str | None:
        """Новый IP камеры (если найден по MAC и отличается от текущего), иначе None.
        Адрес сразу подставляется в camera['ip'] и bays.toml."""
        with self._lock:
            code = camera["id"]
            mac = normalize_mac(self.macs.get(code))
            if mac is None:
                return None
            found = self._scan(force)
            ip = found.get(mac)
            if ip is None:
                self.log(f"{code}: камера с MAC {mac} в сети не найдена")
                return None
            self._report(code, ip)
            if ip == camera.get("ip"):
                return None
            old = camera.get("ip")
            camera["ip"] = ip
            saved = set_camera_ip(self.toml_path, code, ip)
            self.log(
                f"{code}: камера с MAC {mac} найдена по адресу {ip} (был {old}); "
                + ("bays.toml обновлён" if saved else "bays.toml не изменён - правьте вручную")
            )
            return ip

    def discover_new(self) -> list[dict]:
        """Камеры справочника, найденные в сети, но не заведённые в bays.toml: дописывает им блок
        [[camera]] (настройки с работающей камеры того же режима) и запускает наблюдение."""
        added: list[dict] = []
        with self._lock:
            pending = [code for code in self.macs if code not in self.cameras]
            if not pending:
                return []
            found = self._scan(force=False)
            for code in pending:
                mac = normalize_mac(self.macs[code])
                ip = found.get(mac or "")
                if ip is None:
                    if code not in self._missing_logged:
                        self._missing_logged.add(code)
                        self.log(f"{code}: камера с MAC {mac} в сети не найдена (проверю позже)")
                    continue
                self._missing_logged.discard(code)
                mode = self.modes.get(code, "bay")
                source, template = pick_template(self.cameras, mode)
                camera = new_camera_from_template(code, ip, mode, template)
                try:
                    append_camera_block(self.toml_path, camera, source)
                    saved = "блок [[camera]] дописан в bays.toml"
                except OSError as exc:
                    saved = f"bays.toml не записан ({type(exc).__name__}), работает до перезапуска"
                self.cameras[code] = camera
                self._report(code, ip)
                self.log(
                    f"{code}: найдена новая камера по адресу {ip}, режим «{mode}», настройки с "
                    f"{source or 'шаблона по умолчанию'}; {saved}"
                )
                added.append(camera)
        for camera in added:  # наблюдение запускаем уже без блокировки
            if self.on_new_camera is not None:
                try:
                    self.on_new_camera(camera)
                except Exception as exc:  # noqa: BLE001 - одна камера не должна ронять узел
                    self.log(f"{camera['id']}: наблюдение не запущено: {type(exc).__name__}: {exc}")
        return added

    def sync_all(self) -> None:
        """Старт узла: обновить справочник, найти все камеры, поправить IP, завести новые."""
        self.refresh_directory()
        with self._lock:
            found = self._scan(force=True)
        for code, mac in self.macs.items():
            ip = found.get(normalize_mac(mac) or "")
            camera = self.cameras.get(code)
            if ip is None:
                if camera is not None:
                    self.log(f"{code}: камера с MAC {mac} в сети не найдена")
                continue
            if camera is not None:
                self.locate(camera, force=False)
        self.discover_new()

    def _report(self, code: str, ip: str) -> None:
        try:
            with httpx.Client(
                base_url=self.backend, headers=self.headers, timeout=20.0, trust_env=False
            ) as client:
                client.post("/api/v1/cameras/report-ip", json={"code": code, "ip": ip}).raise_for_status()
        except (httpx.HTTPError, OSError) as exc:
            self.log(f"{code}: не удалось сообщить IP в ESP ({type(exc).__name__})")
