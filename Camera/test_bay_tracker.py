import unittest

import plates
from bay_tracker import (
    EMPTY,
    LEAVING,
    OTHER_CAR_MARK,
    PARKED,
    BayTracker,
    Detection,
    TrackerConfig,
)
from test_plates import probs_for

DT = 0.33
KNOWN = plates.KnownPlates({"Е560КС977": "ЗН-1"})


def det(width, cx=1300.0, text="E560KC977", sure=0.9, conf=0.8):
    return Detection(cx=cx, cy=900.0, width=width, conf=conf, probs=probs_for(text, sure))


class Run:
    """Подаёт трекеру кадры с шагом DT и собирает события."""

    def __init__(self, tracker):
        self.tracker, self.t, self.events = tracker, 0.0, []

    def feed(self, seconds, detection=None, width=None, vehicle=None, **kw):
        for _ in range(round(seconds / DT)):
            d = detection if detection is not None else (det(width, **kw) if width else None)
            frame = f"w{width}" if width else "empty"
            self.events += self.tracker.update(self.t, d, frame=frame, vehicle=vehicle)
            self.t += DT

    def approach(self, start=110, end=330, seconds=5, text="T123YX199"):
        """Едет к месту: номер растёт и смещается; пока едет, OCR читает мусор (смазано)."""
        steps = round(seconds / DT)
        for i in range(steps):
            width = start + (end - start) * i / steps
            self.events += self.tracker.update(
                self.t, det(width, cx=1300 + (steps - i) * 60, text=text, sure=0.5), frame=f"w{width:.0f}"
            )
            self.t += DT


def tracker(**kw):
    return BayTracker(TrackerConfig(**kw), known=KNOWN)


def parked(run, seconds=8, width=330, **kw):
    run.approach()
    run.feed(seconds, width=width, **kw)


