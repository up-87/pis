# Wall video — design

Date: 2026-12-04. Status: approved by the owner 2026-12-04.

## Intent

The owner wants to play video on the 128×64 wall panel from the existing
control page: either a short clip from their phone or PC, or a YouTube link.
Video fills the 2:1 panel by cutting the top and bottom of a 16:9 picture
(no black bars, no stretching). Clips live in the same gallery as pictures.
Each time a video is started the owner picks whether it loops or plays once
and then returns the wall to what it was doing.

Playback uses hzeller's `video-viewer` (libav), which was built on the wall
Pi on 2026-12-04 and verified on the panel with
`--led-gpio-mapping=adafruit-hat-pwm`.

## Goals

- "Video" controls on `control.html`, visible only for the Wall tab: choose a
  clip file, or paste a YouTube link; choose loop or once; play; stop.
- Clip conversion (decode, crop to 2:1, scale to 128×64, encode) happens in
  the browser **faster than real time** using WebCodecs. The Pi receives a
  small finished 128×64 file.
- Clips can be saved to the existing gallery and replayed with one tap.
- YouTube links are resolved and decoded on the Pi and cropped to 2:1.
- The control page stays reachable while a video plays.

## Non-goals

- No sound.
- No real-time-recording fallback for browsers without WebCodecs (owner's
  decision): those browsers get a clear "this browser can't convert videos"
  message.
- No video for the matrix display.
- No playlists, queue of videos, seeking, pause, or editing of saved clips.
- No other sites than YouTube; no live streams by design (they may work, but
  are not tested or promised).

## Anti-goals (failure even if it "works")

- Uploaded or downloaded media being parsed by a process that still has root
  privileges.
- Passing user-supplied strings to `yt-dlp` or `video-viewer` arguments.
- A video surviving a restart; the wall coming back dark or stuck after a
  video ends, is stopped, or crashes.
- The control page becoming unreachable during playback.
- Unbounded disk use by clips; unsaved clips left on disk.
- Weakening the security model: the larger body limit applies to the clip
  upload path only.

## Behavior (decided by the owner)

- Sources: an uploaded clip (converted in the browser) or a YouTube URL.
- 16:9 (or any other aspect) is centre-cropped to fill 2:1.
- Loop or once is chosen per start. "Once" returns the wall to what it was
  showing (normal rotation, dark if off). "Loop" repeats until ended.
- Clips are in the same gallery as pictures.
- Text messages during a video: with **once** they wait until the video ends
  and then scroll as usual; with **loop** an arriving message **ends** the
  video and then scrolls on whatever the wall returns to.
- Browser conversion must be faster than real time; no fallback.

## Design calls (mine — check these)

1. **Every other wall control ends a video**: on, off, a picture, another
   video, and a new "Stop video" button. Brightness changes and gallery
   deletes do not; the brightness used is the one at video start, and a
   change applies when the wall returns (it is saved immediately as today).
   Matrix controls never affect the wall video.
2. **Centre crop only** for clips and YouTube; no pan/zoom selection for
   video (the picture crop selector stays for pictures).
3. **Clip limits:** the first 60 s of the source are converted (the page
   says so when the source is longer); output ≤ 30 fps; upload ≤ 3 MiB.
4. **Clip storage:** "Save to gallery" works as for pictures. Saved clips go
   to `/var/lib/displays-video/clips` (outside `/var/lib/displays`, which is `0700` root and must stay so; `daemon` must be able to traverse to the clip). Unsaved clips are written to RAM only
   (`/run/displays-video`, tmpfs) and deleted when playback ends. Cap: 20
   saved clips and 40 MiB total; saving beyond either is `409 "gallery
   full"` and nothing plays.
5. **Gallery thumbnails:** the browser sends a 128×64 still (the frame at
   ~1 s) with the clip; it is stored next to the clip as `<id>.rgb` and served
   exactly like a picture. Tiles for clips show a ▶ badge. Picking a clip tile
   shows the loop/once choice and "Play on wall".
