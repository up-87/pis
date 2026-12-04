import hmac
import ipaddress
import json
import os
import queue
import re
import socket
import ssl
import stat
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


MAX_BODY = 4096


class MatrixControl:
    def __init__(self, state_path, queue_size=8):
        self.state_path = Path(state_path)
        self.lock = threading.Lock()
        self.messages = queue.Queue(maxsize=queue_size)
        self.revision = 0
        self.message_generation = 0
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = {"enabled": True}
        if not isinstance(state, dict) or type(state.get("enabled")) is not bool:
            raise ValueError("invalid display mode state")
        self.enabled = state["enabled"]

    def get_enabled(self):
        with self.lock:
            return self.enabled

    def set_enabled(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        with self.lock:
            self.state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=".mode-", dir=str(self.state_path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    json.dump({"enabled": enabled}, file)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(name, self.state_path)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
            self.enabled = enabled
            self.revision += 1

    def enqueue(self, text, **options):
        if (not isinstance(text, str) or not text.strip() or len(text) > 200
                or not text.isprintable()):
            raise ValueError("text must be 1 to 200 printable characters")
        if (set(options) - {"loop", "invert"}
                or any(type(value) is not bool for value in options.values())):
            raise ValueError("invalid message options")
        with self.lock:
            try:
                self.messages.put_nowait(dict(text=text, **options) if options else text)
                return True
            except queue.Full:
                return False

    def next_message(self):
        return self.next_message_state()[0]

    def next_message_state(self):
        with self.lock:
            try:
                message = self.messages.get_nowait()
            except queue.Empty:
                message = None
            return message, self.revision, self.message_generation

    def stop_messages(self):
        with self.lock:
            self.message_generation += 1
            while not self.messages.empty():
                self.messages.get_nowait()

    def message_stopped(self, generation):
        with self.lock:
            return generation != self.message_generation

    def mode_revision(self):
        with self.lock:
            return self.revision

    def loop_interrupted(self, revision):
        with self.lock:
            return self.revision != revision or not self.messages.empty()


def _read_config(path):
    try:
        path = Path(path)
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077
                or info.st_uid != os.geteuid()):
            return None
        config = json.loads(path.read_text(encoding="utf-8"))
        bind = str(ipaddress.IPv4Address(config["bind_address"]))
        peer = str(ipaddress.IPv4Address(config["allowed_peer"]))
        port = config["port"]
        token = config["token"]
        tls_cert = config["tls_cert"]
        tls_key = config["tls_key"]
        if (bind == "0.0.0.0" or type(port) is not int or not 0 <= port <= 65535
                or not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32,128}", token)
                or not isinstance(tls_cert, str) or not tls_cert
                or not isinstance(tls_key, str) or not tls_key):
            return None
        return {"bind_address": bind, "allowed_peer": peer, "port": port, "token": token,
                "tls_cert": tls_cert, "tls_key": tls_key}
    except (OSError, ValueError, KeyError, TypeError):
        return None


class _Server(HTTPServer):
    def __init__(self, address, control, config, tls_context):
        super().__init__(address, _Handler)
        self.control = control
        self.config = config
        self.tls_context = tls_context
        self.deadlines = {}
        self.thread = threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self.thread.start()
        self.stopped = False

    def get_request(self):
        sock, address = super().get_request()
        try:
            sock.settimeout(2)
            sock = self.tls_context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
            timer = threading.Timer(3, self._abort_request, args=(sock,))
            timer.daemon = True
            self.deadlines[sock] = timer
            timer.start()
            sock.do_handshake()
        except OSError:
            timer = self.deadlines.pop(sock, None)
            if timer is not None:
                timer.cancel()
            sock.close()
            raise
        return sock, address

    @staticmethod
    def _abort_request(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def shutdown_request(self, request):
        timer = self.deadlines.pop(request, None)
        if timer is not None:
            timer.cancel()
        super().shutdown_request(request)

    def stop(self):
        if not self.stopped:
            self.stopped = True
            self.shutdown()
            self.server_close()
            self.thread.join()


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _reply(self, status, value):
        data = json.dumps(value).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass

    def _authorized(self):
        if self.client_address[0] != self.server.config["allowed_peer"] or self.headers.get("Origin"):
            self._reply(403, {"error": "forbidden"})
            return False
        token = self.headers.get("X-Display-Token", "")
        if not hmac.compare_digest(token.encode("utf-8"), self.server.config["token"].encode("ascii")):
            self._reply(401, {"error": "unauthorized"})
            return False
        return True

    def do_GET(self):
        if not self._authorized():
            return
        if self.path == "/status":
            self._reply(200, {"enabled": self.server.control.get_enabled()})
        else:
            self._reply(404, {"error": "not found"})

    def do_POST(self):
        if not self._authorized():
            return
        try:
            if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
                raise ValueError("content type")
            length = int(self.headers.get("Content-Length", ""))
            if length < 0:
                raise ValueError("content length")
            if length > MAX_BODY:
                self._reply(413, {"error": "request too large"})
                return
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("invalid body")
            if self.path == "/mode" and set(body) == {"enabled"}:
                self.server.control.set_enabled(body["enabled"])
                self._reply(200, {"enabled": self.server.control.get_enabled()})
            elif self.path == "/message" and "text" in body:
                options = {key: value for key, value in body.items() if key != "text"}
                if self.server.control.enqueue(body["text"], **options):
                    self._reply(202, {"queued": True})
                else:
                    self._reply(429, {"error": "message queue full"})
            elif self.path == "/message/stop" and not body:
                self.server.control.stop_messages()
                self._reply(200, {"stopped": True})
            elif self.path == "/reset" and not body:
                try:
                    subprocess.run(["/usr/bin/systemctl", "reboot", "--no-block"], check=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=5)
                except (OSError, subprocess.SubprocessError):
                    self._reply(500, {"error": "unable to restart display"})
                else:
                    self._reply(202, {"rebooting": True})
            elif self.path == "/shutdown" and not body:
                try:
                    subprocess.run(["/usr/bin/systemctl", "poweroff", "--no-block"], check=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=5)
                except (OSError, subprocess.SubprocessError):
                    self._reply(500, {"error": "unable to shut down display"})
                else:
                    self._reply(202, {"shuttingDown": True})
            else:
                raise ValueError("invalid request")
        except (ValueError, UnicodeError):
            self._reply(400, {"error": "invalid request"})
        except socket.timeout:
            self._reply(408, {"error": "request timed out"})
        except OSError:
            self._reply(500, {"error": "unable to save mode"})


def start_server(control, config_path):
    config = _read_config(config_path)
    if config is None:
        return None
    try:
        tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls_context.load_cert_chain(config["tls_cert"], config["tls_key"])
    except (OSError, ValueError):
        return None
    return _Server((config["bind_address"], config["port"]), control, config, tls_context)