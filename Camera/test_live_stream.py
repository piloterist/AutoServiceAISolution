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


class ManagerTest(unittest.TestCase):
    def make(self, ffmpeg="ffmpeg"):
        started, logs = [], []
        cams = {"cam1": {"id": "cam1"}, "cam2": {"id": "cam2"}}
        with mock.patch.object(ls, "locate_ffmpeg", return_value=ffmpeg):
            manager = ls.LiveManager(cams, Path("."), lambda: None, logs.append)

        class Fake:
            def __init__(self, camera, *args):
                self.camera, self.stopped = camera, False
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

    def test_without_ffmpeg_nothing_starts_and_one_warning(self):
        manager, started, logs, patch = self.make(ffmpeg=None)
        with patch:
            manager.update(["cam1"])
            manager.update(["cam1"])
        self.assertEqual(started, [])
        self.assertEqual(len([m for m in logs if "ffmpeg не найден" in m]), 1)


if __name__ == "__main__":
    unittest.main()
