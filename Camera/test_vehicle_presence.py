import unittest

import numpy as np

import vehicle_presence as vp

MODEL = vp.ensure_model(download=False)


@unittest.skipIf(MODEL is None, "модель детектора не скачана")
class VehiclePresenceTest(unittest.TestCase):
    def test_a_black_frame_does_not_prove_an_empty_bay(self):
        presence = vp.VehiclePresence(MODEL).check(np.zeros((1080, 1920, 3), np.uint8))
        self.assertTrue(presence.present and presence.dark)

    def test_a_lit_frame_without_a_car_is_empty(self):
        frame = np.full((1080, 1920, 3), 120, np.uint8)
        presence = vp.VehiclePresence(MODEL).check(frame)
        self.assertFalse(presence.present or presence.dark)


class AppearanceTest(unittest.TestCase):
    def frame(self, bgr):
        import numpy as np

        image = np.full((720, 1280, 3), 200, np.uint8)  # светлый пол
        image[200:600, 300:900] = bgr  # «машина»
        return image

    def test_dark_and_white_cars_look_different_but_the_same_car_looks_alike(self):
        box = (300 / 1280, 200 / 720, 900 / 1280, 600 / 720)
        dark = vp.appearance(self.frame((40, 35, 35)), box)
        dark2 = vp.appearance(self.frame((55, 50, 50)), box)
        white = vp.appearance(self.frame((250, 250, 250)), box)
        self.assertAlmostEqual(sum(dark), 1.0, places=2)
        self.assertEqual(len(dark), vp.APPEARANCE_BINS + 3)
        self.assertGreater(vp.appearance_similarity(dark, dark2), 0.9)
        self.assertLess(vp.appearance_similarity(dark, white), 0.1)

    def test_colored_car_goes_to_the_hue_bins(self):
        box = (300 / 1280, 200 / 720, 900 / 1280, 600 / 720)
        red = vp.appearance(self.frame((20, 20, 220)), box)
        blue = vp.appearance(self.frame((220, 40, 20)), box)
        self.assertLess(vp.appearance_similarity(red, blue), 0.1)

    def test_no_box_or_tiny_box_gives_nothing(self):
        self.assertIsNone(vp.appearance(self.frame((40, 35, 35)), None))
        self.assertIsNone(vp.appearance(self.frame((40, 35, 35)), (0.5, 0.5, 0.501, 0.501)))


if __name__ == "__main__":
    unittest.main()
