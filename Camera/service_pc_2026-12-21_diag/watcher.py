"""Наблюдатель за камерой: поток -> номер -> трекер бокса -> события в облако ESP.

Один поток на камеру. Читает RTSP непрерывно (иначе буфер копит задержку), раз в
1/fps секунд распознаёт номер, ведёт BayTracker и отправляет подтверждённые въезды и
выезды на бэкенд (кадр события - JPEG в base64; бэкенд кладёт его на Яндекс.Диск).
События не теряются: недоставленные ждут в очереди, пока бэкенд не ответит.
"""

import base64
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import httpx

import bay_events as be
from bay_tracker import EMPTY, BayTracker, Event, TrackerConfig
from gate_tracker import GateConfig, GateTracker, MotionGate
from mirror_sink import MirrorSink
from plate_pipeline import PlatePipeline, jpeg_bytes
from vehicle_presence import VehiclePresence, appearance, ensure_model
from read_log import ReadLog
from stream_check import build_url, get_password, open_capture

KNOWN_REFRESH_SEC = 600
BAY_REFRESH_SEC = 60
RECONNECT_SEC = 5
# Столько неудачных открытий потока подряд (каждое до 30 с) - и ищем камеру по MAC: возможно,
# у неё сменился IP (camera_locator.py).
RELOCATE_AFTER_FAILURES = 2
# Часы ПК расходятся с сервером больше чем на столько секунд - время событий исправляется (см. _track_clock).
CLOCK_SKEW_LIMIT_SEC = 60.0
MAX_OUTBOX = 200
FRAME_EVERY_SEC = 60  # свежий кадр бокса для страницы («Сейчас»), старый заменяется
FRAME_MAX_WIDTH = 1280  # для страницы хватает; полный кадр (1920) уходит только с событиями
FRAME_QUALITY = 75
WORK_MARGIN = timedelta(minutes=30)  # кадр шлём в рабочие часы цеха +- полчаса
HEARTBEAT_SEC = 30
CAMERA_STALE_SEC = 20  # кадров не было столько - камера считается недоступной
ACTIVE_HOLD_SEC = 5  # после номера или движения в боксе столько секунд держим полную частоту
GATE_FPS = 6  # ворота: проезд длится 1-3 секунды, нужна частота выше, чем у бокса
GATE_MOTION_HOLD_SEC = 4.0  # после движения/номера держим полную частоту (датчик движения ворот)
PRESENCE_RETRY_SEC = 600  # модель детектора не скачалась: повторная попытка
VEHICLE_CHECK_SEC = 2.0  # как часто проверяем «машина в боксе», пока выезд ждёт подтверждения
DIAG_SEC = 300.0  # раз в сколько секунд писать в журнал состояние трекера занятого бокса


