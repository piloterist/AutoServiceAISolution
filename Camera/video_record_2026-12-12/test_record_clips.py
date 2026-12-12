import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import record_clips as rc

LOG = [
    "2026-12-12 15:53:45 [15:53:45] cam2: exit_confirmed номер С057АМ797 (по базе: True, надёжно: True) - x",
    "2026-12-12 15:53:47 [15:53:47] cam2: событие exit_confirmed доставлено в ESP",
    "2026-12-12 15:54:44 [15:54:44] cam2: entry_confirmed номер С056ЕР55 (по базе: False, надёжно: True) - x",
    "2026-12-12 15:50:42 [15:50:42] cam2: состояние LEAVING -> PARKED",
    "2026-12-12 15:44:58 [15:44:58] cam4: entry_confirmed номер None (по базе: False) - номер не виден",
    "2026-12-12 15:05:20 [15:05:20] cam2: plate_found номер У748ОО97 (по базе: False)",
    "2026-12-12 15:55:12 [15:55:12] cam2: состояние PARKED -> LEAVING",
]


def mk(camera, kind, plate, at, reliable=True):
    return rc.Event(camera, kind, plate, at, "", reliable)


T = datetime(2026, 12, 12, 15, 0, 0)


class ParseTest(unittest.TestCase):
    def test_events_are_found(self):
        events = rc.parse_events(LOG)
        self.assertEqual(
            [(e.camera, e.kind, e.plate) for e in events],
            [
                ("cam2", "exit", "С057АМ797"),
                ("cam2", "entry", "С056ЕР55"),
                ("cam2", "leaving_cancelled", "-"),
                ("cam4", "entry", "None"),
                ("cam2", "plate_found", "У748ОО97"),
            ],
        )
        self.assertTrue(events[0].reliable)
        self.assertFalse(events[3].reliable)

    def test_tracker_start_gives_the_parked_plate(self):
        line = "2026-12-12 15:44:45 [15:44:45] cam2: трекер бокса запущен, бокс занят О102АО197"
        event = rc.parse_events([line])[0]
        self.assertEqual((event.kind, event.plate), ("started", "О102АО197"))

    def test_camera_filter(self):
        self.assertEqual({e.camera for e in rc.parse_events(LOG, {"cam4"})}, {"cam4"})

    def test_clip_name_without_plate(self):
        event = rc.parse_events(LOG, {"cam4"})[0]
        self.assertEqual(rc.clip_name(event), "cam4_154458_entry_noplate")

    def test_covered_window(self):
        first, second = rc.parse_events(LOG)[:2]
        clip = rc.Clip("cam2", *rc.clip_window(first, 75, 25), [first])
        self.assertIsNone(rc.is_covered(rc.clip_window(second, 75, 25), [clip], "cam2"))
        near = rc.Event("cam2", "exit", "-", first.at + timedelta(seconds=5))
        self.assertIsNotNone(rc.is_covered(rc.clip_window(near, 20, 10), [clip], "cam2"))
        self.assertIsNone(rc.is_covered(rc.clip_window(near, 20, 10), [clip], "cam3"))

    def test_log_tail_reads_only_new_complete_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "node.log"
            path.write_text("a\n", encoding="utf-8")
            tail = rc.LogTail(path)
            self.assertEqual(tail.read(), [])
            with open(path, "a", encoding="utf-8") as handle:
                handle.write("b\nпол")
            self.assertEqual(tail.read(), ["b"])
            with open(path, "a", encoding="utf-8") as handle:
                handle.write("ная\n")
            self.assertEqual(tail.read(), ["полная"])


