import importlib.util
import io
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, quote, urlsplit


PROJECT_ROOT = Path(__file__).resolve().parents[1]
RESPONSE = b'{"items":[{"statistics":{"subscriberCount":"123"}}]}'


def _load_module(name, relative_path, stubs):
    module_path = PROJECT_ROOT / relative_path
    spec = importlib.util.spec_from_file_location(name, module_path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


def _fake_pil():
    image = types.SimpleNamespace(convert=lambda mode: image)
    image_module = types.SimpleNamespace(
        open=lambda path: image,
        new=lambda *args, **kwargs: image,
    )
    font_module = types.SimpleNamespace(truetype=lambda *args, **kwargs: object())
    pil_module = types.ModuleType("PIL")
    pil_module.Image = image_module
    pil_module.ImageFilter = types.ModuleType("PIL.ImageFilter")
    pil_module.ImageEnhance = types.ModuleType("PIL.ImageEnhance")
    pil_module.ImageDraw = types.ModuleType("PIL.ImageDraw")
    pil_module.ImageFont = font_module
    return {
        "PIL": pil_module,
        "PIL.Image": image_module,
        "PIL.ImageFilter": types.ModuleType("PIL.ImageFilter"),
        "PIL.ImageEnhance": types.ModuleType("PIL.ImageEnhance"),
        "PIL.ImageDraw": types.ModuleType("PIL.ImageDraw"),
        "PIL.ImageFont": font_module,
    }


class YouTubeApiKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        feedparser = types.ModuleType("feedparser")
        led_clock = types.ModuleType("LedClock")
        rolling_clock = types.ModuleType("RollingClock")
        cls.fetchers = {
            "matrix clock": (
                _load_module(
                    "test_rolling_clock_piper",
                    Path("matrix-display/scripts/clock/RollingClockPiper.py"),
                    {"feedparser": feedparser, "LedClock": led_clock},
                ).ReadYoutubeSubscriberCounter,
                "???",
            ),
            "matrix ticker": (
                _load_module(
                    "test_rolling_clock_ticker",
                    Path("matrix-display/scripts/clock/base/RollingClockTicker.py"),
                    {"feedparser": feedparser, "RollingClock": rolling_clock},
                ).ReadYoutubeSubscriberCounter,
                "UP87: ??? Abonnenten",
            ),
        }

        ledbase = types.ModuleType("ledbase")
        ledbase.LedBase = type("LedBase", (), {})
        wall_stubs = {**_fake_pil(), "ledbase": ledbase}
        drawer_youtube = _load_module(
            "test_drawer_youtube",
            Path("wall-display/scripts/led/drawerYouTube.py"),
            wall_stubs,
        )
        yt_stats = _load_module(
            "test_yt_stats",
            Path("wall-display/scripts/led/ytStats.py"),
            wall_stubs,
        )
        cls.fetchers.update({
            "wall drawer": (
                lambda: drawer_youtube.DrawerYouTube().fetchSubCount(), False
            ),
            "wall stats": (
                lambda: yt_stats.DrawerYouTube(0).fetchSubCount(), False
            ),
        })
        cls.drawer_youtube = drawer_youtube
        cls.yt_stats = yt_stats

    def setUp(self):
        for drawer in (self.drawer_youtube.DrawerYouTube, self.yt_stats.DrawerYouTube):
            drawer.channelNumber = 0
            drawer.fetchCount = 0
            for channel in drawer.channels:
                channel.subscribers = 0

    def test_configured_key_is_encoded_and_used_by_each_fetcher(self):
        key = "unit+key&other=/="
        expected_results = {
            "matrix clock": "123",
            "matrix ticker": "UP87: 123 Abonnenten",
            "wall drawer": True,
            "wall stats": True,
        }

        for name, (fetch, _) in self.fetchers.items():
            with self.subTest(fetcher=name):
                requested_urls = []
                responses = []

                def fake_urlopen(url, timeout=None):
                    requested_urls.append((url, timeout))
                    response = io.BytesIO(RESPONSE)
                    responses.append(response)
                    return response

                with patch.dict(os.environ, {"YOUTUBE_API_KEY": key}):
                    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                        result = fetch()

                self.assertEqual(result, expected_results[name])
                self.assertEqual(len(requested_urls), 1)
                requested_url, timeout = requested_urls[0]
                self.assertEqual(parse_qs(urlsplit(requested_url).query)["key"], [key])
                self.assertIn("key=" + quote(key, safe=""), requested_url)
                if name == "wall drawer":
                    self.assertEqual(timeout, 5)
                    self.assertTrue(responses[0].closed)

    def test_missing_or_empty_key_uses_existing_fallback_without_request(self):
        for name, (fetch, fallback) in self.fetchers.items():
            for key_state in ("missing", "empty"):
                with self.subTest(fetcher=name, key_state=key_state):
                    env = {} if key_state == "missing" else {"YOUTUBE_API_KEY": ""}
                    requested_urls = []

                    def fake_urlopen(url, timeout=None):
                        requested_urls.append(url)
                        return io.BytesIO(RESPONSE)

                    with patch.dict(os.environ, env, clear=True):
                        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                            result = fetch()

                    self.assertEqual(result, fallback)
                    self.assertEqual(requested_urls, [])

    def test_wall_drawer_timeout_uses_fallback(self):
        requested = []

        def fake_urlopen(url, timeout=None):
            requested.append((url, timeout))
            raise TimeoutError("request timed out")

        with patch.dict(os.environ, {"YOUTUBE_API_KEY": "configured-key"}):
            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                result = self.drawer_youtube.DrawerYouTube().fetchSubCount()

        self.assertFalse(result)
        self.assertEqual(len(requested), 1)
        self.assertEqual(requested[0][1], 5)

    def test_wall_drawer_fetches_only_enabled_channels(self):
        drawer = self.drawer_youtube.DrawerYouTube()
        self.assertEqual([channel.key for channel in drawer.channels],
                         ["youtube_up87", "youtube_freizeitparks"])
        requested = []

        def fake_urlopen(url, timeout=None):
            requested.append(parse_qs(urlsplit(url).query)["id"][0])
            return io.BytesIO(RESPONSE)

        def fetch(times):
            requested.clear()
            with patch.dict(os.environ, {"YOUTUBE_API_KEY": "configured-key"}):
                with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                    for _ in range(times):
                        drawer.fetchSubCount()
            return list(requested)

        up87, parks = (channel.channelId for channel in drawer.channels)
        drawer.selectChannels({"up87": True, "youtube_up87": False, "youtube_freizeitparks": True,
                               "clock": True})
        self.assertEqual(fetch(3), [parks, parks, parks])
        drawer.selectChannels({"up87": True, "youtube_up87": True, "youtube_freizeitparks": True,
                               "clock": True})
        self.assertEqual(fetch(2), [up87, parks])
        drawer.selectChannels({"up87": True, "youtube_up87": False, "youtube_freizeitparks": False,
                               "clock": True})
        self.assertEqual(fetch(1), [])
        self.assertFalse(drawer.fetchSubCount())

    def test_wall_drawer_leaves_a_channel_as_soon_as_it_is_disabled(self):
        drawer = self.drawer_youtube.DrawerYouTube()
        drawer.currentChannel = drawer.channels[0]
        drawer.selectChannels({"up87": True, "youtube_up87": False, "youtube_freizeitparks": True,
                               "clock": True})
        self.assertIs(drawer.draw(5), False)

    def test_wall_drawer_invalid_responses_use_fallback_and_close_response(self):
        for body in (b"not json", b'{"items":[]}', b'{"items":[{}]}'):
            with self.subTest(body=body):
                response = io.BytesIO(body)

                with patch.dict(os.environ, {"YOUTUBE_API_KEY": "configured-key"}):
                    with patch("urllib.request.urlopen", return_value=response):
                        result = self.drawer_youtube.DrawerYouTube().fetchSubCount()

                self.assertFalse(result)
                self.assertTrue(response.closed)


if __name__ == "__main__":
    unittest.main()