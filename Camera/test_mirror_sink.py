import base64
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mirror_sink import MirrorSink


class MirrorSinkTest(unittest.TestCase):
    def test_without_settings_it_does_nothing(self):
        sink = MirrorSink(environ={})
        self.assertFalse(sink.backend_enabled)
        self.assertIsNone(sink.storage_dir)
        self.assertFalse(sink.save_snapshot("bay", "event", base64.b64encode(b"x").decode()))
        sink.post_latest_frame("bay", b"jpeg")  # не падает и никуда не ходит

    def test_a_snapshot_is_stored_under_the_same_path_as_on_yandex_disk(self):
        with tempfile.TemporaryDirectory() as root:
            sink = MirrorSink(environ={"ESP_LOCAL_STORAGE_DIR": root})
            encoded = base64.b64encode(b"frame").decode()
            self.assertTrue(sink.save_snapshot("bay-1", "event-1", encoded))
            self.assertEqual((Path(root) / "Bays" / "bay-1" / "event-1.jpg").read_bytes(), b"frame")
            # уже лежащий файл не перезаписывается
            self.assertTrue(sink.save_snapshot("bay-1", "event-1", base64.b64encode(b"other").decode()))
            self.assertEqual((Path(root) / "Bays" / "bay-1" / "event-1.jpg").read_bytes(), b"frame")

    def test_bad_input_is_logged_never_raised(self):
        logs = []
        with tempfile.TemporaryDirectory() as root:
            sink = MirrorSink(logs.append, {"ESP_LOCAL_STORAGE_DIR": root})
            self.assertFalse(sink.save_snapshot("bay", "event", "***not base64***"))
            self.assertFalse(sink.save_snapshot("", "event", "eA=="))
        self.assertTrue(any("не записан" in line for line in logs))

    def test_the_fresh_frame_goes_to_the_mirror_and_a_failure_is_swallowed(self):
        sink = MirrorSink(environ={"ESP_MIRROR_BACKEND_URL": "http://localhost:8000", "ESP_MIRROR_API_TOKEN": "t"})
        self.assertTrue(sink.backend_enabled)
        with mock.patch("httpx.Client.post") as post:
            sink.post_latest_frame("bay-1", b"jpeg")
        self.assertEqual(post.call_args.args[0], "/api/v1/bays/bay-1/latest-frame")
        with mock.patch("httpx.Client.post", side_effect=OSError("down")):
            sink.post_latest_frame("bay-1", b"jpeg")  # зеркало выключено - узел работает дальше


class WatcherHookTest(unittest.TestCase):
    """CameraWatcher._flush: кадр события - ещё и на диск, под путём из ответа облака."""

    def run_hook(self, body, saved):
        from types import SimpleNamespace

        import watcher

        with tempfile.TemporaryDirectory() as root:
            fake = SimpleNamespace(bay_id="bay-1", mirror=MirrorSink(environ={"ESP_LOCAL_STORAGE_DIR": root}))
            response = mock.Mock()
            response.json.return_value = saved
            watcher.CameraWatcher._mirror_snapshot(fake, body, response)
            return sorted(str(p.relative_to(root)).replace("\\", "/") for p in Path(root).rglob("*.jpg"))

    def test_entry_and_exit_snapshots_are_written_by_the_cloud_event_id(self):
        body = {"event_type": "entry_confirmed", "snapshot_base64": base64.b64encode(b"x").decode()}
        self.assertEqual(self.run_hook(body, {"id": "ev-1", "has_snapshot": True}), ["Bays/bay-1/ev-1.jpg"])

    def test_other_events_and_events_without_a_cloud_snapshot_are_skipped(self):
        encoded = base64.b64encode(b"x").decode()
        self.assertEqual(self.run_hook({"event_type": "plate_found", "snapshot_base64": encoded}, {"id": "e", "has_snapshot": True}), [])
        self.assertEqual(self.run_hook({"event_type": "exit_confirmed", "snapshot_base64": encoded}, {"id": "e", "has_snapshot": False}), [])


class MirrorHeartbeatTests(unittest.TestCase):
    def test_disabled_sink_sends_nothing(self):
        with mock.patch("mirror_sink.httpx.Client") as client:
            MirrorSink(environ={}).post_heartbeat("cam1", True)
        client.assert_not_called()

    def test_enabled_sink_posts_code_and_state(self):
        env = {"ESP_MIRROR_BACKEND_URL": "http://localhost:8000", "ESP_MIRROR_API_TOKEN": "t"}
        with mock.patch("mirror_sink.httpx.Client") as client:
            MirrorSink(environ=env).post_heartbeat("cam1", False)
        post = client.return_value.__enter__.return_value.post
        post.assert_called_once_with("/api/v1/bays/heartbeat", json={"camera_code": "cam1", "camera_ok": False})


if __name__ == "__main__":
    unittest.main()
