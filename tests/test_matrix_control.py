import http.client
import importlib.util
import inspect
import json
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from test_display_regressions import _fake_pil


PATH = Path(__file__).resolve().parents[1] / "matrix-display/scripts/clock/matrix_control.py"
TOKEN = "a" * 40


def load_control(test):
    test.assertTrue(PATH.exists(), "matrix control is not implemented")
    spec = importlib.util.spec_from_file_location("matrix_control_test", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TLSFixture:
    @classmethod
    def setUpClass(cls):
        cls.tls_temp = tempfile.TemporaryDirectory()
        root = Path(cls.tls_temp.name)
        cls.cert, cls.key = root / "server.crt", root / "server.key"
        cls.other_cert, other_key = root / "other.crt", root / "other.key"
        for cert, key, ip in ((cls.cert, cls.key, "127.0.0.1"),
                              (cls.other_cert, other_key, "127.0.0.2")):
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-keyout", str(key), "-out", str(cert), "-days", "1",
                            "-subj", "/CN=" + ip, "-addext", "subjectAltName=IP:" + ip],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.other_key = other_key
        cls.addClassCleanup(cls.tls_temp.cleanup)

    def https_connection(self, server, timeout=5):
        return http.client.HTTPSConnection(*server.server_address, timeout=timeout,
                                           context=ssl.create_default_context(cafile=str(self.cert)))

    def tls_socket(self, server, timeout=5):
        sock = socket.create_connection(server.server_address, timeout=timeout)
        return ssl.create_default_context(cafile=str(self.cert)).wrap_socket(
            sock, server_hostname="127.0.0.1")