6. **Container/codec:** the browser writes **Matroska/WebM** with VP8 when
   `VideoEncoder.isConfigSupported` allows it, else VP9, else H.264 (AVC in
   Matroska). The Pi accepts only bodies that start with the EBML magic
   `1A 45 DF A3` and opens them with the Matroska demuxer forced (no format
   probing).
7. **Panel hand-over inside `up87.py`** (no second systemd unit): when a
   video starts, the display thread releases its `RGBMatrix`, runs
   `video-viewer` as a child process, and recreates the matrix when the child
   exits or is stopped. The HTTPS server keeps running in the same process,
   so the page stays reachable. If the matrix cannot be recreated, `up87.py`
   exits non-zero and systemd restarts it (no video after restart).
8. **Privileges:** `video-viewer` starts as root only to map the GPIO; it
   already switches to the `daemon` user before opening any file or URL
   (`led-matrix.cc` `drop_privs`, called from `CreateFromOptions` before
   `avformat_open_input`). It is started with a minimal environment,
   `cwd=/`, `stdin=/dev/null`, `close_fds=True`. Clip files are
   `root:daemon 0640` in `root:daemon 0750` directories so `daemon` can read
   them but not change them. `yt-dlp` runs as `daemon` too (subprocess
   `user=`/`group=`), with `HOME` set to a private temp dir.
9. **YouTube input:** the page sends the link; the Pi accepts only
   `https://www.youtube.com/watch?v=<id>`, `https://youtu.be/<id>`,
   `https://www.youtube.com/shorts/<id>` (also without `www.`, `m.`), extracts
   the 11-character id (`[A-Za-z0-9_-]{11}`), and builds the canonical URL
   itself. Only that id ever reaches `yt-dlp`'s argv. `yt-dlp -g` picks a
   small video-only format (≤ 360p, prefer H.264); resolution runs in a
   background thread with a 30 s timeout so neither the HTTP handler nor the
   display loop block. The request returns `202 {"video": "starting"}`;
   `/api/wall/status` reports `starting`, `playing`, or the last error
   ("YouTube link could not be played").
10. **Cropping for YouTube** needs a small change to `video-viewer.cc`: a new
    `-C` flag ("cover": centre-crop the source to the panel's aspect before
    scaling) and a `-M<format>` flag to force the demuxer. The patched source
    is tracked in this repo as `wall-display/video/video-viewer.cc` (the
    vendored `rpi-rgb-led-matrix` tree stays untouched and untracked) and is
    built on the Pi by a documented manual command against
    `/home/pi/rpi-rgb-led-matrix/lib`. Deployment never builds it.
11. **Restart safety:** video state is memory-only. `/run/displays-video` is
    emptied at startup.
12. **Status texts:** "Converting… 42 %", "Clip ready (18 s, 640 KB).",
    "Video playing (loops until the next control).", "Video playing once.",
    "Starting YouTube video…", "Video stopped.", "This browser can't convert
    videos."

## yt-dlp source (decided by the owner)

- **Where `yt-dlp` comes from.** Debian's package (2023.03.04) is too old to
  work with YouTube today. Use the official standalone `yt-dlp_linux_aarch64`
  release binary, installed once by hand to `/usr/local/bin/yt-dlp`
  (root-owned, `0755`), updated by hand when YouTube breaks it. It is not
  installed or updated by deployment.

## Architecture

```
 browser ──HTTPS──▶ wall_control.py (server thread)
   │ WebCodecs convert         │ validates, stores clip, sets video request
   │                           ▼
   │                   WallControl (memory state, lock)
   │                           │ current_video() / video_should_stop()
   │                           ▼
   │                   up87.py display thread
   │                     normal loop ──video request──▶ release RGBMatrix
   │                                                   spawn video-viewer (root → daemon)
   │                                                   poll control every 100 ms
   │                     normal loop ◀──exit/stop───── SIGINT child, wait, recreate RGBMatrix
   └ YouTube URL ──▶ resolver thread: yt-dlp (as daemon) → stream URL → video request
```

### `wall_control.py`

Standard library only. New state on `WallControl`, guarded by `self.lock`:

