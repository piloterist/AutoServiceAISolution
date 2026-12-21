"""Состояние бокса по номеру автомобиля в кадре: въезд и выезд.

Камера смотрит на автомобиль спереди, и номер виден и при заезде, и при выезде задним
ходом (машина удаляется, номер уменьшается). Поэтому всё решается по одному «следу»
номера - его размеру (расстояние) и положению:

    EMPTY    -> номер появился и достаточно крупный              -> APPROACH
    APPROACH -> номер крупный, стоит на месте несколько секунд   -> PARKED  (entry_confirmed)
                номер пропал, не став на месте                   -> EMPTY   (проезд мимо)
    PARKED   -> номер заметно уменьшился или сместился вбок      -> LEAVING
                номер пропал без этого (человек, подъёмник)      -> остаёмся PARKED
    LEAVING  -> номера нет exit_hold_sec секунд                  -> EMPTY   (exit_confirmed)
                машина снова стоит на месте (переставили)        -> PARKED  (или выезд+въезд, если номер другой)

Правила проекта:
- выезд никогда не выводится из простого исчезновения номера - нужно увидеть, что машина
  уходит; кадр выезда - самый дальний, где номер ещё виден (машина у ворот), чтобы было видно,
  что она уехала, а не сдвинулась в боксе;
- номер читается только по кадрам, когда машина уже стоит (при движении кадры смазаны), а при
  выезде не перечитывается: уезжает та же машина, что заехала;
- вертикальное смещение номера игнорируется (подъёмник).

Чистая логика: время и детекции подаёт вызывающий, кадры только передаются в события.
"""

from collections import deque
from dataclasses import dataclass
from statistics import median

import numpy as np

import plates

EMPTY, APPROACH, PARKED, LEAVING = "EMPTY", "APPROACH", "PARKED", "LEAVING"
LEAVE_VOTES = 3  # подряд кадров «уезжает», чтобы не реагировать на один сбой детектора
# Пометка в примечании въезда: сервер не принимает такой въезд за возврат уехавшей машины.
OTHER_CAR_MARK = "бокс освобождался, вид машины другой"
FAR_FRAME_GAP_SEC = 5.0  # пауза без номера дольше этой: появившийся номер - другая машина, снимок выезда не трогаем


def look_similarity(first: list[float], second: list[float]) -> float:
    """Пересечение цветовых гистограмм: 1 - одинаковый вид, 0 - ничего общего."""
    return float(sum(min(a, b) for a, b in zip(first, second, strict=False)))


@dataclass
class Detection:
    cx: float  # центр номера, пиксели кадра
    cy: float
    width: float  # ширина номера, пиксели кадра
    conf: float  # уверенность детектора
    probs: np.ndarray | None = None  # вероятности символов по позициям (plates.SLOTS x ALPHABET)