class MatrixControlTests(TLSFixture, unittest.TestCase):
    def setUp(self):
        self.module = load_control(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.control = self.module.MatrixControl(self.root / "state.json")

    def start_server(self, **overrides):
        config = {"bind_address": "127.0.0.1", "port": 0, "token": TOKEN,
                  "allowed_peer": "127.0.0.1", "tls_cert": str(self.cert),
                  "tls_key": str(self.key)}
        config.update(overrides)
        path = self.root / "config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        path.chmod(0o600)
        server = self.module.start_server(self.control, path)
        self.assertIsNotNone(server)
        self.addCleanup(server.stop)
        return server

    def request(self, server, method, path, body=None, headers=None):
        conn = self.https_connection(server, timeout=3)
        self.addCleanup(conn.close)
        request_headers = {"X-Display-Token": TOKEN}
        if body is not None:
            request_headers["Content-Type"] = "application/json"
            body = json.dumps(body).encode("utf-8")
        request_headers.update(headers or {})
        conn.request(method, path, body=body, headers=request_headers)
        response = conn.getresponse()
        return response.status, json.loads(response.read())

    def test_mode_persists_across_restart(self):
        self.assertTrue(self.control.get_enabled())
        self.control.set_enabled(False)
        self.assertFalse(self.module.MatrixControl(self.root / "state.json").get_enabled())
        self.control.set_enabled(True)
        self.assertTrue(self.module.MatrixControl(self.root / "state.json").get_enabled())

    def test_stop_clears_queued_messages_and_invalidates_active_without_changing_mode(self):
        server = self.start_server()
        self.control.enqueue("active")
        self.control.enqueue("queued")
        message, _, generation = self.control.next_message_state()
        self.assertEqual(message, "active")
        self.assertEqual(self.request(server, "POST", "/message/stop", {},
                                      {"X-Display-Token": "wrong"})[0], 401)
        self.assertEqual(self.request(server, "POST", "/message/stop", {"x": 1})[0], 400)
        self.assertEqual(self.request(server, "POST", "/message/stop", {})[0], 200)
        self.assertTrue(self.control.message_stopped(generation))
        self.assertIsNone(self.control.next_message())
        self.assertTrue(self.control.get_enabled())
        self.control.enqueue("new")
        self.assertEqual(self.control.next_message_state()[0], "new")

    def test_authenticated_reset_requests_nonblocking_system_reboot(self):
        server = self.start_server()
        command = ["/usr/bin/systemctl", "reboot", "--no-block"]
        with patch("subprocess.run") as reboot:
            status, payload = self.request(server, "POST", "/reset", {})
            self.assertEqual(status, 202)
            self.assertEqual(payload, {"rebooting": True})
            reboot.assert_called_once_with(command, check=True, stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            self.assertEqual(self.request(server, "POST", "/reset", {},
                                          {"X-Display-Token": "wrong"})[0], 401)
            self.assertEqual(self.request(server, "POST", "/reset", {"enabled": False})[0], 400)
            self.assertEqual(reboot.call_count, 1, "invalid requests must not invoke reboot")
            reboot.side_effect = OSError("command unavailable")
            status, payload = self.request(server, "POST", "/reset", {})
            self.assertEqual(status, 500)
            self.assertEqual(payload, {"error": "unable to restart display"})

    def test_authenticated_shutdown_requests_nonblocking_poweroff(self):
        server = self.start_server()
        command = ["/usr/bin/systemctl", "poweroff", "--no-block"]
        with patch("subprocess.run") as poweroff:
            status, payload = self.request(server, "POST", "/shutdown", {})
            self.assertEqual(status, 202)
            self.assertEqual(payload, {"shuttingDown": True})
            poweroff.assert_called_once_with(command, check=True, stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            self.assertEqual(self.request(server, "POST", "/shutdown", {},
                                          {"X-Display-Token": "wrong"})[0], 401)
            self.assertEqual(self.request(server, "POST", "/shutdown", {"enabled": False})[0], 400)
            self.assertEqual(poweroff.call_count, 1, "invalid requests must not invoke poweroff")
            poweroff.side_effect = OSError("command unavailable")
            status, payload = self.request(server, "POST", "/shutdown", {})
            self.assertEqual(status, 500)
            self.assertEqual(payload, {"error": "unable to shut down display"})

    def test_failed_persistence_does_not_change_live_mode(self):
        with patch.object(self.module.os, "replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                self.control.set_enabled(False)
        self.assertTrue(self.control.get_enabled())

    def test_message_queue_validates_and_preserves_literal_text(self):
        for invalid in ("", "   ", "x" * 201, "bad\nline", "\ud800", "\u0085", 123):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                self.control.enqueue(invalid)
        self.assertTrue(self.control.enqueue("[date] ö <script>"))
        for _ in range(7):
            self.assertTrue(self.control.enqueue("Hello"))
        self.assertFalse(self.control.enqueue("overflow"))
        self.assertEqual(self.control.next_message(), "[date] ö <script>")
        self.assertTrue(self.control.enqueue("space freed"))

    def test_missing_or_invalid_config_does_not_start_listener(self):
        self.assertIsNone(self.module.start_server(self.control, self.root / "missing.json"))
        path = self.root / "config.json"
        path.write_text(json.dumps({"bind_address": "127.0.0.1", "port": 0,
                                    "token": "short", "allowed_peer": "127.0.0.1"}))
        path.chmod(0o600)
        self.assertIsNone(self.module.start_server(self.control, path))
        path.write_text(json.dumps({"bind_address": "127.0.0.1", "port": 0,
                                    "token": TOKEN, "allowed_peer": "127.0.0.1"}))
        path.chmod(0o644)
        self.assertIsNone(self.module.start_server(self.control, path))

    def test_matrix_requires_tls_configuration(self):
        path = self.root / "config.json"
        path.write_text(json.dumps({"bind_address": "127.0.0.1", "port": 0,
                                    "token": TOKEN, "allowed_peer": "127.0.0.1"}))
        path.chmod(0o600)
        server = self.module.start_server(self.control, path)
        if server is not None:
            server.stop()
        self.assertIsNone(server)
        path.write_text(json.dumps({"bind_address": "127.0.0.1", "port": 0,
                                    "token": TOKEN, "allowed_peer": "127.0.0.1",
                                    "tls_cert": str(self.cert), "tls_key": str(self.root / "missing.key")}))
        self.assertIsNone(self.module.start_server(self.control, path))

    def test_matrix_rejects_plain_http(self):
        server = self.start_server()
        conn = http.client.HTTPConnection(*server.server_address, timeout=5)
        self.addCleanup(conn.close)
        with self.assertRaises((OSError, http.client.HTTPException)):
            conn.request("GET", "/status", headers={"X-Display-Token": TOKEN})
            conn.getresponse()

    def test_stalled_tls_handshake_does_not_block_matrix(self):
        server = self.start_server()
        with socket.create_connection(server.server_address, timeout=5):
            status, _ = self.request(server, "GET", "/status")
        self.assertEqual(status, 200)

    def test_api_authenticates_and_changes_mode(self):
        server = self.start_server()
        status, _ = self.request(server, "POST", "/mode", {"enabled": False},
                                 {"X-Display-Token": "wrong"})
        self.assertEqual(status, 401)
        self.assertTrue(self.control.get_enabled())
        status, data = self.request(server, "POST", "/mode", {"enabled": False})
        self.assertEqual(status, 200)
        self.assertFalse(data["enabled"])
        status, data = self.request(server, "GET", "/status")
        self.assertEqual(status, 200)
        self.assertFalse(data["enabled"])

    def test_api_rejects_unapproved_peer_and_cross_origin(self):
        server = self.start_server(allowed_peer="127.0.0.2")
        status, _ = self.request(server, "GET", "/status")
        self.assertEqual(status, 403)
        server.stop()
        server = self.start_server()
        status, _ = self.request(server, "POST", "/mode", {"enabled": False},
                                 {"Origin": "http://attacker.example"})
        self.assertEqual(status, 403)
        self.assertTrue(self.control.get_enabled())

    def test_api_rejects_bad_requests_and_reports_queue_full(self):
        server = self.start_server()
        for body in ({"enabled": "false"}, {"enabled": False, "extra": 1}):
            status, _ = self.request(server, "POST", "/mode", body)
            self.assertEqual(status, 400)
        status, _ = self.request(server, "POST", "/message", {"text": "x" * 5000})
        self.assertEqual(status, 413)
        for _ in range(8):
            status, _ = self.request(server, "POST", "/message", {"text": "hi"})
            self.assertEqual(status, 202)
        status, _ = self.request(server, "POST", "/message", {"text": "hi"})
        self.assertEqual(status, 429)

    def test_message_options_and_loop_interruption(self):
        server = self.start_server()
        for body in ({"text": "hi", "loop": 1}, {"text": "hi", "invert": "yes"},
                     {"text": "hi", "size": 20}):
            self.assertEqual(self.request(server, "POST", "/message", body)[0], 400)
        body = {"text": "hi", "loop": True, "invert": True}
        self.assertEqual(self.request(server, "POST", "/message", body)[0], 202)
        self.assertEqual(self.control.next_message(), body)
        revision = self.control.mode_revision()
        self.assertFalse(self.control.loop_interrupted(revision))
        self.control.set_enabled(True)
        self.assertTrue(self.control.loop_interrupted(revision))
        revision = self.control.mode_revision()
        self.control.enqueue("next")
        self.assertTrue(self.control.loop_interrupted(revision))

    def test_partial_request_times_out_without_blocking_next_request(self):
        server = self.start_server()
        with self.tls_socket(server) as conn:
            conn.sendall(("POST /message HTTP/1.0\r\nX-Display-Token: " + TOKEN
                          + "\r\nContent-Type: application/json\r\nContent-Length: 20\r\n\r\n{").encode())
            response = conn.recv(4096)
        self.assertIn(b" 408 ", response)
        status, _ = self.request(server, "GET", "/status")
        self.assertEqual(status, 200)

    def test_malformed_json_is_rejected(self):
        server = self.start_server()
        conn = self.https_connection(server, timeout=3)
        self.addCleanup(conn.close)
        conn.request("POST", "/message", body=b"{", headers={"X-Display-Token": TOKEN,
                                                              "Content-Type": "application/json"})
        self.assertEqual(conn.getresponse().status, 400)

    def test_slow_trickled_body_cannot_hold_listener_indefinitely(self):
        server = self.start_server()
        done = threading.Event()
        sent = threading.Event()

        def trickle():
            try:
                with self.tls_socket(server, timeout=1) as conn:
                    conn.sendall(("POST /message HTTP/1.0\r\nX-Display-Token: " + TOKEN
                                  + "\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n{").encode())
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
        conn.request("GET", "/status", headers={"X-Display-Token": TOKEN})
        self.assertEqual(conn.getresponse().status, 200)
        done.set()
        thread.join(timeout=1)

    def test_pacman_renders_message_once_and_respects_disabled_mode(self):
        frames = []

        class Draw:
            def text(self, position, text, *args, **kwargs):
                frames[-1].append(text)
                frames[-1].append(kwargs.get("fill"))

            def rectangle(self, coords, **kwargs):
                frames[-1].append(kwargs.get("fill"))

            def textlength(self, text, font=None):
                return len(text) * 2

        class Canvas:
            def __enter__(self):
                frames.append([])
                return Draw()

            def __exit__(self, *args):
                pass

        serial = types.ModuleType("luma.core.interface.serial")
        serial.spi = lambda **kwargs: object()
        serial.noop = lambda: object()
        device = types.ModuleType("luma.led_matrix.device")
        device.max7219 = lambda *args, **kwargs: types.SimpleNamespace(
            width=8, contrast=lambda value: None)
        render = types.ModuleType("luma.core.render")
        render.canvas = lambda device: Canvas()
        stubs = {**_fake_pil(), "luma": types.ModuleType("luma"),
                 "luma.core": types.ModuleType("luma.core"),
                 "luma.core.interface": types.ModuleType("luma.core.interface"),
                 "luma.core.interface.serial": serial, "luma.core.render": render,
                 "luma.led_matrix": types.ModuleType("luma.led_matrix"),
                 "luma.led_matrix.device": device}
        spec = importlib.util.spec_from_file_location("pac_test", PATH.parent / "Pac.py")
        pac_module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, stubs):
            spec.loader.exec_module(pac_module)
        self.assertIn("control", inspect.signature(pac_module.PacMan).parameters)
        self.control.set_enabled(False)
        self.control.enqueue("Hi")
        pac = pac_module.PacMan(control=self.control)
        calls = []

        def finish_after_frames(seconds):
            calls.append(seconds)
            if len(calls) == 30:
                pac.close()

        with patch.object(pac, "_PacMan__DrawScene") as scene:
            with patch.object(pac_module.time, "sleep", side_effect=finish_after_frames):
                pac.run()
        self.assertGreater(sum("Hi" in frame for frame in frames), 0)
        self.assertEqual(frames[-1], [])
        scene.assert_not_called()
        frames.clear()
        calls.clear()
        self.control.set_enabled(True)
        self.control.enqueue("Hi")
        pac = pac_module.PacMan(control=self.control)
        with patch.object(pac, "_PacMan__DrawScene") as scene:
            with patch.object(pac_module.time, "sleep", side_effect=finish_after_frames):
                pac.run()
        self.assertGreater(sum("Hi" in frame for frame in frames), 0)
        self.assertGreater(scene.call_count, 0)
        frames.clear()
        calls.clear()
        self.control.enqueue("Loop", loop=True, invert=True)
        pac = pac_module.PacMan(control=self.control)
        with patch.object(pac, "_PacMan__DrawScene") as scene:
            with patch.object(pac_module.time, "sleep", side_effect=finish_after_frames):
                pac.run()
        self.assertEqual(len([frame for frame in frames if "Loop" in frame]), 30)
        self.assertEqual(frames[0], ["white", "Loop", "black"])
        for looping in (False, True):
            frames.clear()
            self.control.enqueue("stop me", loop=looping)
            pac = pac_module.PacMan(control=self.control)
            count = []
            def stop_after_one(seconds):
                count.append(1)
                if len(count) == 1:
                    self.control.enqueue("discard")
                    self.control.stop_messages()
                if len(count) == 3:
                    pac.close()
            with patch.object(pac, "_PacMan__DrawScene") as scene:
                with patch.object(pac_module.time, "sleep", side_effect=stop_after_one):
                    pac.run()
            self.assertEqual(sum("stop me" in frame for frame in frames), 1)
            self.assertFalse(any("discard" in frame for frame in frames))
            self.assertEqual(scene.call_count, 2)
        frames.clear()
        self.control.enqueue("Loop", loop=True)
        self.control.set_enabled(False)
        pac = pac_module.PacMan(control=self.control)
        calls.clear()
        def stop_loop(seconds):
            calls.append(seconds)
            if len(calls) == 3:
                self.control.set_enabled(False)
            if len(calls) == 6:
                pac.close()
        with patch.object(pac_module.time, "sleep", side_effect=stop_loop):
            pac.run()
        self.assertIn("Loop", frames[2])
        self.assertEqual(frames[-1], [])


if __name__ == "__main__":
    unittest.main()