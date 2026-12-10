import tempfile
import tomllib
import unittest
from pathlib import Path

import camera_locator as cl
from camera_locator import (
    CameraLocator,
    append_camera_block,
    new_camera_from_template,
    normalize_mac,
    parse_arp,
    pick_template,
    set_camera_ip,
)

ARP = """
Интерфейс: 192.168.0.205 --- 0x5
  адрес в Интернете      Физический адрес      Тип
  192.168.0.1           3c-52-a1-51-01-3d     динамический
  192.168.0.223         9c-a2-f4-da-22-ea     динамический
  192.168.0.255         ff-ff-ff-ff-ff-ff     статический
  224.0.0.22            01-00-5e-00-00-16     статический
  192.168.0.210         00-00-00-00-00-00     динамический
"""

TOML = """[defaults]
timezone = "Europe/Moscow"

[[camera]]
id = "cam1"
ip = "192.168.0.210"   # прежний адрес
rtsp_port = 554
user = "admin"
stream_path = "/stream1"
model = "TP-Link VIGI C440 4mm"
gate_line = []
detect = true
detect_roi = [0.25, 0.10, 0.80, 0.75]

[[bay]]
id = "bay1"
camera_id = "cam1"

# [[camera]]
# id = "gate1"
# ip = "192.168.31.220"
"""


class MacTest(unittest.TestCase):
    def test_normalize(self):
        for raw in ("9ca2f4da22ea", "9c:a2:f4:da:22:ea", "9C-A2-F4-DA-22-EA"):
            self.assertEqual(normalize_mac(raw), "9C-A2-F4-DA-22-EA")
        self.assertIsNone(normalize_mac("nonsense"))
        self.assertIsNone(normalize_mac(None))

    def test_parse_arp_keeps_only_real_hosts(self):
        found = parse_arp(ARP)
        self.assertEqual(found["9C-A2-F4-DA-22-EA"], "192.168.0.223")
        self.assertEqual(found["3C-52-A1-51-01-3D"], "192.168.0.1")
        self.assertEqual(len(found), 2)  # без нулевого, широковещательного и multicast


def write_toml() -> Path:
    path = Path(tempfile.mkdtemp()) / "bays.toml"
    path.write_text(TOML, encoding="utf-8")
    return path


class TomlTest(unittest.TestCase):
    def test_changes_only_the_ip_of_the_named_camera(self):
        path = write_toml()
        self.assertTrue(set_camera_ip(path, "cam1", "192.168.0.223"))
        text = path.read_text(encoding="utf-8")
        self.assertIn('ip = "192.168.0.223"   # прежний адрес', text)
        self.assertEqual(text.count("192.168.0.223"), 1)
        self.assertIn('# ip = "192.168.31.220"', text)  # закомментированный образец не тронут
        self.assertFalse(set_camera_ip(path, "cam9", "1.2.3.4"))


class NewCameraTest(unittest.TestCase):
    def test_bay_camera_copies_everything_but_id_and_ip(self):
        cam1 = tomllib.loads(TOML)["camera"][0]
        source, template = pick_template({"cam1": cam1}, "bay")
        self.assertEqual(source, "cam1")
        camera = new_camera_from_template("cam2", "192.168.0.230", "bay", template)
        self.assertEqual(camera["id"], "cam2")
        self.assertEqual(camera["ip"], "192.168.0.230")
        self.assertEqual(camera["detect_roi"], [0.25, 0.10, 0.80, 0.75])  # зона - как у cam1
        self.assertEqual(camera["user"], "admin")
        self.assertEqual(camera["stream_path"], "/stream1")
        self.assertNotIn("mode", camera)

    def test_gate_without_a_gate_template_gets_gate_defaults(self):
        cam1 = tomllib.loads(TOML)["camera"][0]
        _, template = pick_template({"cam1": cam1}, "gate")
        camera = new_camera_from_template("gate1", "192.168.0.231", "gate", template)
        self.assertEqual(camera["mode"], "gate")
        self.assertEqual(camera["fps"], 6)
        self.assertEqual(camera["detect_roi"], [])
        self.assertEqual(camera["user"], "admin")  # соединение - как у образца

    def test_no_cameras_at_all_uses_the_default_template(self):
        source, template = pick_template({}, "bay")
        self.assertIsNone(source)
        camera = new_camera_from_template("cam1", "192.168.0.5", "bay", template)
        self.assertEqual((camera["user"], camera["rtsp_port"], camera["stream_path"]), ("admin", 554, "/stream1"))

    def test_appended_block_is_valid_toml_and_not_duplicated(self):
        path = write_toml()
        cam1 = tomllib.loads(TOML)["camera"][0]
        camera = new_camera_from_template("cam2", "192.168.0.230", "bay", cam1)
        append_camera_block(path, camera, "cam1")
        append_camera_block(path, camera, "cam1")  # повторно - ничего
        parsed = tomllib.loads(path.read_text(encoding="utf-8"))
        ids = [c["id"] for c in parsed["camera"]]
        self.assertEqual(ids, ["cam1", "cam2"])
        cam2 = parsed["camera"][1]
        self.assertEqual(cam2["ip"], "192.168.0.230")
        self.assertEqual(cam2["detect_roi"], [0.25, 0.10, 0.80, 0.75])
        self.assertEqual(cam2["gate_line"], [])
        self.assertIs(cam2["detect"], True)


class DiscoverTest(unittest.TestCase):
    def locator(self, found: dict[str, str]):
        path = write_toml()
        cameras = {c["id"]: c for c in tomllib.loads(TOML)["camera"]}
        messages: list[str] = []
        locator = CameraLocator("http://x", {}, cameras, path, path.with_name("macs.json"), messages.append)
        locator.macs = {"cam1": "9C-A2-F4-DA-22-EA", "cam2": "3C-78-95-D6-C7-0E"}
        locator.modes = {"cam1": "bay", "cam2": "bay"}
        locator._scan = lambda force: found  # без настоящего сканирования сети
        self.reported: list[tuple[str, str]] = []
        locator._report = lambda code, ip: self.reported.append((code, ip))
        self.started: list[str] = []
        locator.on_new_camera = lambda camera: self.started.append(camera["id"])
        return locator, cameras, path, messages

    def test_found_camera_is_added_started_and_reported(self):
        locator, cameras, path, _ = self.locator({"3C-78-95-D6-C7-0E": "192.168.0.230"})
        added = locator.discover_new()
        self.assertEqual([c["id"] for c in added], ["cam2"])
        self.assertIn("cam2", cameras)
        self.assertEqual(self.started, ["cam2"])
        self.assertEqual(self.reported, [("cam2", "192.168.0.230")])
        self.assertIn("cam2", [c["id"] for c in tomllib.loads(path.read_text(encoding="utf-8"))["camera"]])
        self.assertEqual(locator.discover_new(), [])  # второй раз - нечего добавлять

    def test_camera_not_in_the_network_is_skipped_and_logged_once(self):
        locator, cameras, path, messages = self.locator({})
        self.assertEqual(locator.discover_new(), [])
        self.assertEqual(locator.discover_new(), [])
        self.assertNotIn("cam2", cameras)
        self.assertEqual(sum("не найдена" in m for m in messages), 1)
        self.assertEqual(self.started, [])


if __name__ == "__main__":
    unittest.main()