- `start_video(source, loop)` where `source` is one of
  `("file", path, delete_after)` / `("url", stream_url)`; replaces any
  current video (ends it) and clears a picture.
- `current_video()` → the request or `None`; `video_ended(token)` called by
  the display thread when the child exits (once mode, failure) or after a
  stop; removes unsaved temp files.
- `video_should_stop(token)` → `True` after any ending control, or — in loop
  mode — when a message is queued.
- `stop_video()` for the stop button; `set_enabled` and `show_picture` call
  it too.
- `next_message()` returns `None` while a once-video plays (messages stay
  queued, queue size 8 unchanged; a full queue still returns `503` as today).
- Clip storage helpers like the gallery ones: ids `secrets.token_hex(8)`,
  validated `[0-9a-f]{16}`; files `<id>.mkv` + `<id>.rgb`; atomic writes;
  caps enforced under `gallery_lock`.
- `gallery_list()` returns items with a type; mtime ordering across both
  directories.
- YouTube: `parse_youtube_id(url)` (pure, `ValueError`), a resolver thread
  per request (a newer request supersedes an older one), `yt-dlp` path from a
  constant `/usr/local/bin/yt-dlp`; missing binary → error status.

### API (additions)

| Method / path | Body | Response |
|---|---|---|
| `POST /api/wall/video` | `{"clip": <base64>, "thumb": <pixels>, "loop": bool, "save": bool}` | `200 {"video": "playing", "loop": bool, "saved": null\|"<id>"}`; `409` gallery full; `413` |
| `POST /api/wall/video` | `{"gallery": "<id>", "loop": bool}` | `200 {"video": "playing", …}`; `404` unknown id |
| `POST /api/wall/video` | `{"youtube": "<url>", "loop": bool}` | `202 {"video": "starting"}`; `400` not a YouTube link |
| `POST /api/wall/video/stop` | `{}` | `200 {"video": null}` |
| `GET /api/wall/status` | — | adds `"video": null \| {"state": "starting"\|"playing", "loop": bool, "source": "clip"\|"youtube"}` and `"videoError": null \| "<text>"` |
| `GET /api/wall/gallery` | — | adds `"items": [{"id": …, "type": "picture"\|"clip"}, …]` newest first; `"pictures"` unchanged |
| `GET /api/wall/gallery/<id>` | — | for a clip: its thumbnail `{"pixels": …}` |
| `POST /api/wall/gallery/delete` | `{"id": …}` | deletes a picture or a clip (+ thumbnail) |
| `GET /video-encode.js` | — | the script |

- Body limit: `POST /api/wall/video` up to 4.25 MiB (3 MiB clip base64 +
  thumbnail + JSON); all other paths unchanged. Chosen by path before reading.
- Exact key sets per form; `bool` fields must be real booleans; base64
  strict; clip must start with the EBML magic; thumbnail exactly 24 576 bytes.
- `/api/matrix/video…` → `404`.

### `up87.py`

- New `playVideo(request)` path in `run()`: clear and release the matrix
  (drop the frame canvas, `del self.matrix`), start `video-viewer` with
  `subprocess.Popen` and the fixed argv below, then poll every 100 ms:
  child exited → done; `control.video_should_stop(token)` → `SIGINT`, wait
  up to 5 s, then `SIGKILL`. Afterwards recreate the matrix through
  `ledbase` (factor matrix creation into a method), reapply brightness,
  call `control.video_ended(token)`, and continue the loop where it left off.
- `stop()` (service shutdown) also stops a running child.
- argv: `/home/pi/rpi-rgb-led-matrix/utils/video-viewer`, `-C`, `-Mmatroska`
  (clips only), `-f` (loop only), the `ledbase` panel options
  (`--led-gpio-mapping=adafruit-hat-pwm --led-rows=64 --led-cols=128
  --led-pwm-bits=11 --led-pwm-lsb-nanoseconds=130 --led-slowdown-gpio=2
  --led-rgb-sequence=RGB`), `--led-brightness=<current>`, then the path or
  stream URL. Panel options live in one shared place with `ledbase.py`.
