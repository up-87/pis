import base64
import importlib.util
import json
import os
import stat
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
