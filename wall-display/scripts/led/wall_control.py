import base64
import http.client
import ipaddress
import json
import os
import queue
import re
import secrets
import socket
import ssl
import stat
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


MAX_BODY = 4096
MAX_PICTURE_BODY = 40960
MAX_VIDEO_BODY = 4456448
PICTURE_BYTES = 128 * 64 * 3
DEFAULT_BRIGHTNESS = 20
MAX_PICTURE_SECONDS = 86400
# Names match pictureEffect.EFFECTS, which renders them on the wall.
PICTURE_EFFECTS = ("none", "scan", "shine", "glitch")


GALLERY_LIMIT = 50
CLIP_MAX_BYTES = 3145728
CLIP_LIMIT = 20
CLIP_TOTAL_BYTES = 41943040
EBML_MAGIC = b"\x1a\x45\xdf\xa3"
YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com")
_ID = re.compile(r"[0-9a-f]{16}")
_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")


class GalleryFull(Exception):
    pass


def check_picture(pixels, seconds, effect="none"):
    if type(pixels) is not bytes or len(pixels) != PICTURE_BYTES:
        raise ValueError("picture must be 128x64 RGB bytes")
    if seconds is not None and (type(seconds) is not int
                                or not 1 <= seconds <= MAX_PICTURE_SECONDS):
        raise ValueError("seconds must be an integer from 1 to 86400 or null")
    if not isinstance(effect, str) or effect not in PICTURE_EFFECTS:
        raise ValueError("unknown picture effect")


def check_clip(clip):
    if (type(clip) is not bytes or len(clip) <= len(EBML_MAGIC) or len(clip) > CLIP_MAX_BYTES
            or not clip.startswith(EBML_MAGIC)):
        raise ValueError("clip must be a Matroska file of at most 3 MiB")


def parse_youtube_id(url):
    if not isinstance(url, str) or len(url) > 2048:
        raise ValueError("not a YouTube link")
    parts = urlsplit(url.strip())
    if (parts.scheme != "https" or parts.username is not None or parts.password is not None
            or parts.port is not None or parts.fragment):
        raise ValueError("not a YouTube link")
    if parts.hostname == "youtu.be":
        candidate = parts.path[1:]
    elif parts.hostname in YOUTUBE_HOSTS and parts.path == "/watch":
        values = parse_qs(parts.query).get("v", [])
        candidate = values[0] if len(values) == 1 else ""
    elif parts.hostname in YOUTUBE_HOSTS and parts.path.startswith("/shorts/"):
        candidate = parts.path[len("/shorts/"):]
    else:
        raise ValueError("not a YouTube link")
    if not _YOUTUBE_ID.fullmatch(candidate):
        raise ValueError("not a YouTube link")
    return candidate


YTDLP = "/usr/local/bin/yt-dlp"
YTDLP_FORMAT = "bv*[height<=360][vcodec^=avc1]/bv*[height<=360]/worst[height>=144]"
YOUTUBE_ERROR = "YouTube link could not be played"