def log(message: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


class FrameReader(threading.Thread):
    """Вычитывает поток без остановки и хранит только последний кадр нужной частоты.

    Распознавание и отправка событий занимают от долей секунды до секунд (выгрузка кадра на
    Яндекс.Диск идёт внутри запроса к бэкенду). Если читать поток в том же цикле, камера
    копит пакеты, часть теряется - в логе `bad cseq`, битые кадры, обрыв потока.
    """

    def __init__(self, cap, fps: float):
        super().__init__(name="frame-reader", daemon=True)
        self.cap, self.fps = cap, fps
        self.alive = True
        self.last_grab = time.time()  # когда камера в последний раз отдала кадр
        self._latest: tuple[float, object] | None = None
        self._ready = threading.Condition()
        self._stopped = False

    def stop(self) -> None:
        self._stopped = True

    def take(self, timeout: float = 1.0) -> tuple[float, object] | None:
        with self._ready:
            if self._latest is None:
                self._ready.wait(timeout)
            item, self._latest = self._latest, None
            return item

    def run(self) -> None:
        last = 0.0
        while not self._stopped:
            if not self.cap.grab():
                self.alive = False
                with self._ready:
                    self._ready.notify_all()
                return
            now = time.time()
            self.last_grab = now
            if now - last < 1.0 / self.fps:
                continue
            last = now
            ok, frame = self.cap.retrieve()
            if ok and frame is not None:
                with self._ready:
                    self._latest = (now, frame)
                    self._ready.notify()


class CameraWatcher(threading.Thread):
    def __init__(
        self, camera: dict, defaults: dict, detection: dict, backend: str, headers: dict,
        locator=None,
    ):  # fmt: skip
        super().__init__(name=f"watch-{camera['id']}", daemon=True)
        self.camera = camera
        self.locator = locator  # CameraLocator: найдёт новый IP камеры по MAC, если он сменился
        # mode = "gate": ворота кузовного цеха (машина проезжает мимо камеры, не останавливаясь),
        # вместо слежения за боксом (BayTracker) ведётся GateTracker.
        self.mode = camera.get("mode", "bay")
        self.gate = self.mode == "gate"
        self.fps = float(camera.get("fps", GATE_FPS if self.gate else detection.get("fps", 3)))
        self.motion_threshold = float(camera.get("motion_threshold", detection.get("motion_threshold", 0)))
        self.gate_fields = {k: v for k, v in detection.items() if k in GateConfig.__dataclass_fields__}
        # Пока в кадре нет номера и бокс пуст, достаточно редких проверок: это в разы дешевле.
        self.idle_fps = float(detection.get("idle_fps", 1))
        self.frame_every = float(detection.get("frame_every_sec", FRAME_EVERY_SEC))
        tracker_fields = {
            k: v for k, v in detection.items() if k in TrackerConfig.__dataclass_fields__
        }
        self.tracker_fields = {"exit_hold_sec": float(defaults.get("exit_hold_sec", 20)), **tracker_fields}
        self.roi = camera.get("detect_roi") or None
        # Проверка кадром, что машина не осталась в боксе (vehicle_presence.py): выезд по номеру
        # подтверждается, только когда в зоне бокса машины нет.
        self.vehicle_check = bool(detection.get("vehicle_check", True))
        self.presence: VehiclePresence | None = None  # детектор «машина в боксе», когда готов
        self.vehicle_params = {
            "min_score": float(detection.get("vehicle_min_score", 0.25)),
            "min_area": float(detection.get("vehicle_min_area", 0.10)),
            "zone": camera.get("vehicle_zone") or None,
        }
        self.backend, self.headers = backend, headers
        self.mirror = MirrorSink(lambda text: log(f"{camera['id']}: {text}"))  # двойная запись (по .env)
        self.outbox: deque[dict] = deque(maxlen=MAX_OUTBOX)
        self.known: dict[str, str] = {}
        self.bay_id: str | None = None
        self.occupied_plate: str | None = None  # что бэкенд знает о боксе на старте
        self.schedule: dict | None = None  # рабочие часы цеха из карточки бокса
        self.tz = ZoneInfo(defaults.get("timezone", "Europe/Moscow"))
        self.reader: FrameReader | None = None
        self.stop_event = threading.Event()
        # На сколько секунд часы этого ПК впереди часов сервера (по заголовку Date ответа). Больше
        # clock_skew_limit_sec - время событий исправляется на эту величину (2026-12-10: часы нового ПК
        # шли на 5 часов вперёд и въезд «из будущего» сломал историю бокса).
        self.clock_skew = 0.0

    # ---- бэкенд ------------------------------------------------------------------

    def _client(self) -> httpx.Client:
        # trust_env=False: системные прокси не должны перехватывать обращения к бэкенду.
        return httpx.Client(base_url=self.backend, headers=self.headers, timeout=30.0, trust_env=False)

    def _track_clock(self, response: httpx.Response) -> None:
        """Сверяет часы ПК с часами сервера по заголовку Date (точность до секунды-двух)."""
        try:
            server = parsedate_to_datetime(response.headers["date"]).timestamp()
        except (KeyError, TypeError, ValueError):
            return
        skew = time.time() - server
        skew = skew if abs(skew) > CLOCK_SKEW_LIMIT_SEC else 0.0
        if skew != self.clock_skew:
            log(
                f"{self.camera['id']}: часы ПК расходятся с сервером на {skew:+.0f} с - "
                + ("время событий исправляется" if skew else "расхождения больше нет")
            )
        self.clock_skew = skew

    def _find_bay(self, client: httpx.Client) -> dict | None:
        response = client.get("/api/v1/bays")
        response.raise_for_status()
        self._track_clock(response)
        for bay in response.json()["bays"]:
            if bay.get("camera_code") == self.camera["id"] and bay.get("enabled", True):
                return bay
        return None

    def _refresh_known(self, client: httpx.Client) -> None:
        response = client.get("/api/v1/bays/known-plates")
        response.raise_for_status()
        self.known = {p["plate"]: p["work_order_number"] for p in response.json()["plates"]}
        log(f"{self.camera['id']}: известных номеров из заказ-нарядов: {len(self.known)}")

    def _flush(self, client: httpx.Client) -> None:
        while self.outbox:
            body = self.outbox[0]
            if self.bay_id is None:
                return
            response = client.post(f"/api/v1/bays/{self.bay_id}/events", json=body)
            response.raise_for_status()
            self._mirror_snapshot(body, response)
            self.outbox.popleft()
            log(f"{self.camera['id']}: событие {body['event_type']} доставлено в ESP")

    def _mirror_snapshot(self, body: dict, response: httpx.Response) -> None:
        """Двойная запись: кадр события - ещё и на локальный диск, под тем же путём, что в облаке
        (Bays/<бокс>/<событие>.jpg). Только у событий, чей кадр облако себе сохранило."""
        if body.get("event_type") not in ("entry_confirmed", "exit_confirmed"):
            return
        try:
            saved = response.json()
            if saved.get("has_snapshot") and saved.get("id"):
                self.mirror.save_snapshot(self.bay_id, str(saved["id"]), body.get("snapshot_base64"))
        except ValueError:
            pass

    def in_work_hours(self, now: float) -> bool:
        """Рабочие часы цеха (+- полчаса). Без расписания шлём всегда."""
        schedule = self.schedule
        if not schedule or not schedule.get("work_start") or not schedule.get("work_end"):
            return True
        local = datetime.fromtimestamp(now, self.tz)
        if schedule.get("work_days") and local.weekday() not in schedule["work_days"]:
            return False
        start = datetime.combine(local.date(), datetime.strptime(schedule["work_start"], "%H:%M:%S").time(), self.tz)
        end = datetime.combine(local.date(), datetime.strptime(schedule["work_end"], "%H:%M:%S").time(), self.tz)
        return start - WORK_MARGIN <= local <= end + WORK_MARGIN

    @property
    def camera_ok(self) -> bool:
        reader = self.reader
        return reader is not None and reader.alive and time.time() - reader.last_grab < CAMERA_STALE_SEC

    def _heartbeat_loop(self) -> None:
        """Раз в полминуты сообщает бэкенду: узел жив, камера отдаёт (не отдаёт) видео. Идёт в
        отдельном потоке: пока поток камеры не открывается (таймаут 30 с), узел всё равно виден."""
        code = self.camera["id"]
        failures = 0
        first = True  # первый сигнал сразу при старте, не через полминуты
        with self._client() as client:
            while first or not self.stop_event.wait(HEARTBEAT_SEC):
                first = False
                self.mirror.post_heartbeat(code, self.camera_ok)  # в зеркало независимо от облака
                try:
                    client.post(
                        "/api/v1/bays/heartbeat",
                        json={"camera_code": code, "camera_ok": self.camera_ok},
                    ).raise_for_status()
                    if failures:
                        log(f"{code}: сигнал узла на сервер снова проходит")
                        failures = 0
                except Exception as exc:  # noqa: BLE001 - поток сигнала не должен умирать молча
                    failures += 1  # бэкенд недоступен или сбой: следующая попытка через полминуты
                    if failures in (1, 10) or failures % 100 == 0:
                        log(f"{code}: сигнал узла не доставлен ({type(exc).__name__}: {exc})")

    def _post_latest_frame(self, client: httpx.Client, frame) -> None:
        """Свежий кадр бокса раз в минуту: мастер видит, что в боксе происходит сейчас, и пропущенный
        выезд (бокс «занят», а на кадре пусто) заметен сразу."""
        jpeg = jpeg_bytes(frame, FRAME_MAX_WIDTH, FRAME_QUALITY)
        if not jpeg:
            return
        try:
            response = client.post(
                f"/api/v1/bays/{self.bay_id}/latest-frame",
                json={"snapshot_base64": base64.b64encode(jpeg).decode()},
            )
            response.raise_for_status()
        except (httpx.HTTPError, OSError) as exc:
            log(f"{self.camera['id']}: кадр бокса не отправлен ({type(exc).__name__})")
        self.mirror.post_latest_frame(self.bay_id, jpeg)  # и в локальное зеркало (если включено)

    # ---- события -----------------------------------------------------------------

    def _appearance(self, frame) -> list[float] | None:
        presence = self.presence
        if presence is None:
            return None
        try:
            found = presence.check(frame)
            if found is None or not found.present or found.box is None:
                return None
            return appearance(frame, found.box)
        except Exception as exc:  # noqa: BLE001 - отпечаток необязателен: событие уйдёт и без него
            log(f"{self.camera['id']}: отпечаток внешнего вида не снят ({type(exc).__name__})")
            return None

    def _queue(self, event: Event, conn, look: list[float] | None = None) -> None:
        result = event.result
        entry = event.kind == "entry_confirmed"
        found = event.kind == "plate_found"
        note = result.summary
        if result.matched and result.work_order_number:
            fixed = " (номер исправлен по базе)" if result.raw and result.raw != result.plate else ""
            note = f"заказ-наряд {result.work_order_number}{fixed}; {note}"
        if self.gate:
            note = f"проезд ворот: {'въезд' if entry else 'выезд'}; {note}"
        elif found:
            note = f"повторное распознавание: {note}"
        elif not entry:
            note = f"выезд по треку номера; {note}"
            if event.extra:
                note = f"{note}; {event.extra}"
        body = {
            "event_type": event.kind,
            "plate": result.plate,
            "ocr_confidence": min(max(result.confidence, 0.0), 1.0),
            "occurred_at": datetime.fromtimestamp(event.t - self.clock_skew).astimezone().isoformat(),
            "note": note[:500],
            # Ворота: нечитаемый или ненадёжный номер проверяет человек и у въезда, и у выезда.
            "needs_review": (entry or self.gate) and not result.reliable,  # plate_found правит заезд сам
            "source": "auto",
        }
        jpeg = jpeg_bytes(event.frame) if event.frame is not None else None
        if jpeg:
            body["snapshot_base64"] = base64.b64encode(jpeg).decode()
        if entry and result.plate is None and not self.gate and event.frame is not None:
            # Въезд без номера: «отпечаток» внешнего вида (цвет кузова), чтобы сервер отличил другую
            # машину от той же, которую подняли на подъёмник (2026-12-14, Бокс 2).
            look = look or self._appearance(event.frame)
            if look:
                body["appearance"] = look
        self.outbox.append(body)
        if not found:  # plate_found правит текущий заезд на сервере, в местный журнал интервалов не пишется
            try:
                be.record_event(
                    conn, bay_id=self.bay_id or self.camera["id"], camera_id=self.camera["id"],
                    event_type=event.kind, plate_normalized=result.plate, ocr_confidence=result.confidence,
                    review_status="needs_review" if body["needs_review"] else "auto", note=note,
                )  # fmt: skip
            except Exception as exc:  # noqa: BLE001 - сбой местного журнала не должен убивать поток камеры
                log(f"{self.camera['id']}: местный журнал событий не записал {event.kind} ({type(exc).__name__}: {exc})")
        log(
            f"{self.camera['id']}: {event.kind} номер {result.plate} "
            f"(по базе: {result.matched}, надёжно: {result.reliable}) - {result.summary}"
        )

    def _start_presence_loader(self) -> None:
        """Детектор «машина в боксе» готовится В ФОНЕ: модель (36 МБ) может скачиваться минутами по
        слабому каналу площадки, а узел всё это время должен наблюдать и слать сигнал «я на связи».
        Пока детектор не готов (или модели нет), выезд подтверждается только по номеру."""
        cam = self.camera["id"]
        if not self.vehicle_check:
            log(f"{cam}: проверка выезда кадром выключена настройкой")
            return

        def load() -> None:
            while not self.stop_event.is_set():
                model = ensure_model()
                if model is not None:
                    try:
                        self.presence = VehiclePresence(model, **self.vehicle_params)
                    except Exception as exc:  # noqa: BLE001 - сбой модели не должен останавливать узел
                        log(f"{cam}: детектор машин не запустился ({type(exc).__name__}), проверка выезда кадром отключена")
                        return
                    log(f"{cam}: проверка выезда кадром включена (машина в боксе не даст подтвердить выезд)")
                    return
                log(f"{cam}: модель детектора машин не скачалась, повторю через 10 минут; выезд пока подтверждается только по номеру")
                if self.stop_event.wait(PRESENCE_RETRY_SEC):
                    return

        threading.Thread(target=load, name="vehicle-model", daemon=True).start()

    # ---- основной цикл -------------------------------------------------------------

    def stop(self) -> None:
        self.stop_event.set()

    def run(self) -> None:
        cam = self.camera
        # Сигнал «я на связи» - первым делом, до загрузки моделей: пока они грузятся, узел виден.
        threading.Thread(target=self._heartbeat_loop, name="heartbeat", daemon=True).start()
        log(f"{cam['id']}: загружаю модели распознавания номера...")
        pipeline = PlatePipeline(roi=self.roi, layered=not self.gate)
        if not self.gate:  # ворота: проверка кадром не нужна
            self._start_presence_loader()
        motion = MotionGate(self.motion_threshold, GATE_MOTION_HOLD_SEC) if self.gate else None
        conn = be.connect()
        readlog = ReadLog(cam["id"])
        track = 0  # номер «следа» машины для журнала чтения номера (см. read_log.py)
        password = get_password(cam["user"])

        def stream_url() -> str:  # IP берём каждый раз: locator мог подставить новый
            return build_url(
                cam["ip"], str(cam["rtsp_port"]), cam["user"], password,
                cam["stream_path"], mask=False,
            )  # fmt: skip

        open_failures = 0
        tracker: BayTracker | None = None
        last_refresh = {"known": 0.0, "bay": 0.0}
        failures = 0
        last_frame_post = 0.0
        last_processed = 0.0
        last_vehicle_check = 0.0
        last_diag = 0.0  # когда в журнал последний раз писали, что ждёт трекер занятого бокса
        last_det_at = None  # когда в кадре последний раз находили номер
        last_vehicle_seen: bool | None = None
        active_until = 0.0
        down_since: float | None = None  # когда камера пропала (для строк «КАМЕРА ПРОПАЛА / СНОВА В СЕТИ» в журнале)
        kind = "ворота" if self.gate else "бокс"
        log(f"{cam['id']}: наблюдение запущено ({kind}), {self.fps:g} кадр/с, область детектора: {self.roi or 'весь кадр'}")
        with self._client() as client:
            while not self.stop_event.is_set():
                cap = open_capture(stream_url())
                if not cap.isOpened():
                    cap.release()
                    open_failures += 1
                    if down_since is None:
                        down_since = time.time()
                        log(f"{cam['id']}: КАМЕРА НЕДОСТУПНА с {datetime.fromtimestamp(down_since):%H:%M:%S}")
                    log(f"{cam['id']}: поток не открылся, повторяю через {RECONNECT_SEC} с")
                    if self.locator is not None and open_failures >= RELOCATE_AFTER_FAILURES:
                        try:
                            self.locator.locate(cam)
                        except Exception as exc:  # noqa: BLE001 - поиск не должен ронять наблюдение
                            log(f"{cam['id']}: поиск камеры по MAC упал: {type(exc).__name__}: {exc}")
                    time.sleep(RECONNECT_SEC)
                    continue
                open_failures = 0
                if down_since is not None:
                    back = time.time()
                    log(
                        f"{cam['id']}: КАМЕРА СНОВА В СЕТИ в {datetime.fromtimestamp(back):%H:%M:%S} "
                        f"(не было {(back - down_since) / 60:.1f} мин, с {datetime.fromtimestamp(down_since):%H:%M:%S})"
                    )
                    down_since = None
                else:
                    log(f"{cam['id']}: поток открыт")
                reader = FrameReader(cap, self.fps)
                self.reader = reader
                reader.start()
                while not self.stop_event.is_set():
                    item = reader.take()
                    if item is None:
                        if not reader.alive:
                            if down_since is None:
                                down_since = reader.last_grab  # последний полученный кадр
                                log(f"{cam['id']}: КАМЕРА ПРОПАЛА, последний кадр в {datetime.fromtimestamp(down_since):%H:%M:%S}")
                            log(f"{cam['id']}: поток оборвался, переподключаюсь")
                            break
                        continue
                    now, frame = item
                    if (
                        not self.gate  # у ворот кадры в простое не пропускаем: проезд короткий
                        and tracker is not None
                        and tracker.state == EMPTY
                        and now > active_until
                        and now - last_processed < 1.0 / self.idle_fps
                    ):
                        continue  # пустой бокс: распознаём реже
                    last_processed = now
                    try:
                        if now - last_refresh["bay"] > BAY_REFRESH_SEC or self.bay_id is None:
                            bay = self._find_bay(client)
                            last_refresh["bay"] = now
                            self.bay_id = bay["id"] if bay else None
                            self.schedule = bay
                            if bay is None:
                                log(f"{cam['id']}: в ESP нет бокса с кодом камеры {cam['id']} - события копятся")
                            elif tracker is None:
                                occupied = bay["plate"] if bay["state"] != "free" else None
                                self.occupied_plate = occupied
                        if now - last_refresh["known"] > KNOWN_REFRESH_SEC:
                            self._refresh_known(client)
                            last_refresh["known"] = now
                        if self.outbox:
                            self._flush(client)
                        if failures:
                            log(f"{cam['id']}: связь с бэкендом восстановлена")
                            failures = 0
                    except (httpx.HTTPError, OSError) as exc:
                        failures += 1
                        if failures in (1, 10) or failures % 100 == 0:
                            log(f"{cam['id']}: бэкенд недоступен ({type(exc).__name__}), события ждут в очереди")
                    if tracker is None and self.gate:
                        tracker = GateTracker(
                            GateConfig(frame_width=float(frame.shape[1]), **self.gate_fields),
                            known=self.known,
                        )
                        log(f"{cam['id']}: трекер ворот запущен")
                    if tracker is None:
                        occupied = self.occupied_plate
                        tracker = BayTracker(
                            TrackerConfig(
                                frame_width=float(frame.shape[1]),
                                **{**self.tracker_fields, "vehicle_check": False},
                            ),
                            known=self.known,
                            occupied_plate=occupied,
                        )
                        log(f"{cam['id']}: трекер бокса запущен, бокс {'занят ' + occupied if occupied else 'свободен'}")
                    tracker.known = self.known
                    before = tracker.state
                    if (
                        motion is not None
                        and not getattr(tracker, "startup_unverified", False)  # сверка после включения: номер ищем всегда
                        and not (hasattr(tracker, "retry_wanted") and tracker.retry_wanted(now))  # повторное чтение номера: ищем и в тихом кадре
                        and not motion.active(now, frame)
                    ):
                        det = None  # в кадре тихо: номер не ищем, но след (если идёт) закончится
                    else:
                        det = pipeline.detect(frame)
                    if motion is not None and det is not None:
                        motion.note_detection(now)
                    vehicle = None
                    vehicle_dark = False
                    look = None
                    # Выезд пора подтверждать (exit_due) и/или следим за сменой машины без читаемого
                    # номера (gap_due: номера нет давно, см. BayTracker.gap_check_due).
                    exit_due = det is None and tracker.exit_check_due(now)
                    gap_due = det is None and getattr(tracker, "gap_check_due", lambda _t: False)(now)
                    presence = self.presence  # готовится в фоне: появляется, когда скачана модель
                    if presence is not None and not tracker.cfg.vehicle_check:
                        tracker.cfg.vehicle_check = True
                    if (
                        presence is not None
                        and det is None
                        and now - last_vehicle_check >= VEHICLE_CHECK_SEC
                        and (exit_due or gap_due)
                    ):
                        last_vehicle_check = now
                        found = presence.check(frame)
                        if found is not None:
                            vehicle = found.present
                            vehicle_dark = found.dark
                            if vehicle and gap_due and found.box is not None:
                                try:
                                    look = appearance(frame, found.box)
                                except Exception as exc:  # noqa: BLE001 - вид необязателен
                                    log(f"{cam['id']}: вид машины не снят ({type(exc).__name__})")
                            if (
                                not vehicle
                                and not found.dark
                                and tracker.state != EMPTY
                                and pipeline.detect(frame) is not None
                            ):
                                # Детектор машин не нашёл машину (поднятая на подъёмник, обрезана
                                # верхом кадра - 2026-12-16, Бокс 5), но номер в кадре читается:
                                # машина на месте, выезд подтверждать нельзя.
                                vehicle = True
                            if vehicle != last_vehicle_seen:
                                last_vehicle_seen = vehicle
                                log(
                                    f"{cam['id']}: проверка кадром ({tracker.state}): машина в боксе "
                                    f"{'ЕСТЬ' if vehicle else 'нет'} "
                                    + (
                                        "(кадр тёмный, проверить нельзя)"
                                        if found.dark
                                        else f"(уверенность {found.score:.2f}, доля кадра {found.area:.2f})"
                                    )
                                )
                    events = tracker.update(
                        now,
                        det,
                        frame,
                        vehicle=vehicle,
                        **({} if self.gate else {"dark": vehicle_dark, "look": look, "exit_probe": exit_due}),
                    )
                    if det is not None:
                        last_det_at = now
                    if (
                        not self.gate
                        and tracker.state != EMPTY
                        and hasattr(tracker, "diag")
                        and now - last_diag >= DIAG_SEC
                    ):
                        last_diag = now
                        seen = f"{now - last_det_at:.0f} с назад" if last_det_at is not None else "не было"
                        log(f"{cam['id']}: бокс занят, трекер ждёт: {tracker.diag(now)}; номер в кадре видели {seen}")
                    if before == EMPTY and tracker.state != EMPTY:
                        track += 1
                    if det is not None or tracker.state != EMPTY:
                        active_until = now + ACTIVE_HOLD_SEC
                    if det is not None:  # на любом расстоянии, до и после запуска следа
                        readlog.read(track + (tracker.state == EMPTY), tracker.state, det)
                    for event in events:
                        readlog.decision(track, event)
                        entry_look = None
                        if not self.gate and event.kind == "entry_confirmed" and event.frame is not None:
                            # Вид машины при въезде: с ним сверяется то, что встанет в бокс после
                            # освобождения, если номер не читается (BayTracker._decide_gap).
                            entry_look = self._appearance(event.frame)
                            if entry_look is not None:
                                tracker.parked_look = entry_look
                        self._queue(event, conn, entry_look)
                    for note in tracker.notes:
                        log(f"{cam['id']}: {note}")
                    tracker.notes.clear()
                    if tracker.state != before:
                        log(f"{cam['id']}: состояние {before} -> {tracker.state}")
                    if (
                        now - last_frame_post >= self.frame_every
                        and self.bay_id is not None
                        and self.in_work_hours(now)
                    ):
                        last_frame_post = now
                        self._post_latest_frame(client, frame)
                reader.stop()
                reader.join(timeout=5)
                self.reader = None
                cap.release()
                time.sleep(RECONNECT_SEC)
