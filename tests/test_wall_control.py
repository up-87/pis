import base64
import http.client
import importlib.util
import inspect
import json
import os
import runpy
import stat
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from test_matrix_control import TOKEN as MATRIX_TOKEN, TLSFixture, load_control
from test_display_regressions import FakeImage, _fake_pil


ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "wall-display/scripts/led/wall_control.py"
TOKEN = "b" * 40
PICTURE_SIZE = 128 * 64 * 3
ALL_DRAWERS = {"up87": True, "youtube_up87": True, "youtube_freizeitparks": True, "clock": True}


def drawers(**changes):
    return dict(ALL_DRAWERS, **changes)
PIX = base64.b64encode(bytes(PICTURE_SIZE)).decode()


class WallControlTests(TLSFixture, unittest.TestCase):
    def setUp(self):
        self.assertTrue(PATH.exists(), "wall control is not implemented")
        spec = importlib.util.spec_from_file_location("wall_control_test", PATH)
        self.wall = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.wall)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.control = self.wall.WallControl(self.root / "wall-state.json")

    def write_config(self, name, data):
        path = self.root / name
        path.write_text(json.dumps(data), encoding="utf-8")
        path.chmod(0o600)
        return path

    def start_matrix(self, **overrides):
        module = load_control(self)
        control = module.MatrixControl(self.root / "matrix-state.json")
        config = {
            "bind_address": "127.0.0.1", "port": 0,
            "token": MATRIX_TOKEN, "allowed_peer": "127.0.0.1",
            "tls_cert": str(self.cert), "tls_key": str(self.key)}
        config.update(overrides)
        path = self.write_config("matrix.json", config)
        server = module.start_server(control, path)
        self.assertIsNotNone(server)
        self.addCleanup(server.stop)
        return control, server

    def start_wall(self, matrix_port=1, **overrides):
        config = {"bind_address": "127.0.0.1", "port": 0,
                  "allowed_hosts": ["127.0.0.1"],
                  "matrix_url": "https://127.0.0.1:{}".format(matrix_port),
                  "matrix_token": MATRIX_TOKEN, "matrix_ca": str(self.cert),
                  "tls_cert": str(self.cert), "tls_key": str(self.key)}
        config.update(overrides)
        path = self.write_config("wall.json", config)
        server = self.wall.start_server(self.control, path)
        self.assertIsNotNone(server)
        self.addCleanup(server.stop)
        return server

    def request(self, server, method, path, body=None, headers=None):
        conn = self.https_connection(server)
        self.addCleanup(conn.close)
        request_headers = {}
        if body is not None:
            request_headers["Content-Type"] = "application/json"
            body = json.dumps(body).encode("utf-8")
        request_headers.update(headers or {})
        conn.request(method, path, body=body, headers=request_headers)
        response = conn.getresponse()
        raw = response.read()
        return response.status, raw, dict(response.getheaders())

    def test_missing_and_invalid_configuration_disables_listener(self):
        self.assertIsNone(self.wall.start_server(self.control, self.root / "missing.json"))
        path = self.write_config("invalid.json", {"token": "short"})
        self.assertIsNone(self.wall.start_server(self.control, path))
        config = {"bind_address": "127.0.0.1", "port": 0, "allowed_hosts": ["127.0.0.1"],
                  "matrix_url": "http://127.0.0.1:8766", "matrix_token": MATRIX_TOKEN,
                  "matrix_ca": str(self.cert), "tls_cert": str(self.cert), "tls_key": str(self.key)}
        path = self.write_config("invalid.json", config)
        self.assertIsNone(self.wall.start_server(self.control, path))
        config["matrix_url"] = "https://127.0.0.1:8766"
        config["matrix_ca"] = str(self.root / "missing.crt")
        path = self.write_config("invalid.json", config)
        self.assertIsNone(self.wall.start_server(self.control, path))

    def test_page_is_available_without_embedding_password(self):
        server = self.start_wall()
        status, body, headers = self.request(server, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"text/html", headers["Content-Type"].encode())
        self.assertNotIn(TOKEN.encode(), body)

    def test_message_stop_and_bar_visibility(self):
        matrix, matrix_server = self.start_matrix()
        server = self.start_wall(matrix_port=matrix_server.server_address[1])
        status, _, _ = self.request(server, "POST", "/api/wall/message",
                                    {"text": "hello", "bar_visible": False})
        self.assertEqual(status, 202)
        message, _, generation = self.control.next_message_state()
        self.assertFalse(message["bar_visible"])
        self.control.enqueue("pending")
        for invalid in (1, "false", None):
            status, _, _ = self.request(server, "POST", "/api/wall/message",
                                        {"text": "x", "bar_visible": invalid})
            self.assertEqual(status, 400)
        status, _, _ = self.request(server, "POST", "/api/wall/message/stop", {"x": 1})
        self.assertEqual(status, 400)
        status, _, _ = self.request(server, "POST", "/api/wall/message/stop", {},
                                    {"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(self.request(server, "POST", "/api/wall/message/stop", {})[0], 200)
        self.assertTrue(self.control.message_stopped(generation))
        self.assertIsNone(self.control.next_message())
        self.assertTrue(self.control.get_enabled())
        self.control.enqueue("new")
        self.assertEqual(self.control.next_message_state()[0], "new")
        matrix.enqueue("queued")
        self.assertEqual(self.request(server, "POST", "/api/matrix/message/stop", {})[0], 200)
        self.assertIsNone(matrix.next_message())

    def test_reset_routes_reboot_only_the_selected_display(self):
        matrix_control, matrix_server = self.start_matrix()
        server = self.start_wall(matrix_port=matrix_server.server_address[1])
        command = ["/usr/bin/systemctl", "reboot", "--no-block"]
        with patch("subprocess.run") as reboot:
            status, body, _ = self.request(server, "POST", "/api/wall/reset", {})
            self.assertEqual(status, 202)
            self.assertEqual(json.loads(body), {"rebooting": True})
            reboot.assert_called_once_with(command, check=True, stdin=self.wall.subprocess.DEVNULL,
                                           stdout=self.wall.subprocess.DEVNULL,
                                           stderr=self.wall.subprocess.DEVNULL, timeout=5)
            self.assertEqual(self.request(server, "POST", "/api/wall/reset", {"enabled": False})[0], 400)
            self.assertEqual(self.request(server, "POST", "/api/wall/reset", {},
                                          {"Origin": "https://evil.example"})[0], 403)
            self.assertEqual(reboot.call_count, 1, "invalid requests must not invoke reboot")
            self.assertTrue(self.control.get_enabled())
            self.assertEqual(self.control.get_brightness(), 20)
            reboot.side_effect = OSError("command unavailable")
            status, body, _ = self.request(server, "POST", "/api/wall/reset", {})
            self.assertEqual(status, 500)
            self.assertEqual(json.loads(body), {"error": "unable to restart display"})

            reboot.side_effect = None
            reboot.reset_mock()
            status, body, _ = self.request(server, "POST", "/api/matrix/reset", {})
            self.assertEqual(status, 202)
            self.assertEqual(json.loads(body), {"rebooting": True})
            reboot.assert_called_once_with(command, check=True, stdin=self.wall.subprocess.DEVNULL,
                                           stdout=self.wall.subprocess.DEVNULL,
                                           stderr=self.wall.subprocess.DEVNULL, timeout=5)
            self.assertTrue(matrix_control.get_enabled())
            reboot.side_effect = OSError("command unavailable")
            status, body, _ = self.request(server, "POST", "/api/matrix/reset", {})
            self.assertEqual(status, 500)
            self.assertEqual(json.loads(body), {"error": "unable to restart display"})

    def test_shutdown_routes_poweroff_only_to_the_selected_display(self):
        matrix_control, matrix_server = self.start_matrix()
        server = self.start_wall(matrix_port=matrix_server.server_address[1])
        command = ["/usr/bin/systemctl", "poweroff", "--no-block"]
        with patch("subprocess.run") as poweroff:
            status, body, _ = self.request(server, "POST", "/api/wall/shutdown", {})
            self.assertEqual(status, 202)
            self.assertEqual(json.loads(body), {"shuttingDown": True})
            poweroff.assert_called_once_with(command, check=True, stdin=self.wall.subprocess.DEVNULL,
                                             stdout=self.wall.subprocess.DEVNULL,
                                             stderr=self.wall.subprocess.DEVNULL, timeout=5)
            self.assertEqual(self.request(server, "POST", "/api/wall/shutdown", {"enabled": False})[0], 400)
            self.assertEqual(self.request(server, "POST", "/api/wall/shutdown", {},
                                          {"Origin": "https://evil.example"})[0], 403)
            self.assertEqual(poweroff.call_count, 1, "invalid requests must not invoke poweroff")
            poweroff.side_effect = OSError("command unavailable")
            status, body, _ = self.request(server, "POST", "/api/wall/shutdown", {})
            self.assertEqual(status, 500)
            self.assertEqual(json.loads(body), {"error": "unable to shut down display"})

            poweroff.side_effect = None
            poweroff.reset_mock()
            status, body, _ = self.request(server, "POST", "/api/matrix/shutdown", {})
            self.assertEqual(status, 202)
            self.assertEqual(json.loads(body), {"shuttingDown": True})
            poweroff.assert_called_once_with(command, check=True, stdin=self.wall.subprocess.DEVNULL,
                                             stdout=self.wall.subprocess.DEVNULL,
                                             stderr=self.wall.subprocess.DEVNULL, timeout=5)
            self.assertTrue(matrix_control.get_enabled())
            poweroff.side_effect = OSError("command unavailable")
            status, body, _ = self.request(server, "POST", "/api/matrix/shutdown", {})
            self.assertEqual(status, 500)
            self.assertEqual(json.loads(body), {"error": "unable to shut down display"})

    def test_wall_api_rejects_cross_origin_and_host(self):
        server = self.start_wall()
        for headers, expected in (({"Origin": "https://evil.example"}, 403),
                                  ({"Host": "evil.example"}, 403)):
            status, _, _ = self.request(server, "POST", "/api/wall/mode",
                                        {"enabled": False}, headers)
            self.assertEqual(status, expected)
        self.assertTrue(self.control.get_enabled())
        status, _, _ = self.request(server, "POST", "/api/wall/mode", {"enabled": False})
        self.assertEqual(status, 200)
        self.assertFalse(self.wall.WallControl(self.root / "wall-state.json").get_enabled())
        host, port = server.server_address
        status, _, _ = self.request(server, "POST", "/api/wall/mode", {"enabled": True},
                                    {"Origin": "https://{}:{}".format(host, port)})
        self.assertEqual(status, 200)

    def test_legacy_wall_token_is_accepted_but_not_required(self):
        server = self.start_wall(token=TOKEN)
        status, _, _ = self.request(server, "GET", "/api/wall/status")
        self.assertEqual(status, 200)

    def test_wall_rejects_plain_http(self):
        server = self.start_wall()
        conn = http.client.HTTPConnection(*server.server_address, timeout=5)
        self.addCleanup(conn.close)
        with self.assertRaises((OSError, http.client.HTTPException)):
            conn.request("GET", "/")
            conn.getresponse()

    def test_stalled_tls_handshake_does_not_block_wall(self):
        server = self.start_wall()
        with socket.create_connection(server.server_address, timeout=5):
            status, _, _ = self.request(server, "GET", "/api/wall/status")
        self.assertEqual(status, 200)

    def test_untrusted_matrix_certificate_is_rejected(self):
        matrix_control, matrix = self.start_matrix()
        server = self.start_wall(matrix_port=matrix.server_address[1], matrix_ca=str(self.other_cert))
        status, _, _ = self.request(server, "POST", "/api/matrix/mode", {"enabled": False})
        self.assertEqual(status, 502)
        self.assertTrue(matrix_control.get_enabled())

    def test_matrix_certificate_must_match_its_address(self):
        matrix_control, matrix = self.start_matrix(tls_cert=str(self.other_cert), tls_key=str(self.other_key))
        server = self.start_wall(matrix_port=matrix.server_address[1], matrix_ca=str(self.other_cert))
        status, _, _ = self.request(server, "POST", "/api/matrix/mode", {"enabled": False})
        self.assertEqual(status, 502)
        self.assertTrue(matrix_control.get_enabled())

    def test_matrix_secret_is_still_required(self):
        matrix_control, matrix = self.start_matrix()
        server = self.start_wall(matrix_port=matrix.server_address[1], matrix_token="c" * 40)
        status, _, _ = self.request(server, "POST", "/api/matrix/mode", {"enabled": False})
        self.assertEqual(status, 502)
        self.assertTrue(matrix_control.get_enabled())

    def test_partial_request_times_out_without_blocking_next_request(self):
        server = self.start_wall()
        host, port = server.server_address
        with self.tls_socket(server) as conn:
            request = ("POST /api/wall/message HTTP/1.0\r\nHost: {}:{}\r\n"
                       "X-Display-Token: {}\r\nContent-Type: application/json\r\n"
                       "Content-Length: 20\r\n\r\n{{").format(host, port, TOKEN)
            conn.sendall(request.encode())
            response = conn.recv(4096)
        self.assertIn(b" 408 ", response)
        status, _, _ = self.request(server, "GET", "/api/wall/status")
        self.assertEqual(status, 200)

    def test_malformed_json_is_rejected(self):
        server = self.start_wall()
        conn = self.https_connection(server, timeout=3)
        self.addCleanup(conn.close)
        conn.request("POST", "/api/wall/message", body=b"{", headers={"X-Display-Token": TOKEN,
                                                                       "Content-Type": "application/json"})
        self.assertEqual(conn.getresponse().status, 400)

    def test_slow_trickled_body_cannot_hold_listener_indefinitely(self):
        server = self.start_wall()
        done = threading.Event()
        sent = threading.Event()

        def trickle():
            try:
                with self.tls_socket(server, timeout=1) as conn:
                    host, port = server.server_address
                    request = ("POST /api/wall/message HTTP/1.0\r\nHost: {}:{}\r\n"
                               "X-Display-Token: {}\r\nContent-Type: application/json\r\n"
                               "Content-Length: 100\r\n\r\n{{").format(host, port, TOKEN)
                    conn.sendall(request.encode())
                    sent.set()
                    while not done.wait(0.3):
                        conn.sendall(b" ")
            except OSError:
                pass

        thread = threading.Thread(target=trickle, daemon=True)
        thread.start()
        self.addCleanup(done.set)
        self.assertTrue(sent.wait(2))
        time.sleep(0.2)
        conn = self.https_connection(server)
        self.addCleanup(conn.close)
        conn.request("GET", "/api/wall/status", headers={"X-Display-Token": TOKEN})
        self.assertEqual(conn.getresponse().status, 200)
        done.set()
        thread.join(timeout=1)

    def test_old_state_file_defaults_brightness_to_20(self):
        path = self.root / "old.json"
        path.write_text('{"enabled": false}', encoding="utf-8")
        control = self.wall.WallControl(path)
        self.assertEqual((control.get_enabled(), control.get_brightness()), (False, 20))

    def test_brightness_validates_and_persists(self):
        for bad in (0, 101, True, 20.0, "20", None):
            with self.assertRaises(ValueError):
                self.control.set_brightness(bad)
        self.control.set_brightness(55)
        again = self.wall.WallControl(self.root / "wall-state.json")
        self.assertEqual(again.get_brightness(), 55)
        self.assertTrue(again.get_enabled())
        self.control.set_enabled(False)
        self.assertEqual(self.wall.WallControl(self.root / "wall-state.json").get_brightness(), 55)

    def test_invalid_brightness_in_state_file_is_rejected(self):
        path = self.root / "bad.json"
        for state in ('{"enabled": true, "brightness": 0}', '{"enabled": true, "brightness": true}'):
            path.write_text(state, encoding="utf-8")
            with self.assertRaises(ValueError):
                self.wall.WallControl(path)

    def test_drawers_default_on_validate_and_persist(self):
        self.assertEqual(self.control.get_drawers(), ALL_DRAWERS)
        chosen = drawers(up87=False, youtube_up87=False, clock=False)
        for bad in (drawers(up87=False, youtube_up87=False, youtube_freizeitparks=False, clock=False),
                    {"up87": True, "youtube": True, "clock": True},
                    drawers(x=True), drawers(up87=1), [], None):
            with self.assertRaises(ValueError):
                self.control.set_drawers(bad)
        self.control.set_brightness(45)
        self.control.set_drawers(chosen)
        again = self.wall.WallControl(self.root / "wall-state.json")
        self.assertEqual(again.get_drawers(), chosen)
        self.assertEqual((again.get_enabled(), again.get_brightness()), (True, 45))
        self.control.set_enabled(False)
        self.control.set_brightness(50)
        again = self.wall.WallControl(self.root / "wall-state.json")
        self.assertEqual(again.get_drawers(), chosen)
        returned = again.get_drawers()
        returned["clock"] = True
        self.assertFalse(again.get_drawers()["clock"], "callers get a copy")

    def test_invalid_drawers_in_state_file_is_rejected(self):
        path = self.root / "bad.json"
        none_on = json.dumps(dict.fromkeys(ALL_DRAWERS, False))
        for state in (none_on, '{"up87": true}', '[]'):
            path.write_text('{"enabled": true, "drawers": %s}' % state, encoding="utf-8")
            with self.assertRaises(ValueError):
                self.wall.WallControl(path)

    def test_drawers_endpoint_and_status(self):
        server = self.start_wall()
        chosen = drawers(youtube_freizeitparks=False)
        status, raw, _ = self.request(server, "POST", "/api/wall/drawers", {"drawers": chosen})
        self.assertEqual((status, json.loads(raw)), (200, {"drawers": chosen}))
        for bad in ({"drawers": dict.fromkeys(ALL_DRAWERS, False)},
                    {"drawers": chosen, "x": 1}, {}, {"drawers": True}):
            status, _, _ = self.request(server, "POST", "/api/wall/drawers", bad)
            self.assertEqual(status, 400, bad)
        status, raw, _ = self.request(server, "GET", "/api/wall/status")
        self.assertEqual(json.loads(raw)["drawers"], chosen)
        status, _, _ = self.request(server, "POST", "/api/matrix/drawers", {"drawers": chosen})
        self.assertEqual(status, 404)

    def test_picture_validation(self):
        good = bytes(self.wall.PICTURE_BYTES)
        for pixels, seconds in ((good[:-1], 5), (bytearray(good), 5), ("x" * 24576, 5),
                                (good, 0), (good, 86401), (good, True), (good, 1.5)):
            with self.assertRaises(ValueError):
                self.control.show_picture(pixels, seconds)
        self.assertIsNone(self.control.current_picture())

    def test_picture_expires_on_monotonic_deadline(self):
        pixels = bytes(self.wall.PICTURE_BYTES)
        with patch.object(self.wall.time, "monotonic", return_value=100.0):
            self.control.show_picture(pixels, 30)
        with patch.object(self.wall.time, "monotonic", return_value=129.9):
            self.assertIs(self.control.current_picture(), pixels)
        with patch.object(self.wall.time, "monotonic", return_value=130.0):
            self.assertIsNone(self.control.current_picture())

    def test_kept_picture_ends_on_mode_change_but_not_message_or_brightness(self):
        pixels = bytes(self.wall.PICTURE_BYTES)
        self.control.show_picture(pixels, None)
        self.control.enqueue("hi")
        self.control.set_brightness(40)
        self.assertIs(self.control.current_picture(), pixels)
        self.control.set_enabled(True)
        self.assertIsNone(self.control.current_picture())

    def test_unsaved_picture_writes_nothing(self):
        before = sorted(p.name for p in self.root.rglob("*"))
        self.control.show_picture(bytes(self.wall.PICTURE_BYTES), None)
        self.assertEqual(sorted(p.name for p in self.root.rglob("*")), before)

    def test_gallery_save_list_load_delete(self):
        size = self.wall.PICTURE_BYTES
        first = self.control.gallery_save(bytes(size))
        second = self.control.gallery_save(b"\x01" * size)
        gallery = self.root / "wall-gallery"
        os.utime(gallery / (first + ".rgb"), (1, 1))
        self.assertRegex(first, r"^[0-9a-f]{16}$")
        self.assertEqual(self.control.gallery_list(), [second, first])
        self.assertEqual(self.control.gallery_load(second), b"\x01" * size)
        self.assertEqual(stat.S_IMODE(gallery.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((gallery / (first + ".rgb")).stat().st_mode), 0o600)
        self.control.gallery_delete(first)
        self.assertEqual(self.control.gallery_list(), [second])
        with self.assertRaises(KeyError):
            self.control.gallery_load(first)
        with self.assertRaises(ValueError):
            self.control.gallery_save(b"short")

    def test_gallery_rejects_bad_ids_without_touching_files(self):
        outside = self.root / "secret.rgb"
        outside.write_bytes(bytes(self.wall.PICTURE_BYTES))
        for bad in ("../secret", "ABCDEF0123456789", "abc", "", None, 7, "0123456789abcdef/"):
            with self.assertRaises(KeyError):
                self.control.gallery_load(bad)
            with self.assertRaises(KeyError):
                self.control.gallery_delete(bad)
        self.assertTrue(outside.exists())

    def test_gallery_disk_work_does_not_block_display_state(self):
        free = []

        def display_lock_free(*args, **kwargs):
            acquired = self.control.lock.acquire(blocking=False)
            if acquired:
                self.control.lock.release()
            free.append(acquired)

        with patch.object(self.wall.os, "fsync", side_effect=display_lock_free):
            picture_id = self.control.gallery_save(bytes(self.wall.PICTURE_BYTES))
        real_read = Path.read_bytes
        with patch.object(self.wall.Path, "read_bytes",
                          lambda path: display_lock_free() or real_read(path)):
            self.control.gallery_load(picture_id)
        self.assertEqual(free, [True, True])

    def test_gallery_is_capped(self):
        for _ in range(self.wall.GALLERY_LIMIT):
            self.control.gallery_save(bytes(self.wall.PICTURE_BYTES))
        with self.assertRaises(self.wall.GalleryFull):
            self.control.gallery_save(bytes(self.wall.PICTURE_BYTES))
        self.assertEqual(len(self.control.gallery_list()), 50)

    def test_gallery_ignores_stray_and_wrong_size_files(self):
        good = self.control.gallery_save(bytes(self.wall.PICTURE_BYTES))
        gallery = self.root / "wall-gallery"
        (gallery / ".pic-tmp123").write_bytes(b"x")
        (gallery / "0123456789abcdef.rgb").write_bytes(b"short")
        (gallery / "notes.txt").write_text("x", encoding="utf-8")
        self.assertEqual(self.control.gallery_list(), [good])
        with self.assertRaises(KeyError):
            self.control.gallery_load("0123456789abcdef")

    def test_picture_endpoint_shows_and_saves(self):
        server = self.start_wall()
        status, raw, _ = self.request(server, "POST", "/api/wall/picture",
                                      {"pixels": PIX, "seconds": 30, "save": False})
        self.assertEqual((status, json.loads(raw)), (200, {"picture": True, "seconds": 30, "saved": None}))
        self.assertEqual(self.control.current_picture(), bytes(24576))
        self.assertEqual(self.control.gallery_list(), [])
        status, raw, _ = self.request(server, "POST", "/api/wall/picture",
                                      {"pixels": PIX, "seconds": None, "save": True})
        self.assertEqual(status, 200)
        saved = json.loads(raw)["saved"]
        self.assertEqual(self.control.gallery_list(), [saved])
        status, raw, _ = self.request(server, "GET", "/api/wall/gallery")
        self.assertEqual((status, json.loads(raw)),
                         (200, {"pictures": [saved], "items": [{"id": saved, "type": "picture"}]}))
        status, raw, _ = self.request(server, "GET", "/api/wall/gallery/" + saved)
        self.assertEqual((status, json.loads(raw)), (200, {"pixels": PIX}))
        self.control.set_enabled(True)
        self.assertIsNone(self.control.current_picture())
        status, raw, _ = self.request(server, "POST", "/api/wall/picture", {"gallery": saved, "seconds": 5})
        self.assertEqual((status, json.loads(raw)), (200, {"picture": True, "seconds": 5}))
        self.assertEqual(self.control.current_picture(), bytes(24576))
        status, raw, _ = self.request(server, "POST", "/api/wall/gallery/delete", {"id": saved})
        self.assertEqual((status, json.loads(raw)), (200, {"deleted": True}))
        self.assertEqual(self.control.gallery_list(), [])

    def test_picture_requests_are_validated(self):
        server = self.start_wall()
        short = base64.b64encode(bytes(24575)).decode()
        for body in ({"pixels": short, "seconds": 5, "save": False},
                     {"pixels": PIX[:-4] + "!!!!", "seconds": 5, "save": False},
                     {"pixels": PIX + "\n", "seconds": 5, "save": False},
                     {"pixels": PIX, "seconds": True, "save": False},
                     {"pixels": PIX, "seconds": 0, "save": False},
                     {"pixels": PIX, "seconds": 5},
                     {"pixels": PIX, "seconds": 5, "save": False, "gallery": "0" * 16},
                     {"gallery": "0" * 16, "seconds": 5, "save": False},
                     {"pixels": PIX, "seconds": 5, "save": "yes"},
                     {"pixels": 5, "seconds": 5, "save": False},
                     {"pixels": PIX, "seconds": 5, "save": False, "effect": "sparkle"},
                     {"pixels": PIX, "seconds": 5, "save": False, "effect": None},
                     {"gallery": "0" * 16, "seconds": 5, "effect": 1}):
            status, _, _ = self.request(server, "POST", "/api/wall/picture", body)
            self.assertEqual(status, 400, body)
        self.assertIsNone(self.control.current_picture())

    def test_picture_effect_is_shown_and_defaults_to_none(self):
        pixels = bytes(self.wall.PICTURE_BYTES)
        self.assertEqual(self.wall.PICTURE_EFFECTS, ("none", "scan", "shine", "glitch"))
        with self.assertRaises(ValueError):
            self.control.show_picture(pixels, 5, "sparkle")
        self.assertEqual(self.control.current_picture_state(), (None, "none"))
        self.control.show_picture(pixels, 5, "shine")
        self.assertEqual(self.control.current_picture_state(), (pixels, "shine"))
        self.control.show_picture(pixels, 5)
        self.assertEqual(self.control.current_picture_state(), (pixels, "none"))
        server = self.start_wall()
        status, raw, _ = self.request(server, "POST", "/api/wall/picture",
                                      {"pixels": PIX, "seconds": 30, "save": False, "effect": "scan"})
        self.assertEqual((status, json.loads(raw)), (200, {"picture": True, "seconds": 30, "saved": None}))
        self.assertEqual(self.control.current_picture_state(), (bytes(24576), "scan"))
        status, raw, _ = self.request(server, "POST", "/api/wall/picture",
                                      {"pixels": PIX, "seconds": None, "save": True})
        saved = json.loads(raw)["saved"]
        status, _, _ = self.request(server, "POST", "/api/wall/picture",
                                    {"gallery": saved, "seconds": 5, "effect": "glitch"})
        self.assertEqual(status, 200)
        self.assertEqual(self.control.current_picture_state()[1], "glitch")

    def test_unknown_or_malformed_gallery_ids_are_404(self):
        server = self.start_wall()
        for path in ("/api/wall/gallery/0123456789abcdef", "/api/wall/gallery/..%2Fwall-state.json",
                     "/api/wall/gallery/0123456789ABCDEF", "/api/wall/gallery/0123456789abcdef/",
                     "/api/wall/gallery/0123456789abcdef?x=1", "/api/wall/gallery/"):
            status, _, _ = self.request(server, "GET", path)
            self.assertEqual(status, 404, path)
        status, _, _ = self.request(server, "POST", "/api/wall/picture",
                                    {"gallery": "0123456789abcdef", "seconds": 5})
        self.assertEqual(status, 404)
        status, _, _ = self.request(server, "POST", "/api/wall/gallery/delete", {"id": "../x"})
        self.assertEqual(status, 404)
        status, _, _ = self.request(server, "POST", "/api/wall/gallery/delete", {"id": "0" * 16, "x": 1})
        self.assertEqual(status, 400)

    def test_full_gallery_is_409_and_shows_nothing(self):
        server = self.start_wall()
        for _ in range(50):
            self.control.gallery_save(bytes(24576))
        status, _, _ = self.request(server, "POST", "/api/wall/picture",
                                    {"pixels": PIX, "seconds": 5, "save": True})
        self.assertEqual(status, 409)
        self.assertIsNone(self.control.current_picture())

    def test_body_limits_are_per_path(self):
        server = self.start_wall()
        status, _, _ = self.request(server, "POST", "/api/wall/picture",
                                    {"pixels": "A" * 41000, "seconds": 5, "save": False})
        self.assertEqual(status, 413)
        status, _, _ = self.request(server, "POST", "/api/wall/brightness",
                                    {"brightness": 1, "x": "a" * 5000})
        self.assertEqual(status, 413)
        status, _, _ = self.request(server, "POST", "/api/wall/gallery/delete",
                                    {"id": "a" * 5000})
        self.assertEqual(status, 413)

    def test_brightness_endpoint_and_status(self):
        server = self.start_wall()
        status, raw, _ = self.request(server, "POST", "/api/wall/brightness", {"brightness": 40})
        self.assertEqual((status, json.loads(raw)), (200, {"brightness": 40}))
        for bad in ({"brightness": 0}, {"brightness": True}, {"brightness": 40, "x": 1}):
            status, _, _ = self.request(server, "POST", "/api/wall/brightness", bad)
            self.assertEqual(status, 400, bad)
        status, raw, _ = self.request(server, "GET", "/api/wall/status")
        self.assertEqual(json.loads(raw), {"enabled": True, "brightness": 40,
                                           "drawers": ALL_DRAWERS,
                                           "video": None, "videoError": None})

    def test_matrix_has_no_picture_gallery_or_brightness(self):
        server = self.start_wall()
        status, _, _ = self.request(server, "POST", "/api/matrix/picture",
                                    {"pixels": PIX, "seconds": 5, "save": False})
        self.assertEqual(status, 404)
        status, _, _ = self.request(server, "POST", "/api/matrix/brightness", {"brightness": 5})
        self.assertEqual(status, 404)
        status, _, _ = self.request(server, "GET", "/api/matrix/gallery")
        self.assertEqual(status, 404)

    def test_crop_script_is_served_with_host_checks(self):
        server = self.start_wall()
        status, raw, headers = self.request(server, "GET", "/image-crop.js")
        self.assertEqual(status, 200)
        self.assertIn(b"ImageCrop", raw)
        self.assertEqual(headers["Content-Type"], "text/javascript; charset=utf-8")
        status, _, _ = self.request(server, "GET", "/image-crop.js", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)

    def test_literal_messages_queue_and_full_response(self):
        server = self.start_wall()
        for invalid in ("", "bad\nline", "\ud800", "\u0085"):
            status, _, _ = self.request(server, "POST", "/api/wall/message", {"text": invalid})
            self.assertEqual(status, 400)
        for _ in range(8):
            status, _, _ = self.request(server, "POST", "/api/wall/message",
                                        {"text": "[date] ö <script>"})
            self.assertEqual(status, 202)
        status, _, _ = self.request(server, "POST", "/api/wall/message", {"text": "extra"})
        self.assertEqual(status, 429)
        self.assertEqual(self.control.next_message(), "[date] ö <script>")
        status, _, _ = self.request(server, "POST", "/api/wall/message", {"text": "x" * 5000})
        self.assertEqual(status, 413)

    def test_styled_messages_and_loop_interruption(self):
        server = self.start_wall()
        for options in ({"loop": 1}, {"size": True}, {"size": 49},
                        {"text_color": "red"}, {"bar_color": "#12345g"}, {"invert": True}):
            self.assertEqual(self.request(server, "POST", "/api/wall/message",
                                          {"text": "hi", **options})[0], 400)
        body = {"text": "hi", "loop": True, "size": 30,
                "text_color": "#abcdef", "bar_color": "#123456"}
        self.assertEqual(self.request(server, "POST", "/api/wall/message", body)[0], 202)
        self.assertEqual(self.control.next_message(), body)
        revision = self.control.mode_revision()
        self.assertFalse(self.control.loop_interrupted(revision))
        self.control.set_enabled(True)
        self.assertTrue(self.control.loop_interrupted(revision))
        revision = self.control.mode_revision()
        self.control.enqueue("next")
        self.assertTrue(self.control.loop_interrupted(revision))

    def test_matrix_requests_are_forwarded_and_errors_are_reported(self):
        matrix_control, matrix = self.start_matrix()
        server = self.start_wall(matrix_port=matrix.server_address[1])
        status, raw, _ = self.request(server, "GET", "/api/matrix/status")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["enabled"])
        status, _, _ = self.request(server, "POST", "/api/matrix/mode", {"enabled": False})
        self.assertEqual(status, 200)
        self.assertFalse(matrix_control.get_enabled())
        status, _, _ = self.request(server, "POST", "/api/matrix/message", {"text": "Hello"})
        self.assertEqual(status, 202)
        self.assertEqual(matrix_control.next_message(), "Hello")
        options = {"text": "Loop", "loop": True, "invert": True}
        status, _, _ = self.request(server, "POST", "/api/matrix/message", options)
        self.assertEqual(status, 202)
        self.assertEqual(matrix_control.next_message(), options)
        for _ in range(8):
            matrix_control.enqueue("full")
        status, _, _ = self.request(server, "POST", "/api/matrix/message", {"text": "extra"})
        self.assertEqual(status, 429)
        matrix.stop()
        status, _, _ = self.request(server, "GET", "/api/matrix/status")
        self.assertEqual(status, 502)

    def test_matrix_timeout_is_reported_as_unavailable(self):
        listening = socket.socket()
        listening.bind(("127.0.0.1", 0))
        listening.listen(1)
        self.addCleanup(listening.close)
        done = threading.Event()
        self.addCleanup(done.set)

        def stall():
            conn, _ = listening.accept()
            with conn:
                conn.recv(4096)
                done.wait(5)

        thread = threading.Thread(target=stall, daemon=True)
        thread.start()
        server = self.start_wall(matrix_port=listening.getsockname()[1])
        status, _, _ = self.request(server, "GET", "/api/matrix/status")
        self.assertEqual(status, 502)
        done.set()
        thread.join(timeout=1)

    def test_legacy_entry_point_does_not_open_an_unauthenticated_listener(self):
        zmq = types.ModuleType("zmq")
        zmq.Context = lambda: self.fail("legacy entry point attempted to open a listener")
        psutil = types.ModuleType("psutil")
        psutil.process_iter = lambda *args: []
        up87 = types.ModuleType("up87")
        up87.UP87Matrix = lambda: types.SimpleNamespace(start=lambda: None)
        with patch.dict(sys.modules, {"zmq": zmq, "psutil": psutil, "up87": up87}):
            with self.assertRaises(SystemExit):
                runpy.run_path(str(ROOT / "wall-display/scripts/led/up87piper.py"), run_name="__main__")

    def _load_up87(self):
        rig = types.SimpleNamespace(frames=[], background_calls=[], drawn=[], selected=[], submitted=[],
                                    built=[], text_options=[])

        class FakeCanvas:
            def Clear(self):
                pass

            def SetImage(self, image, *args, **kwargs):
                rig.frames.append(image)

        class FakePicture:
            def __init__(self, raw, original=None):
                self.raw = raw
                self.original = original

            def copy(self):
                return FakePicture(self.raw, self)

        canvas = FakeCanvas()
        rig.matrix = types.SimpleNamespace(CreateFrameCanvas=lambda: canvas,
                                           SwapOnVSync=lambda frame: canvas, brightness=20)
        ledbase = types.ModuleType("ledbase")

        def initialize_ledbase(self, drop_privileges=True):
            self.matrix = rig.matrix
            self.drop_privileges = drop_privileges

        ledbase.LedBase = type("LedBase", (), {"__init__": initialize_ledbase})

        def drawer_class(name):
            def draw(step):
                rig.background_calls.append(step)
                rig.drawn.append((name, step))
                return FakeImage()
            def select(drawers):
                rig.selected.append((name, drawers))
            if name == "DrawerYouTube":
                return lambda: types.SimpleNamespace(draw=draw, selectChannels=select)
            return lambda: types.SimpleNamespace(draw=draw)

        def frombytes(mode, size, data):
            self.assertEqual((mode, size), ("RGB", (128, 64)))
            rig.built.append(data)
            return FakePicture(data)

        stubs = {**_fake_pil(), "ledbase": ledbase}
        stubs["PIL.Image"].frombytes = frombytes
        for module_name, class_name in (("drawerUP87", "DrawerUP87"),
                                        ("drawerYouTube", "DrawerYouTube"),
                                        ("drawerClock", "DrawerClock")):
            module = types.ModuleType(module_name)
            setattr(module, class_name, drawer_class(class_name))
            stubs[module_name] = module

        class Decorator:
            def __init__(self, text, image, literal=False, **options):
                rig.submitted.append((text, literal))
                rig.text_options.append(options)
                self.options = options
                self.loop = options.get("loop", False)
                self.remaining = 2

            def decorate(self, image):
                image.message = True
                self.remaining -= 1
                return self if self.loop or self.remaining else None

        decorator = types.ModuleType("decoratorText")
        decorator.DecoratorText = Decorator
        stubs["decoratorText"] = decorator

        def create_effect(name, image):
            rig.effects.append((name, image.raw))
            return types.SimpleNamespace(frame=lambda step: rig.effect_steps.append(step) or image.copy())

        effect = types.ModuleType("pictureEffect")
        effect.createEffect = create_effect
        stubs["pictureEffect"] = effect
        rig.effects, rig.effect_steps = [], []
        spec = importlib.util.spec_from_file_location("up87_test", ROOT / "wall-display/scripts/led/up87.py")
        rig.module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, stubs):
            spec.loader.exec_module(rig.module)
        rig.is_picture = lambda image: isinstance(image, FakePicture)

        def run_frames(count=4, on_frame=None):
            app = rig.module.UP87Matrix(control=self.control)
            self.assertFalse(app.drop_privileges)
            done = []

            def advance(seconds):
                done.append(1)
                if on_frame is not None:
                    on_frame(len(done))
                if len(done) == count:
                    app.stop()

            with patch.object(rig.module.time, "sleep", side_effect=advance):
                app.run()

        rig.run_frames = run_frames
        return rig

    def test_wall_renders_one_time_message_when_off_and_resumes_background_when_on(self):
        rig = self._load_up87()
        self.assertIn("control", inspect.signature(rig.module.UP87Matrix).parameters)
        self.control.set_enabled(False)
        self.control.enqueue("[date]")
        rig.run_frames()
        self.assertEqual(rig.background_calls, [])
        self.assertEqual(rig.submitted, [("[date]", True)])
        self.assertTrue(getattr(rig.frames[0], "message", False))
        self.assertFalse(getattr(rig.frames[-1], "message", False))
        self.control.set_enabled(True)
        self.control.enqueue("[date]")
        rig.run_frames()
        self.assertGreater(len(rig.background_calls), 0)
        self.assertEqual(rig.submitted[-1], ("[date]", True))

    def test_wall_loop_is_replaced_by_next_message_and_mode(self):
        rig = self._load_up87()
        self.control.enqueue("loop", loop=True, size=30, text_color="#010203", bar_color="#040506")
        def action(frame):
            if frame == 3:
                self.control.enqueue("next")
        rig.run_frames(count=7, on_frame=action)
        self.assertEqual(rig.submitted, [("loop", True), ("next", True)])
        rig.submitted.clear()
        self.control.enqueue("loop", loop=True)
        rig.run_frames(count=5, on_frame=lambda frame: self.control.set_enabled(True) if frame == 2 else None)
        self.assertFalse(getattr(rig.frames[-1], "message", False))

    def test_stop_interrupts_active_wall_text_and_preserves_picture(self):
        for loop in (False, True):
            with self.subTest(loop=loop):
                rig = self._load_up87()
                pixels = bytes(PICTURE_SIZE)
                self.control.show_picture(pixels, None)
                self.control.enqueue("active", loop=loop, bar_visible=False)
                def stop(frame):
                    if frame == 1:
                        self.control.enqueue("queued")
                        self.control.stop_messages()
                rig.run_frames(count=4, on_frame=stop)
                self.assertEqual(rig.submitted, [("active", True)])
                self.assertIs(rig.text_options[0]["barVisible"], False)
                self.assertTrue(getattr(rig.frames[0], "message", False))
                self.assertFalse(getattr(rig.frames[1], "message", False))
                self.assertTrue(all(rig.is_picture(frame) for frame in rig.frames))

    def test_wall_shows_picture_with_text_over_it_when_off(self):
        rig = self._load_up87()
        pixels = bytes(PICTURE_SIZE)
        self.control.set_enabled(False)
        self.control.show_picture(pixels, None)
        self.control.enqueue("hi")
        rig.run_frames()
        self.assertEqual(rig.background_calls, [])
        self.assertTrue(all(rig.is_picture(frame) for frame in rig.frames))
        self.assertEqual(rig.built, [pixels])
        self.assertTrue(getattr(rig.frames[0], "message", False))
        self.assertFalse(getattr(rig.frames[0].original, "message", False))
        self.assertFalse(getattr(rig.frames[-1], "message", False))

    def test_wall_picture_pauses_rotation_and_resumes_after_expiry(self):
        rig = self._load_up87()
        clock = [0.0]
        with patch.object(self.wall.time, "monotonic", side_effect=lambda: clock[0]):
            self.control.show_picture(bytes(PICTURE_SIZE), 1)

            def expire(frame):
                if frame == 2:
                    clock[0] = 5.0

            rig.run_frames(on_frame=expire)
        self.assertEqual([rig.is_picture(frame) for frame in rig.frames], [True, True, False, False])
        self.assertEqual(rig.background_calls, [0, 1])

    def test_wall_picture_effect_runs_from_step_zero_for_each_picture(self):
        rig = self._load_up87()
        first, second = bytes(PICTURE_SIZE), bytes([1]) * PICTURE_SIZE
        self.control.show_picture(first, None, "scan")

        def replace(frame):
            if frame == 2:
                self.control.show_picture(first, None, "shine")
            if frame == 3:
                self.control.show_picture(second, None, "shine")

        rig.run_frames(count=5, on_frame=replace)
        self.assertEqual(rig.effects, [("scan", first), ("shine", first), ("shine", second)])
        self.assertEqual(rig.effect_steps, [0, 1, 0, 0, 1])
        self.assertEqual(rig.built, [first, first, second])
        self.assertTrue(all(rig.is_picture(frame) for frame in rig.frames))

    def test_wall_returns_to_dark_after_picture_when_off(self):
        rig = self._load_up87()
        clock = [0.0]
        self.control.set_enabled(False)
        with patch.object(self.wall.time, "monotonic", side_effect=lambda: clock[0]):
            self.control.show_picture(bytes(PICTURE_SIZE), 1)

            def expire(frame):
                if frame == 2:
                    clock[0] = 5.0

            rig.run_frames(on_frame=expire)
        self.assertEqual([rig.is_picture(frame) for frame in rig.frames], [True, True, False, False])
        self.assertEqual(rig.background_calls, [])

    def test_wall_applies_brightness_changes(self):
        rig = self._load_up87()
        self.control.set_brightness(70)
        applied = []
        rig.run_frames(on_frame=lambda frame: applied.append(rig.matrix.brightness)
                       or (frame == 2 and self.control.set_brightness(30)))
        self.assertEqual(applied[0], 70)
        self.assertEqual(rig.matrix.brightness, 30)

    def test_wall_rotation_skips_disabled_drawers(self):
        rig = self._load_up87()
        self.assertEqual([name for element in rig.module.UP87Matrix.me for name in element.names],
                         list(self.wall.DRAWERS))
        for element in rig.module.UP87Matrix.me:
            element.stepCount = 0  # two frames per drawer
        self.control.set_drawers(drawers(up87=False, youtube_up87=False))
        rig.run_frames(count=6)
        self.assertEqual(rig.drawn, [("DrawerYouTube", 0), ("DrawerYouTube", 1), ("DrawerClock", 0),
                                     ("DrawerClock", 1), ("DrawerYouTube", 0), ("DrawerYouTube", 1)])
        self.assertEqual(set(name for name, _ in rig.selected), {"DrawerYouTube"})
        self.assertEqual(rig.selected[0][1], drawers(up87=False, youtube_up87=False),
                         "the YouTube drawer learns which channels are on")

    def test_wall_leaves_a_drawer_as_soon_as_it_is_disabled(self):
        rig = self._load_up87()
        for element in rig.module.UP87Matrix.me:
            element.stepCount = 0
        rig.run_frames(count=5, on_frame=lambda frame: frame == 1 and self.control.set_drawers(
            drawers(up87=False, youtube_up87=False, youtube_freizeitparks=False)))
        self.assertEqual(rig.drawn, [("DrawerUP87", 0), ("DrawerClock", 0), ("DrawerClock", 1),
                                     ("DrawerClock", 0), ("DrawerClock", 1)])

if __name__ == "__main__":
    unittest.main()