def resolve_youtube(video_id, runner=subprocess.run):
    if not isinstance(video_id, str) or not _YOUTUBE_ID.fullmatch(video_id):
        raise ValueError("invalid YouTube id")
    argv = [YTDLP, "--no-config", "--no-playlist", "--no-cache-dir", "-g", "-f", YTDLP_FORMAT,
            "--", "https://www.youtube.com/watch?v=" + video_id]
    try:
        result = runner(argv, user="daemon", group="daemon", timeout=30, cwd="/",
                        env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin"},
                        stdin=subprocess.DEVNULL, capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        raise ValueError("yt-dlp failed")
    lines = result.stdout.splitlines() if result.returncode == 0 else []
    if not lines or not lines[0].startswith("https://"):
        raise ValueError("yt-dlp failed")
    return lines[0]


class VideoRequest:
    def __init__(self, token, target, loop, source, forced_format, delete_after):
        self.token = token
        self.target = target
        self.loop = loop
        self.source = source
        self.forced_format = forced_format
        self.delete_after = delete_after
        self.started = False


def _valid_brightness(value):
    return type(value) is int and 1 <= value <= 100


# Rotation items the page switches: one per drawer, the YouTube drawer split
# per channel (keys as in drawerYouTube.py's channel list).
DRAWERS = ("up87", "youtube_up87", "youtube_freizeitparks", "clock")


def _valid_drawers(value):
    # Every drawer named, booleans only, and at least one left on.
    return (isinstance(value, dict) and set(value) == set(DRAWERS)
            and all(type(on) is bool for on in value.values()) and any(value.values()))


class WallControl:
    def __init__(self, state_path, gallery_dir=None, queue_size=8, clip_dir=None,
                 temp_dir=None, video_gid=None, youtube_resolver=None):
        self.state_path = Path(state_path)
        self.gallery_dir = (Path(gallery_dir) if gallery_dir is not None
                            else self.state_path.parent / "wall-gallery")
        self.clip_dir = (Path(clip_dir) if clip_dir is not None
                         else self.state_path.parent / "wall-clips")
        self.temp_dir = (Path(temp_dir) if temp_dir is not None
                         else self.state_path.parent / "wall-video-tmp")
        self.video_gid = video_gid
        self.youtube_resolver = youtube_resolver or resolve_youtube
        self.video = None
        self.video_requests = {}
        self.video_token = 0
        self.youtube_pending = None
        self.last_video_error = None
        self.resolver_thread = None
        self.lock = threading.Lock()
        self.gallery_lock = threading.Lock()  # disk IO stays off the display loop's lock
        self.messages = queue.Queue(maxsize=queue_size)
        self.revision = 0
        self.message_generation = 0
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = {"enabled": True}
        if not isinstance(state, dict) or type(state.get("enabled")) is not bool:
            raise ValueError("invalid display mode state")
        brightness = state.get("brightness", DEFAULT_BRIGHTNESS)
        if not _valid_brightness(brightness):
            raise ValueError("invalid display brightness state")
        drawers = state.get("drawers", dict.fromkeys(DRAWERS, True))
        if not _valid_drawers(drawers):
            raise ValueError("invalid display drawers state")
        self.enabled = state["enabled"]
        self.brightness = brightness
        self.drawers = drawers
        self.picture = None
        self.picture_effect = "none"
        self.picture_deadline = None

    def _write_state(self, enabled, brightness, drawers):
        self.state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".mode-", dir=str(self.state_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump({"enabled": enabled, "brightness": brightness, "drawers": drawers}, file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(name, self.state_path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def get_enabled(self):
        with self.lock:
            return self.enabled

    def set_enabled(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        with self.lock:
            self._write_state(enabled, self.brightness, self.drawers)
            self.enabled = enabled
            self.revision += 1
            self.picture = None
            self.picture_deadline = None
            self._end_video()

    def get_brightness(self):
        with self.lock:
            return self.brightness

    def set_brightness(self, brightness):
        if not _valid_brightness(brightness):
            raise ValueError("brightness must be an integer from 1 to 100")
        with self.lock:
            self._write_state(self.enabled, brightness, self.drawers)
            self.brightness = brightness

    def get_drawers(self):
        with self.lock:
            return dict(self.drawers)

    def set_drawers(self, drawers):
        if not _valid_drawers(drawers):
            raise ValueError("drawers must name every rotation item as a boolean with one on")
        drawers = dict(drawers)
        with self.lock:
            self._write_state(self.enabled, self.brightness, drawers)
            self.drawers = drawers

    def show_picture(self, pixels, seconds, effect="none"):
        check_picture(pixels, seconds, effect)
        with self.lock:
            self._end_video()
            self.picture = pixels
            self.picture_effect = effect
            self.picture_deadline = None if seconds is None else time.monotonic() + seconds

    def current_picture(self):
        return self.current_picture_state()[0]

    def current_picture_state(self):
        with self.lock:
            if self.picture_deadline is not None and time.monotonic() >= self.picture_deadline:
                self.picture = None
                self.picture_deadline = None
            if self.picture is None:
                return None, "none"
            return self.picture, self.picture_effect

    def _gallery_path(self, picture_id):
        if not isinstance(picture_id, str) or not re.fullmatch(r"[0-9a-f]{16}", picture_id):
            raise KeyError(picture_id)
        return self.gallery_dir / (picture_id + ".rgb")

    def _picture_entries(self):
        self.gallery_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        entries = []
        for path in self.gallery_dir.iterdir():
            if path.suffix != ".rgb" or not _ID.fullmatch(path.stem):
                continue
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_size == PICTURE_BYTES:
                entries.append((info.st_mtime, path.stem))
        return entries

    def _gallery_entries(self):
        return [picture_id for _, picture_id in sorted(self._picture_entries(), reverse=True)]

    def _clip_entries(self):
        entries = []
        if not self.clip_dir.is_dir():
            return entries
        for path in self.clip_dir.iterdir():
            if path.suffix != ".mkv" or not _ID.fullmatch(path.stem):
                continue
            info = path.lstat()
            if stat.S_ISREG(info.st_mode):
                entries.append((info.st_mtime, path.stem, info.st_size))
        return entries

    def gallery_list(self):
        with self.gallery_lock:
            return self._gallery_entries()

    def gallery_items(self):
        with self.gallery_lock:
            items = [(mtime, item_id, "picture") for mtime, item_id in self._picture_entries()]
            items += [(mtime, item_id, "clip") for mtime, item_id, _ in self._clip_entries()]
        items.sort(reverse=True)
        return [{"id": item_id, "type": kind} for _, item_id, kind in items]

    def gallery_load(self, picture_id):
        path = self._gallery_path(picture_id)
        with self.gallery_lock:
            try:
                info = path.lstat()
            except FileNotFoundError:
                path = self.clip_dir / (picture_id + ".rgb")
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    raise KeyError(picture_id)
            if not stat.S_ISREG(info.st_mode) or info.st_size != PICTURE_BYTES:
                raise KeyError(picture_id)
            pixels = path.read_bytes()
        if len(pixels) != PICTURE_BYTES:
            raise KeyError(picture_id)
        return pixels

    def gallery_save(self, pixels):
        if type(pixels) is not bytes or len(pixels) != PICTURE_BYTES:
            raise ValueError("picture must be 128x64 RGB bytes")
        with self.gallery_lock:
            if len(self._gallery_entries()) >= GALLERY_LIMIT:
                raise GalleryFull()
            picture_id = secrets.token_hex(8)
            fd, name = tempfile.mkstemp(prefix=".pic-", dir=str(self.gallery_dir))
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "wb") as file:
                    file.write(pixels)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(name, self.gallery_dir / (picture_id + ".rgb"))
            finally:
                if os.path.exists(name):
                    os.unlink(name)
            return picture_id

    def gallery_delete(self, picture_id):
        path = self._gallery_path(picture_id)
        with self.gallery_lock:
            try:
                path.unlink()
                return
            except FileNotFoundError:
                pass
            try:
                (self.clip_dir / (picture_id + ".mkv")).unlink()
            except FileNotFoundError:
                raise KeyError(picture_id)
            try:
                (self.clip_dir / (picture_id + ".rgb")).unlink()
            except FileNotFoundError:
                pass

    def _group(self):
        if self.video_gid is None:
            import grp
            self.video_gid = grp.getgrnam("daemon").gr_gid
        return self.video_gid

    def _video_dir(self, directory):
        directory.mkdir(mode=0o750, parents=True, exist_ok=True)
        os.chmod(str(directory), 0o750)
        os.chown(str(directory), -1, self._group())

    def _write_video_file(self, directory, prefix, data, final_name=None):
        self._video_dir(directory)
        fd, name = tempfile.mkstemp(prefix=prefix, suffix=".mkv", dir=str(directory))
        try:
            os.fchmod(fd, 0o640)
            os.fchown(fd, -1, self._group())
            with os.fdopen(fd, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            if final_name is None:
                return Path(name)
            os.replace(name, str(directory / final_name))
            return directory / final_name
        finally:
            if final_name is not None and os.path.exists(name):
                os.unlink(name)

    def clip_save(self, clip, thumb):
        check_clip(clip)
        if type(thumb) is not bytes or len(thumb) != PICTURE_BYTES:
            raise ValueError("thumbnail must be 128x64 RGB bytes")
        with self.gallery_lock:
            entries = self._clip_entries()
            if (len(entries) >= CLIP_LIMIT
                    or sum(size for _, _, size in entries) + len(clip) > CLIP_TOTAL_BYTES):
                raise GalleryFull()
            clip_id = secrets.token_hex(8)
            self._write_video_file(self.clip_dir, ".clip-", thumb, clip_id + ".rgb")
            self._write_video_file(self.clip_dir, ".clip-", clip, clip_id + ".mkv")
            return clip_id

    def clip_path(self, clip_id):
        if not isinstance(clip_id, str) or not _ID.fullmatch(clip_id):
            raise KeyError(clip_id)
        path = self.clip_dir / (clip_id + ".mkv")
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                raise KeyError(clip_id)
        except FileNotFoundError:
            raise KeyError(clip_id)
        return path

    def clip_temp(self, clip):
        check_clip(clip)
        return self._write_video_file(self.temp_dir, "clip-", clip)

    def clean_temp(self):
        if not self.temp_dir.is_dir():
            return
        for path in self.temp_dir.iterdir():
            if path.is_file() or path.is_symlink():
                path.unlink()

    def _end_video(self):
        # Caller holds self.lock. A request the display never picked up is
        # dropped here; a started one is cleaned up by video_ended().
        self.youtube_pending = None
        self.last_video_error = None
        request, self.video = self.video, None
        if request is not None and not request.started:
            self.video_requests.pop(request.token, None)
            self._remove_temp(request)

    @staticmethod
    def _remove_temp(request):
        if request.delete_after:
            try:
                os.unlink(request.target)
            except FileNotFoundError:
                pass

    def _start_video(self, target, loop, source, forced_format, delete_after):
        with self.lock:
            self._end_video()
            self.picture = None
            self.picture_deadline = None
            self.video_token += 1
            request = VideoRequest(self.video_token, str(target), loop, source,
                                   forced_format, delete_after)
            self.video = request
            self.video_requests[request.token] = request

    def play_clip_bytes(self, clip, loop):
        if type(loop) is not bool:
            raise ValueError("loop must be a boolean")
        path = self.clip_temp(clip)
        self._start_video(path, loop, "clip", "matroska", True)

    def play_clip(self, clip_id, loop):
        if type(loop) is not bool:
            raise ValueError("loop must be a boolean")
        self._start_video(self.clip_path(clip_id), loop, "clip", "matroska", False)

    def play_youtube(self, url, loop):
        if type(loop) is not bool:
            raise ValueError("loop must be a boolean")
        video_id = parse_youtube_id(url)
        with self.lock:
            self._end_video()
            self.picture = None
            self.picture_deadline = None
            self.video_token += 1
            token = self.video_token
            self.youtube_pending = (token, loop)
        thread = threading.Thread(target=self._resolve, args=(token, video_id, loop), daemon=True)
        self.resolver_thread = thread
        thread.start()

    def _resolve(self, token, video_id, loop):
        try:
            url = self.youtube_resolver(video_id)
        except Exception:
            url = None
        with self.lock:
            if self.youtube_pending is None or self.youtube_pending[0] != token:
                return
            self.youtube_pending = None
            if url is None:
                self.last_video_error = YOUTUBE_ERROR
                return
            request = VideoRequest(token, url, loop, "youtube", None, False)
            self.video = request
            self.video_requests[token] = request

    def current_video(self):
        with self.lock:
            if self.video is not None:
                self.video.started = True
            return self.video

    def video_should_stop(self, token):
        with self.lock:
            return (self.video is None or self.video.token != token
                    or (self.video.loop and not self.messages.empty()))

    def video_ended(self, token, error=None):
        with self.lock:
            request = self.video_requests.pop(token, None)
            if request is None:
                return
            if self.video is request:
                self.video = None
                self.last_video_error = error
            self._remove_temp(request)

    def stop_video(self):
        with self.lock:
            self._end_video()

    def video_status(self):
        with self.lock:
            if self.video is not None:
                return {"state": "playing", "loop": self.video.loop, "source": self.video.source}
            if self.youtube_pending is not None:
                return {"state": "starting", "loop": self.youtube_pending[1], "source": "youtube"}
            return None

    def video_error(self):
        with self.lock:
            return self.last_video_error

    def enqueue(self, text, **options):
        if (not isinstance(text, str) or not text.strip() or len(text) > 200
                or not text.isprintable()):
            raise ValueError("text must be 1 to 200 printable characters")
        if (set(options) - {"loop", "size", "text_color", "bar_color", "bar_visible"}
                or ("loop" in options and type(options["loop"]) is not bool)
                or ("bar_visible" in options and type(options["bar_visible"]) is not bool)
                or ("size" in options and (type(options["size"]) is not int or not 15 <= options["size"] <= 48))
                or any(not isinstance(options[key], str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", options[key])
                       for key in ("text_color", "bar_color") if key in options)):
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
            message = None
            if self.video is None or self.video.loop:
                try:
                    message = self.messages.get_nowait()
                except queue.Empty:
                    pass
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
        port = config["port"]
        hosts = config["allowed_hosts"]
        matrix_token = config["matrix_token"]
        tls_cert = config["tls_cert"]
        tls_key = config["tls_key"]
        matrix_ca = config["matrix_ca"]
        matrix = urlsplit(config["matrix_url"])
        matrix_ip = str(ipaddress.IPv4Address(matrix.hostname))
        if (bind == "0.0.0.0" or type(port) is not int or not 0 <= port <= 65535
                or not isinstance(hosts, list) or not hosts
                or any(not isinstance(host, str) or not re.fullmatch(r"[a-zA-Z0-9.-]+", host) for host in hosts)
                or not isinstance(matrix_token, str) or not re.fullmatch(r"[0-9a-f]{32,128}", matrix_token)
                or any(not isinstance(value, str) or not value for value in (tls_cert, tls_key, matrix_ca))
                or matrix.scheme != "https" or not matrix.port
                or matrix.username or matrix.password or matrix.path not in ("", "/")
                or matrix.query or matrix.fragment):
            return None
        return {"bind_address": bind, "port": port, "allowed_hosts": [host.lower() for host in hosts],
                "matrix_token": matrix_token, "matrix_ip": matrix_ip, "matrix_port": matrix.port,
                "tls_cert": tls_cert, "tls_key": tls_key, "matrix_ca": matrix_ca}
    except (OSError, ValueError, KeyError, TypeError):
        return None


class _Server(HTTPServer):
    def __init__(self, address, control, config, tls_context, matrix_context):
        super().__init__(address, _Handler)
        self.control = control
        self.config = config
        self.tls_context = tls_context
        self.matrix_context = matrix_context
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

    def _send(self, status, data, content_type="application/json"):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass

    def _reply(self, status, value):
        self._send(status, json.dumps(value).encode("utf-8"))

    def _valid_host_and_origin(self):
        host = self.headers.get("Host", "")
        try:
            parsed = urlsplit("//" + host)
            valid = (parsed.hostname in self.server.config["allowed_hosts"]
                     and parsed.port == self.server.server_address[1]
                     and not parsed.username and not parsed.password and not parsed.path
                     and not parsed.query and not parsed.fragment)
        except ValueError:
            valid = False
        origin = self.headers.get("Origin")
        if not valid or (origin is not None and origin != "https://" + host):
            self._reply(403, {"error": "forbidden"})
            return False
        return True

    def _forward(self, method, action, body=None):
        config = self.server.config
        connection = http.client.HTTPSConnection(config["matrix_ip"], config["matrix_port"], timeout=2,
                                                 context=self.server.matrix_context)
        headers = {"X-Display-Token": config["matrix_token"]}
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body).encode("utf-8")
        try:
            connection.request(method, "/" + action, body=body, headers=headers)
            response = connection.getresponse()
            data = response.read(MAX_BODY + 1)
            if len(data) > MAX_BODY:
                raise ValueError("oversized response")
            result = json.loads(data.decode("utf-8"))
            if response.status not in (200, 202, 400, 429, 500):
                raise ValueError("matrix request failed")
            self._reply(response.status, result)
        except (OSError, ValueError, http.client.HTTPException):
            self._reply(502, {"error": "matrix unavailable"})
        finally:
            connection.close()

    def do_GET(self):
        if not self._valid_host_and_origin():
            return
        if self.path == "/":
            page = Path(__file__).with_name("control.html").read_bytes()
            self._send(200, page, "text/html; charset=utf-8")
        elif self.path in ("/image-crop.js", "/video-encode.js"):
            script = Path(__file__).with_name(self.path[1:]).read_bytes()
            self._send(200, script, "text/javascript; charset=utf-8")
        elif self.path == "/api/wall/status":
            control = self.server.control
            self._reply(200, {"enabled": control.get_enabled(), "brightness": control.get_brightness(),
                              "drawers": control.get_drawers(),
                              "video": control.video_status(), "videoError": control.video_error()})
        elif self.path == "/api/wall/gallery":
            control = self.server.control
            self._reply(200, {"pictures": control.gallery_list(), "items": control.gallery_items()})
        elif re.fullmatch(r"/api/wall/gallery/[0-9a-f]{16}", self.path):
            try:
                pixels = self.server.control.gallery_load(self.path.rsplit("/", 1)[1])
            except KeyError:
                self._reply(404, {"error": "not found"})
                return
            self._reply(200, {"pixels": base64.b64encode(pixels).decode("ascii")})
        elif self.path == "/api/matrix/status":
            self._forward("GET", "status")
        else:
            self._reply(404, {"error": "not found"})

    def do_POST(self):
        if not self._valid_host_and_origin():
            return
        paths = {"/api/wall/mode": ("wall", "mode"), "/api/wall/message": ("wall", "message"),
                 "/api/wall/picture": ("wall", "picture"), "/api/wall/brightness": ("wall", "brightness"),
                 "/api/wall/drawers": ("wall", "drawers"),
                 "/api/wall/gallery/delete": ("wall", "gallery_delete"),
                 "/api/wall/video": ("wall", "video"), "/api/wall/video/stop": ("wall", "video_stop"),
                 "/api/matrix/mode": ("matrix", "mode"), "/api/matrix/message": ("matrix", "message"),
                 "/api/wall/message/stop": ("wall", "message/stop"),
                 "/api/matrix/message/stop": ("matrix", "message/stop"),
                 "/api/wall/reset": ("wall", "reset"), "/api/matrix/reset": ("matrix", "reset"),
                 "/api/wall/shutdown": ("wall", "shutdown"), "/api/matrix/shutdown": ("matrix", "shutdown")}
        if self.path not in paths:
            self._reply(404, {"error": "not found"})
            return
        target, action = paths[self.path]
        try:
            if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
                raise ValueError("content type")
            length = int(self.headers.get("Content-Length", ""))
            if length < 0:
                raise ValueError("content length")
            limits = {"picture": MAX_PICTURE_BODY, "video": MAX_VIDEO_BODY}
            if length > limits.get(action, MAX_BODY):
                self._reply(413, {"error": "request too large"})
                return
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("invalid body")
            if action == "mode" and (set(body) != {"enabled"} or type(body["enabled"]) is not bool):
                raise ValueError("invalid mode")
            if action == "message" and ("text" not in body or set(body) -
                    ({"text", "loop", "invert"} if target == "matrix" else
                     {"text", "loop", "size", "text_color", "bar_color", "bar_visible"})):
                raise ValueError("invalid message")
            if action in ("message/stop", "reset", "shutdown") and body:
                raise ValueError("invalid request")
            if target == "matrix":
                self._forward("POST", action, body)
            elif action == "mode":
                self.server.control.set_enabled(body["enabled"])
                self._reply(200, {"enabled": self.server.control.get_enabled()})
            elif action == "message":
                options = {key: value for key, value in body.items() if key != "text"}
                if self.server.control.enqueue(body["text"], **options):
                    self._reply(202, {"queued": True})
                else:
                    self._reply(429, {"error": "message queue full"})
            elif action == "message/stop":
                self.server.control.stop_messages()
                self._reply(200, {"stopped": True})
            elif action == "reset":
                try:
                    subprocess.run(["/usr/bin/systemctl", "reboot", "--no-block"], check=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=5)
                except (OSError, subprocess.SubprocessError):
                    self._reply(500, {"error": "unable to restart display"})
                else:
                    self._reply(202, {"rebooting": True})
            elif action == "shutdown":
                try:
                    subprocess.run(["/usr/bin/systemctl", "poweroff", "--no-block"], check=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=5)
                except (OSError, subprocess.SubprocessError):
                    self._reply(500, {"error": "unable to shut down display"})
                else:
                    self._reply(202, {"shuttingDown": True})
            elif action == "brightness":
                if set(body) != {"brightness"}:
                    raise ValueError("invalid brightness")
                self.server.control.set_brightness(body["brightness"])
                self._reply(200, {"brightness": self.server.control.get_brightness()})
            elif action == "drawers":
                if set(body) != {"drawers"}:
                    raise ValueError("invalid drawers")
                self.server.control.set_drawers(body["drawers"])
                self._reply(200, {"drawers": self.server.control.get_drawers()})
            elif action == "picture":
                self._post_picture(body)
            elif action == "video":
                self._post_video(body)
            elif action == "video_stop":
                if body:
                    raise ValueError("invalid stop")
                self.server.control.stop_video()
                self._reply(200, {"video": None})
            else:
                if set(body) != {"id"}:
                    raise ValueError("invalid delete")
                try:
                    self.server.control.gallery_delete(body["id"])
                except KeyError:
                    self._reply(404, {"error": "not found"})
                    return
                self._reply(200, {"deleted": True})
        except (ValueError, UnicodeError, KeyError):
            self._reply(400, {"error": "invalid request"})
        except socket.timeout:
            self._reply(408, {"error": "request timed out"})
        except OSError:
            self._reply(500, {"error": "unable to save"})

    def _post_picture(self, body):
        control = self.server.control
        seconds = body.get("seconds")
        effect = body.get("effect", "none")
        fields = set(body) - {"effect"}
        if fields == {"pixels", "seconds", "save"}:
            if not isinstance(body["pixels"], str) or type(body["save"]) is not bool:
                raise ValueError("invalid picture")
            pixels = base64.b64decode(body["pixels"].encode("ascii"), validate=True)
            check_picture(pixels, seconds, effect)
            saved = None
            if body["save"]:
                try:
                    saved = control.gallery_save(pixels)
                except GalleryFull:
                    self._reply(409, {"error": "gallery full"})
                    return
            control.show_picture(pixels, seconds, effect)
            self._reply(200, {"picture": True, "seconds": seconds, "saved": saved})
        elif fields == {"gallery", "seconds"}:
            check_picture(bytes(PICTURE_BYTES), seconds, effect)
            try:
                pixels = control.gallery_load(body["gallery"])
            except KeyError:
                self._reply(404, {"error": "not found"})
                return
            control.show_picture(pixels, seconds, effect)
            self._reply(200, {"picture": True, "seconds": seconds})
        else:
            raise ValueError("invalid picture")

    def _post_video(self, body):
        control = self.server.control
        loop = body.get("loop")
        if type(loop) is not bool:
            raise ValueError("invalid video")
        if set(body) == {"clip", "thumb", "loop", "save"}:
            if (not isinstance(body["clip"], str) or not isinstance(body["thumb"], str)
                    or type(body["save"]) is not bool):
                raise ValueError("invalid video")
            clip = base64.b64decode(body["clip"].encode("ascii"), validate=True)
            thumb = base64.b64decode(body["thumb"].encode("ascii"), validate=True)
            check_clip(clip)
            if len(thumb) != PICTURE_BYTES:
                raise ValueError("invalid thumbnail")
            saved = None
            if body["save"]:
                try:
                    saved = control.clip_save(clip, thumb)
                except GalleryFull:
                    self._reply(409, {"error": "gallery full"})
                    return
                control.play_clip(saved, loop)
            else:
                control.play_clip_bytes(clip, loop)
            self._reply(200, {"video": "playing", "loop": loop, "saved": saved})
        elif set(body) == {"gallery", "loop"}:
            try:
                control.play_clip(body["gallery"], loop)
            except KeyError:
                self._reply(404, {"error": "not found"})
                return
            self._reply(200, {"video": "playing", "loop": loop})
        elif set(body) == {"youtube", "loop"}:
            control.play_youtube(body["youtube"], loop)
            self._reply(202, {"video": "starting"})
        else:
            raise ValueError("invalid video")


def start_server(control, config_path):
    config = _read_config(config_path)
    if config is None:
        return None
    try:
        tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls_context.load_cert_chain(config["tls_cert"], config["tls_key"])
        matrix_context = ssl.create_default_context(cafile=config["matrix_ca"])
    except (OSError, ValueError):
        return None
    return _Server((config["bind_address"], config["port"]), control, config,
                   tls_context, matrix_context)