class CleanTest(unittest.TestCase):
    def window(self, event):
        return rc.clip_window(event, 75, 25)

    def test_clean_entry_and_matching_exit(self):
        entry = mk("cam2", "entry", "С057АМ797", T)
        exit_ = mk("cam2", "exit", "С057АМ797", T + timedelta(minutes=40))
        history = [entry, exit_]
        self.assertTrue(rc.is_clean(entry, history, self.window(entry)))
        self.assertTrue(rc.is_clean(exit_, history, self.window(exit_)))

    def test_unreliable_or_plateless_is_not_clean(self):
        bad = mk("cam2", "entry", "С057АМ797", T, reliable=False)
        self.assertFalse(rc.is_clean(bad, [bad], self.window(bad)))
        none = mk("cam2", "entry", "None", T)
        self.assertFalse(rc.is_clean(none, [none], self.window(none)))

    def test_another_car_leaving_just_before_the_entry_spoils_it(self):
        other = mk("cam2", "exit", "К111КК77", T - timedelta(seconds=30))
        entry = mk("cam2", "entry", "С057АМ797", T)
        self.assertFalse(rc.is_clean(entry, [other, entry], self.window(entry)))
        far = mk("cam2", "exit", "К111КК77", T - timedelta(seconds=200))
        self.assertTrue(rc.is_clean(entry, [far, entry], self.window(entry)))

    def test_other_camera_events_do_not_matter(self):
        other = mk("cam3", "exit", "К111КК77", T - timedelta(seconds=30))
        entry = mk("cam2", "entry", "С057АМ797", T)
        self.assertTrue(rc.is_clean(entry, [other, entry], self.window(entry)))

    def test_false_exit_flap_spoils_the_exit_clip(self):
        entry = mk("cam2", "entry", "С057АМ797", T)
        flap = mk("cam2", "leaving_cancelled", "-", T + timedelta(minutes=39, seconds=30))
        exit_ = mk("cam2", "exit", "С057АМ797", T + timedelta(minutes=40))
        self.assertFalse(rc.is_clean(exit_, [entry, flap, exit_], self.window(exit_)))

    def test_exit_of_a_different_plate_is_not_clean(self):
        entry = mk("cam2", "entry", "С057АМ797", T)
        exit_ = mk("cam2", "exit", "К111КК77", T + timedelta(minutes=40))
        self.assertFalse(rc.is_clean(exit_, [entry, exit_], self.window(exit_)))

    def test_exit_without_known_entry_is_not_clean(self):
        exit_ = mk("cam2", "exit", "С057АМ797", T)
        self.assertFalse(rc.is_clean(exit_, [exit_], self.window(exit_)))

    def test_exit_after_tracker_restart_uses_started_plate(self):
        started = mk("cam2", "started", "О102АО197", T - timedelta(minutes=5), reliable=False)
        exit_ = mk("cam2", "exit", "О102АО197", T)
        self.assertTrue(rc.is_clean(exit_, [started, exit_], self.window(exit_)))

    def test_exit_with_a_one_symbol_misread_still_matches(self):
        entry = mk("cam2", "entry", "С057АМ797", T)
        exit_ = mk("cam2", "exit", "С057АМ777", T + timedelta(minutes=40))
        self.assertTrue(rc.is_clean(exit_, [entry, exit_], self.window(exit_)))


class CutTest(unittest.TestCase):
    def test_cut_from_real_segments(self):
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            self.skipTest("ffmpeg не установлен")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            base = datetime(2026, 12, 12, 15, 0, 0)
            for index in range(6):  # 6 сегментов по 4 с
                started = base + timedelta(seconds=4 * index)
                target = folder / f"seg_{started:%Y%m%d_%H%M%S}.ts"
                subprocess.run(
                    [ffmpeg, "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                     "testsrc=size=160x120:rate=10", "-t", "4", "-g", "10", "-c:v", "libx264",
                     "-f", "mpegts", str(target)],
                    check=True,
                )  # fmt: skip
            window = (base + timedelta(seconds=6), base + timedelta(seconds=18))
            picked = rc.pick_segments(list(folder.glob("seg_*.ts")), window, 4)
            self.assertEqual(len(picked), 5)  # сегменты 4-8, 8-12, 12-16, 16-20 и 0-4/20-24 не нужны
            ok, error = rc.cut_clip(ffmpeg, picked, window, folder / "out" / "clip.mp4")
            self.assertTrue(ok, error)
            self.assertGreater((folder / "out" / "clip.mp4").stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
