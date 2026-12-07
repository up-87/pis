import base64
import importlib.util
import json
import os
import signal
import stat
import subprocess
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import test_wall_control as twc
from test_matrix_control import TLSFixture


ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "wall-display/scripts/led/wall_control.py"
THUMB = bytes(128 * 64 * 3)
CLIP = b"\x1a\x45\xdf\xa3" + b"\x00" * 60
VIDEO_ID = "dQw4w9WgXcQ"
POSIX = hasattr(os, "getgid")


class WallVideoTests(TLSFixture, unittest.TestCase):
    write_config = twc.WallControlTests.write_config
    start_wall = twc.WallControlTests.start_wall
    request = twc.WallControlTests.request

    def setUp(self):
        spec = importlib.util.spec_from_file_location("wall_control_video_test", PATH)
        self.wall = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.wall)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.resolved = []
        self.control = self.make_control()

    def make_control(self, resolver=None):
        return self.wall.WallControl(
            self.root / "wall-state.json", clip_dir=self.root / "clips",
            temp_dir=self.root / "run", video_gid=os.getgid() if POSIX else None,
            youtube_resolver=resolver or self.fake_resolver)

    def fake_resolver(self, video_id):
        self.resolved.append(video_id)
        return "https://media.example/" + video_id

    # --- YouTube links -------------------------------------------------

    def test_parse_youtube_id_accepts_known_forms(self):
        for url in ("https://www.youtube.com/watch?v=" + VIDEO_ID,
                    "https://youtube.com/watch?v=" + VIDEO_ID,
                    "https://m.youtube.com/watch?v=" + VIDEO_ID + "&t=10",
                    "https://www.youtube.com/watch?feature=share&v=" + VIDEO_ID,
                    "https://youtu.be/" + VIDEO_ID,
                    "https://youtu.be/" + VIDEO_ID + "?si=abc",
                    "https://www.youtube.com/shorts/" + VIDEO_ID,
                    "  https://youtu.be/" + VIDEO_ID + "  "):
            self.assertEqual(self.wall.parse_youtube_id(url), VIDEO_ID, url)

    def test_parse_youtube_id_rejects(self):
        for url in ("http://www.youtube.com/watch?v=" + VIDEO_ID,
                    "https://evil.com/watch?v=" + VIDEO_ID,
                    "https://youtube.com.evil.com/watch?v=" + VIDEO_ID,
                    "https://a@youtube.com/watch?v=" + VIDEO_ID,
                    "https://www.youtube.com:8443/watch?v=" + VIDEO_ID,
                    "https://www.youtube.com/watch?v=" + VIDEO_ID[:10],
                    "https://www.youtube.com/watch?v=" + VIDEO_ID + "x",
                    "https://www.youtube.com/watch?v=--exec=rm",
                    "https://www.youtube.com/watch?v=" + VIDEO_ID + "&v=AAAAAAAAAAA",
                    "https://youtu.be/" + VIDEO_ID + "/extra",
                    "https://www.youtube.com/playlist?list=" + VIDEO_ID,
                    "https://www.youtube.com/shorts/",
                    "", "x" * 3000, None, 7):
            with self.assertRaises(ValueError, msg=repr(url)):
                self.wall.parse_youtube_id(url)

    # --- clip storage --------------------------------------------------

    def test_check_clip(self):
        self.wall.check_clip(CLIP)
        for bad in (b"", b"\x1a\x45\xdf", b"RIFF" + bytes(20), bytearray(CLIP), "x",
                    self.wall.EBML_MAGIC + bytes(self.wall.CLIP_MAX_BYTES)):
            with self.assertRaises(ValueError):
                self.wall.check_clip(bad)
        self.assertEqual(self.wall.CLIP_MAX_BYTES, 3145728)
        self.assertEqual(self.wall.MAX_VIDEO_BODY, 4456448)

    @unittest.skipUnless(POSIX, "POSIX modes")
    def test_clip_save_modes_and_group(self):
        clip_id = self.control.clip_save(CLIP, THUMB)
        self.assertRegex(clip_id, r"^[0-9a-f]{16}$")
        clips = self.root / "clips"
        self.assertEqual(stat.S_IMODE(clips.stat().st_mode), 0o750)
        for name in (clip_id + ".mkv", clip_id + ".rgb"):
            info = (clips / name).stat()
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o640, name)
            self.assertEqual(info.st_gid, os.getgid())
        self.assertEqual((clips / (clip_id + ".mkv")).read_bytes(), CLIP)
        self.assertEqual(self.control.clip_path(clip_id), clips / (clip_id + ".mkv"))
        with self.assertRaises(ValueError):
            self.control.clip_save(CLIP, b"short")
        with self.assertRaises(ValueError):
            self.control.clip_save(b"bad", THUMB)

    def test_clip_count_is_capped(self):
        for _ in range(self.wall.CLIP_LIMIT):
            self.control.clip_save(CLIP, THUMB)
        with self.assertRaises(self.wall.GalleryFull):
            self.control.clip_save(CLIP, THUMB)
        self.assertEqual(self.wall.CLIP_LIMIT, 20)

    def test_clip_total_size_is_capped(self):
        self.assertEqual(self.wall.CLIP_TOTAL_BYTES, 41943040)
        self.wall.CLIP_TOTAL_BYTES = len(CLIP) * 2 + 1
        self.control.clip_save(CLIP, THUMB)
        self.control.clip_save(CLIP, THUMB)
        with self.assertRaises(self.wall.GalleryFull):
            self.control.clip_save(CLIP, THUMB)

    def test_gallery_items_mixed_newest_first(self):
        picture = self.control.gallery_save(THUMB)
        clip = self.control.clip_save(CLIP, THUMB)
        os.utime(self.root / "wall-gallery" / (picture + ".rgb"), (5, 5))
        os.utime(self.root / "clips" / (clip + ".mkv"), (9, 9))
        self.assertEqual(self.control.gallery_items(),
                         [{"id": clip, "type": "clip"}, {"id": picture, "type": "picture"}])
        self.assertEqual(self.control.gallery_list(), [picture])

    def test_gallery_load_clip_returns_thumbnail(self):
        thumb = b"\x07" * len(THUMB)
        clip = self.control.clip_save(CLIP, thumb)
        self.assertEqual(self.control.gallery_load(clip), thumb)

    def test_gallery_delete_clip_removes_both(self):
        clip = self.control.clip_save(CLIP, THUMB)
        self.control.gallery_delete(clip)
        self.assertEqual(list((self.root / "clips").iterdir()), [])
        with self.assertRaises(KeyError):
            self.control.gallery_delete(clip)

    def test_clip_path_rejects_bad_ids(self):
        (self.root / "secret.mkv").write_bytes(CLIP)
        for bad in ("../secret", "ABCDEF0123456789", "0123456789abcde", "", None, 7,
                    "0123456789abcdef"):
            with self.assertRaises(KeyError, msg=repr(bad)):
                self.control.clip_path(bad)

    def test_clip_temp_and_clean_temp(self):
        path = self.control.clip_temp(CLIP)
        self.assertEqual(path.parent, self.root / "run")
        self.assertEqual(path.read_bytes(), CLIP)
        if POSIX:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o750)
        (self.root / "run" / "stray").write_bytes(b"x")
        self.control.clean_temp()
        self.assertEqual(list((self.root / "run").iterdir()), [])

    # --- video state ---------------------------------------------------

    def play_once(self):
        self.control.play_clip_bytes(CLIP, False)
        return self.control.current_video()

    def test_play_clip_sets_request_and_clears_picture(self):
        self.control.show_picture(THUMB, None)
        self.control.play_clip_bytes(CLIP, True)
        request = self.control.current_video()
        self.assertIsNone(self.control.current_picture())
        self.assertEqual((request.loop, request.source, request.forced_format, request.delete_after),
                         (True, "clip", "matroska", True))
        self.assertEqual(Path(request.target).read_bytes(), CLIP)
        self.assertEqual(self.control.video_status(),
                         {"state": "playing", "loop": True, "source": "clip"})
        saved = self.control.clip_save(CLIP, THUMB)
        self.control.play_clip(saved, False)
        request = self.control.current_video()
        self.assertEqual((request.target, request.delete_after),
                         (str(self.root / "clips" / (saved + ".mkv")), False))
        with self.assertRaises(KeyError):
            self.control.play_clip("0123456789abcdef", False)
        with self.assertRaises(ValueError):
            self.control.play_clip_bytes(CLIP, 1)

    def test_set_enabled_show_picture_stop_video_end_video(self):
        for end in (lambda: self.control.set_enabled(True),
                    lambda: self.control.set_enabled(False),
                    lambda: self.control.show_picture(THUMB, 5),
                    self.control.stop_video,
                    lambda: self.control.play_clip_bytes(CLIP, False)):
            request = self.play_once()
            end()
            self.assertTrue(self.control.video_should_stop(request.token))
            current = self.control.current_video()
            self.assertTrue(current is None or current.token != request.token)

    def test_brightness_and_gallery_delete_do_not_end_video(self):
        saved = self.control.clip_save(CLIP, THUMB)
        self.control.play_clip(saved, False)
        request = self.control.current_video()
        self.control.set_brightness(50)
        self.control.gallery_delete(saved)
        self.assertFalse(self.control.video_should_stop(request.token))
        self.assertIs(self.control.current_video(), request)

    def test_delete_clip_while_playing_keeps_request(self):
        saved = self.control.clip_save(CLIP, THUMB)
        self.control.play_clip(saved, True)
        request = self.control.current_video()
        self.control.gallery_delete(saved)
        self.assertIs(self.control.current_video(), request)
        self.control.video_ended(request.token)
        self.assertIsNone(self.control.video_error())

    def test_once_video_holds_messages(self):
        request = self.play_once()
        self.assertTrue(self.control.enqueue("hello"))
        self.assertIsNone(self.control.next_message())
        self.assertFalse(self.control.video_should_stop(request.token))
        self.control.video_ended(request.token)
        self.assertEqual(self.control.next_message(), "hello")

    def test_loop_video_ends_on_message(self):
        self.control.play_clip_bytes(CLIP, True)
        request = self.control.current_video()
        self.assertFalse(self.control.video_should_stop(request.token))
        self.control.enqueue("hi")
        self.assertTrue(self.control.video_should_stop(request.token))
        self.control.video_ended(request.token)
        self.assertIsNone(self.control.current_video())
        self.assertEqual(self.control.next_message(), "hi")

    def test_video_ended_removes_unsaved_temp_file(self):
        request = self.play_once()
        self.control.video_ended(request.token)
        self.assertFalse(Path(request.target).exists())
        self.assertIsNone(self.control.video_status())
        saved = self.control.clip_save(CLIP, THUMB)
        self.control.play_clip(saved, False)
        request = self.control.current_video()
        self.control.video_ended(request.token)
        self.assertTrue(Path(request.target).exists())

    def test_replaced_unplayed_clip_is_removed(self):
        self.control.play_clip_bytes(CLIP, False)
        first = list((self.root / "run").iterdir())
        self.control.play_clip_bytes(CLIP, False)
        second = list((self.root / "run").iterdir())
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first, second)

    def test_video_ended_with_error_sets_video_error(self):
        request = self.play_once()
        self.control.video_ended(request.token, "Video could not be played")
        self.assertEqual(self.control.video_error(), "Video could not be played")
        self.play_once()
        self.assertIsNone(self.control.video_error())

    def test_stale_token_is_ignored(self):
        old = self.play_once()
        new = self.play_once()
        self.control.video_ended(old.token, "Video could not be played")
        self.assertIs(self.control.current_video(), new)
        self.assertIsNone(self.control.video_error())
        self.control.video_ended(12345)

    # --- YouTube resolution --------------------------------------------

    def test_play_youtube_resolves_in_background(self):
        self.control.play_youtube("https://youtu.be/" + VIDEO_ID, True)
        self.control.resolver_thread.join(5)
        request = self.control.current_video()
        self.assertEqual(self.resolved, [VIDEO_ID])
        self.assertEqual((request.target, request.loop, request.source, request.forced_format),
                         ("https://media.example/" + VIDEO_ID, True, "youtube", None))
        with self.assertRaises(ValueError):
            self.control.play_youtube("https://example.com/x", True)

    def test_youtube_status_is_starting_while_resolving(self):
        gate = threading.Event()

        def slow(video_id):
            gate.wait(5)
            return "https://media.example/x"
        self.control = self.make_control(slow)
        self.control.play_youtube("https://youtu.be/" + VIDEO_ID, False)
        self.assertEqual(self.control.video_status(),
                         {"state": "starting", "loop": False, "source": "youtube"})
        self.assertIsNone(self.control.current_video())
        gate.set()
        self.control.resolver_thread.join(5)
        self.assertEqual(self.control.video_status()["state"], "playing")

    def test_newer_request_supersedes_resolving_youtube(self):
        gate = threading.Event()

        def slow(video_id):
            gate.wait(5)
            return "https://media.example/late"
        self.control = self.make_control(slow)
        self.control.play_youtube("https://youtu.be/" + VIDEO_ID, False)
        self.control.play_clip_bytes(CLIP, False)
        clip = self.control.current_video()
        gate.set()
        self.control.resolver_thread.join(5)
        self.assertIs(self.control.current_video(), clip)
        self.control.stop_video()
        self.control.play_youtube("https://youtu.be/" + VIDEO_ID, False)
        self.control.stop_video()
        self.assertIsNone(self.control.video_status())

    def test_resolve_youtube_argv(self):
        calls = []

        def runner(argv, **kwargs):
            calls.append((argv, kwargs))
            return subprocess.CompletedProcess(argv, 0, "https://r1.example/v?x=1\nhttps://other\n", "")
        url = self.wall.resolve_youtube(VIDEO_ID, runner=runner)
        self.assertEqual(url, "https://r1.example/v?x=1")
        argv, kwargs = calls[0]
        self.assertEqual(argv, [self.wall.YTDLP, "--no-config", "--no-playlist", "--no-cache-dir",
                                "-g", "-f", self.wall.YTDLP_FORMAT, "--",
                                "https://www.youtube.com/watch?v=" + VIDEO_ID])
        self.assertEqual(self.wall.YTDLP, "/usr/local/bin/yt-dlp")
        self.assertEqual((kwargs["user"], kwargs["group"], kwargs["timeout"]), ("daemon", "daemon", 30))
        self.assertEqual(kwargs["env"], {"HOME": "/nonexistent", "PATH": "/usr/bin:/bin"})
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        with self.assertRaises(ValueError):
            self.wall.resolve_youtube("--exec=x", runner=runner)

    def test_resolver_failure_sets_error_and_no_video(self):
        def timeout(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, 30)

        def missing(argv, **kwargs):
            raise FileNotFoundError(argv[0])

        def failed(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 1, "", "ERROR: private video")

        def no_url(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, "file:///etc/passwd\n", "")
        for runner in (timeout, missing, failed, no_url):
            self.control = self.make_control(
                lambda video_id, runner=runner: self.wall.resolve_youtube(video_id, runner=runner))
            self.control.play_youtube("https://youtu.be/" + VIDEO_ID, True)
            self.control.resolver_thread.join(5)
            self.assertIsNone(self.control.current_video(), runner.__name__)
            self.assertIsNone(self.control.video_status(), runner.__name__)
            self.assertEqual(self.control.video_error(), "YouTube link could not be played")

    def test_default_resolver_is_resolve_youtube(self):
        control = self.wall.WallControl(self.root / "other.json")
        self.assertIs(control.youtube_resolver, self.wall.resolve_youtube)

    # --- HTTP ----------------------------------------------------------

    def clip_body(self, **overrides):
        body = {"clip": base64.b64encode(CLIP).decode(), "thumb": base64.b64encode(THUMB).decode(),
                "loop": False, "save": False}
        body.update(overrides)
        return body

    def post(self, server, path, body):
        status, raw, _ = self.request(server, "POST", path, body)
        return status, json.loads(raw)

    def test_video_clip_endpoint_plays_and_saves(self):
        server = self.start_wall()
        self.assertEqual(self.post(server, "/api/wall/video", self.clip_body(loop=True)),
                         (200, {"video": "playing", "loop": True, "saved": None}))
        self.assertTrue(self.control.current_video().delete_after)
        status, result = self.post(server, "/api/wall/video", self.clip_body(save=True))
        self.assertEqual(status, 200)
        self.assertRegex(result["saved"], r"^[0-9a-f]{16}$")
        self.assertFalse(self.control.current_video().delete_after)

    def test_full_clip_gallery_is_409_and_plays_nothing(self):
        server = self.start_wall()
        for _ in range(self.wall.CLIP_LIMIT):
            self.control.clip_save(CLIP, THUMB)
        self.assertEqual(self.post(server, "/api/wall/video", self.clip_body(save=True)),
                         (409, {"error": "gallery full"}))
        self.assertIsNone(self.control.current_video())

    def test_video_gallery_and_youtube_forms(self):
        server = self.start_wall()
        saved = self.control.clip_save(CLIP, THUMB)
        self.assertEqual(self.post(server, "/api/wall/video", {"gallery": saved, "loop": True}),
                         (200, {"video": "playing", "loop": True}))
        status, _ = self.post(server, "/api/wall/video", {"gallery": "0123456789abcdef", "loop": True})
        self.assertEqual(status, 404)
        status, _ = self.post(server, "/api/wall/video", {"gallery": "../x", "loop": True})
        self.assertEqual(status, 404)
        self.assertEqual(self.post(server, "/api/wall/video",
                                   {"youtube": "https://youtu.be/" + VIDEO_ID, "loop": False}),
                         (202, {"video": "starting"}))
        self.control.resolver_thread.join(5)
        self.assertEqual(self.control.current_video().source, "youtube")
        status, _ = self.post(server, "/api/wall/video", {"youtube": "https://evil.com/x", "loop": False})
        self.assertEqual(status, 400)

    def test_video_requests_are_validated(self):
        server = self.start_wall()
        bad = [self.clip_body(loop=1), self.clip_body(save="yes"), self.clip_body(extra=1),
               self.clip_body(clip="!!!"), self.clip_body(clip=base64.b64encode(b"RIFF1234").decode()),
               self.clip_body(thumb=base64.b64encode(b"short").decode()), self.clip_body(clip=5),
               {"gallery": "0123456789abcdef"}, {"youtube": "https://youtu.be/" + VIDEO_ID},
               {"youtube": "https://youtu.be/" + VIDEO_ID, "gallery": "0123456789abcdef", "loop": True},
               {}, []]
        for body in bad:
            status, _ = self.post(server, "/api/wall/video", body)
            self.assertEqual(status, 400, body)
        self.assertIsNone(self.control.current_video())

    def declared_length_status(self, server, path, length):
        conn = self.https_connection(server)
        self.addCleanup(conn.close)
        conn.putrequest("POST", path)
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(length))
        conn.endheaders()
        return conn.getresponse().status

    def test_video_body_limits(self):
        server = self.start_wall()
        limit = self.wall.MAX_VIDEO_BODY
        self.assertEqual(self.declared_length_status(server, "/api/wall/video", limit + 1), 413)
        self.assertEqual(self.declared_length_status(server, "/api/wall/video/stop", 4097), 413)
        self.assertEqual(self.declared_length_status(server, "/api/wall/message", limit), 413)
        status, _, _ = self.request(server, "POST", "/api/wall/video",
                                    self.clip_body(clip="A" * (limit - 200000)))
        self.assertEqual(status, 400)
        status, _, _ = self.request(server, "POST", "/api/wall/video/stop", {"x": "a" * 5000})
        self.assertEqual(status, 413)
        status, _, _ = self.request(server, "POST", "/api/wall/picture",
                                    {"pixels": "A" * 41000, "seconds": 5, "save": False})
        self.assertEqual(status, 413)

    def test_video_stop_endpoint(self):
        server = self.start_wall()
        self.control.play_clip_bytes(CLIP, True)
        self.assertEqual(self.post(server, "/api/wall/video/stop", {}), (200, {"video": None}))
        self.assertIsNone(self.control.current_video())
        status, _ = self.post(server, "/api/wall/video/stop", {"now": True})
        self.assertEqual(status, 400)

    def test_status_reports_video_and_error(self):
        server = self.start_wall()
        status, raw, _ = self.request(server, "GET", "/api/wall/status")
        self.assertEqual(json.loads(raw), {"enabled": True, "brightness": 20,
                                           "drawers": twc.ALL_DRAWERS,
                                           "video": None, "videoError": None})
        self.control.play_clip_bytes(CLIP, False)
        request = self.control.current_video()
        status, raw, _ = self.request(server, "GET", "/api/wall/status")
        self.assertEqual(json.loads(raw)["video"], {"state": "playing", "loop": False, "source": "clip"})
        self.control.video_ended(request.token, "Video could not be played")
        status, raw, _ = self.request(server, "GET", "/api/wall/status")
        self.assertEqual(json.loads(raw)["videoError"], "Video could not be played")

    def test_gallery_lists_items_with_types(self):
        server = self.start_wall()
        picture = self.control.gallery_save(THUMB)
        clip = self.control.clip_save(CLIP, THUMB)
        os.utime(self.root / "wall-gallery" / (picture + ".rgb"), (5, 5))
        status, raw, _ = self.request(server, "GET", "/api/wall/gallery")
        self.assertEqual(json.loads(raw), {"pictures": [picture], "items": [
            {"id": clip, "type": "clip"}, {"id": picture, "type": "picture"}]})
        status, raw, _ = self.request(server, "GET", "/api/wall/gallery/" + clip)
        self.assertEqual((status, base64.b64decode(json.loads(raw)["pixels"])), (200, THUMB))
        self.assertEqual(self.post(server, "/api/wall/gallery/delete", {"id": clip}),
                         (200, {"deleted": True}))

    # --- panel hand-over in up87.py -------------------------------------

    def load_rig(self, polls=(0,), wait_times_out=False):
        rig = twc.WallControlTests._load_up87(self)
        rig.events = []
        rig.children = []
        rig.fail_create = False
        rig.matrix.Clear = lambda: rig.events.append("clear")
        test = self

        def create(drop_privileges):
            rig.events.append(("create", drop_privileges))
            if rig.fail_create:
                raise RuntimeError("panel busy")
            rig.matrix = types.SimpleNamespace(
                CreateFrameCanvas=rig.matrix.CreateFrameCanvas, SwapOnVSync=rig.matrix.SwapOnVSync,
                brightness=20, Clear=lambda: rig.events.append("clear"))
            return rig.matrix

        class Child:
            def __init__(self, args, **kwargs):
                test.assertIsNone(rig.app.matrix, "matrix must be released before the viewer starts")
                rig.events.append("spawn")
                self.args, self.kwargs = args, kwargs
                self.polls = list(polls)
                self.returncode = None
                self.signals = []
                self.killed = False
                rig.children.append(self)

            def poll(self):
                value = self.polls.pop(0) if self.polls else None
                if value is not None:
                    self.returncode = value
                return value

            def send_signal(self, sig):
                self.signals.append(sig)

            def wait(self, timeout=None):
                if wait_times_out and not self.killed:
                    raise subprocess.TimeoutExpired("viewer", timeout)
                self.returncode = -2
                return self.returncode

            def kill(self):
                self.killed = True

        rig.module.ledbase.createMatrix = create
        rig.module.ledbase.VIEWER_PANEL_FLAGS = ["--panel-flags"]
        rig.module.popen = Child
        return rig

    def run_app(self, rig, frames, on_frame=None):
        rig.app = rig.module.UP87Matrix(control=self.control)
        count = [0]

        def advance(seconds):
            count[0] += 1
            if on_frame is not None:
                on_frame(count[0], rig.app)
            if count[0] >= frames:
                rig.app.stop()
        with patch.object(rig.module.time, "sleep", side_effect=advance):
            rig.app.run()

    def test_viewer_args_clip_loop_and_youtube(self):
        rig = self.load_rig()
        app = rig.module.UP87Matrix(control=self.control)
        self.assertEqual(rig.module.VIEWER, "/home/pi/rpi-rgb-led-matrix/utils/video-viewer")
        clip = self.wall.VideoRequest(1, "/run/displays-video/c.mkv", True, "clip", "matroska", True)
        self.assertEqual(app.viewerArgs(clip, 35),
                         [rig.module.VIEWER, "-C", "-Mmatroska", "-f", "--panel-flags",
                          "--led-brightness=35", "/run/displays-video/c.mkv"])
        tube = self.wall.VideoRequest(2, "https://media.example/v", False, "youtube", None, False)
        self.assertEqual(app.viewerArgs(tube, 20),
                         [rig.module.VIEWER, "-C", "--panel-flags", "--led-brightness=20",
                          "https://media.example/v"])

    def test_video_releases_matrix_before_spawn_and_recreates_after(self):
        rig = self.load_rig(polls=(None, 0))
        self.control.play_clip_bytes(CLIP, False)
        target = self.control.current_video().target
        self.run_app(rig, 4)
        self.assertEqual(rig.events[:3], ["clear", "spawn", ("create", False)])
        child = rig.children[0]
        self.assertEqual(child.args[-1], target)
        self.assertEqual(child.kwargs, {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                                        "stderr": subprocess.DEVNULL, "cwd": "/", "close_fds": True,
                                        "env": {"PATH": "/usr/bin:/bin"}})
        self.assertIsNone(self.control.video_status())
        self.assertIsNone(self.control.video_error())
        self.assertFalse(Path(target).exists())
        self.assertGreater(len(rig.background_calls), 0)

    def test_should_stop_sends_sigint_then_kill_after_timeout(self):
        rig = self.load_rig(polls=(), wait_times_out=True)
        self.control.play_clip_bytes(CLIP, True)
        self.run_app(rig, 5, on_frame=lambda n, app: n == 1 and self.control.stop_video())
        child = rig.children[0]
        self.assertEqual(child.signals, [signal.SIGINT])
        self.assertTrue(child.killed)
        self.assertIn(("create", False), rig.events)
        self.assertIsNone(self.control.video_error())

    def test_viewer_nonzero_exit_reports_error_and_restores_matrix(self):
        rig = self.load_rig(polls=(1,))
        self.control.play_clip_bytes(CLIP, False)
        self.run_app(rig, 3)
        self.assertEqual(self.control.video_error(), "Video could not be played")
        self.assertIn(("create", False), rig.events)
        self.assertGreater(len(rig.background_calls), 0)

    def test_missing_viewer_reports_error(self):
        rig = self.load_rig()

        def missing(args, **kwargs):
            raise FileNotFoundError(args[0])
        rig.module.popen = missing
        self.control.play_clip_bytes(CLIP, False)
        self.run_app(rig, 3)
        self.assertEqual(self.control.video_error(), "Video player missing")
        self.assertIn(("create", False), rig.events)

    def test_rotation_resumes_same_element_and_step(self):
        rig = self.load_rig(polls=(0,))
        self.run_app(rig, 5, on_frame=lambda n, app: n == 2 and self.control.play_clip_bytes(CLIP, False))
        # The fake viewer exits on its first poll, so the video costs no sleep tick.
        self.assertEqual(rig.background_calls, [0, 1, 2, 3, 4])
        self.assertEqual(len(rig.children), 1)
        self.assertEqual(rig.events, ["clear", "spawn", ("create", False)])

    def test_brightness_reapplied_after_video(self):
        rig = self.load_rig(polls=(None, 0))
        self.control.set_brightness(70)
        self.control.play_clip_bytes(CLIP, False)
        self.run_app(rig, 4)
        self.assertIn("--led-brightness=70", rig.children[0].args)
        self.assertEqual(rig.matrix.brightness, 70)

    def test_matrix_recreate_failure_ends_thread(self):
        rig = self.load_rig()
        rig.fail_create = True
        self.control.play_clip_bytes(CLIP, False)
        with self.assertRaises(RuntimeError):
            self.run_app(rig, 50)

    def test_stop_during_video_interrupts_child(self):
        rig = self.load_rig(polls=())
        self.control.play_clip_bytes(CLIP, True)
        self.run_app(rig, 1)
        self.assertEqual(rig.children[0].signals, [signal.SIGINT])
        self.assertEqual(rig.events[-1], ("create", False))

    def test_entry_point_uses_video_paths_and_empties_temp(self):
        calls = []

        class Control:
            def __init__(self, state_path, **kwargs):
                calls.append(("control", state_path, kwargs))

            def clean_temp(self):
                calls.append("clean_temp")

        wall_control = types.ModuleType("wall_control")
        wall_control.WallControl = Control
        wall_control.start_server = lambda control, path: calls.append("server") or None
        ledbase = types.ModuleType("ledbase")
        ledbase.LedBase = type("LedBase", (), {"__init__": lambda self, drop_privileges=True: None})
        ledbase.start = lambda app: calls.append("start")
        stubs = {**twc._fake_pil(), "ledbase": ledbase, "wall_control": wall_control,
                 "decoratorText": types.SimpleNamespace(DecoratorText=object),
                 "pictureEffect": types.SimpleNamespace(createEffect=None)}
        for module_name, class_name in (("drawerUP87", "DrawerUP87"), ("drawerYouTube", "DrawerYouTube"),
                                        ("drawerClock", "DrawerClock")):
            stubs[module_name] = types.SimpleNamespace(**{class_name: lambda: None})
        with patch.dict(twc.sys.modules, stubs):
            twc.runpy.run_path(str(ROOT / "wall-display/scripts/led/up87.py"), run_name="__main__")
        self.assertEqual(calls[0], ("control", "/var/lib/displays/wall-mode.json",
                                    {"clip_dir": "/var/lib/displays-video/clips",
                                     "temp_dir": "/run/displays-video"}))
        self.assertEqual(calls[1:], ["clean_temp", "server", "start"])

    def test_encode_script_is_served_with_host_checks(self):
        server = self.start_wall()
        status, raw, headers = self.request(server, "GET", "/video-encode.js")
        self.assertEqual(status, 200)
        self.assertIn(b"VideoEncode", raw)
        self.assertEqual(headers["Content-Type"], "text/javascript; charset=utf-8")
        status, _, _ = self.request(server, "GET", "/video-encode.js", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)

    def test_matrix_has_no_video(self):
        server = self.start_wall()
        for path in ("/api/matrix/video", "/api/matrix/video/stop"):
            status, _ = self.post(server, path, {})
            self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
