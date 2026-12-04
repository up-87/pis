# Wall Video Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Play browser-converted clips (also from the gallery) and YouTube links on the wall panel through `video-viewer`, looping or once, with the control page reachable throughout.

**Architecture:** The browser converts clips with WebCodecs into a 128×64 Matroska file and uploads it. `wall_control.py` validates and stores clips, resolves YouTube ids with `yt-dlp` in a background thread, and holds the video state. The `up87.py` display thread releases its `RGBMatrix`, runs `video-viewer` as a child (root → `daemon` before any file/URL is opened), and recreates the matrix afterwards (in-process hand-over verified on the panel 2026-12-04).

**Tech Stack:** Python 3.11 stdlib (wall), Pillow + `rgbmatrix`; browser JS without dependencies (WebCodecs, `requestVideoFrameCallback`); C++ `video-viewer` against libav 5.1.

**Spec:** `docs/superpowers/specs/2026-12-04-wall-video-design.md`

## Global Constraints

- Wall Python: stdlib + Pillow + `rgbmatrix` only; snake_case in new modules, camelCase in legacy display code; explicit `ValueError` validation.
- Atomic writes: temp file + `fsync` + `os.replace`.
- Body limit: `POST /api/wall/video` ≤ 4 456 448 bytes (4.25 MiB); all other paths unchanged (`MAX_BODY` 4096, picture 40960). Chosen by path before reading.
- Clip ≤ 3 145 728 bytes (3 MiB), must start with `1A 45 DF A3`; thumbnail exactly 24 576 bytes.
- Saved clips: max 20 and 40 MiB total (41 943 040 bytes) in `/var/lib/displays-video/clips` (`root:daemon 0750`, files `root:daemon 0640`). Unsaved clips in `/run/displays-video` (same modes), deleted after playback and emptied at start.
- Ids: `secrets.token_hex(8)`, validated `[0-9a-f]{16}` before any path is built.
- YouTube: only the 11-char id `[A-Za-z0-9_-]{11}` reaches argv; `yt-dlp` at `/usr/local/bin/yt-dlp`, run as `daemon`, 30 s timeout.
- Viewer: `/home/pi/rpi-rgb-led-matrix/utils/video-viewer`; panel flags `--led-gpio-mapping=adafruit-hat-pwm --led-rows=64 --led-cols=128 --led-pwm-bits=11 --led-pwm-lsb-nanoseconds=130 --led-slowdown-gpio=2 --led-rgb-sequence=RGB`.
- Clip conversion: first 60 s, ≤ 30 fps, centre crop to 2:1, no non-WebCodecs fallback.
- Page: all server text via `textContent`; no `innerHTML`.
- Never touch the Pis without the owner's approval for that action (granted for SSH work in this session; still announce display interruptions).

## Review Focus

- A YouTube video that fails to resolve or play (private, region-locked, yt-dlp outdated) must leave the wall in its normal state with an error in status, never dark. → Task 3 test `test_resolver_failure_sets_error_and_no_video`, Task 5 test `test_viewer_nonzero_exit_reports_error_and_restores_matrix`.
- A second video started while a YouTube link is still resolving must win; the late resolution must not start the older video. → Task 3 test `test_newer_request_supersedes_resolving_youtube`.
- Deleting a saved clip while it plays must not crash the viewer or the display loop (file unlinked while open is fine on Linux). → Task 2 test `test_delete_clip_while_playing_keeps_request`.
- Service shutdown during a video must stop the child, so systemd doesn't wait 30 s. → Task 5 test `test_stop_during_video_interrupts_child`.
- Portrait and odd-aspect sources must still fill 2:1 without stretch. → Task 6 geometry tests for 9:16 and 4:3.

---

### Task 1: Patched `video-viewer` (crop + forced demuxer)

