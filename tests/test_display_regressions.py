import importlib.util
import sys
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_module(name, relative_path, stubs):
    spec = importlib.util.spec_from_file_location(name, PROJECT_ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


class FakeImage:
    def __init__(self):
        self.pastes = []

    def convert(self, mode):
        return self

    def paste(self, image, position):
        self.pastes.append((image, position))


class FakeFont:
    def getlength(self, text):
        return len(text) * 10


class FakeDraw:
    def __init__(self):
        self.texts = []

    def textlength(self, text, font=None):
        return len(text) * 10

    def text(self, position, text, *args, **kwargs):
        self.texts.append((position, text))

    def rectangle(self, *args, **kwargs):
        pass


def _fake_pil():
    pil_module = types.ModuleType("PIL")
    image_module = types.ModuleType("PIL.Image")
    image_module.open = lambda path: FakeImage()
    image_module.new = lambda *args, **kwargs: FakeImage()
    image_ops = types.ModuleType("PIL.ImageOps")
    image_ops.mirror = lambda image: image
    image_draw = types.ModuleType("PIL.ImageDraw")
    image_draw.Draw = lambda image: FakeDraw()
    image_font = types.ModuleType("PIL.ImageFont")
    image_font.truetype = lambda *args, **kwargs: FakeFont()
    image_filter = types.ModuleType("PIL.ImageFilter")
    image_enhance = types.ModuleType("PIL.ImageEnhance")
    image_enhance.Brightness = lambda image: types.SimpleNamespace(enhance=lambda value: image)

    pil_module.Image = image_module
    pil_module.ImageOps = image_ops
    pil_module.ImageDraw = image_draw
    pil_module.ImageFont = image_font
    pil_module.ImageFilter = image_filter
    pil_module.ImageEnhance = image_enhance
    return {
        "PIL": pil_module,
        "PIL.Image": image_module,
        "PIL.ImageOps": image_ops,
        "PIL.ImageDraw": image_draw,
        "PIL.ImageFont": image_font,
        "PIL.ImageFilter": image_filter,
        "PIL.ImageEnhance": image_enhance,
    }


def _fake_rgbmatrix():
    module = types.ModuleType("rgbmatrix")
    module.RGBMatrix = lambda **kwargs: object()
    module.RGBMatrixOptions = type("RGBMatrixOptions", (), {})
    return {"rgbmatrix": module}


class DisplayRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pil_stubs = _fake_pil()
        cls.drawer_clock = _load_module(
            "test_drawer_clock",
            Path("wall-display/scripts/led/drawerClock.py"),
            pil_stubs,
        )
        cls.decorator_text = _load_module(
            "test_decorator_text",
            Path("wall-display/scripts/led/decoratorText.py"),
            pil_stubs,
        )
        cls.drawer_youtube = _load_module(
            "test_drawer_youtube_rendering",
            Path("wall-display/scripts/led/drawerYouTube.py"),
            pil_stubs,
        )
        cls.ledbase = _load_module(
            "test_ledbase",
            Path("wall-display/scripts/led/ledbase.py"),
            _fake_rgbmatrix(),
        )

    def test_january_and_december_use_zero_based_month_names(self):
        cases = (
            (datetime(2026, 1, 1), "Donnerstag, der 1. Januar 2026"),
            (datetime(2026, 12, 31), "Donnerstag, der 31. Dezember 2026"),
        )
        for today, expected in cases:
            with self.subTest(today=today):
                fixed_datetime = type(
                    "FixedDateTime",
                    (),
                    {"today": classmethod(lambda cls, value=today: value)},
                )
                with self.subTest(renderer="clock"):
                    with patch.object(self.drawer_clock, "datetime", fixed_datetime):
                        try:
                            actual = self.drawer_clock.DrawerClock().getDate()
                        except IndexError as error:
                            self.fail("clock date formatting raised IndexError: {}".format(error))
                    self.assertEqual(actual, expected)
                with self.subTest(renderer="decorator"):
                    with patch.object(self.decorator_text, "datetime", fixed_datetime):
                        try:
                            actual = self.decorator_text.DecoratorText("[date]", FakeImage()).text
                        except IndexError as error:
                            self.fail("decorator date formatting raised IndexError: {}".format(error))
                    self.assertEqual(actual, expected)

    def test_decorator_and_youtube_rendering_use_supported_text_measurement(self):
        with self.subTest(renderer="decorator"):
            try:
                decorator = self.decorator_text.DecoratorText("sample", FakeImage())
            except AttributeError as error:
                self.fail("decorator uses an unsupported Pillow text API: {}".format(error))
            self.assertEqual(decorator.textSize, 60)

        with self.subTest(renderer="youtube"):
            drawer = self.drawer_youtube.DrawerYouTube()
            drawer.currentChannel = drawer.channels[0]
            try:
                image = drawer.draw(101)
            except AttributeError as error:
                self.fail("YouTube drawer uses an unsupported Pillow text API: {}".format(error))
            self.assertIsInstance(image, FakeImage)

    def test_submitted_date_token_is_literal(self):
        import inspect
        self.assertIn("literal", inspect.signature(self.decorator_text.DecoratorText).parameters)
        decorator = self.decorator_text.DecoratorText("[date]", FakeImage(), literal=True)
        self.assertEqual(decorator.text, "[date]")

    def test_looping_decorator_repeats_without_removing_bar(self):
        draw = FakeDraw()
        rectangles = []
        draw.rectangle = lambda coords, **kwargs: rectangles.append((coords, kwargs))
        with patch.object(self.decorator_text.ImageDraw, "Draw", return_value=draw):
            decorator = self.decorator_text.DecoratorText(
                "hello", FakeImage(), literal=True, loop=True, size=30,
                colorBg=(1, 2, 3), colorFg=(4, 5, 6))
            for _ in range(500):
                self.assertIs(decorator.decorate(FakeImage()), decorator)
        self.assertTrue(all(item[1]["fill"] == (1, 2, 3) for item in rectangles))
        self.assertGreater(len(draw.texts), 128)
        self.assertLess(rectangles[25][0][0][1], 46)

    def test_hidden_bar_still_draws_text(self):
        draw = FakeDraw()
        rectangles = []
        draw.rectangle = lambda *args, **kwargs: rectangles.append(args)
        with patch.object(self.decorator_text.ImageDraw, "Draw", return_value=draw):
            decorator = self.decorator_text.DecoratorText("hello", FakeImage(), barVisible=False)
            for _ in range(250):
                decorator.decorate(FakeImage())
        self.assertEqual(rectangles, [])
        self.assertTrue(draw.texts)

    def test_wall_driver_privilege_drop_is_enabled_by_default_and_configurable(self):
        options = types.SimpleNamespace()
        with patch.object(self.ledbase, "RGBMatrixOptions", return_value=options):
            with patch.object(self.ledbase, "RGBMatrix", return_value=object()):
                self.ledbase.LedBase()
                self.assertEqual(options.drop_privileges, True)
                self.ledbase.LedBase(drop_privileges=False)
                self.assertEqual(options.drop_privileges, False)

    def test_viewer_panel_flags_mirror_the_driver_options(self):
        options = types.SimpleNamespace()
        with patch.object(self.ledbase, "RGBMatrixOptions", return_value=options):
            with patch.object(self.ledbase, "RGBMatrix", side_effect=lambda options: ("matrix", options)):
                matrix = self.ledbase.createMatrix(False)
        self.assertEqual(matrix, ("matrix", options))
        self.assertEqual((options.rows, options.cols, options.pwm_bits, options.pwm_lsb_nanoseconds,
                          options.gpio_slowdown, options.led_rgb_sequence, options.drop_privileges),
                         (64, 128, 11, 130, 2, "RGB", False))
        self.assertEqual(self.ledbase.VIEWER_PANEL_FLAGS, [
            "--led-gpio-mapping=adafruit-hat-pwm", "--led-rows=64", "--led-cols=128",
            "--led-pwm-bits=11", "--led-pwm-lsb-nanoseconds=130", "--led-slowdown-gpio=2",
            "--led-rgb-sequence=RGB"])

    def test_controlled_wall_worker_disables_driver_privilege_drop(self):
        ledbase_module = types.ModuleType("ledbase")
        ledbase_module.LedBase = self.ledbase.LedBase

        class FakeDrawer:
            def __init__(self):
                pass

            def draw(self, step):
                return FakeImage()

        class FakeDecoratorText:
            def __init__(self, *args, **kwargs):
                pass

        stubs = {
            **_fake_pil(),
            "ledbase": ledbase_module,
            "drawerUP87": types.SimpleNamespace(DrawerUP87=FakeDrawer),
            "drawerYouTube": types.SimpleNamespace(DrawerYouTube=FakeDrawer),
            "drawerClock": types.SimpleNamespace(DrawerClock=FakeDrawer),
            "decoratorText": types.SimpleNamespace(DecoratorText=FakeDecoratorText),
            "pictureEffect": types.SimpleNamespace(createEffect=None),
        }
        module = _load_module("test_controlled_up87", Path("wall-display/scripts/led/up87.py"), stubs)
        options = types.SimpleNamespace()
        with patch.object(self.ledbase, "RGBMatrixOptions", return_value=options):
            with patch.object(self.ledbase, "RGBMatrix", return_value=object()):
                module.UP87Matrix(control=object())
        self.assertEqual(options.drop_privileges, False)

    def test_wall_worker_failure_exits_with_nonzero_status(self):
        class FailedWorker:
            def __init__(self):
                self.alive = False
                self.stopped = False
                self.joined = False

            def start(self):
                pass

            def is_alive(self):
                return self.alive

            def stop(self):
                self.stopped = True

            def join(self):
                self.joined = True

        worker = FailedWorker()
        with patch.object(self.ledbase.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(SystemExit) as result:
                self.ledbase.start(worker)

        self.assertNotEqual(result.exception.code, 0)
        self.assertTrue(worker.stopped)
        self.assertTrue(worker.joined)

    def test_wall_worker_interrupt_stops_and_joins_cleanly(self):
        class WaitingWorker:
            def __init__(self):
                self.alive = True
                self.stopped = False
                self.joined = False

            def start(self):
                pass

            def is_alive(self):
                return self.alive

            def stop(self):
                self.stopped = True
                self.alive = False

            def join(self):
                self.joined = True

        worker = WaitingWorker()
        with patch.object(self.ledbase.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(SystemExit) as result:
                self.ledbase.start(worker)

        self.assertEqual(result.exception.code, 0)
        self.assertTrue(worker.stopped)
        self.assertTrue(worker.joined)

    def _run_pac_entrypoint(self, mode):
        worker_instances = []

        class FakeThread:
            def __init__(self):
                self.alive = mode == "interrupt"
                self.joined = False
                worker_instances.append(self)

            def start(self):
                pass

            def is_alive(self):
                return self.alive

            def join(self, timeout=None):
                if mode == "interrupt" and timeout is not None:
                    raise KeyboardInterrupt
                self.alive = False
                self.joined = True

        threading_module = types.ModuleType("threading")
        threading_module.Thread = FakeThread
        time_module = types.ModuleType("time")
        time_module.sleep = lambda seconds: (_ for _ in ()).throw(KeyboardInterrupt())
        serial_module = types.ModuleType("luma.core.interface.serial")
        serial_module.spi = lambda **kwargs: object()
        serial_module.noop = lambda: object()
        matrix_device = types.ModuleType("luma.led_matrix.device")
        matrix_device.max7219 = lambda *args, **kwargs: types.SimpleNamespace(contrast=lambda value: None)
        render_module = types.ModuleType("luma.core.render")
        render_module.canvas = lambda device: None
        matrix_control = types.ModuleType("matrix_control")
        matrix_control.MatrixControl = lambda path: object()
        matrix_control.start_server = lambda control, path: None
        stubs = {
            **_fake_pil(),
            "threading": threading_module,
            "time": time_module,
            "luma": types.ModuleType("luma"),
            "luma.core": types.ModuleType("luma.core"),
            "luma.core.interface": types.ModuleType("luma.core.interface"),
            "luma.core.interface.serial": serial_module,
            "luma.core.render": render_module,
            "luma.led_matrix": types.ModuleType("luma.led_matrix"),
            "luma.led_matrix.device": matrix_device,
            "matrix_control": matrix_control,
        }
        path = PROJECT_ROOT / "matrix-display/scripts/clock/Pac.py"
        spec = importlib.util.spec_from_file_location("__main__", path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, stubs):
            spec.loader.exec_module(module)
        return module, worker_instances[0]

    def test_matrix_worker_failure_exits_with_nonzero_status(self):
        with self.assertRaises(SystemExit) as result:
            self._run_pac_entrypoint("failure")

        self.assertNotEqual(result.exception.code, 0)

    def test_matrix_worker_interrupt_stops_and_joins_cleanly(self):
        module, worker = self._run_pac_entrypoint("interrupt")

        self.assertFalse(module.pacman._PacMan__Run)
        self.assertFalse(worker.alive)
        self.assertTrue(worker.joined)


if __name__ == "__main__":
    unittest.main()