import importlib.util
from pathlib import Path
import random
import unittest

try:
    from PIL import Image, ImageChops
except ImportError:  # the Pis have Pillow; the workstation may not
    Image = None


ROOT = Path(__file__).resolve().parents[1]


def _picture():
    image = Image.new("RGB", (128, 64))
    image.putdata([((x * 2) % 256, (y * 4) % 256, (x + y) % 256) for y in range(64) for x in range(128)])
    return image


def _same(first, second):
    return ImageChops.difference(first, second).getbbox() is None


@unittest.skipIf(Image is None, "Pillow is not installed")
class PictureEffectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location(
            "test_picture_effect_module", ROOT / "wall-display/scripts/led/pictureEffect.py")
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def frames(self, name, steps, **kwargs):
        picture = _picture()
        effect = self.module.createEffect(name, picture, **kwargs)
        return picture, [effect.frame(step) for step in steps]

    def assertFrame(self, frame):
        self.assertEqual((frame.mode, frame.size), ("RGB", (128, 64)))

    def test_names_match_the_control_api(self):
        self.assertEqual(self.module.EFFECTS, ("none", "scan", "shine", "glitch"))
        with self.assertRaises(ValueError):
            self.module.createEffect("sparkle", _picture())

    def test_none_returns_an_unchanged_copy(self):
        picture, (frame,) = self.frames("none", [7])
        self.assertTrue(_same(frame, picture))
        frame.putpixel((0, 0), (1, 1, 1))
        self.assertNotEqual(picture.getpixel((0, 0)), (1, 1, 1), "decorating a frame must not touch the picture")

    def test_scan_moves_the_logo_blur_band_down(self):
        picture, frames = self.frames("scan", [50, 51, 80])
        for frame in frames:
            self.assertFrame(frame)
        changed = ImageChops.difference(frames[0], picture).getbbox()
        self.assertIsNotNone(changed)
        self.assertGreaterEqual(changed[1], 45)
        self.assertLessEqual(changed[3], 50)
        self.assertEqual(ImageChops.difference(frames[1], picture).getbbox()[3], 51)
        self.assertTrue(_same(frames[2], picture), "the band pauses below the panel like the logo's")

    def test_shine_sweeps_a_light_band_then_rests(self):
        period = self.module.EffectShine.period
        picture, frames = self.frames("shine", [0, 20, 40, period - 1, period])
        for frame in frames:
            self.assertFrame(frame)
        self.assertTrue(_same(frames[0], picture))
        lit = [ImageChops.difference(frame, picture).getbbox() for frame in frames[1:3]]
        self.assertTrue(all(box is not None for box in lit))
        self.assertLess(lit[0][0], lit[1][0], "the band moves left to right")
        self.assertTrue(all(sum(frames[1].getpixel((x, 32))) >= sum(picture.getpixel((x, 32)))
                            for x in range(128)), "shine only brightens")
        self.assertTrue(_same(frames[3], picture))
        self.assertTrue(_same(frames[4], picture))

    def test_glitch_bursts_briefly_and_is_steady_between(self):
        period, burst = self.module.EffectGlitch.period, self.module.EffectGlitch.burst
        steps = [0, period - burst - 1, period - burst, period - 1, period]
        picture, frames = self.frames("glitch", steps, rng=random.Random(4))
        for frame in frames:
            self.assertFrame(frame)
        self.assertEqual([_same(frame, picture) for frame in frames], [True, True, False, False, True])
        _, again = self.frames("glitch", steps, rng=random.Random(4))
        self.assertTrue(all(_same(a, b) for a, b in zip(frames, again)))


if __name__ == "__main__":
    unittest.main()