**Files:**
- Create: `wall-display/video/video-viewer.cc` (copy of `wall-display/rpi-rgb-led-matrix/utils/video-viewer.cc`, md5 `05bf3a2ebc85124681cb47350a1a4381`, then patched)
- Create: `wall-display/video/README.md` (build command, origin, license note: GPL-2.0 like upstream)

**Interfaces:**
- Produces: CLI flags `-C` (cover: centre-crop source to panel aspect before scaling, no black bars) and `-M<format>` (force demuxer via `av_find_input_format`, e.g. `-Mmatroska`; unknown name → usage error, exit 1).

- [ ] **Step 1:** Copy the upstream file; add `-C` and `-M` to the getopt string and usage text.
- [ ] **Step 2:** Implement `-C`: compute the source crop rectangle with the panel aspect (`matrix->width() / matrix->height()`); pass cropped source to `sws_scale` by offsetting the plane pointers (`data[i] + y*linesize[i] + x*bytes_per_pixel`, chroma planes with the format's shifts from `av_pix_fmt_desc_get`) and creating the `SwsContext` for the cropped size; no letterbox offsets when `-C` is set.
- [ ] **Step 3:** Implement `-M`: pass the `AVInputFormat*` to `avformat_open_input`.
- [ ] **Step 4:** Copy to the Pi (`/home/pi/video-viewer-src/video-viewer.cc`) and build with the command in `wall-display/video/README.md` into `/home/pi/rpi-rgb-led-matrix/utils/video-viewer` (keep the old binary as `video-viewer.orig`).
- [ ] **Step 5: Verify offline (no panel):** generate a 16:9 GIF with `make_test_clip.py`-style Pillow script (256×144) and run `./video-viewer -v -C -O/tmp/x.stream --led-rows=64 --led-cols=128 clip.gif`. Expected: verbose output reports scaling of a 256×128 crop to 128×64 with no black border; `-Mnonexistent` exits 1 with a usage error; `-Mmatroska` on the GIF fails to open (proves the format is forced).
- [ ] **Step 6: Commit** `wall-display/video/`.

### Task 2: Clip storage and YouTube id parsing in `wall_control.py`

**Files:**
- Modify: `wall-display/scripts/led/wall_control.py`
- Test: `tests/test_wall_control.py`

**Interfaces:**
- Produces:
  - constants `CLIP_MAX_BYTES = 3145728`, `CLIP_LIMIT = 20`, `CLIP_TOTAL_BYTES = 41943040`, `MAX_VIDEO_BODY = 4456448`, `EBML_MAGIC = b"\x1a\x45\xdf\xa3"`
  - `parse_youtube_id(url: str) -> str` (raises `ValueError`)
  - `check_clip(clip: bytes) -> None` (raises `ValueError`)
  - `WallControl(state_path, gallery_dir=None, queue_size=8, clip_dir=None, temp_dir=None, video_gid=None)`; defaults: `clip_dir=/var/lib/displays-video/clips`, `temp_dir=/run/displays-video`, `video_gid=grp.getgrnam("daemon").gr_gid` resolved lazily on first clip write.
  - `clip_save(clip: bytes, thumb: bytes) -> str` (raises `GalleryFull`), `clip_path(clip_id: str) -> Path` (raises `KeyError`), `clip_temp(clip: bytes) -> Path`, `clean_temp() -> None`
  - `gallery_items() -> list[dict]` (`{"id", "type": "picture"|"clip"}`, newest first by mtime across both); `gallery_load` returns a clip's thumbnail; `gallery_delete` removes picture, or clip + thumbnail.

- [ ] **Step 1: Write failing tests:**
  - `test_parse_youtube_id_accepts_known_forms`: `watch?v=dQw4w9WgXcQ`, `youtu.be/dQw4w9WgXcQ`, `youtube.com/shorts/dQw4w9WgXcQ`, `m.youtube.com/watch?v=…&t=10` → `"dQw4w9WgXcQ"`.
  - `test_parse_youtube_id_rejects`: `http://` scheme, `https://evil.com/watch?v=dQw4w9WgXcQ`, `https://youtube.com.evil.com/…`, id of length 10/12, `--exec`-style ids, user-info `https://a@youtube.com/…`, non-str → `ValueError`.
  - `test_check_clip`: wrong magic, empty, > 3 MiB, non-bytes → `ValueError`; magic + 10 bytes passes.
  - `test_clip_save_modes_and_group`: with `video_gid=os.getgid()` on POSIX (skip ownership on Windows): files `0640`, dir `0750`, `<id>.mkv` and `<id>.rgb` exist, id matches `[0-9a-f]{16}`.
  - `test_clip_caps`: 20 saves then `GalleryFull`; separately, patched `CLIP_TOTAL_BYTES` small → `GalleryFull`.
  - `test_gallery_items_mixed_newest_first` (set mtimes with `os.utime`), `test_gallery_load_clip_returns_thumbnail`, `test_gallery_delete_clip_removes_both`, `test_clip_path_rejects_bad_ids` (`../x`, uppercase, 15 chars) → `KeyError`.
  - `test_clip_temp_and_clean_temp`: temp file written `0640`, `clean_temp()` empties the dir.
  - `test_delete_clip_while_playing_keeps_request` (lives in Task 3's test class once video state exists; write it there).
- [ ] **Step 2:** Run on the Pi interpreter: `.\deploy\deploy.ps1 -Target wall -Action Test` → new tests FAIL.
- [ ] **Step 3:** Implement. Clip writes reuse the picture save pattern (mkstemp in target dir, `fchmod`, `fchown(fd, 0, gid)` only when running as root, fsync, `os.replace`); dirs created with `mkdir(mode=0o750)` then `chmod`/`chown` when root. `gallery_list()` keeps returning picture ids only.
- [ ] **Step 4:** Run tests → PASS.
- [ ] **Step 5: Commit.**

### Task 3: Video state, message rules and YouTube resolver

**Files:**
- Modify: `wall-display/scripts/led/wall_control.py`
- Test: `tests/test_wall_control.py`

**Interfaces:**
- Consumes: Task 2 storage and `parse_youtube_id`.
- Produces:
  - `class VideoRequest` with attributes `token: int`, `target: str` (file path or stream URL), `loop: bool`, `source: "clip"|"youtube"`, `forced_format: "matroska"|None`, `delete_after: bool`
  - `WallControl.play_clip_bytes(clip: bytes, loop: bool) -> None`, `play_clip(clip_id: str, loop: bool) -> None` (KeyError), `play_youtube(url: str, loop: bool) -> None` (ValueError for bad URL; returns immediately)
  - `current_video() -> VideoRequest | None`, `video_should_stop(token: int) -> bool`, `video_ended(token: int, error: str | None = None) -> None`, `stop_video() -> None`
  - `video_status() -> dict | None` (`{"state": "starting"|"playing", "loop", "source"}`), `video_error() -> str | None`
  - `resolve_youtube(video_id: str, runner=subprocess.run) -> str` (module function; raises `ValueError` on failure)
  - constants `YTDLP = "/usr/local/bin/yt-dlp"`, `YTDLP_FORMAT = "bv*[height<=360][vcodec^=avc1]/bv*[height<=360]/worst[height>=144]"`

- [ ] **Step 1: Write failing tests:**
  - `test_play_clip_sets_request_and_clears_picture`; `test_set_enabled_show_picture_stop_video_end_video` (each makes `video_should_stop(token)` true and `current_video()` None); `test_brightness_and_gallery_delete_do_not_end_video`.
  - `test_once_video_holds_messages`: once-video active → `next_message()` None, message still queued; after `video_ended(token)` → message returned.
  - `test_loop_video_ends_on_message`: loop-video + `enqueue("hi")` → `video_should_stop` True; after `video_ended`, `next_message()` returns `"hi"`.
  - `test_video_ended_removes_unsaved_temp_file` and keeps saved clips; `test_video_ended_with_error_sets_video_error`; `test_stale_token_is_ignored`.
  - `test_delete_clip_while_playing_keeps_request`.
  - `test_resolve_youtube_argv`: stub runner records call; argv exactly `[YTDLP, "--no-config", "--no-playlist", "--no-cache-dir", "-g", "-f", YTDLP_FORMAT, "--", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"]`, `user="daemon"`, `group="daemon"`, `timeout=30`, env has only `HOME` (a temp dir) and `PATH="/usr/bin:/bin"`; returns first stdout line starting with `https://`.
  - `test_resolver_failure_sets_error_and_no_video`: runner raises `TimeoutExpired` / returns code 1 / outputs no https line / `FileNotFoundError` → `current_video()` None, `video_status()` None, `video_error()` == `"YouTube link could not be played"`.
  - `test_newer_request_supersedes_resolving_youtube`: resolver blocked on an event; `play_clip` meanwhile; releasing the resolver must not replace the clip request.
  - `play_youtube` tests inject the resolver via `WallControl(..., youtube_resolver=callable)`; the default is `resolve_youtube`. Threads are daemon threads; tests join via a returned/handled `threading.Thread` attribute `control.resolver_thread`.
- [ ] **Step 2:** Run on Pi → FAIL.
- [ ] **Step 3:** Implement; all state under `self.lock`; `next_message()` checks for an active once-video before reading the queue; `set_enabled`, `show_picture`, `stop_video`, and every `play_*` end the previous video (set a stop flag for the old token, clear error). `play_youtube` sets status `starting` immediately.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5: Commit.**

### Task 4: HTTP endpoints

**Files:**
- Modify: `wall-display/scripts/led/wall_control.py` (`do_GET`, `do_POST`, new `_post_video`)
- Test: `tests/test_wall_control.py`

**Interfaces:**
- Consumes: Tasks 2–3.
- Produces: the API table in the spec (`POST /api/wall/video` 3 forms, `POST /api/wall/video/stop`, status additions `video`/`videoError`, gallery `items`, `GET /video-encode.js`).

- [ ] **Step 1: Write failing tests** (existing TLS server fixture):
  - clip form → 200 `{"video": "playing", "loop": false, "saved": null}`; with `save` → `saved` id; full → 409 and `current_video()` None.
  - gallery form → 200; unknown id → 404; YouTube form → 202 `{"video": "starting"}`; bad link → 400.
  - exact key sets; non-bool `loop`/`save` → 400; bad base64, bad magic, wrong thumbnail length → 400.
  - body 4 456 449 bytes on `/api/wall/video` → 413; 4097 bytes on `/api/wall/video/stop` → 413.
  - `/api/wall/video/stop` with `{}` → 200 `{"video": null}`; non-empty body → 400.
  - status contains `video` and `videoError`; gallery response has `items` with types and unchanged `pictures`.
  - `GET /video-encode.js` → 200 `text/javascript; charset=utf-8`, subject to host/origin checks.
  - `/api/matrix/video` → 404.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS. **Step 5: Commit.**

### Task 5: Panel hand-over in `up87.py` / `ledbase.py`

**Files:**
- Modify: `wall-display/scripts/led/ledbase.py`, `wall-display/scripts/led/up87.py`
- Test: `tests/test_display_regressions.py`

**Interfaces:**
- Consumes: `VideoRequest`, `current_video`, `video_should_stop`, `video_ended`, `clean_temp`, `get_brightness`.
- Produces:
  - `ledbase.createMatrix(drop_privileges: bool) -> RGBMatrix` (used by `LedBase.__init__`), `ledbase.VIEWER_PANEL_FLAGS: list[str]` (the flags from Global Constraints, kept next to the options they mirror)
  - `up87.VIEWER = "/home/pi/rpi-rgb-led-matrix/utils/video-viewer"`
  - `UP87Matrix.viewerArgs(request, brightness) -> list[str]`: `[VIEWER, "-C"] + (["-Mmatroska"] if forced_format) + (["-f"] if loop) + VIEWER_PANEL_FLAGS + ["--led-brightness=%d" % brightness, request.target]`
  - `UP87Matrix.playVideo(request) -> None`; module-level `popen = subprocess.Popen` used for injection in tests.

- [ ] **Step 1: Write failing tests** (fake `rgbmatrix` with a matrix factory that records create/clear/delete; fake `Popen` with scripted `poll()` results):
  - `test_video_releases_matrix_before_spawn_and_recreates_after`
  - `test_viewer_args_clip_loop_and_youtube`
  - `test_should_stop_sends_sigint_then_kill_after_timeout`
  - `test_viewer_nonzero_exit_reports_error_and_restores_matrix` (exit 1 without stop → `video_ended(token, "Video could not be played")`)
  - `test_missing_viewer_reports_error` (`FileNotFoundError` → `video_ended(token, "Video player missing")`, matrix recreated)
  - `test_rotation_resumes_same_element_and_step`
  - `test_brightness_reapplied_after_video`
  - `test_matrix_recreate_failure_ends_thread` (factory raises → `run()` returns, so `ledbase.start` exits non-zero)
  - `test_stop_during_video_interrupts_child`
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement. Child: `stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL, cwd="/", close_fds=True, env={"PATH": "/usr/bin:/bin"}`; poll every 0.1 s; SIGINT then 5 s wait then `kill()`. `__main__` calls `control.clean_temp()` before starting.
- [ ] **Step 4:** Run → PASS (also the whole existing regression suite).
- [ ] **Step 5: Commit.**

### Task 6: `video-encode.js`

**Files:**
- Create: `wall-display/scripts/led/video-encode.js`
- Test: `tests/test_video_encode.js`

**Interfaces:**
- Produces global/module `VideoEncode`:
  - `supported() -> boolean` (`VideoEncoder`, `VideoFrame`, `HTMLVideoElement.prototype.requestVideoFrameCallback` present)
  - `geometry.coverRect(srcW, srcH, outW, outH) -> {sx, sy, sw, sh}`
  - `ebml.size(n) -> Uint8Array`, `ebml.element(id: number, payload: Uint8Array) -> Uint8Array`, `ebml.uint(n) -> Uint8Array`, `ebml.float(x) -> Uint8Array` (8-byte)
  - `muxMatroska({width, height, codecId, codecPrivate, durationMs, chunks: [{timestampMs, key, data}]}) -> Uint8Array`
  - `convert(file, {width: 128, height: 64, maxSeconds: 60, maxFps: 30, onProgress(fraction)}) -> Promise<{blob, thumbnail: ImageData, seconds, truncated: boolean}>`
- Codec choice: first of `vp8` (`V_VP8`), `vp09.00.10.08` (`V_VP9`), `avc1.42001f` with `avc: {format: "avc"}` (`V_MPEG4/ISO/AVC`, `codecPrivate` = decoder config `description`) that `VideoEncoder.isConfigSupported` accepts; keyframe every 2 s; bitrate 400 kbit/s.

- [ ] **Step 1: Write failing tests:** `coverRect(1920,1080,128,64)` → `{sx:0, sy:60, sw:1920, sh:960}`; `(1080,1920,…)` → `{sx:0, sy:690, sw:1080, sh:540}`; `(640,480,…)` → `{sx:0, sy:80, sw:640, sh:320}`; `(300,100,…)` → `{sx:50, sy:0, sw:200, sh:100}`. `ebml.size(1)` → `[0x81]`, `ebml.size(127)` → `[0x40,0x7f]`, `ebml.size(16383)` → `[0x20,0x3f,0xff]`. Muxed output of two fake chunks starts with `1A 45 DF A3`, contains DocType `webm` for VP8/VP9 and `matroska` for AVC, `CodecID` string, `PixelWidth` 128, two SimpleBlocks with track 1, relative timecodes 0 and 40, keyframe flag `0x80` only on the first. `supported()` false in Node.
- [ ] **Step 2:** `node tests/test_video_encode.js` → FAIL.
- [ ] **Step 3:** Implement: same UMD wrapper as `image-crop.js`. Muxer: EBML header, Segment (unknown-size not allowed — compute sizes), Info (TimecodeScale 1 000 000, Duration float), Tracks (one video track, `FlagLacing` 0), Clusters every keyframe with `Timecode` + SimpleBlocks (relative int16 timecodes). Capture: hidden muted `<video>` with `playsInline`, `playbackRate` starting at 4; `requestVideoFrameCallback` → frames at `mediaTime`, skip frames closer than `1/maxFps`; if `metadata.presentedFrames` jumps by > 1 more than twice in a row, halve the rate (min 1); stop at `maxSeconds` or `ended`. Thumbnail: frame nearest 1 s.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5: Commit.**

### Task 7: Control page video UI

**Files:**
- Modify: `wall-display/scripts/led/control.html`
- Test: `tests/test_control_page.js`

**Interfaces:**
- Consumes: `VideoEncode` (Task 6), API (Task 4).
- Produces: elements `video-section`, `video-file`, `video-progress`, `video-preview` (`<video>` pixelated, muted, loop), `youtube-url`, `video-loop`, `video-save`, `play-video`, `play-youtube`, `stop-video`; clip tiles get class `clip` and a ▶ badge.

- [ ] **Step 1: Write failing tests** (stub `VideoEncode`): section hidden on the Matrix tab; unsupported → `play-video` disabled and status "This browser can't convert videos."; clip send body `{clip, thumb, loop, save}` with base64 of blob bytes; YouTube send `{youtube, loop}` and status "Starting YouTube video…", then polling shows "Video playing once." / the error text; stop posts `{}` to `/api/wall/video/stop`; gallery `items` render clip tiles; picking a clip tile and pressing play sends `{gallery, loop}`; delete dialog works for clips; `<script src="/video-encode.js">` present.
- [ ] **Step 2:** `node tests/test_control_page.js` → FAIL. **Step 3:** Implement (status texts exactly as spec call 12; polling every 2 s up to 30 s). **Step 4:** Run → PASS. **Step 5: Commit.**

### Task 8: Deployment list, README, Pi setup and end-to-end

**Files:**
- Modify: `deploy/file-lists.json` (add `video-encode.js` to wall), `README.md` (Home-network display control: video endpoints, per-path limit, clip storage and caps, privilege model, yt-dlp manual install/update, viewer build; Current Pi configuration: libav dev packages, viewer build, yt-dlp), `deploy/inspection.md` (append observed facts only: libav install, viewer build, mapping finding, hand-over spike)

- [ ] **Step 1:** `.\deploy\deploy.ps1 -Target wall -Action Package -OutputPath "$env:TEMP\wall.zip"` → contains `video-encode.js`, no `wall-display/video/`.
- [ ] **Step 2 (Pi, announce):** install `yt-dlp` standalone binary to `/usr/local/bin/yt-dlp` (root, 0755); `sudo -u daemon env HOME=/tmp /usr/local/bin/yt-dlp --version` works.
- [ ] **Step 3 (Pi):** `.\deploy\deploy.ps1 -Target wall -Action Test` → all suites pass on Python 3.11.2; `node` tests pass locally.
- [ ] **Step 4 (Pi, announce display restart):** `.\deploy\deploy.ps1 -Target wall -Action Deploy`; report service/journal state.
- [ ] **Step 5:** Owner checks on the panel: clip once → returns to rotation; clip loop + message → video ends, message scrolls; gallery clip; YouTube once/loop; stop button; page reachable during video.
- [ ] **Step 6: Commit** docs and file list.