- **Feasibility gate:** releasing and recreating `RGBMatrix` inside one
  Python process must be proven on the Pi before the rest is built (see
  plan step 1). If it fails, stop and come back to the owner; the fallback is
  a second systemd unit that takes over the panel, which takes the page
  offline during video and needs a new design.

### Front end

- **`video-encode.js`** (new, reusable, dependency-free, like
  `image-crop.js`): `VideoEncode.supported()`,
  `VideoEncode.convert(file, {width: 128, height: 64, maxSeconds: 60,
  maxFps: 30, onProgress})` → `{blob, thumbnail: ImageData, seconds}`.
  Frames are captured from a hidden, muted `<video>` played at increased
  `playbackRate` with `requestVideoFrameCallback` (using `mediaTime` for
  timestamps); if frames are dropped the rate is lowered. Each frame is
  centre-cropped into a 128×64 canvas, wrapped in `VideoFrame`, and encoded
  with `VideoEncoder`. A minimal Matroska muxer (EBML header, Segment, Info
  with duration, one video Track, Clusters of SimpleBlocks, keyframe every
  2 s) is part of the file; geometry and EBML writing are pure functions
  exposed for tests.
- **`control.html`** (Wall tab): "Choose video" file input, progress text,
  pixelated preview `<video>` of the result, "YouTube link" input, "Loop"
  checkbox, "Save to gallery" checkbox (uploads only), "Play on wall",
  "Stop video". Gallery tiles for clips get a ▶ badge; picking one offers
  Loop + "Play on wall". Status polling shows `starting`/`playing`/errors.
  All server text via `textContent`.

### Pi setup (manual, documented in README, not done by deployment)

1. Build the patched viewer:
   `g++ -O3 -I/home/pi/rpi-rgb-led-matrix/include video-viewer.cc -o video-viewer
   -L/home/pi/rpi-rgb-led-matrix/lib -lrgbmatrix -lrt -lm -lpthread
   $(pkg-config --cflags --libs libavcodec libavformat libswscale libavutil)`
   into `/home/pi/rpi-rgb-led-matrix/utils/video-viewer` (root-owned 0755).
2. Install `yt-dlp` (see "yt-dlp source").
3. libav dev packages: already installed on 2026-12-04.

### Deployment

`deploy/file-lists.json` gains `video-encode.js` for the wall. The patched
`video-viewer.cc` is tracked but not deployed. `pi_deploy.py`'s dependency
check is not extended to native binaries; `up87.py` reports a missing viewer
as a video error instead of failing the service.

## Tests

- `tests/test_wall_control.py`: YouTube id parsing (accepted forms; rejects
  other hosts, `http`, extra path, bad ids, injection like `--exec`); every
  new endpoint's codes; per-path body limit; EBML magic check; clip caps;
  file modes/ownership calls; unsaved clip removed on `video_ended`; message
  semantics (once: `next_message` returns `None` until ended; loop: queuing a
  message makes `video_should_stop` true); on/off/picture/stop end a video;
  brightness and gallery delete don't; resolver with a stubbed subprocess
  (argv exactly as expected, runs as daemon, timeout → error status).
- `tests/test_display_regressions.py`: hand-over with a stub matrix factory
  and stub `Popen`: matrix released before spawn, argv correct for clip/loop/
  YouTube, stop → SIGINT, matrix recreated and brightness reapplied, normal
  rotation resumes at the same element/step, recreate failure → thread ends
  so the process exits non-zero.
- `tests/test_video_encode.js` (new): crop geometry for 16:9, 4:3, portrait;
  EBML integer/size encoding; muxer output structure for a few fake chunks;
  `supported()` false without WebCodecs.
- `tests/test_control_page.js`: video controls hidden for matrix; unsupported
  message; clip send body; YouTube send body; loop/save flags; stop; gallery
  clip pick; status texts.
- On the Pi (with approval): the feasibility spike, then manual end-to-end
  checks the owner confirms on the panel.

## Left to the builder

Exact CSS/layout, element IDs, helper names, Matroska details beyond the
list above, the `-C` crop implementation inside `video-viewer.cc`, and error
message wording other than those listed.
