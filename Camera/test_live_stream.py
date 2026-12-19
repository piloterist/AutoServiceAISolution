import unittest
from pathlib import Path
from unittest import mock

import live_stream as ls

PLAYLIST = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:2
#EXT-X-MEDIA-SEQUENCE:7
#EXTINF:1.920000,
seg_00007.ts
#EXTINF:2.000000,
seg_00008.ts
"""


class ParsePlaylistTest(unittest.TestCase):
    def test_segments_with_durations(self):
        self.assertEqual(ls.parse_playlist(PLAYLIST), [("seg_00007.ts", 1.92), ("seg_00008.ts", 2.0)])

    def test_empty(self):
        self.assertEqual(ls.parse_playlist(""), [])


class AudioDetectionTest(unittest.TestCase):
    def stream(self, camera=None):
        logs = []
        stream = ls.LiveStream(camera or {"id": "cam1"}, "ffmpeg", lambda: None, logs.append)
        return stream, logs

    def feed(self, stream, lines):
        for line in lines:
            stream._scan_line(line)

    def test_audio_in_the_camera_stream_is_reported(self):
        stream, logs = self.stream()
        self.feed(stream, [
            "Input #0, rtsp, from 'rtsp://x':",
            "  Stream #0:0: Video: h264 (High), yuv420p, 1280x720",
            "  Stream #0:1: Audio: pcm_alaw, 8000 Hz, mono, s16, 64 kb/s",
            "Output #0, hls, to 'index.m3u8':",
        ])  # fmt: skip
        self.assertEqual(stream._audio_codec, "pcm_alaw")
        self.assertTrue(any("звук есть (pcm_alaw)" in m for m in logs))

    def test_no_audio_is_reported_with_a_hint(self):
        stream, logs = self.stream()
        self.feed(stream, [
            "  Stream #0:0: Video: h264 (High), yuv420p, 1280x720",
            "Output #0, hls, to 'index.m3u8':",
            "  Stream #0:0: Audio: aac, 16000 Hz, mono",  # выход, не вход - не считается
        ])  # fmt: skip
        self.assertIsNone(stream._audio_codec)
        self.assertTrue(any("ЗВУКА НЕТ" in m for m in logs))


class ManagerTest(unittest.TestCase):
    def make(self, ffmpeg="ffmpeg"):
        started, logs = [], []
        cams = {"cam1": {"id": "cam1"}, "cam2": {"id": "cam2"}}
        with mock.patch.object(ls, "locate_ffmpeg", return_value=ffmpeg):
            manager = ls.LiveManager(cams, Path("."), lambda: None, logs.append)

        class Fake:
            def __init__(self, camera, *args):
                self.camera, self.stopped = camera, False
                self.to_cloud, self.to_mirror = True, False
                started.append(camera["id"])

            def start(self):
                pass

            def is_alive(self):
                return not self.stopped

            def stop(self):
                self.stopped = True

        return manager, started, logs, mock.patch.object(ls, "LiveStream", Fake)

    def test_starts_only_wanted_and_stops_when_nobody_watches(self):
        manager, started, _logs, patch = self.make()
        with patch:
            manager.update(["cam1"])
            manager.update(["cam1"])  # повторно не запускается
            self.assertEqual(started, ["cam1"])
            manager.update([])
            self.assertEqual(manager.streams, {})
            manager.update(["cam1", "unknown"])  # неизвестная камера пропускается
            self.assertEqual(started, ["cam1", "cam1"])

    def test_the_stream_runs_while_either_site_watches_and_serves_only_who_asks(self):
        manager, started, _logs, patch = self.make()
        with patch:
            manager.update(["cam1"], ["cam1", "cam2"])  # рабочий сайт смотрит cam1, зеркало - обе
            self.assertEqual(sorted(started), ["cam1", "cam2"])
            flags = {code: (st.to_cloud, st.to_mirror) for code, st in manager.streams.items()}
            self.assertEqual(flags, {"cam1": (True, True), "cam2": (False, True)})
            manager.update(["cam1"], [])  # зеркало перестало смотреть
            self.assertEqual(list(manager.streams), ["cam1"])
            self.assertEqual((manager.streams["cam1"].to_cloud, manager.streams["cam1"].to_mirror), (True, False))

    def test_without_ffmpeg_nothing_starts_and_one_warning(self):
        manager, started, logs, patch = self.make(ffmpeg=None)
        with patch:
            manager.update(["cam1"])
            manager.update(["cam1"])
        self.assertEqual(started, [])
        self.assertEqual(len([m for m in logs if "ffmpeg не найден" in m]), 1)


if __name__ == "__main__":
    unittest.main()
