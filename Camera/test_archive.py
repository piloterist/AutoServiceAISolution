"""Видеоархив узла: плейлисты, куски записи, очистка, клипы, запись ffmpeg (archive.py)."""

import shutil
import subprocess
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, time as dtime
from pathlib import Path

import archive
from archive import ArchiveConfig, ArchiveService, Recorder, build_playlist, clean_archive, ranges_of


def make_segment(root: Path, camera: str, moment: datetime, size: int = 100) -> int:
    path = root / camera / moment.strftime("%Y-%m-%d") / moment.strftime("%H%M%S.ts")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return int(moment.timestamp())


class PlaylistTest(unittest.TestCase):
    def test_durations_ranges_and_playlist_with_a_gap(self):
        base = int(datetime(2026, 12, 27, 10, 0, 0).timestamp())
        epochs = [base, base + 10, base + 20, base + 300, base + 310]  # разрыв 4,5 минуты
        self.assertEqual(ranges_of(epochs), [(base, base + 30), (base + 300, base + 320)])
        text = build_playlist(epochs)
        self.assertEqual(text.count("#EXTINF"), 5)
        self.assertEqual(text.count("#EXT-X-DISCONTINUITY"), 1)  # только перед вторым куском
        self.assertIn(f"seg/{base + 300}.ts", text)
        self.assertTrue(text.rstrip().endswith("#EXT-X-ENDLIST"))
        self.assertEqual(text.count("#EXT-X-PROGRAM-DATE-TIME"), 2)

    def test_real_durations_follow_the_next_segment_start(self):
        base = int(datetime(2026, 12, 27, 10, 0, 0).timestamp())
        text = build_playlist([base, base + 11, base + 21])
        self.assertIn("#EXTINF:11.000", text)
        self.assertIn("#EXTINF:10.000", text)  # у последнего - обычные 10 с


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.config = ArchiveConfig(enabled=True, directory=self.tmp)
        self.service = ArchiveService({"cam1": {"id": "cam1"}}, self.config, lambda: None, lambda m: None)
        self.day = datetime(2026, 12, 27, 10, 0, 0)
        self.epochs = [make_segment(self.tmp, "cam1", self.day + timedelta(seconds=10 * i)) for i in range(6)]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_days_and_overview(self):
        make_segment(self.tmp, "cam1", datetime(2026, 12, 26, 9, 0, 0))
        self.assertEqual(self.service.days("cam1"), {"days": ["2026-12-27", "2026-12-26"]})
        self.assertEqual(
            self.service.overview("cam1", "2026-12-27"), {"ranges": [[self.epochs[0], self.epochs[-1] + 10]]}
        )
        self.assertEqual(self.service.days("camX"), {"days": []})

    def test_playlist_for_a_range_and_the_segment_file(self):
        text = self.service.playlist("cam1", {"from_ts": self.epochs[1], "to_ts": self.epochs[4]})["text"]
        listed = [line for line in text.splitlines() if line.startswith("seg/")]
        self.assertEqual(listed[0], f"seg/{self.epochs[1]}.ts")
        self.assertNotIn(f"seg/{self.epochs[5]}.ts", text)
        path = self.service.segment_file("cam1", {"name": str(self.epochs[2])})
        self.assertTrue(path.is_file())
        with self.assertRaises(FileNotFoundError):
            self.service.segment_file("cam1", {"name": "5"})
        with self.assertRaises(ValueError):
            self.service.segment_file("cam1", {"name": "../x"})
        with self.assertRaises(FileNotFoundError):
            self.service.playlist("cam1", {"from_ts": 1, "to_ts": 100})

    def test_a_saved_clip_survives_cleaning_and_plays_by_its_own_playlist(self):
        clip_id = "11111111-2222-3333-4444-555555555555"
        info = self.service.save_clip(
            "cam1", {"clip_id": clip_id, "from_ts": self.epochs[1], "to_ts": self.epochs[4]}
        )
        self.assertEqual(info["segments"], 3)
        # Очистка всего архива (хранить 0 дней) клип не трогает.
        self.config.keep_days = 0
        clean_archive(self.config, ["cam1"], today=date(2027, 1, 20))
        self.assertEqual(self.service.days("cam1"), {"days": []})
        text = self.service.playlist("cam1", {"clip": clip_id})["text"]
        self.assertEqual(text.count("#EXTINF"), 3)
        self.assertTrue(self.service.segment_file("cam1", {"name": str(self.epochs[2]), "clip": clip_id}).is_file())
        self.service.delete_clip({"clip_id": clip_id})
        self.assertFalse((self.config.clips_dir / clip_id).exists())

    def test_clip_ids_are_validated(self):
        with self.assertRaises(ValueError):
            self.service.clip_folder("../../x")


class CleanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_old_days_are_removed(self):
        config = ArchiveConfig(enabled=True, directory=self.tmp, keep_days=10)
        make_segment(self.tmp, "cam1", datetime(2026, 12, 10, 10, 0, 0))
        make_segment(self.tmp, "cam1", datetime(2026, 12, 20, 10, 0, 0))
        clean_archive(config, ["cam1"], today=date(2026, 12, 27))
        self.assertFalse((self.tmp / "cam1" / "2026-12-10").exists())
        self.assertTrue((self.tmp / "cam1" / "2026-12-20").exists())

    def test_size_cap_drops_the_oldest_first(self):
        config = ArchiveConfig(enabled=True, directory=self.tmp, keep_days=10, max_gb=300 / 1024**3)
        first = make_segment(self.tmp, "cam1", datetime(2026, 12, 26, 10, 0, 0), size=200)
        second = make_segment(self.tmp, "cam2", datetime(2026, 12, 26, 10, 0, 10), size=200)
        third = make_segment(self.tmp, "cam1", datetime(2026, 12, 27, 10, 0, 0), size=200)
        clean_archive(config, ["cam1", "cam2"], today=date(2026, 12, 27))
        left = [
            e
            for e in (first, second, third)
            if archive.segment_path(self.tmp / ("cam2" if e == second else "cam1"), e).exists()
        ]
        self.assertEqual(left, [third])  # 600 байт при пределе 300: самые старые стёрты


class WindowTest(unittest.TestCase):
    def test_window(self):
        self.assertTrue(archive.in_window(datetime(2026, 12, 27, 8, 0), dtime(8), dtime(22)))
        self.assertTrue(archive.in_window(datetime(2026, 12, 27, 21, 59), dtime(8), dtime(22)))
        self.assertFalse(archive.in_window(datetime(2026, 12, 27, 22, 0), dtime(8), dtime(22)))
        self.assertFalse(archive.in_window(datetime(2026, 12, 27, 7, 59), dtime(8), dtime(22)))

    def test_config_from_toml(self):
        config = ArchiveConfig.from_toml({"enabled": True, "from": "09:30", "to": "20:15", "keep_days": 7}, Path("C:/app"))
        self.assertEqual((config.start, config.end, config.keep_days), (dtime(9, 30), dtime(20, 15), 7))
        self.assertEqual(config.directory, Path("C:/app") / "archive")
        self.assertFalse(ArchiveConfig.from_toml({}, Path("C:/app")).enabled)  # по умолчанию выключено


class RecordingTest(unittest.TestCase):
    """Настоящая запись ffmpeg из тестового файла (камеры нет): сегменты по часам, плейлист из них."""

    def test_ffmpeg_writes_clock_aligned_segments(self):
        from stream_check import find_ffmpeg

        ffmpeg = find_ffmpeg()
        if ffmpeg is None:
            self.skipTest("ffmpeg не найден")
        tmp = Path(tempfile.mkdtemp())
        try:
            sample = tmp / "sample.mp4"
            subprocess.run(
                [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10",
                 "-t", "6", "-c:v", "libx264", "-g", "20", "-pix_fmt", "yuv420p", str(sample)],
                check=True,
            )  # fmt: skip
            config = ArchiveConfig(enabled=True, directory=tmp / "arch", start=dtime(0, 0), end=dtime(23, 59, 59))
            recorder = Recorder(
                {"id": "camT"}, config, ffmpeg, lambda m: None,
                input_args=["-re", "-stream_loop", "-1", "-i", str(sample)],
            )  # fmt: skip
            recorder.start()
            time.sleep(26)
            recorder.stop()
            recorder.join(15)
            segments = archive.list_segments(config.directory / "camT", date.today() - timedelta(days=1), date.today() + timedelta(days=1))
            self.assertGreaterEqual(len(segments), 2)
            text = build_playlist([e for e, _ in segments])
            self.assertEqual(text.count("#EXTINF"), len(segments))
            self.assertGreater(max(p.stat().st_size for _, p in segments), 1000)  # полный сегмент не пуст
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