class BayTrackerTest(unittest.TestCase):
    def test_entry_is_confirmed_once_the_car_stands_still_close_enough(self):
        run = Run(tracker())
        run.approach()
        self.assertEqual(run.events, [])  # ещё едет
        run.feed(8, width=330)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        event = run.events[0]
        self.assertEqual((event.result.plate, event.result.matched), ("Е560КС977", True))
        self.assertEqual(event.result.work_order_number, "ЗН-1")
        self.assertEqual(event.frame, "w330")
        self.assertEqual(run.tracker.state, PARKED)

    def test_the_plate_is_read_from_the_standing_car_not_from_the_moving_one(self):
        run = Run(tracker())
        run.approach(text="T123YX199")  # пока едет, читается другое
        run.feed(8, width=330)
        self.assertEqual(run.events[0].result.plate, "Е560КС977")

    def test_far_parked_car_is_not_an_entry(self):
        run = Run(tracker())
        run.feed(30, width=120)
        self.assertEqual(run.events, [])

    def test_drive_by_gives_no_events(self):
        run = Run(tracker())
        for i in range(30):
            run.events += run.tracker.update(run.t, det(140, cx=400 + i * 60), frame=None)
            run.t += DT
        run.feed(10)  # пусто
        self.assertEqual(run.events, [])
        self.assertEqual(run.tracker.state, EMPTY)

    def test_unsure_reading_waits_for_more_frames_then_flags_the_entry(self):
        run = Run(tracker())
        run.approach()
        run.feed(6, width=330, text="T123YX199", sure=0.3)  # номер читается плохо
        self.assertEqual(run.events, [])  # ждём ещё кадров
        run.feed(8, width=330, text="T123YX199", sure=0.3)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        self.assertFalse(run.events[0].result.reliable)

    def test_occluded_plate_is_not_an_exit(self):
        run = Run(tracker())
        parked(run)
        run.feed(120)  # номер не виден минуты две
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        self.assertEqual(run.tracker.state, PARKED)

    def test_lift_moving_the_plate_up_is_not_leaving(self):
        run = Run(tracker())
        parked(run)
        for _ in range(30):
            moved = Detection(1300, 500.0, 330, 0.8, probs_for("E560KC977"))
            run.events += run.tracker.update(run.t, moved)
            run.t += DT
        self.assertEqual(run.tracker.state, PARKED)

    def test_exit_needs_the_car_to_leave_and_then_disappear(self):
        run = Run(tracker())
        parked(run)
        for width in (300, 250, 200, 150, 110, 90):  # машина уезжает, номер мельчает
            run.feed(1.0, width=width)
        self.assertEqual(run.tracker.state, LEAVING)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        run.feed(25)  # ушла из кадра
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed", "exit_confirmed"])
        exit_event = run.events[1]
        self.assertEqual(exit_event.result.plate, "Е560КС977")  # номер не перечитывается
        self.assertEqual(run.tracker.state, EMPTY)

    def test_the_exit_frame_is_the_farthest_one(self):
        run = Run(tracker())
        parked(run)
        for width in (300, 250, 200, 150, 110, 90):
            run.feed(1.0, width=width)
        run.feed(25)
        self.assertEqual(run.events[1].frame, "w90")

    def test_the_exit_frame_is_not_replaced_by_the_frames_of_the_car_that_drives_in(self):
        """2026-11-20: Peugeot уехала, через две минуты въехала Audi; её номер сначала мельче, чем
        у уезжающей в конце, и подменял снимок выезда."""
        run = Run(tracker())
        parked(run)
        for width in (300, 250, 200, 150):
            run.feed(1.0, width=width)
        run.feed(3.0)  # номер пропал: уехала
        run.feed(5)  # пустой бокс (меньше срока подтверждения выезда), приезжает другая машина
        for width in (60, 80, 120):  # номер новой машины мельче, чем был у уезжающей
            run.feed(1.0, detection=det(width, text="T123YX199"), width=width)
        run.approach(start=120, end=330, seconds=4, text="T123YX199")
        run.feed(10, width=330, text="T123YX199")
        self.assertEqual(
            [e.kind for e in run.events], ["entry_confirmed", "exit_confirmed", "entry_confirmed"]
        )
        self.assertEqual(run.events[1].frame, "w150")  # кадр уехавшей, а не новой машины

    def test_car_that_comes_back_before_the_hold_is_not_an_exit(self):
        run = Run(tracker())
        parked(run)
        for width in (250, 200, 150):
            run.feed(1.0, width=width)
        run.feed(10)
        run.approach(start=150, end=330, seconds=4)
        run.feed(8, width=330)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        self.assertEqual(run.tracker.state, PARKED)

    def test_other_car_after_leaving_gives_exit_and_entry(self):
        run = Run(tracker())
        parked(run)
        for width in (250, 200, 150):
            run.feed(1.0, width=width)
        run.feed(14, width=330, text="T123YX199")
        self.assertEqual(
            [e.kind for e in run.events], ["entry_confirmed", "exit_confirmed", "entry_confirmed"]
        )
        self.assertEqual(run.events[1].result.plate, "Е560КС977")
        self.assertFalse(run.events[2].result.matched)
        self.assertEqual(run.events[2].result.plate, "Т123УХ199")

    def test_the_same_car_read_with_a_shorter_region_is_not_an_exit(self):
        # Номер въезда с регионом 977, перечитанный - без последней цифры региона: та же машина.
        run = Run(BayTracker(TrackerConfig(), known=None))
        parked(run)
        for width in (250, 200, 150):
            run.feed(1.0, width=width)
        run.feed(14, width=330, text="E560KC97")
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        self.assertEqual(run.tracker.state, PARKED)

    def test_a_plate_that_vanishes_at_large_size_is_not_an_exit_for_a_while(self):
        run = Run(tracker())
        parked(run)
        for width in (300, 250, 240, 240):  # сдвинулось/закрыли, но номер всё ещё крупный
            run.feed(1.0, width=width)
        self.assertEqual(run.tracker.state, LEAVING)
        run.feed(120)  # номера нет две минуты
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        run.feed(500)  # и ещё долго: бокс правда пуст
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed", "exit_confirmed"])

    def test_an_unreliable_read_of_another_plate_is_not_a_new_car(self):
        # 2026-11-18: капот/люди закрывают номер, читается мусор на 20-47 % - раньше это давало
        # выезд и въезд «другой машины» по кругу.
        run = Run(tracker())
        parked(run)
        for width in (250, 200, 150):
            run.feed(1.0, width=width)
        run.feed(25, width=330, text="M511AA99", sure=0.15)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        self.assertEqual(run.tracker.state, PARKED)

    def test_a_dirty_plate_after_the_car_drove_away_is_a_new_car(self):
        # 2026-11-24: уехала одна машина, на подъёмник встала другая с грязным номером; чтение
        # ненадёжное, и узел считал, что стоит прежняя машина (выезд и въезд не были записаны).
        run = Run(BayTracker(TrackerConfig(vehicle_check=True), known=KNOWN))
        parked(run)
        for width in (250, 200, 150):
            run.feed(1.0, width=width)
        run.feed(25, vehicle=True)  # номера нет, детектор видит машину: выезд ждёт
        run.feed(25, width=330, text="M511AA99", sure=0.15)
        self.assertEqual(
            [e.kind for e in run.events], ["entry_confirmed", "exit_confirmed", "entry_confirmed"]
        )
        self.assertEqual(run.events[1].result.plate, "Е560КС977")
        self.assertFalse(run.events[2].result.reliable)
        self.assertEqual(run.tracker.state, PARKED)

    def test_a_car_that_left_unnoticed_is_closed_by_the_vehicle_check(self):
        # 2026-11-24: номер уехавшей машины в кадре не пропадал «уезжая», трекер оставался PARKED.
        run = Run(tracker(vehicle_check=True))
        parked(run)
        run.feed(30)  # номера нет, но ещё рано проверять
        self.assertFalse(run.tracker.exit_check_due(run.t))
        run.feed(40)
        self.assertTrue(run.tracker.exit_check_due(run.t))
        run.feed(DT, vehicle=False)  # две проверки «пусто» (по кадру) - ещё не выезд
        run.feed(DT, vehicle=False)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        run.feed(DT, vehicle=False)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed", "exit_confirmed"])
        self.assertEqual(run.tracker.state, EMPTY)
        run.approach(text="M511AA99")  # потом встаёт другая машина с грязным номером
        run.feed(25, width=330, text="M511AA99", sure=0.15)
        self.assertEqual(
            [e.kind for e in run.events], ["entry_confirmed", "exit_confirmed", "entry_confirmed"]
        )

    def test_a_car_hidden_from_plate_reading_stays_while_the_detector_sees_it(self):
        run = Run(tracker(vehicle_check=True))
        parked(run)
        run.feed(70)
        run.feed(5, vehicle=True)  # машина на месте, номер закрыт
        self.assertFalse(run.tracker.exit_check_due(run.t))  # следующая проверка нескоро
        run.feed(300)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        self.assertEqual(run.tracker.state, PARKED)

    def test_restart_with_occupied_bay_does_not_repeat_the_entry(self):
        run = Run(BayTracker(TrackerConfig(), known=KNOWN, occupied_plate="Е560КС977"))
        run.feed(15, width=330)
        self.assertEqual(run.events, [])
        for width in (250, 200, 150):
            run.feed(1.0, width=width)
        run.feed(25)
        self.assertEqual([e.kind for e in run.events], ["exit_confirmed"])

    def _restarted(self, **kw):
        return Run(
            BayTracker(
                TrackerConfig(vehicle_check=True, **kw), known=KNOWN, occupied_plate="Е560КС977"
            )
        )

    def test_restart_with_no_plate_and_no_car_empties_the_bay(self):
        # 2026-11-24: узел включили, машина за ночь уехала - бокс висел «занят» до вмешательства.
        run = self._restarted()
        run.feed(25)  # номера нет, но выдержка после включения ещё не прошла
        self.assertFalse(run.tracker.exit_check_due(run.t))
        run.feed(6)
        self.assertTrue(run.tracker.exit_check_due(run.t))
        run.feed(6, vehicle=False)  # проверки кадром: машины нет
        self.assertEqual([e.kind for e in run.events], ["exit_confirmed"])
        self.assertEqual(run.tracker.state, EMPTY)
        self.assertIn("ни номера, ни машины", run.events[0].extra)

    def test_restart_keeps_the_bay_occupied_when_a_car_is_seen_without_a_plate(self):
        run = self._restarted()
        run.feed(40)
        run.feed(10, vehicle=True)  # номер не виден, но машина в боксе
        self.assertEqual(run.events, [])
        self.assertEqual(run.tracker.state, PARKED)
        run.feed(30, vehicle=False)  # дальше обычные правила: пропажа номера выездом не считается
        self.assertEqual(run.events, [])

    def test_restart_keeps_the_bay_occupied_when_the_plate_is_visible(self):
        run = self._restarted()
        run.feed(40, width=330)
        run.feed(30, vehicle=False)  # номер был виден: бокс занят, пустую проверку не слушаем
        self.assertEqual(run.events, [])
        self.assertEqual(run.tracker.state, PARKED)

    def test_restart_keeps_the_bay_occupied_when_a_weak_plate_is_seen_big(self):
        # Машина на подъёмнике: номер у края кадра, уверенность 0,27 < min_conf (0,35), а детектор
        # машин видит только днище. Слабый, но крупный номер - бокс занят.
        run = self._restarted()
        run.feed(60, width=230, conf=0.27)
        run.feed(30, vehicle=False)
        self.assertEqual(run.events, [])
        self.assertEqual(run.tracker.state, PARKED)

    def test_restart_with_a_too_weak_or_small_plate_still_empties_the_bay(self):
        for kwargs in ({"width": 230, "conf": 0.15}, {"width": 60, "conf": 0.27}):
            run = self._restarted()
            run.feed(40, **kwargs)  # ниже порогов присутствия: как «номера нет»
            run.feed(8, vehicle=False)
            self.assertEqual([e.kind for e in run.events], ["exit_confirmed"], kwargs)

    def test_parked_car_with_a_weak_big_plate_is_not_taken_for_gone(self):
        run = Run(tracker(vehicle_check=True))
        parked(run)
        run.feed(150, width=230, conf=0.27)  # номер слабый, но крупный
        run.feed(10, vehicle=False)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        self.assertEqual(run.tracker.state, PARKED)

    def test_restart_without_the_car_detector_does_not_empty_the_bay(self):
        run = self._restarted()
        run.feed(120)  # проверок нет (модель ещё не скачана): сами бокс не освобождаем
        self.assertEqual(run.events, [])
        self.assertEqual(run.tracker.state, PARKED)

    def _leaving(self, near=False, **kw):
        """near: номер пропал, едва сдвинувшись (не «вдаль»): детектор машин ещё решает; без near
        номер успел стать мелким - уехала вдаль, выезд подтверждается без проверки кадром."""
        run = Run(tracker(vehicle_check=True, **kw))
        parked(run)
        widths = (300, 250, 240) if near else (300, 250, 200, 150, 110, 90)
        for width in widths:  # машина уезжает, номер мельчает
            run.feed(1.0, width=width)
        self.assertEqual(run.tracker.state, LEAVING)
        return run

    def test_a_car_that_went_far_still_needs_the_vehicle_check_to_say_the_bay_is_empty(self):
        # 2026-12-11, Боксы 1 и 4: машину передвинули, номер стал мельче и пропал за рабочим, а
        # выезд «вдаль» без проверки закрыл заезд стоящей машины. Теперь детектор машин решает.
        run = self._leaving()
        run.feed(25, vehicle=True)  # номер пропал, но детектор видит машину
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        run.feed(40, vehicle=True)  # машина стоит давно: «уезжает» было ложным
        self.assertEqual(run.tracker.state, PARKED)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])

    def test_a_car_that_went_far_leaves_once_the_bay_is_seen_empty(self):
        run = self._leaving()
        run.feed(25, vehicle=False)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed", "exit_confirmed"])
        self.assertEqual(
            run.events[1].extra,
            "машина уехала вдаль, номер пропал; машины в боксе нет (проверка кадром)",
        )
        self.assertEqual(run.tracker.state, EMPTY)

    def test_a_car_that_went_far_leaves_anyway_when_the_vehicle_check_does_not_answer(self):
        run = self._leaving()
        run.feed(25)  # ответов проверки нет
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        run.feed(130)  # vehicle_wait_sec: сбой модели ничего не блокирует
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed", "exit_confirmed"])

    def test_a_car_still_in_the_bay_blocks_the_exit_and_returns_to_parked(self):
        run = self._leaving(near=True, exit_hold_max_sec=20)
        run.feed(25, vehicle=True)  # номер пропал, но детектор видит машину
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        self.assertTrue(run.tracker.exit_check_due(run.t))
        run.feed(40, vehicle=True)  # машина стоит давно: «уезжает» было ложным
        self.assertEqual(run.tracker.state, PARKED)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])

    def test_an_empty_bay_confirms_the_exit_after_several_checks(self):
        run = self._leaving()
        run.feed(19, vehicle=False)  # до срока выезда проверки не считаются
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        run.feed(3, vehicle=False)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed", "exit_confirmed"])
        self.assertEqual(run.tracker.state, EMPTY)

    def test_a_vehicle_seen_between_empty_checks_restarts_the_count(self):
        run = self._leaving(near=True, exit_hold_max_sec=20, vehicle_empty_checks=3)
        run.feed(21)  # дошли до срока выезда, проверок ещё не было
        run.tracker.update(run.t, None, vehicle=False)
        run.tracker.update(run.t + 1, None, vehicle=False)
        run.tracker.update(run.t + 2, None, vehicle=True)  # мигнуло: машина
        run.tracker.update(run.t + 3, None, vehicle=False)
        run.tracker.update(run.t + 4, None, vehicle=False)
        self.assertEqual(run.tracker.state, LEAVING)
        events = run.tracker.update(run.t + 5, None, vehicle=False)
        self.assertEqual([e.kind for e in events], ["exit_confirmed"])

    def test_a_check_that_never_answers_does_not_block_the_exit_forever(self):
        run = self._leaving(near=True, exit_hold_max_sec=20)
        run.feed(100)  # проверка не отвечает (vehicle=None)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        run.feed(60)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed", "exit_confirmed"])

    def test_without_the_vehicle_check_nothing_changes(self):
        run = Run(tracker())  # vehicle_check выключен
        parked(run)
        for width in (300, 250, 200, 150, 110, 90):
            run.feed(1.0, width=width)
        run.feed(25, vehicle=True)  # ответ игнорируется
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed", "exit_confirmed"])
        self.assertFalse(run.tracker.exit_check_due(run.t))

    # ---- въезд без номера: пустой бокс, а детектор видит стоящую машину -------------------

    def _empty_checks(self, run, seconds, vehicle=True, dark=False):
        """Ответы проверки кадра в пустом боксе: раз в 15 секунд (как в узле)."""
        end = run.t + seconds
        while run.t < end:
            run.events += run.tracker.update(run.t, None, frame="car", vehicle=vehicle, dark=dark)
            run.t += 15.0

    def test_a_standing_car_without_a_plate_makes_an_entry_with_review(self):
        run = Run(tracker(vehicle_check=True))
        self._empty_checks(run, 170)
        self.assertEqual(run.events, [])  # меньше трёх минут: ещё не въезд
        self._empty_checks(run, 30)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        result = run.events[0].result
        self.assertIsNone(result.plate)
        self.assertFalse(result.reliable)  # сервер: needs_review, бокс «Проверить номер»
        self.assertEqual(run.tracker.state, PARKED)
        self._empty_checks(run, 300)
        self.assertEqual(len(run.events), 1)  # один раз за эпизод

    def test_the_entry_without_a_plate_starts_when_the_car_was_first_seen(self):
        run = Run(tracker(vehicle_check=True))
        run.t = 1000.0
        self._empty_checks(run, 200)
        self.assertEqual(run.events[0].t, 1000.0)

    def test_an_empty_check_in_between_restarts_the_wait(self):
        run = Run(tracker(vehicle_check=True))
        self._empty_checks(run, 120)  # человек, тележка: то видно «машину», то нет
        self._empty_checks(run, 15, vehicle=False)
        self._empty_checks(run, 120)
        self.assertEqual(run.events, [])

    def test_a_dark_frame_is_neither_a_car_nor_an_empty_bay(self):
        run = Run(tracker(vehicle_check=True))
        self._empty_checks(run, 600, dark=True)  # свет выключен: «машина есть» ничего не значит
        self.assertEqual(run.events, [])
        self._empty_checks(run, 120)
        self._empty_checks(run, 15, dark=True)  # темнота обрывает серию
        self._empty_checks(run, 120)
        self.assertEqual(run.events, [])

    def test_an_empty_bay_never_gives_an_entry(self):
        run = Run(tracker(vehicle_check=True))
        self._empty_checks(run, 3600, vehicle=False)
        self.assertEqual(run.events, [])

    def test_without_the_vehicle_check_there_is_no_entry_without_a_plate(self):
        run = Run(tracker())
        self._empty_checks(run, 600)
        self.assertEqual(run.events, [])

    def test_a_plate_that_shows_up_wins_over_the_waiting(self):
        run = Run(tracker(vehicle_check=True))
        self._empty_checks(run, 100)  # стоит минуту-другую, номер не виден
        run.approach()
        run.feed(8, width=330)  # а потом номер прочитался
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        self.assertEqual(run.events[0].result.plate, "Е560КС977")

    def test_the_car_without_a_plate_is_closed_when_it_leaves(self):
        run = Run(tracker(vehicle_check=True))
        self._empty_checks(run, 200)
        self.assertEqual(run.tracker.state, PARKED)
        run.feed(70)  # номера нет, пора проверять кадром
        run.feed(DT, vehicle=False)
        run.feed(DT, vehicle=False)
        run.feed(DT, vehicle=False)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed", "exit_confirmed"])
        self.assertIsNone(run.events[1].result.plate)
        self.assertEqual(run.tracker.state, EMPTY)

    def test_a_new_car_after_an_exit_is_not_dated_before_the_server_grace_period(self):
        # Сервер отбрасывает въезд раньше 2 минут после выезда (считает возвратом уехавшей).
        run = Run(tracker(vehicle_check=True))
        parked(run)
        for width in (300, 250, 200, 150, 110, 90):
            run.feed(1.0, width=width)
        run.feed(25, vehicle=False)
        exit_t = run.events[1].t
        self._empty_checks(run, 200)  # новая машина встала сразу и не читается
        entry = run.events[2]
        self.assertEqual(entry.kind, "entry_confirmed")
        self.assertGreaterEqual(entry.t, exit_t + 130)

    def test_known_plates_may_be_passed_as_a_plain_dict(self):
        run = Run(BayTracker(TrackerConfig(), known={"Е560КС977": "ЗН-1"}))
        parked(run)
        self.assertEqual(run.events[0].result.work_order_number, "ЗН-1")

    # ---- повторное чтение номера у стоящей машины (2026-12-11, Бокс 4) ---------------------

    def _plateless_parked(self, **kw):
        run = Run(tracker(vehicle_check=True, **kw))
        self._empty_checks(run, 200)
        self.assertEqual(run.tracker.state, PARKED)
        run.events.clear()
        return run

    def test_a_plate_that_becomes_visible_later_is_read_by_a_retry(self):
        run = self._plateless_parked()
        run.feed(60)  # минуту номера нет (загорожен)
        self.assertEqual(run.events, [])
        run.feed(14, width=330, conf=0.9)  # номер открылся: окно повторного чтения
        self.assertEqual([e.kind for e in run.events], ["plate_found"])
        found = run.events[0]
        self.assertEqual((found.result.plate, found.result.matched), ("Е560КС977", True))
        run.feed(300, width=330, conf=0.9)
        self.assertEqual(len(run.events), 1)  # прочитан - попытки прекращены
        self.assertEqual(run.tracker.state, PARKED)

    def test_the_retry_accepts_a_weaker_detection_than_the_entry(self):
        run = self._plateless_parked()
        run.feed(60)
        run.feed(14, width=330, conf=0.3)  # ниже min_conf=0.35, но выше порога повторной попытки
        self.assertEqual([e.kind for e in run.events], ["plate_found"])

    def test_retries_wait_for_their_minute_and_are_repeated_while_unread(self):
        run = self._plateless_parked()
        run.feed(30, width=330, conf=0.9, text="ZZZZZZZZZ", sure=0.2)  # рано: минута не прошла
        self.assertEqual(run.events, [])
        run.feed(120, width=330, conf=0.9, text="ZZZZZZZZZ", sure=0.2)  # попытки есть, номер мусор
        self.assertEqual(run.events, [])
        run.feed(45, width=330, conf=0.9)  # следующая попытка читает хорошо
        self.assertEqual([e.kind for e in run.events], ["plate_found"])

    def test_a_reliable_entry_is_not_retried(self):
        run = Run(tracker())
        parked(run)
        run.events.clear()
        run.feed(200, width=330, conf=0.9)
        self.assertEqual(run.events, [])


    def test_a_different_car_on_the_same_spot_is_an_exit_and_an_entry(self):
        """2026-12-17, Бокс 5: уехал Maybach, на то же место (тот же размер номера) встал Nissan, а
        заезд Maybach остался открытым."""
        run = Run(tracker())
        parked(run)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        run.events.clear()
        run.feed(60, width=330, text="T123YX199", sure=0.9)
        self.assertEqual([e.kind for e in run.events], ["exit_confirmed", "entry_confirmed"])
        exit_event, entry = run.events
        self.assertEqual(exit_event.result.plate, "Е560КС977")
        self.assertEqual(entry.result.plate[:6], "Т123УХ")
        self.assertIn("смена машины", exit_event.extra)
        self.assertEqual(run.tracker.state, PARKED)
        run.events.clear()
        run.feed(40, width=330, text="T123YX199", sure=0.9)
        self.assertEqual(run.events, [])  # дальше та же новая машина

    def test_a_plate_read_after_the_box_was_emptied_is_another_car(self):
        # 2026-12-19, Бокс 2: Nissan без номера уехал, встала Kia с чистым номером
        run = self._plateless_parked()
        run.feed(61)  # пауза между проверками присутствия
        self._empty_checks(run, 30, vehicle=False)  # две проверки «машины нет» подряд
        run.feed(60)  # новая машина ещё без читаемого номера
        run.events.clear()
        run.feed(14, width=330, conf=0.9, text="T436OH197", sure=0.95)
        self.assertEqual([e.kind for e in run.events], ["exit_confirmed", "entry_confirmed"])
        self.assertIn("436", run.events[1].result.plate)
        self.assertEqual(run.tracker.state, PARKED)

    def test_a_plate_read_without_the_box_being_emptied_stays_the_same_car(self):
        run = self._plateless_parked()
        self._empty_checks(run, 30, vehicle=True)  # машина всё время в боксе
        run.feed(60)
        run.feed(14, width=330, conf=0.9)
        self.assertEqual([e.kind for e in run.events], ["plate_found"])

    def test_one_empty_check_is_not_enough_to_call_it_another_car(self):
        run = self._plateless_parked()
        run.feed(61)
        self._empty_checks(run, 15, vehicle=False)  # одна проверка, потом машина снова видна
        self._empty_checks(run, 30, vehicle=True)
        run.feed(60)
        run.feed(14, width=330, conf=0.9)
        self.assertEqual([e.kind for e in run.events], ["plate_found"])

    def test_a_misread_of_the_same_plate_is_not_a_swap(self):
        run = Run(tracker())
        parked(run)
        run.events.clear()
        run.feed(60, width=330, text="E560KC977".replace("5", "6"), sure=0.9)  # один знак иначе
        self.assertEqual(run.events, [])

    def test_a_short_glimpse_of_another_plate_is_not_a_swap(self):
        run = Run(tracker())
        parked(run)
        run.events.clear()
        run.feed(10, width=330, text="T123YX199", sure=0.9)  # меньше двух окон подряд
        run.feed(40, width=330)
        self.assertEqual(run.events, [])

    # ---- смена машины без читаемого номера: выезд только когда появилось новое ----------

    BLUE = [0.0] * 12 + [0.9, 0.1, 0.0]  # вид «синяя/тёмная»
    GRAY = [0.0] * 12 + [0.0, 0.1, 0.9]  # вид «светло-серая»

    def _parked_with_look(self, look):
        run = Run(tracker(vehicle_check=True))
        parked(run)
        self.assertEqual([e.kind for e in run.events], ["entry_confirmed"])
        run.tracker.parked_look = look
        run.events.clear()
        run.feed(12)  # номера в кадре нет 12 секунд: пора следить за боксом
        return run

    @staticmethod
    def _probe(run, present, look=None):
        run.events += run.tracker.update(
            run.t, None, frame="probe", vehicle=present, look=look, exit_probe=False
        )
        run.t += 2.0

    def test_other_car_without_plate_after_emptied_box_is_exit_and_entry(self):
        run = self._parked_with_look(self.BLUE)
        self.assertTrue(run.tracker.gap_check_due(run.t))
        self._probe(run, False)
        self._probe(run, False)
        self.assertEqual(run.events, [])  # пустота сама выезд не ставит
        self._probe(run, True, self.GRAY)
        self.assertEqual(run.events, [])  # одной проверки мало
        self._probe(run, True, self.GRAY)
        self.assertEqual([e.kind for e in run.events], ["exit_confirmed", "entry_confirmed"])
        exit_event, entry_event = run.events
        self.assertEqual(exit_event.result.plate, "Е560КС977")
        self.assertIsNone(entry_event.result.plate)
        self.assertIn(OTHER_CAR_MARK, entry_event.result.summary)
        self.assertLess(exit_event.t, entry_event.t)
        self.assertEqual(run.tracker.state, PARKED)
        self.assertEqual(run.tracker.parked_look, self.GRAY)

    def test_same_look_after_emptied_box_is_the_same_car(self):
        """Подняли на подъёмник и опустили: детектор терял машину, вернулась та же - событий нет."""
        run = self._parked_with_look(self.BLUE)
        for _ in range(3):
            self._probe(run, False)
        for _ in range(3):
            self._probe(run, True, self.BLUE)
        self.assertEqual(run.events, [])
        self.assertEqual(run.tracker.parked.plate, "Е560КС977")
        self.assertTrue(any("ту же машину" in note for note in run.tracker.notes))

    def test_emptiness_alone_never_closes_the_stay(self):
        run = self._parked_with_look(self.BLUE)
        for _ in range(40):
            self._probe(run, False)
        self.assertEqual(run.events, [])
        self.assertEqual(run.tracker.parked.plate, "Е560КС977")

    def test_no_entry_look_means_no_swap(self):
        run = self._parked_with_look(None)
        for _ in range(2):
            self._probe(run, False)
        for _ in range(3):
            self._probe(run, True, self.GRAY)
        self.assertEqual(run.events, [])

    def test_car_without_emptied_box_is_not_a_swap(self):
        """Машина в кадре всё время (человек загородил номер): вид другой, но бокс не освобождался."""
        run = self._parked_with_look(self.BLUE)
        for _ in range(6):
            self._probe(run, True, self.GRAY)
        self.assertEqual(run.events, [])

    def test_probe_results_do_not_confirm_exit_by_themselves(self):
        run = self._parked_with_look(self.BLUE)
        run.events += run.tracker.update(run.t, None, frame="p", vehicle=False, exit_probe=False)
        self.assertEqual(run.tracker.empty_checks, 0)  # старый счётчик выезда не тронут

    # ---- слабое чтение номера и принудительный выезд (2026-12-21, Бокс 2) -------------------

    def test_a_weak_read_is_entry_without_plate(self):
        run = Run(tracker())
        run.feed(40, width=330, text="T123YX199", sure=0.08)
        entries = [e for e in run.events if e.kind == "entry_confirmed"]
        self.assertEqual(len(entries), 1)
        self.assertIsNone(entries[0].result.plate)
        self.assertIn("без номера", entries[0].result.summary)

    def test_a_confident_read_keeps_its_plate(self):
        run = Run(tracker())
        parked(run)
        self.assertEqual(run.events[0].result.plate, "Е560КС977")

    def test_long_empty_box_closes_the_stay_by_itself(self):
        run = self._parked_with_look(self.BLUE)
        for _ in range(400):  # 800 с пустоты, пробы раз в 2 с
            self._probe(run, False)
            if run.events:
                break
        self.assertEqual([e.kind for e in run.events], ["exit_confirmed"])
        self.assertIn("пуст", run.events[0].extra)
        self.assertEqual(run.tracker.state, EMPTY)

    def test_a_car_seen_again_restarts_the_long_empty_wait(self):
        run = self._parked_with_look(self.BLUE)
        for _ in range(200):  # 400 с пусто
            self._probe(run, False)
        self._probe(run, True, self.BLUE)
        for _ in range(200):  # ещё 400 с: от возврата машины до порога не дошло
            self._probe(run, False)
        self.assertEqual(run.events, [])

    def test_diag_line_describes_the_waiting_tracker(self):
        run = self._parked_with_look(self.BLUE)
        self.assertIn("PARKED", run.tracker.diag(run.t))


if __name__ == "__main__":
    unittest.main()
