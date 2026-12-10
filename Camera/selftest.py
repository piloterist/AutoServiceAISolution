"""Самопроверка узла на площадке: камера, кадр, связь с сервером ESP, токен, распознавание.

    python selftest.py            полная проверка (используется установщиком), ~40 секунд
    python selftest.py --quick    без чтения кадра и распознавания (для окна «Состояние»)

Печатает строки «OK|ЗАГОЛОВОК|подробности», «WARN|...» или «FAIL|...»: их читает установщик.
Код выхода 1, если есть хотя бы одно FAIL. Ничего не меняет, кроме файла captures/install_test.jpg.
"""

import argparse
import os
import socket
import sys
import time

import httpx
from dotenv import load_dotenv

import bay_events as be

RESULTS: list[str] = []


def report(level: str, title: str, details: str = "") -> None:
    line = f"{level}|{title}|{details}"
    RESULTS.append(line)
    print(line, flush=True)


def check_camera_port(camera: dict) -> bool:
    ip, port = camera["ip"], int(camera["rtsp_port"])
    try:
        with socket.create_connection((ip, port), timeout=5):
            report("OK", "Камера в сети", f"{ip}:{port} отвечает")
            return True
    except OSError as exc:
        report("FAIL", "Камера не отвечает", f"{ip}:{port}: {exc}. Проверьте IP камеры и кабель")
        return False


def grab_frame(camera: dict):
    import cv2

    import keyring

    from stream_check import KEYRING_SERVICE, build_url, open_capture

    # Пароль берём сами, а не через stream_check.get_password(): без него он запросил бы
    # ввод в консоли, а здесь консоли может не быть и ждать нельзя.
    password = os.environ.get("CAMERA_PASSWORD") or keyring.get_password(
        KEYRING_SERVICE, camera["user"]
    )
    if not password:
        report("FAIL", "Нет пароля камеры", "в Диспетчере учётных данных Windows пароль не найден")
        return None

    url = build_url(
        camera["ip"], str(camera["rtsp_port"]), camera["user"], password, camera["stream_path"],
        mask=False,
    )  # fmt: skip
    cap = open_capture(url)
    if not cap.isOpened():
        report(
            "FAIL", "Поток камеры не открылся",
            "неверный логин/пароль или путь потока (обычно /stream1)",
        )  # fmt: skip
        return None
    frame, frames, started = None, 0, time.monotonic()
    try:
        while time.monotonic() - started < 6:
            ok, candidate = cap.read()
            if ok and candidate is not None:
                frames += 1
                if frames > 10:  # первые кадры после подключения бывают битыми
                    frame = candidate
    finally:
        cap.release()
    if frame is None:
        report("FAIL", "Камера не отдаёт кадры", "поток открылся, но кадров нет")
        return None
    height, width = frame.shape[:2]
    fps = frames / max(time.monotonic() - started, 0.1)
    out = be.ROOT / "captures"
    out.mkdir(exist_ok=True)
    cv2.imwrite(str(out / "install_test.jpg"), frame)
    report("OK", "Кадр с камеры получен", f"{width}x{height}, ~{fps:.0f} кадр/с, снимок captures/install_test.jpg")
    return frame


def check_backend(url: str, token: str | None) -> None:
    base = url.rstrip("/")
    try:
        with httpx.Client(timeout=15, trust_env=False) as client:
            health = client.get(base + "/health")
            if health.status_code != 200:
                report("FAIL", "Сервер ESP не здоров", f"{base}/health -> {health.status_code}")
                return
            report("OK", "Сервер ESP доступен", base)
            if not token:
                report("FAIL", "Нет токена сервера", "в Диспетчере учётных данных токен не найден")
                return
            pending = client.get(
                base + "/api/v1/bays/snapshot-requests/pending",
                headers={"Authorization": f"Bearer {token}"},
            )
            if pending.status_code == 200:
                report("OK", "Токен принят сервером", "узел сможет отправлять события и кадры")
            elif pending.status_code in (401, 403):
                report("FAIL", "Токен не принят сервером", "проверьте API_TOKEN (ответ 401/403)")
            else:
                report("WARN", "Неожиданный ответ сервера", f"{pending.status_code}")
    except httpx.HTTPError as exc:
        report("FAIL", "Нет связи с сервером ESP", f"{base}: {type(exc).__name__}: {exc}")


def check_recognition(frame, camera: dict) -> None:
    from plate_pipeline import PlatePipeline

    try:
        pipeline = PlatePipeline(roi=camera.get("detect_roi") or None)
        pipeline.detect(frame)  # прогрев
        started = time.perf_counter()
        runs = 3
        found = None
        for _ in range(runs):
            found = pipeline.detect(frame)
        ms = (time.perf_counter() - started) / runs * 1000
    except Exception as exc:  # noqa: BLE001 - любая причина важна для отчёта
        report("FAIL", "Распознавание не запустилось", f"{type(exc).__name__}: {exc}")
        return
    level = "OK" if ms < 1500 else "WARN"
    note = "" if level == "OK" else " (медленно: узел будет отставать)"
    seen = "номер в кадре найден" if found is not None else "номера в кадре нет (так и должно быть без машины)"
    report(level, "Распознавание номеров работает", f"{ms:.0f} мс на кадр, {seen}{note}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    load_dotenv(be.ROOT / ".env")
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()

    import keyring

    config = be.load_config()
    camera = config["camera"][0]
    reachable = check_camera_port(camera)
    token = os.environ.get("ESP_API_TOKEN") or keyring.get_password("esp-backend", "api")
    backend = os.environ.get("ESP_BACKEND_URL")
    if backend:
        check_backend(backend, token)
    else:
        report("FAIL", "Не задан адрес сервера", "ESP_BACKEND_URL отсутствует в app\\.env")

    if not args.quick and reachable:
        frame = grab_frame(camera)
        if frame is not None:
            check_recognition(frame, camera)

    return 1 if any(line.startswith("FAIL|") for line in RESULTS) else 0


if __name__ == "__main__":
    sys.exit(main())