@dataclass
class TrackerConfig:
    frame_width: float = 2560.0
    min_conf: float = 0.35
    approach_min_width: float = 100.0  # меньше - номер ещё слишком мелкий, не считаем
    # Слабая находка номера (уверенность ниже min_conf: номер у края кадра, на подъёмнике) для чтения
    # не годится, но говорит «в боксе машина»: пока стоящая машина (PARKED, в том числе после
    # перезапуска узла) даёт такой номер крупнее presence_min_width, бокс не считается пустым.
    # На въезд и чтение номера это не влияет (2026-12-08: поднятая на подъёмник машина с номером
    # у верхнего края кадра, уверенность 0,27 < 0,35, узел закрывал её заезд).
    presence_min_conf: float = 0.20
    presence_min_width: float = 100.0
    park_min_width: float = 150.0  # номер должен быть не мельче (машина у подъёмника)
    park_still_sec: float = 4.0
    still_shift_frac: float = 0.012  # допустимое смещение по горизонтали (доля ширины кадра)
    still_width_ratio: float = 0.12  # допустимое изменение размера номера
    # Чтение номера идёт только по кадрам неподвижной машины: заметное смещение сбрасывает серию.
    move_reset_frac: float = 0.008
    move_reset_ratio: float = 0.08
    leave_width_ratio: float = 0.75  # номер мельче этой доли от стояночного - уезжает
    leave_shift_frac: float = 0.06
    exit_hold_sec: float = 20.0  # номера нет столько секунд после «уезжает» - выезд
    # Выезд подтверждается, только если перед пропажей номер успел сильно уменьшиться (машина
    # уехала вдаль), а не исчез на большом размере (номер закрыли руками, подъёмник, сбой): меньше
    # этой доли от стояночного размера. Иначе ждём дольше и подтверждаем выезд лишь через
    # exit_hold_max_sec без номера.
    exit_far_ratio: float = 0.55
    exit_hold_max_sec: float = 600.0
    # Второй голос при выезде: детектор машин (vehicle_presence.py). Когда по номеру выезд пора
    # подтверждать, проверяем кадр: машина всё ещё в боксе - выезд ложный. Подтверждаем, только
    # когда подряд vehicle_empty_checks проверок (раз в несколько секунд) не нашли машину;
    # нашли машину vehicle_back_sec подряд - возвращаемся в PARKED. Нет ответов проверки
    # vehicle_wait_sec - работаем как без неё, чтобы сбой модели ничего не блокировал.
    vehicle_check: bool = False
    vehicle_empty_checks: int = 3
    vehicle_back_sec: float = 30.0
    vehicle_wait_sec: float = 120.0
    # После перезапуска узла сервер говорит «бокс занят», но пока узел был выключен, машина могла
    # уехать. Если startup_hold_sec секунд номера в кадре нет и vehicle_empty_checks проверок подряд
    # не нашли машину, бокс пуст: подтверждаем выезд (2026-11-24: бокс висел «занят» после ночи).
    startup_hold_sec: float = 30.0
    # Машина стоит в боксе, а номера в кадре нет parked_absent_sec: проверяем кадром, на месте ли
    # она. Бокс пуст vehicle_empty_checks проверок подряд - машина уехала незаметно для номера
    # (2026-11-24: уехала, на подъёмник встала другая с грязным номером, выезд не записался).
    # Машина на месте - следующая проверка через parked_recheck_sec, чтобы не гонять модель зря.
    parked_absent_sec: float = 60.0
    parked_recheck_sec: float = 60.0
    # Пустой бокс: номера нет, но машина могла встать и не читаться (закрыт, грязный, низко, мелкий).
    # Раз в empty_check_sec секунд кадр проверяет детектор машин; машина подряд noplate_entry_sec
    # секунд (проверки «есть», тёмный кадр и «нет» серию сбрасывают) - въезд БЕЗ номера с пометкой
    # «проверить номер»: бокс становится занятым, оператор вводит номер руками (2026-12-10).
    empty_check_sec: float = 15.0
    noplate_entry_sec: float = 180.0
    # Сервер считает въезд раньше чем через 2 минуты после выезда возвратом уехавшей машины и
    # отбрасывает его: время въезда без номера не раньше выезда плюс столько секунд.
    noplate_after_exit_sec: float = 130.0
    # Машина стоит, а номер не распознан (въезд «без номера» или неуверенное чтение): раз в
    # retry_read_sec секунд, пока она в боксе, пробуем прочитать номер ещё раз, пока не прочитан
    # (2026-12-11, Бокс 4: номер на кадре отлично виден, но при въезде его кто-то загораживал).
    # Для повторных попыток порог ниже: детектор от retry_det_min_conf, итог - от
    # retry_min_confidence (или совпадение с базой заказ-нарядов).
    retry_read_sec: float = 60.0
    retry_det_min_conf: float = 0.25
    retry_min_confidence: float = 0.60
    lost_timeout_sec: float = 6.0
    min_reads: int = 5  # сколько прочтений неподвижной машины нужно для решения о въезде
    # Если номер за park_still_sec не стал надёжным, ждём ещё столько секунд (больше кадров),
    # и только потом подтверждаем въезд с пометкой «нужна проверка».
    extra_read_sec: float = 8.0
    # Смена машины без выезда (2026-12-17, Бокс 5: Maybach уехал, на то же место встал Nissan, а
    # заезд Maybach остался открытым: номер на том же месте и того же размера - «не уезжает»).
    # Пока машина PARKED, крупные номера в кадре копятся окнами по swap_window_sec секунд; окно с
    # уверенным и ЯВНО другим номером (совпадает не больше 3 из 6 первых знаков), swap_votes окон
    # подряд - машина сменилась: выезд прежней и въезд новой. Грязный номер той же машины, прочитанный
    # с ошибкой в одном-двух знаках, сюда не попадает.
    swap_window_sec: float = 15.0
    swap_votes: int = 2
    # Машина стоит БЕЗ номера, а потом номер уверенно (не ниже gap_min_confidence) прочитан повторной
    # попыткой: если между ними бокс освобождался (gap_empty_checks проверок «машины нет» подряд),
    # это другая машина (2026-12-19, Бокс 2: Nissan без номера уехал, встала Kia), а не та же с
    # открывшимся номером. Без освобождения бокса номер просто вписывается в заезд.
    gap_empty_checks: int = 2
    gap_min_confidence: float = 0.8
    # Смена машины, у которой номер не читается (2026-12-20, Бокс 2: Audi с номером уехала, встал
    # Hyundai без читаемого номера - заезд Audi остался открытым). Пока номера в кадре нет
    # gap_watch_sec секунд, детектор машин опрашивается раз в gap_probe_sec (в LEAVING - чаще).
    # Выезд по пустоте бокса НЕ ставится никогда: ждём, пока в боксе после освобождения
    # (gap_empty_checks проверок «машины нет» подряд) снова появится машина (gap_new_votes
    # проверок подряд) и её вид (цвет кузова) явно отличается от вида машины при въезде
    # (сходство ниже look_different) - тогда выезд прежней и въезд новой без номера. Вид не
    # отличается (подняли на подъёмник и опустили, та же машина) или сравнить нечем - ничего не пишем.
    gap_watch_sec: float = 10.0
    gap_probe_sec: float = 4.0
    gap_leaving_probe_sec: float = 2.0
    gap_new_votes: int = 2
    gap_stale_sec: float = 20.0
    look_different: float = 0.30
    # Номер прочитан слабее этого (первые 6 знаков, и в базе заказ-нарядов не найден) - не выдумываем
    # цифры: заезд записывается «без номера» (2026-12-21, Бокс 2: 14% давали номера С951КС99,
    # потом К151КК11, С111КН99... - каждый раз новые).
    min_plate_confidence: float = 0.25
    # Бокс пуст (детектор машин «нет» подряд) столько секунд, номера в кадре нет - выезд ставится сам
    # (2026-12-21, Бокс 2: пустой бокс остался «занятым»). Подъёмник без номера детектор теряет
    # редко, поэтому окно длинное; 0 - отключено.
    forced_exit_empty_sec: float = 600.0


@dataclass
class Event:
    kind: str  # entry_confirmed / exit_confirmed
    t: float
    result: plates.PlateResult
    frame: object | None
    extra: str = ""  # пометка для журнала события (например, выезд подтверждён проверкой кадра)


class BayTracker:
    def __init__(
        self,
        config: TrackerConfig,
        known: plates.KnownPlates | dict[str, str] | None = None,
        occupied_plate: str | None = None,
    ):
        self.cfg = config
        self.known = known
        self.state = EMPTY
        self.parked: plates.PlateResult | None = None
        self.ref: tuple[float, float] | None = None  # (cx, width) машины на месте
        self._reset_track()
        # «Бокс занят» со слов сервера ещё не подтверждено кадром: ни номер, ни машину не видели.
        self.startup_unverified = False
        self.startup_t: float | None = None
        self.plate_absent_since: float | None = None  # PARKED: с какого момента номера не видно
        self.next_presence_check = 0.0
        self.next_empty_check = 0.0  # EMPTY: когда следующая проверка кадра детектором машин
        self._reset_swap()
        self.box_empty_run = 0  # PARKED: наибольшая серия проверок «машины в боксе нет» за этот заезд
        self.parked_look: list[float] | None = None  # вид машины при въезде (выставляет узел)
        self.notes: list[str] = []  # строки для журнала узла: почему трекер решил так, а не иначе
        self.next_gap_probe = 0.0
        self._reset_gap()
        self.noplate_since: float | None = None  # EMPTY: с какой проверки подряд видна машина
        self.last_exit_t: float | None = None  # когда трекер последний раз записал выезд
        self._reset_retry(0.0)
        if occupied_plate:  # узел перезапустили, а бокс уже занят - второй въезд не пишем
            self.state = PARKED
            self.parked = plates.PlateResult(occupied_plate, 1.0, True)
            self.startup_unverified = True

    # ---- служебное -------------------------------------------------------------

    def _reset_swap(self) -> None:
        self.swap_reads = plates.SlotReads()
        self.swap_start: float | None = None
        self.swap_votes_now = 0
        self.swap_frame, self.swap_score = None, 0.0

    def _watch_swap(self, t: float, det: Detection, frame) -> list[Event]:
        """PARKED: в кадре крупный уверенно читаемый номер, явно не тот, что у стоящей машины, -
        машина сменилась без выезда (см. swap_window_sec)."""
        if (
            self.parked is None
            or not self.parked.plate
            or det.probs is None
            or det.width < self.cfg.park_min_width
        ):
            return []
        if self.swap_start is None:
            self.swap_start = t
        self.swap_reads.add(det.probs, det.width / 100.0 * det.conf)
        score = det.width * det.conf
        if frame is not None and score > self.swap_score:
            self.swap_score, self.swap_frame = score, frame
        if t - self.swap_start < self.cfg.swap_window_sec:
            return []
        result = (
            plates.resolve_plate(self.swap_reads, self._known_index())
            if self.swap_reads.count >= self.cfg.min_reads
            else None
        )
        different = (
            result is not None
            and result.reliable
            and sum(a == b for a, b in zip(result.plate[:6], self.parked.plate[:6])) <= 3
            and len(result.plate) >= 6
        )
        best_frame = self.swap_frame
        window_start = self.swap_start
        self.swap_reads, self.swap_start = plates.SlotReads(), None
        self.swap_frame, self.swap_score = None, 0.0
        if not different:
            self.swap_votes_now = 0
            return []
        self.swap_votes_now += 1
        if self.swap_votes_now < self.cfg.swap_votes:
            return []
        old = self.parked
        self._reset_swap()
        self.history.clear()
        self.reads.clear()
        self.still_since, self.prev = None, None
        self.history.append((t, det.cx, det.width))  # по ней _entry задаст эталон места
        self.best_frame, self.best_score = best_frame, det.width * det.conf
        self.parked = None
        exit_event = Event(
            "exit_confirmed",
            window_start,
            old,
            self.best_frame,
            extra=f"в боксе другая машина ({result.plate}), прежняя уехала: смена машины без выезда",
        )
        entry = self._entry(t, result)
        entry.frame = best_frame
        return [exit_event, entry]

    def _known_index(self) -> plates.KnownPlates | None:
        if self.known is None or isinstance(self.known, plates.KnownPlates):
            return self.known
        cached = getattr(self, "_known_cache", None)
        if cached is None or cached[0] is not self.known or cached[1] != len(self.known):
            cached = (self.known, len(self.known), plates.KnownPlates(self.known))
            self._known_cache = cached
        return cached[2]

    def _reset_track(self) -> None:
        self.history: deque[tuple[float, float, float]] = deque()  # (t, cx, width)
        self.reads = plates.SlotReads()
        self.still_since: float | None = None  # когда машина встала (последнее заметное движение)
        self.prev: tuple[float, float] | None = None  # (cx, width) прошлого кадра
        self.last_seen: float | None = None
        self.best_frame = None
        self.best_score = 0.0
        self.leave_votes = 0
        self.leave_t: float | None = None
        self.leave_frame = None
        self.far_width = float("inf")
        self.far_frame = None
        self.far_closed = False  # снимок выезда закрыт: номер снова виден после паузы - другая машина
        # Номер вернулся после паузы, за которую выезд по номеру уже можно было подтверждать (машина
        # уехала вдаль и номера не было 20+ секунд): это другая машина, даже если номер не читается.
        self.after_exit_gap = False
        self._reset_vehicle()

    def _reset_gap(self) -> None:
        self.gap_run = 0  # подряд проверок «машины в боксе нет»
        self.gap_emptied = False  # бокс освобождался (gap_empty_checks «нет» подряд)
        self.gap_present = 0  # после освобождения: подряд проверок «машина есть»
        self.gap_look: list[float] | None = None
        self.gap_last_t: float | None = None
        self.gap_empty_since: float | None = None  # с какой проверки идёт серия «машины нет»

    def _reset_retry(self, next_t: float) -> None:
        """Окно повторного чтения номера закрыто; следующее - не раньше next_t."""
        self.retry_start: float | None = None
        self.retry_last: float | None = None
        self.retry_prev: tuple[float, float] | None = None
        self.retry_reads = plates.SlotReads()
        self.retry_frame, self.retry_score = None, 0.0
        self.next_retry_t = next_t
        if next_t == 0.0:
            self.retry_resolved = False

    def _reset_vehicle(self) -> None:
        self.empty_checks = 0
        self.vehicle_since: float | None = None  # с какого момента проверки видят машину
        self.exit_ready_since: float | None = None

    def _observe(self, t: float, det: Detection, frame) -> None:
        self.last_seen = t
        self.history.append((t, det.cx, det.width))
        horizon = t - self.cfg.park_still_sec - 1.0
        while self.history and self.history[0][0] < horizon:
            self.history.popleft()
        moved = self.prev is not None and (
            abs(det.cx - self.prev[0]) > self.cfg.move_reset_frac * self.cfg.frame_width
            or abs(det.width - self.prev[1]) > self.cfg.move_reset_ratio * self.prev[1]
        )
        if moved or self.still_since is None:
            self.reads.clear()
            self.still_since = t
            self.best_frame, self.best_score = None, 0.0
        self.prev = (det.cx, det.width)
        if det.probs is not None and det.width >= self.cfg.approach_min_width:
            self.reads.add(det.probs, det.width / 100.0 * det.conf)
        score = det.width * det.conf
        if frame is not None and score > self.best_score:
            self.best_score, self.best_frame = score, frame

    def _still(self, t: float, det: Detection) -> bool:
        window = [h for h in self.history if h[0] >= t - self.cfg.park_still_sec]
        covers = bool(window) and t - self.history[0][0] >= self.cfg.park_still_sec * 0.9
        if not covers or len(window) < 3:
            return False
        shift = self.cfg.still_shift_frac * self.cfg.frame_width
        return all(
            abs(cx - det.cx) <= shift
            and abs(w - det.width) <= self.cfg.still_width_ratio * det.width
            for _, cx, w in window
        )

    def _set_reference(self, t: float) -> None:
        window = [h for h in self.history if h[0] >= t - self.cfg.park_still_sec] or list(
            self.history
        )
        self.ref = (median(h[1] for h in window), median(h[2] for h in window))

    def _read_result(self, t: float) -> plates.PlateResult | None:
        """Номер по кадрам неподвижной машины, когда его пора подтверждать; иначе None."""
        assert self.still_since is not None
        if self.reads.count < self.cfg.min_reads:
            return None
        result = plates.resolve_plate(self.reads, self._known_index())
        waited = t - self.still_since
        if result.reliable or waited >= self.cfg.park_still_sec + self.cfg.extra_read_sec:
            return self._weak_to_plateless(result)
        return None

    def _weak_to_plateless(self, result: plates.PlateResult) -> plates.PlateResult:
        """Слабое чтение (не из базы заказ-нарядов) - «без номера», а не выдуманные цифры."""
        if (
            result.plate is None
            or result.matched
            or result.confidence >= self.cfg.min_plate_confidence
        ):
            return result
        return plates.PlateResult(
            None,
            0.0,
            False,
            summary=(
                f"номер не прочитан уверенно ({result.confidence:.0%} < "
                f"{self.cfg.min_plate_confidence:.0%}): без номера; {result.summary}"
            ),
            raw=result.raw,
        )

    def diag(self, t: float) -> str:
        """Строка состояния для журнала узла: что трекер сейчас ждёт."""
        absent = f"{t - self.plate_absent_since:.0f} с" if self.plate_absent_since is not None else "нет"
        empty_since = (
            f"{t - self.gap_empty_since:.0f} с" if self.gap_run and self.gap_empty_since is not None else "нет"
        )
        plate = self.parked.plate if self.parked is not None else None
        return (
            f"{self.state}, номер заезда {plate or 'без номера'}, номера в кадре нет {absent}, "
            f"пустых проверок выезда {self.empty_checks}, бокс пуст подряд {empty_since} "
            f"(серия {self.gap_run}), след {'идёт' if self.history else 'нет'}"
        )

    def _entry(self, t: float, result: plates.PlateResult) -> Event:
        self.state = PARKED
        self.parked = result
        self.box_empty_run = 0
        self.parked_look = None
        self._reset_gap()
        self._set_reference(t)
        self._reset_swap()
        frame = self.best_frame
        self.leave_votes, self.leave_t, self.leave_frame = 0, None, None
        self.after_exit_gap = False
        self.plate_absent_since, self.next_presence_check = None, 0.0
        self._reset_retry(t + self.cfg.retry_read_sec)
        self.retry_resolved = False
        return Event("entry_confirmed", t, result, frame)

    # ---- основной шаг ----------------------------------------------------------

    def update(
        self,
        t: float,
        det: Detection | None,
        frame=None,
        vehicle: bool | None = None,
        dark: bool = False,
        look: list[float] | None = None,
        exit_probe: bool = True,
    ) -> list[Event]:
        """vehicle: итог свежей проверки «в боксе есть машина» (True - есть, False - нет); None -
        новой проверки нет (её просят, когда exit_check_due()). dark: кадр почти чёрный, проверка
        ничего не доказывает (в пустом боксе такой ответ не считается ни «есть», ни «нет»).
        look: «вид» найденной машины (цветовая гистограмма). exit_probe=False: проверку просили
        не для подтверждения выезда (gap_check_due), на выезд она не влияет."""
        events: list[Event] = []
        if vehicle is not None:
            events = self._watch_gap(t, frame, vehicle, dark, look)
        if not events:
            events = self._dispatch(t, det, frame, vehicle if exit_probe else None, dark)
        for event in events:
            if event.kind == "exit_confirmed":
                self.last_exit_t = event.t
        return events

    # ---- смена машины без читаемого номера ----------------------------------------------

    def _gap_active(self, t: float) -> bool:
        if (
            not self.cfg.vehicle_check
            or self.parked is None
            or self.startup_unverified
            or self.state not in (PARKED, LEAVING)
        ):
            return False
        since = self.plate_absent_since if self.state == PARKED else self.last_seen
        return since is not None and t - since >= self.cfg.gap_watch_sec

    def gap_check_due(self, t: float) -> bool:
        """Номера нет уже давно: пора спросить детектор машин (для слежения за сменой машины)."""
        return t >= self.next_gap_probe and self._gap_active(t)

    def _watch_gap(self, t, frame, vehicle, dark, look) -> list[Event]:
        if dark or not self._gap_active(t):
            return []
        probe_sec = (
            self.cfg.gap_leaving_probe_sec if self.state == LEAVING else self.cfg.gap_probe_sec
        )
        self.next_gap_probe = t + probe_sec
        if self.gap_last_t is not None and t - self.gap_last_t > self.cfg.gap_stale_sec:
            self._reset_gap()  # проверки надолго прерывались: серию «подряд» не склеиваем
        self.gap_last_t = t
        if not vehicle:
            if self.gap_run == 0:
                self.gap_empty_since = t
            self.gap_run += 1
            self.gap_present = 0
            self.box_empty_run = max(self.box_empty_run, self.gap_run)
            if self.gap_run >= self.cfg.gap_empty_checks:
                self.gap_emptied = True
            if (
                self.cfg.forced_exit_empty_sec > 0
                and self.gap_empty_since is not None
                and t - self.gap_empty_since >= self.cfg.forced_exit_empty_sec
            ):
                return self._forced_exit(t, frame)
            return []
        self.gap_run = 0
        if not self.gap_emptied:
            return []
        self.gap_present += 1
        if look is not None:
            self.gap_look = look
        if self.gap_present < self.cfg.gap_new_votes:
            return []
        return self._decide_gap(t, frame)

    def _forced_exit(self, t: float, frame) -> list[Event]:
        """Бокс пуст долго и устойчиво, а обычный выезд не сработал: закрываем заезд по времени
        начала пустоты."""
        since = self.gap_empty_since if self.gap_empty_since is not None else t
        minutes = round((t - since) / 60)
        self.notes.append(f"бокс пуст {minutes} мин подряд (проверка кадром): выезд поставлен принудительно")
        event = Event(
            "exit_confirmed",
            since,
            self.parked,
            frame,
            extra=f"бокс пуст {minutes} мин подряд (проверка кадром)",
        )
        self.state = EMPTY
        self.parked, self.ref = None, None
        self._reset_gap()
        self._reset_swap()
        self._reset_track()
        self.leave_votes, self.leave_t, self.leave_frame = 0, None, None
        self.after_exit_gap = False
        self.plate_absent_since, self.next_presence_check = None, 0.0
        return [event]

    def _decide_gap(self, t: float, frame) -> list[Event]:
        """Бокс освобождался, и в нём снова есть машина, а прежнего номера в кадре нет."""
        look, prior = self.gap_look, self.parked_look
        if look is None or prior is None:
            self.notes.append(
                "бокс освобождался и машина снова в кадре, но вид сравнить нечем (нет отпечатка): "
                "прежний заезд оставлен"
            )
            self._reset_gap()
            return []
        similarity = look_similarity(look, prior)
        if similarity >= self.cfg.look_different:
            self.notes.append(
                f"бокс освобождался, машина снова в кадре, вид тот же (сходство {similarity:.2f}): "
                "считаем ту же машину"
            )
            self._reset_gap()
            return []
        old = self.parked
        leaving = self.state == LEAVING
        since = self.last_seen if leaving else self.plate_absent_since
        exit_t = min(since if since is not None else t, t)
        exit_frame = self._exit_frame() if leaving else None
        self.notes.append(
            f"в боксе другая машина без читаемого номера (сходство вида {similarity:.2f}): "
            "выезд прежней и въезд новой"
        )
        result = plates.PlateResult(
            None,
            0.0,
            False,
            summary=(
                f"номер не виден, в боксе другая машина ({OTHER_CAR_MARK}, сходство {similarity:.2f})"
            ),
        )
        self.state = PARKED
        self.parked, self.ref = result, None
        self.parked_look = look
        self.box_empty_run = 0
        self._reset_gap()
        self._reset_swap()
        self._reset_track()
        self.leave_votes, self.leave_t, self.leave_frame = 0, None, None
        self.after_exit_gap = False
        self.startup_unverified = False
        self.plate_absent_since, self.next_presence_check = None, 0.0
        self.noplate_since = None
        self._reset_retry(t + self.cfg.retry_read_sec)
        self.retry_resolved = False
        return [
            Event(
                "exit_confirmed",
                exit_t,
                old,
                exit_frame,
                extra="смена машины: бокс освобождался, в нём другая машина",
            ),
            Event("entry_confirmed", t, result, frame, extra="въезд без номера (смена машины)"),
        ]

    def _dispatch(self, t, det, frame, vehicle, dark) -> list[Event]:
        weak_plate = False
        retry_det = det if det is not None and det.conf >= self.cfg.retry_det_min_conf else None
        if det is not None and det.conf < self.cfg.min_conf:
            weak_plate = (
                det.conf >= self.cfg.presence_min_conf and det.width >= self.cfg.presence_min_width
            )
            det = None
        if weak_plate and det is None and self.state == PARKED:
            # Номер виден слабо, но крупно: машина на месте. Выезд не выводим и отсчёт «номера нет»
            # начинаем заново, как при хорошо видимом номере.
            self.startup_unverified = False
            self.plate_absent_since = None
            self.empty_checks = 0
            return self._retry_read(t, retry_det, frame)
        if self.state == EMPTY:
            return self._update_empty(t, det, frame, vehicle, dark)
        if self.state == APPROACH:
            return self._update_approach(t, det, frame)
        if self.state == PARKED:
            events = self._update_parked(t, det, frame, vehicle)
            if not events and self.state == PARKED:
                events = self._retry_read(t, retry_det, frame)
            return events
        return self._update_leaving(t, det, frame, vehicle)

    def _update_empty(self, t, det, frame, vehicle=None, dark=False) -> list[Event]:
        if det is not None and det.width >= self.cfg.approach_min_width:
            self._reset_track()
            self.noplate_since = None
            self.state = APPROACH
            self._observe(t, det, frame)
            return []
        if det is None and vehicle is not None and self.cfg.vehicle_check:
            return self._check_empty_box(t, frame, vehicle, dark)
        return []

    def _check_empty_box(self, t, frame, vehicle, dark) -> list[Event]:
        """Бокс «пуст», номера нет: машина, стоящая подряд noplate_entry_sec секунд, - это въезд
        без номера. Проверки идут раз в empty_check_sec (лишние ответы пропускаем)."""
        if t < self.next_empty_check:
            return []
        self.next_empty_check = t + self.cfg.empty_check_sec
        if dark or not vehicle:
            self.noplate_since = None
            return []
        if self.noplate_since is None:
            self.noplate_since = t
        if t - self.noplate_since < self.cfg.noplate_entry_sec:
            return []
        since = self.noplate_since
        if self.last_exit_t is not None:
            since = max(since, self.last_exit_t + self.cfg.noplate_after_exit_sec)
        since = min(since, t)
        minutes = round((t - self.noplate_since) / 60)
        result = plates.PlateResult(
            None,
            0.0,
            False,
            summary=f"номер не виден, машина стоит в боксе уже {minutes} мин (проверка кадром)",
        )
        self.state = PARKED
        self.parked, self.ref = result, None
        self.box_empty_run = 0
        self.parked_look = None
        self._reset_gap()
        self._reset_track()
        self.leave_votes, self.leave_t, self.leave_frame = 0, None, None
        self.after_exit_gap = False
        self.startup_unverified = False
        self.plate_absent_since, self.next_presence_check = None, 0.0
        self.noplate_since = None
        self._reset_retry(t + self.cfg.retry_read_sec)
        self.retry_resolved = False
        return [Event("entry_confirmed", since, result, frame, extra="въезд без номера")]

    def _update_approach(self, t, det, frame) -> list[Event]:
        if det is None:
            if self.last_seen is not None and t - self.last_seen > self.cfg.lost_timeout_sec:
                self.state = EMPTY  # проезд мимо или номер потерян, не встав на месте
                self._reset_track()
            return []
        self._observe(t, det, frame)
        if det.width >= self.cfg.park_min_width and self._still(t, det):
            result = self._read_result(t)
            if result is not None:
                return [self._entry(t, result)]
        return []

    def _is_leaving(self, det: Detection) -> bool:
        assert self.ref is not None
        ref_cx, ref_w = self.ref
        return (
            det.width < ref_w * self.cfg.leave_width_ratio
            or abs(det.cx - ref_cx) > self.cfg.leave_shift_frac * self.cfg.frame_width
        )

    def _verify_after_restart(self, t, frame, vehicle) -> list[Event]:
        """Узел включили при «занятом» боксе: номера в кадре нет. Если и машины нет - бокс пуст."""
        if self.startup_t is None:
            self.startup_t = t
        if t - self.startup_t < self.cfg.startup_hold_sec or vehicle is None:
            return []
        if vehicle:  # машина стоит, номер просто не виден (закрыт, не читается): бокс занят
            self.startup_unverified = False
            return []
        self.empty_checks += 1
        if self.empty_checks < self.cfg.vehicle_empty_checks:
            return []
        event = Event(
            "exit_confirmed",
            t,
            self.parked,
            frame,
            extra="после включения узла в боксе нет ни номера, ни машины",
        )
        self.state = EMPTY
        self.parked, self.ref = None, None
        self.startup_unverified = False
        self._reset_track()
        return [event]

    def _update_parked(self, t, det, frame, vehicle=None) -> list[Event]:
        if self.startup_unverified:
            if det is not None and det.width >= self.cfg.approach_min_width * 0.4:
                self.startup_unverified = False  # номер виден: бокс занят, дальше как обычно
            else:
                return self._verify_after_restart(t, frame, vehicle)
        if det is None or det.width < self.cfg.approach_min_width * 0.4:
            # Номер не виден (человек, подъёмник): выезд по номеру не выводим, но если машину
            # давно не видно по номеру, сверяемся с детектором машин.
            return self._check_presence_without_plate(t, frame, vehicle)
        self.plate_absent_since = None
        self.empty_checks = 0
        self._reset_gap()
        swapped = self._watch_swap(t, det, frame)
        if swapped:
            return swapped
        if self.ref is None:  # после перезапуска узла: первое наблюдение - эталон
            if det.width >= self.cfg.approach_min_width:
                self.ref = (det.cx, det.width)
            return []
        if not self._is_leaving(det):
            self.leave_votes, self.leave_frame = 0, None
            return []
        if self.leave_votes == 0:
            self.leave_frame = frame
        self.leave_votes += 1
        if self.leave_votes >= LEAVE_VOTES:
            self.state = LEAVING
            self.leave_t = t
            self.leave_votes = 0
            self.history.clear()
            self.reads.clear()
            self.still_since, self.prev = None, None
            self.last_seen = t
            self.best_frame, self.best_score = None, 0.0
            self.far_width, self.far_frame = det.width, frame
            self.far_closed = False
            self._reset_vehicle()
        return []

    def _needs_retry(self) -> bool:
        return (
            self.state == PARKED
            and self.parked is not None
            and not self.retry_resolved
            and not self.startup_unverified
            and not self.parked.reliable
        )

    def retry_wanted(self, t: float) -> bool:
        """Пора (или идёт окно) повторного чтения номера: узел ищет номер и в «тихом» кадре."""
        return self._needs_retry() and (self.retry_start is not None or t >= self.next_retry_t)

    def _retry_read(self, t, det, frame) -> list[Event]:
        """Машина стоит без надёжного номера: раз в retry_read_sec собираем кадры неподвижной
        машины и читаем номер заново, порог ниже, чем при въезде. Прочитали - событие plate_found
        (сервер вписывает номер в заезд), попытки прекращаются."""
        if not self._needs_retry():
            return []
        usable = det is not None and det.width >= self.cfg.approach_min_width
        if self.retry_start is None:
            if t < self.next_retry_t or not usable:
                return []
            self.retry_start, self.retry_prev = t, None
            self.retry_reads = plates.SlotReads()
            self.retry_frame, self.retry_score = None, 0.0
        window = self.cfg.park_still_sec + self.cfg.extra_read_sec
        if not usable:
            if self.retry_last is not None and t - self.retry_last > self.cfg.lost_timeout_sec:
                self._reset_retry(t + self.cfg.retry_read_sec)  # номер пропал: в следующий раз
            return []
        self.retry_last = t
        moved = self.retry_prev is not None and (
            abs(det.cx - self.retry_prev[0]) > self.cfg.move_reset_frac * self.cfg.frame_width
            or abs(det.width - self.retry_prev[1]) > self.cfg.move_reset_ratio * self.retry_prev[1]
        )
        if moved:  # машина двигалась: серию начинаем заново
            self.retry_start = t
            self.retry_reads = plates.SlotReads()
            self.retry_frame, self.retry_score = None, 0.0
        self.retry_prev = (det.cx, det.width)
        if det.probs is not None:
            self.retry_reads.add(det.probs, det.width / 100.0 * det.conf)
        score = det.width * det.conf
        if frame is not None and score > self.retry_score:
            self.retry_score, self.retry_frame = score, frame
        elapsed = t - self.retry_start
        if elapsed >= self.cfg.park_still_sec and self.retry_reads.count >= self.cfg.min_reads:
            result = plates.resolve_plate(self.retry_reads, self._known_index())
            if result.plate and (
                result.reliable or result.confidence >= self.cfg.retry_min_confidence
            ):
                if self._other_car_after_gap(result):
                    return self._swap_after_gap(t, det, result)
                self.parked = result
                self.retry_resolved = True
                found = self.retry_frame
                self._reset_retry(t + self.cfg.retry_read_sec)
                self.retry_resolved = True
                return [Event("plate_found", t, result, found, extra="повторное распознавание")]
        if elapsed >= window:
            self._reset_retry(t + self.cfg.retry_read_sec)  # не вышло: ещё раз через минуту
        return []

    def _other_car_after_gap(self, result) -> bool:
        """Заезд был без номера, бокс с тех пор освобождался, а теперь номер прочитан уверенно -
        в боксе другая машина."""
        return (
            self.parked is not None
            and self.parked.plate is None
            and self.box_empty_run >= self.cfg.gap_empty_checks
            and result.reliable
            and result.confidence >= self.cfg.gap_min_confidence
        )

    def _swap_after_gap(self, t: float, det, result) -> list[Event]:
        old = self.parked
        window_start = self.retry_start if self.retry_start is not None else t
        found = self.retry_frame
        self._reset_swap()
        self.history.clear()
        self.reads.clear()
        self.still_since, self.prev = None, None
        self.history.append((t, det.cx, det.width))  # по ней _entry задаст эталон места
        self.best_frame, self.best_score = found, det.width * det.conf
        self.parked = None
        exit_event = Event(
            "exit_confirmed",
            window_start,
            old,
            found,
            extra=f"в боксе другая машина ({result.plate}): прежняя без номера уехала, бокс освобождался",
        )
        entry = self._entry(t, result)
        entry.frame = found
        return [exit_event, entry]

    def _check_presence_without_plate(self, t, frame, vehicle) -> list[Event]:
        if self.plate_absent_since is None:
            self.plate_absent_since = t
        if vehicle is None or t - self.plate_absent_since < self.cfg.parked_absent_sec:
            return []
        if vehicle:  # машина на месте, номер просто не виден
            self.empty_checks = 0
            self.next_presence_check = t + self.cfg.parked_recheck_sec
            return []
        self.empty_checks += 1
        self.box_empty_run = max(self.box_empty_run, self.empty_checks)
        if self.empty_checks < self.cfg.vehicle_empty_checks:
            return []
        event = Event(
            "exit_confirmed",
            self.plate_absent_since,
            self.parked,
            frame,
            extra="номер не виден, машины в боксе нет (проверка кадром)",
        )
        self.state = EMPTY
        self.parked, self.ref = None, None
        self._reset_track()
        return [event]

    def _went_far(self) -> bool:
        """Номер перед пропажей стал мелким - машина уехала вдаль, а не пропал на месте."""
        if self.ref is None:
            return True
        return self.far_width <= self.ref[1] * self.cfg.exit_far_ratio

    def _exit_frame(self):
        """Самый дальний кадр с номером: машина у ворот, а не просто сдвинулась в боксе."""
        return self.far_frame if self.far_frame is not None else self.leave_frame

    def exit_check_due(self, t: float) -> bool:
        """Номера нет, и выезд по номеру пора подтверждать: нужна проверка «машина в боксе»."""
        if self.startup_unverified and self.state == PARKED:
            return (
                self.cfg.vehicle_check
                and self.startup_t is not None
                and t - self.startup_t >= self.cfg.startup_hold_sec
            )
        if self.state == PARKED:
            return (
                self.cfg.vehicle_check
                and self.plate_absent_since is not None
                and t - self.plate_absent_since >= self.cfg.parked_absent_sec
                and t >= self.next_presence_check
            )
        if self.state == EMPTY:
            return self.cfg.vehicle_check and t >= self.next_empty_check
        if not self.cfg.vehicle_check or self.state != LEAVING or self.last_seen is None:
            return False
        return self._exit_ready(t - self.last_seen)

    def _exit_ready(self, absent: float) -> bool:
        return absent >= self.cfg.exit_hold_sec and (
            self._went_far() or absent >= self.cfg.exit_hold_max_sec
        )

    def _vehicle_blocks_exit(self, t: float, vehicle: bool | None) -> bool:
        """True - выезд пока подтверждать нельзя (ждём проверку или машина ещё в боксе)."""
        if not self.cfg.vehicle_check:
            return False
        if self.exit_ready_since is None:
            self.exit_ready_since = t
        if vehicle is None:  # проверки нет: ждём, но не бесконечно
            return t - self.exit_ready_since < self.cfg.vehicle_wait_sec
        self.exit_ready_since = t  # проверка отвечает - ожидание с начала
        if vehicle:
            self.empty_checks = 0
            if self.vehicle_since is None:
                self.vehicle_since = t
            return True
        self.vehicle_since = None
        self.empty_checks += 1
        self.box_empty_run = max(self.box_empty_run, self.empty_checks)
        return self.empty_checks < self.cfg.vehicle_empty_checks

    def _back_to_parked(self) -> None:
        """Машина всё это время стояла в боксе: «уезжает» было ложным."""
        self.notes.append("LEAVING -> PARKED: машина в боксе всё это время (проверка кадром)")
        self.state = PARKED  # эталон (положение и размер номера на месте) остаётся прежним
        self.history.clear()
        self.still_since, self.prev = None, None
        self.leave_votes, self.leave_t, self.leave_frame = 0, None, None
        self.far_width, self.far_frame = float("inf"), None
        self.far_closed = False
        self.after_exit_gap = False
        self.plate_absent_since = None
        self._reset_vehicle()

    def _update_leaving(self, t, det, frame, vehicle=None) -> list[Event]:
        if det is None:
            assert self.last_seen is not None and self.leave_t is not None
            absent = t - self.last_seen
            if self._exit_ready(absent):
                # Номер перед пропажей стал мелким (уехала вдаль) и не виден exit_hold_sec. Выезд
                # подтверждается только если детектор машин не видит машину в боксе: 2026-12-11
                # машину передвигали, номер стал мельче и пропал за рабочим, а выезд без проверки
                # закрыл заезд стоящей машины (Бокс 1, Бокс 4). Нет ответов проверки
                # vehicle_wait_sec - выезд как раньше (сбой модели ничего не блокирует).
                went_far = self.ref is not None and self._went_far()
                if self._vehicle_blocks_exit(t, vehicle):
                    if self.vehicle_since is not None and (
                        t - self.vehicle_since >= self.cfg.vehicle_back_sec
                    ):
                        self._back_to_parked()
                    return []
                event = Event(
                    "exit_confirmed",
                    self.last_seen,
                    self.parked,
                    self._exit_frame(),
                    extra="; ".join(
                        part
                        for part in (
                            "машина уехала вдаль, номер пропал" if went_far else "",
                            "машины в боксе нет (проверка кадром)" if vehicle is False else "",
                        )
                        if part
                    ),
                )
                self.state = EMPTY
                self.parked, self.ref = None, None
                self._reset_track()
                return [event]
            return []
        self._reset_gap()
        saw_empty = self.empty_checks > 0  # детектор уже видел пустой бокс: машина уезжала
        self._reset_vehicle()  # номер снова виден: проверки машины начинаются заново
        if self.last_seen is not None and t - self.last_seen > FAR_FRAME_GAP_SEC:
            # Номер пропадал надолго: это уже другая машина. Её кадры не должны подменять
            # снимок выезда уехавшей (2026-11-20: на фото выезда Peugeot стояла вошедшая Audi).
            self.far_closed = True
            if self._exit_ready(t - self.last_seen) or saw_empty:
                self.after_exit_gap = True
        self._observe(t, det, frame)
        if not self.far_closed and det.width <= self.far_width:
            self.far_width = det.width
            if frame is not None:
                self.far_frame = frame
        if det.width >= self.cfg.park_min_width and self._still(t, det):
            result = self._read_result(t)
            if result is None:
                return []
            # Сравниваем серию и цифры без региона: по базе номер мог быть дополнен («К679ОО777»),
            # а перечитанный остаётся «К679ОО77». Иначе та же машина давала бы ложные выезд+въезд.
            # Ненадёжное чтение другого номера (закрыт капотом, людьми, плохой ракурс) - это не новая
            # машина: выезд и въезд «другой» записываем, только если номер считан уверенно.
            same_car = (
                self.parked is None
                or self.parked.plate is None  # въезд без номера: сравнить не с чем, та же машина
                or result.plate is None  # номер не прочитан уверенно: не повод считать машину другой
                or result.plate[:6] == self.parked.plate[:6]
                or (not result.reliable and not self.after_exit_gap)
            )
            if same_car:
                self.notes.append(
                    f"LEAVING -> PARKED: номер {result.plate} "
                    f"({'совпал с прежним' if result.plate and self.parked and self.parked.plate and result.plate[:6] == self.parked.plate[:6] else 'ненадёжный' if not result.reliable else 'прежний заезд без номера'}), "
                    "та же машина"
                )
                self.state = PARKED  # переставили на другое место того же бокса
                self._set_reference(t)
                self.leave_votes, self.leave_t, self.leave_frame = 0, None, None
                self.far_width, self.far_frame = float("inf"), None
                self.far_closed = False
                self.after_exit_gap = False
                self.plate_absent_since = None
                return []
            exit_event = Event("exit_confirmed", self.leave_t, self.parked, self._exit_frame())
            self.parked = None
            return [exit_event, self._entry(t, result)]
        return []
