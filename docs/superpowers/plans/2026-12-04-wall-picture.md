# Wall Picture, Gallery and Brightness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show browser-cropped 128×64 pictures on the wall (timed or until the next control), with an optional on-Pi gallery and a persisted brightness control.

**Architecture:** `WallControl` (stdlib only) gains in-memory picture state, a capped raw-pixel gallery directory, and brightness in the existing atomic state file; the HTTPS handler gets new wall-only endpoints with a 40 KiB limit for the picture path only. `up87.py` renders the picture (pausing the rotation, text still scrolls over it) and applies brightness. The browser does all image work in a reusable `image-crop.js`; `control.html` wires it up.

**Tech Stack:** Python 3.11 stdlib + Pillow + `rgbmatrix` (wall); vanilla browser JS; `unittest` and Node test scripts.

**Spec:** `docs/superpowers/specs/2026-12-04-wall-picture-design.md`

## Global Constraints

- `wall_control.py`: standard library only; validation errors are `ValueError`; state writes atomic (temp file + `fsync` + `os.replace`).
- Wall runs Python 3.11, but keep new code 3.9-compatible (no `match`, no `X | Y`).
- No new third-party dependencies (Python or JS). `image-crop.js` has zero dependencies and nothing wall-specific.
- Pixels: base64 of exactly 24 576 bytes (128×64 RGB, row-major), decoded with `base64.b64decode(value, validate=True)`. The Pi never parses an image file format.
- `seconds`: `int` 1–86400 or `None`; `bool` rejected. Brightness: `int` 1–100, default 20; `bool` rejected.
- Body limit: 40960 bytes for `POST /api/wall/picture` only; 4096 everywhere else; chosen from the path before reading the body.
- Gallery: ids `secrets.token_hex(8)`, validated `[0-9a-f]{16}` before any path use; files `<id>.rgb`, mode `0600`, dir `0700`; cap 50; newest first by mtime.
- Unsaved pictures never touch disk. Restart shows no picture.
- No changes to TLS/host/origin checks, services, entry points, matrix code, or `ledbase.py`.
- All server-provided text in the page goes through `textContent`, never `innerHTML`.
- Test commands (Windows workstation, Python via WSL):
  - Python: `wsl -e sh -c 'cd /mnt/h/Uwe/workspace/pis && python3 -m unittest discover -s tests -p "test_*.py"'` (baseline: 58 tests OK)
  - JS: `node .\tests\test_control_page.js` and `node .\tests\test_image_crop.js`

## Review Focus

1. **Gallery id from the URL path with traversal or odd encodings** (`/api/wall/gallery/..%2Fx`, uppercase hex, trailing slash, query string) → `404`, no filesystem access outside the gallery dir. Test in Task 4.
2. **Picture shown while text is scrolling, and picture expiring mid-message** → text keeps scrolling to the end over the picture, then over the restored background; the cached picture image is never drawn on directly (copy per frame). Test in Task 5.
3. **Wall off + timed picture expires** → back to dark, rotation step/element unchanged from before the picture. Test in Task 5.
4. **Portrait phone photo, rotated three times, zoomed to max, dragged past the edge** → output still fully covered, no transparent/black borders. Test in Task 3.
5. **Corrupt or empty gallery file on disk (e.g. power loss mid-write left a stray temp file, or a `.rgb` of the wrong size)** → listing ignores temp files and wrong-size files; loading a wrong-size file is `404`, not a crash. Test in Task 2.

---

### Task 1: Brightness and in-memory picture state in `WallControl`

**Files:**
- Modify: `wall-display/scripts/led/wall_control.py` (`WallControl`)
- Test: `tests/test_wall_control.py`

**Interfaces:**
- Produces:
  - `PICTURE_BYTES = 128 * 64 * 3` (module constant)
  - `WallControl.get_brightness() -> int`, `WallControl.set_brightness(value: int) -> None`
  - `WallControl.show_picture(pixels: bytes, seconds: Optional[int]) -> None`
  - `WallControl.current_picture() -> Optional[bytes]` (same `bytes` object until replaced/cleared)
  - `set_enabled` now also clears the picture after the successful write.

- [ ] **Step 1: Write the failing tests** (in `WallControlTests`, using `self.control` / `self.root`)

```python
def test_old_state_file_defaults_brightness_to_20(self):
    path = self.root / "old.json"; path.write_text('{"enabled": false}')
    control = self.wall.WallControl(path)
    self.assertEqual((control.get_enabled(), control.get_brightness()), (False, 20))

def test_brightness_validates_and_persists(self):
    for bad in (0, 101, True, 20.0, "20", None):
        with self.assertRaises(ValueError): self.control.set_brightness(bad)
    self.control.set_brightness(55)
    again = self.wall.WallControl(self.root / "wall-state.json")
    self.assertEqual(again.get_brightness(), 55)
    self.assertTrue(again.get_enabled())  # enabled preserved by brightness write
    self.control.set_enabled(False)
    self.assertEqual(self.wall.WallControl(self.root / "wall-state.json").get_brightness(), 55)

def test_invalid_brightness_in_state_file_is_rejected(self):
    path = self.root / "bad.json"; path.write_text('{"enabled": true, "brightness": 0}')
    with self.assertRaises(ValueError): self.wall.WallControl(path)

def test_picture_validation(self):
    good = bytes(self.wall.PICTURE_BYTES)
    for pixels, seconds in ((good[:-1], 5), (bytearray(good), 5), ("x" * 24576, 5),
                            (good, 0), (good, 86401), (good, True), (good, 1.5)):
        with self.assertRaises(ValueError): self.control.show_picture(pixels, seconds)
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
    self.control.enqueue("hi"); self.control.set_brightness(40)
    self.assertIs(self.control.current_picture(), pixels)
    self.control.set_enabled(True)  # same mode still ends it
    self.assertIsNone(self.control.current_picture())

def test_unsaved_picture_writes_nothing(self):
    before = sorted(p.name for p in self.root.rglob("*"))
    self.control.show_picture(bytes(self.wall.PICTURE_BYTES), None)
    self.assertEqual(sorted(p.name for p in self.root.rglob("*")), before)
```

- [ ] **Step 2: Run to verify they fail**

Run: the Python command from Global Constraints. Expected: the new tests error with `AttributeError` (`get_brightness`, `PICTURE_BYTES`, `time`).

- [ ] **Step 3: Implement** in `wall_control.py`: `import time`; state is `{"enabled", "brightness"}` with missing brightness → 20 and invalid → `ValueError`; replace `set_enabled`'s inline write with a private `_write_state(enabled, brightness)` used by both setters; picture stored as `(bytes, deadline_or_None)` under `self.lock`, deadline from `time.monotonic()`, `current_picture` clears when `time.monotonic() >= deadline`. `pixels` must be exactly `type(...) is bytes`.

- [ ] **Step 4: Run tests.** Expected: all pass (58 + 7).

- [ ] **Step 5: Commit**

```bash
git add wall-display/scripts/led/wall_control.py tests/test_wall_control.py
git commit -m "Add wall brightness state and in-memory picture"
```

### Task 2: Gallery storage in `WallControl`

**Files:**
- Modify: `wall-display/scripts/led/wall_control.py`
- Test: `tests/test_wall_control.py`

**Interfaces:**
- Consumes: `PICTURE_BYTES`, `WallControl.__init__` from Task 1.
- Produces:
  - `WallControl(state_path, gallery_dir=None, queue_size=8)`; default gallery dir `Path(state_path).parent / "wall-gallery"`
  - `GALLERY_LIMIT = 50`, `class GalleryFull(Exception)`
  - `gallery_list() -> List[str]` (newest first), `gallery_load(picture_id: str) -> bytes`, `gallery_save(pixels: bytes) -> str`, `gallery_delete(picture_id: str) -> None`
  - Unknown/invalid id → `KeyError` (load/delete). Bad pixels → `ValueError`. Full → `GalleryFull`.

- [ ] **Step 1: Write the failing tests**

```python
def test_gallery_save_list_load_delete(self):
    a = self.control.gallery_save(bytes(self.wall.PICTURE_BYTES))
    b = self.control.gallery_save(b"\x01" * self.wall.PICTURE_BYTES)
    os.utime(self.root / "wall-gallery" / (a + ".rgb"), (1, 1))
    self.assertRegex(a, r"^[0-9a-f]{16}$")
    self.assertEqual(self.control.gallery_list(), [b, a])
    self.assertEqual(self.control.gallery_load(b), b"\x01" * self.wall.PICTURE_BYTES)
    self.assertEqual(stat.S_IMODE((self.root / "wall-gallery").stat().st_mode), 0o700)
    self.assertEqual(stat.S_IMODE((self.root / "wall-gallery" / (a + ".rgb")).stat().st_mode), 0o600)
    self.control.gallery_delete(a)
    self.assertEqual(self.control.gallery_list(), [b])
    with self.assertRaises(KeyError): self.control.gallery_load(a)

def test_gallery_rejects_bad_ids_without_touching_files(self):
    outside = self.root / "secret.rgb"; outside.write_bytes(bytes(self.wall.PICTURE_BYTES))
    for bad in ("../secret", "ABCDEF0123456789", "abc", "", None, 7, "0123456789abcdef/"):
        with self.assertRaises(KeyError): self.control.gallery_load(bad)
        with self.assertRaises(KeyError): self.control.gallery_delete(bad)
    self.assertTrue(outside.exists())

def test_gallery_is_capped(self):
    for _ in range(self.wall.GALLERY_LIMIT):
        self.control.gallery_save(bytes(self.wall.PICTURE_BYTES))
    with self.assertRaises(self.wall.GalleryFull):
        self.control.gallery_save(bytes(self.wall.PICTURE_BYTES))

def test_gallery_ignores_stray_and_wrong_size_files(self):  # Review Focus 5
    good = self.control.gallery_save(bytes(self.wall.PICTURE_BYTES))
    gallery = self.root / "wall-gallery"
    (gallery / ".pic-tmp123").write_bytes(b"x")
    (gallery / "0123456789abcdef.rgb").write_bytes(b"short")
    (gallery / "notes.txt").write_text("x")
    self.assertEqual(self.control.gallery_list(), [good])
    with self.assertRaises(KeyError): self.control.gallery_load("0123456789abcdef")
```

(add `import os, stat` to the test imports if missing)

- [ ] **Step 2: Run to verify they fail.** Expected: `AttributeError: gallery_save` / `GALLERY_LIMIT`.

- [ ] **Step 3: Implement.** Id check `re.fullmatch(r"[0-9a-f]{16}", id)` on `str` before any `Path`; list = `*.rgb` files whose stem matches and size == `PICTURE_BYTES`, sorted by `st_mtime` desc; cap counts that list; save via `tempfile.mkstemp(prefix=".pic-", dir=gallery)` + `os.fchmod(fd, 0o600)` + write + `fsync` + `os.replace`; dir created with `mkdir(mode=0o700, parents=True, exist_ok=True)` lazily on first save/list; wrong-size or missing file on load/delete → `KeyError`. Gallery ops hold `self.lock`.

- [ ] **Step 4: Run tests.** Expected: all pass.

- [ ] **Step 5: Commit** — `git commit -m "Add capped wall picture gallery storage"`

### Task 3: Reusable `image-crop.js`

**Files:**
- Create: `wall-display/scripts/led/image-crop.js`
- Create: `tests/test_image_crop.js`

**Interfaces:**
- Produces (global `ImageCrop`, also `module.exports` when defined):
  - `ImageCrop.create(container, {width, height, maxZoom = 8, maxSource = 2048, onChange})` → `{load(blob): Promise<void>, rotate(): void, toCanvas(): HTMLCanvasElement, hasImage(): boolean, clear(): void, destroy(): void}`
  - Pure geometry on `ImageCrop.geometry`, all units in source pixels after rotation:
    - `coverScale(srcW, srcH, frameW, frameH) -> number` (= `max(frameW/srcW, frameH/srcH)`)
    - `rotatedSize(w, h, quarterTurns) -> {width, height}`
    - `clampOffset(view, srcW, srcH, frameW, frameH) -> view` where `view = {x, y, zoom}`; `x, y` are the source-space coordinates of the frame centre; `zoom` multiplies `coverScale` and is clamped to `[1, maxZoom]`
    - `sourceRect(view, srcW, srcH, frameW, frameH) -> {sx, sy, sw, sh}` the region of the (rotated) source shown in the frame.

- [ ] **Step 1: Write the failing test** `tests/test_image_crop.js` (Node, `assert`, `require('../wall-display/scripts/led/image-crop.js')`):

```js
const g = require('../wall-display/scripts/led/image-crop.js').geometry;
assert.strictEqual(g.coverScale(400, 400, 128, 64), 0.32);
assert.deepStrictEqual(g.rotatedSize(3000, 4000, 1), {width: 4000, height: 3000});
assert.deepStrictEqual(g.rotatedSize(3000, 4000, 4), {width: 3000, height: 4000});
// Review Focus 4: portrait, 3 turns, max zoom, dragged far past the edge
const {width: w, height: h} = g.rotatedSize(3000, 4000, 3);
const v = g.clampOffset({x: -1e6, y: 1e6, zoom: 99}, w, h, 128, 64, 8);
assert.strictEqual(v.zoom, 8);
const r = g.sourceRect(v, w, h, 128, 64);
assert.ok(r.sx >= 0 && r.sy >= 0 && r.sx + r.sw <= w + 1e-9 && r.sy + r.sh <= h + 1e-9);
assert.ok(Math.abs(r.sw / r.sh - 2) < 1e-9);
const z = g.clampOffset({x: 0, y: 0, zoom: 0.1}, 400, 400, 128, 64, 8);
assert.deepStrictEqual(g.sourceRect(z, 400, 400, 128, 64), {sx: 0, sy: 100, sw: 400, sh: 200});
console.log('Image crop geometry: OK');
```

(`clampOffset` takes `maxZoom` as the 6th argument.)

- [ ] **Step 2: Run** `node .\tests\test_image_crop.js`. Expected: fails with `Cannot find module`.

- [ ] **Step 3: Implement** `image-crop.js` as an IIFE. `create` builds inside `container`: a `<canvas class="imgcrop-frame">` (CSS width 100%, aspect `width/height`, backing size × `devicePixelRatio`, `touch-action: none`) and an `<input type="range" class="imgcrop-zoom">` (1..maxZoom, step 0.01); injects one `<style id="imgcrop-style">` once. `load`: `createImageBitmap(blob, {imageOrientation: 'from-image'})`, falling back to an `<img>` + object URL; downscale so the longest side ≤ `maxSource` into an offscreen canvas; reset rotation and view. `rotate`: quarterTurns = (q + 1) % 4, rebuild the rotated source canvas, reset view. Pointer Events with `setPointerCapture`: one pointer pans, two pointers pinch (zoom by distance ratio around the midpoint); `wheel` (passive: false, `preventDefault`) zooms by `Math.exp(-deltaY * 0.0015)`. Every change → `clampOffset` → redraw → `onChange()`. `toCanvas()` draws `sourceRect` into a new `width×height` canvas with `imageSmoothingQuality = 'high'`. `destroy` removes listeners and the elements it added. Export with `if (typeof module !== 'undefined') module.exports = api; else window.ImageCrop = api;`.

- [ ] **Step 4: Run** `node .\tests\test_image_crop.js`. Expected: `Image crop geometry: OK`.

- [ ] **Step 5: Commit** — `git commit -m "Add reusable image crop selector"`

### Task 4: HTTP API, per-path body limit, script route, deploy list

**Files:**
- Modify: `wall-display/scripts/led/wall_control.py` (`_Handler`)
- Modify: `deploy/file-lists.json` (wall `files`: add `"image-crop.js"`)
- Test: `tests/test_wall_control.py`

**Interfaces:**
- Consumes: Task 1 + 2 methods, `GalleryFull`, `PICTURE_BYTES`; `image-crop.js` from Task 3.
- Produces: the endpoint table in the spec (exact bodies and responses), including `GET /api/wall/status` → `{"enabled": bool, "brightness": int}` and `MAX_PICTURE_BODY = 40960`.

- [ ] **Step 1: Write the failing tests** (use existing `start_wall()` / `request()`; `PIX = base64.b64encode(bytes(24576)).decode()`):

```python
def test_picture_endpoint_shows_and_saves(self):
    s = self.start_wall()
    st, raw, _ = self.request(s, "POST", "/api/wall/picture", {"pixels": PIX, "seconds": 30, "save": False})
    self.assertEqual((st, json.loads(raw)), (200, {"picture": True, "seconds": 30, "saved": None}))
    self.assertEqual(self.control.current_picture(), bytes(24576))
    st, raw, _ = self.request(s, "POST", "/api/wall/picture", {"pixels": PIX, "seconds": None, "save": True})
    saved = json.loads(raw)["saved"]
    self.assertEqual(self.control.gallery_list(), [saved])
    st, raw, _ = self.request(s, "GET", "/api/wall/gallery")
    self.assertEqual(json.loads(raw), {"pictures": [saved]})
    st, raw, _ = self.request(s, "GET", "/api/wall/gallery/" + saved)
    self.assertEqual(json.loads(raw), {"pixels": PIX})
    self.control.set_enabled(True)
    st, raw, _ = self.request(s, "POST", "/api/wall/picture", {"gallery": saved, "seconds": 5})
    self.assertEqual((st, json.loads(raw)), (200, {"picture": True, "seconds": 5}))
    st, raw, _ = self.request(s, "POST", "/api/wall/gallery/delete", {"id": saved})
    self.assertEqual((st, json.loads(raw)), (200, {"deleted": True}))

def test_picture_requests_are_validated(self):
    s = self.start_wall()
    short = base64.b64encode(bytes(24575)).decode()
    for body in ({"pixels": short, "seconds": 5, "save": False},
                 {"pixels": PIX[:-4] + "!!!!", "seconds": 5, "save": False},
                 {"pixels": PIX, "seconds": True, "save": False},
                 {"pixels": PIX, "seconds": 5},
                 {"pixels": PIX, "seconds": 5, "save": False, "gallery": "0" * 16},
                 {"gallery": "0" * 16, "seconds": 5, "save": False},
                 {"pixels": PIX, "seconds": 5, "save": "yes"}):
        self.assertEqual(self.request(s, "POST", "/api/wall/picture", body)[0], 400, body)
    self.assertIsNone(self.control.current_picture())

def test_unknown_or_malformed_gallery_ids_are_404(self):  # Review Focus 1
    s = self.start_wall()
    for path in ("/api/wall/gallery/0123456789abcdef", "/api/wall/gallery/..%2Fwall-state.json",
                 "/api/wall/gallery/0123456789ABCDEF", "/api/wall/gallery/0123456789abcdef/",
                 "/api/wall/gallery/0123456789abcdef?x=1"):
        self.assertEqual(self.request(s, "GET", path)[0], 404, path)
    self.assertEqual(self.request(s, "POST", "/api/wall/picture", {"gallery": "0123456789abcdef", "seconds": 5})[0], 404)
    self.assertEqual(self.request(s, "POST", "/api/wall/gallery/delete", {"id": "../x"})[0], 404)

def test_full_gallery_is_409_and_shows_nothing(self):
    s = self.start_wall()
    for _ in range(50): self.control.gallery_save(bytes(24576))
    st, _, _ = self.request(s, "POST", "/api/wall/picture", {"pixels": PIX, "seconds": 5, "save": True})
    self.assertEqual(st, 409); self.assertIsNone(self.control.current_picture())

def test_body_limits_are_per_path(self):
    s = self.start_wall()
    big = {"pixels": "A" * 41000, "seconds": 5, "save": False}
    self.assertEqual(self.request(s, "POST", "/api/wall/picture", big)[0], 413)
    self.assertEqual(self.request(s, "POST", "/api/wall/message", {"text": "a" * 5000})[0], 413)
    self.assertEqual(self.request(s, "POST", "/api/wall/brightness", {"brightness": 1, "x": "a" * 5000})[0], 413)

def test_brightness_endpoint_and_status(self):
    s = self.start_wall()
    st, raw, _ = self.request(s, "POST", "/api/wall/brightness", {"brightness": 40})
    self.assertEqual((st, json.loads(raw)), (200, {"brightness": 40}))
    for bad in ({"brightness": 0}, {"brightness": True}, {"brightness": 40, "x": 1}):
        self.assertEqual(self.request(s, "POST", "/api/wall/brightness", bad)[0], 400)
    self.assertEqual(json.loads(self.request(s, "GET", "/api/wall/status")[1]), {"enabled": True, "brightness": 40})

def test_matrix_has_no_picture_gallery_or_brightness(self):
    s = self.start_wall()
    self.assertEqual(self.request(s, "POST", "/api/matrix/picture", {"pixels": PIX, "seconds": 5, "save": False})[0], 404)
    self.assertEqual(self.request(s, "POST", "/api/matrix/brightness", {"brightness": 5})[0], 404)
    self.assertEqual(self.request(s, "GET", "/api/matrix/gallery")[0], 404)

def test_crop_script_is_served_with_host_checks(self):
    s = self.start_wall()
    st, raw, headers = self.request(s, "GET", "/image-crop.js")
    self.assertEqual(st, 200); self.assertIn(b"ImageCrop", raw)
    self.assertEqual(headers["Content-Type"], "text/javascript; charset=utf-8")
    self.assertEqual(self.request(s, "GET", "/image-crop.js", headers={"Host": "evil.example"})[0], 403)
```

Note: matrix `404` means the handler must check the path is known *before* forwarding; existing matrix paths are unchanged. Update the existing `GET /api/wall/status` assertion(s) for the added `brightness` key if any test compares the whole body.

- [ ] **Step 2: Run to verify they fail.** Expected: new tests fail (404/400 mismatches, missing keys).

- [ ] **Step 3: Implement** in `_Handler`: in `do_POST`, look up the path first (unknown → `404`), pick `MAX_PICTURE_BODY` for `/api/wall/picture` else `MAX_BODY`, then read. Picture: exact key set `{"pixels","seconds","save"}` or `{"gallery","seconds"}`; base64 strict decode → `binascii.Error` mapped to `400`; on `save` call `gallery_save` first (`GalleryFull` → `409 {"error": "gallery full"}`), then `show_picture`. Gallery form: `gallery_load` (`KeyError` → `404`). Delete: exact key `{"id"}`, `KeyError` → `404`. Brightness: exact key `{"brightness"}`. In `do_GET`: `/image-crop.js`, `/api/wall/gallery`, and `/api/wall/gallery/<id>` with `re.fullmatch(r"/api/wall/gallery/([0-9a-f]{16})", self.path)`; anything else unchanged/`404`. Note `KeyError` is currently caught as `400` in `do_POST`; handle gallery `KeyError`s explicitly before that catch. Add `"image-crop.js"` to the wall list in `deploy/file-lists.json` (alphabetical, after `"drawerYouTube.py"`).

- [ ] **Step 4: Run tests.** Expected: all pass. Then verify packaging (local, safe):

Run: `.\deploy\deploy.ps1 -Target wall -Action Package -OutputPath "$env:TEMP\wall.zip"` — Expected: succeeds and the archive contains `image-crop.js`.

- [ ] **Step 5: Commit** — `git commit -m "Add wall picture, gallery and brightness endpoints"`

### Task 5: Display loop — picture rendering and brightness in `up87.py`

**Files:**
- Modify: `wall-display/scripts/led/up87.py` (`UP87Matrix.run`)
- Modify: `tests/test_display_regressions.py` (`_fake_pil`: add `image_module.frombytes = lambda mode, size, data: FakeImage()` and a `FakeImage.copy` returning a new `FakeImage` tagged `picture=True` when the source had it — or equivalent the builder prefers)
- Test: `tests/test_wall_control.py` (extend the existing loop test pattern into a new test)

**Interfaces:**
- Consumes: `control.current_picture()`, `control.get_brightness()`, `control.get_enabled()`, `control.next_message()`.
- Produces: no new API. Behavior: picture frame = copy of cached `Image.frombytes("RGB", (128, 64), raw)`; `step`/`element` not advanced while a picture shows; `self.matrix.brightness` set whenever `get_brightness()` differs from the last applied value (also on the first frame).

- [ ] **Step 1: Write the failing test** `test_wall_shows_picture_with_text_and_resumes` reusing the scaffolding of `test_wall_renders_one_time_message_when_off_and_resumes_background_when_on` (factor its stub setup into a helper `_load_up87(self, frames, background_calls, submitted)` returning `(module, matrix)`; `matrix` gains a settable `brightness` attribute). Assertions:
  - Wall off, `show_picture(px, None)`, `enqueue("hi")`, run 4 frames: `background_calls == []`; every frame came from the picture (tag set by fake `frombytes`/`copy`), first frame has `message`; the cached picture object itself never has `message` set (Review Focus 2).
  - Wall on, `show_picture(px, None)`, run 4 frames: `background_calls == []` (rotation paused, not advanced).
  - Timed picture expiring after frame 2 (patch `wall_control.time.monotonic` with an increasing sequence), wall off: frames 3–4 are not picture frames and `background_calls == []` (back to dark — Review Focus 3); with wall on, the first background call after expiry is step `0` of element `0`.
  - `set_brightness(70)` before run: `matrix.brightness == 70` after the run.

- [ ] **Step 2: Run to verify it fails.** Expected: assertion failures (picture never drawn, brightness unset).

- [ ] **Step 3: Implement** in `run()`: at the top of each frame read `brightness = self.control.get_brightness()` when `control` exists and set `self.matrix.brightness` if changed. Then `raw = self.control.current_picture()`; if `raw is not None`: rebuild the cached image only when `raw is not self._pictureRaw`, `img = self._pictureImg.copy()`, skip the step/element advance; else existing logic. Keep the camelCase legacy style.

- [ ] **Step 4: Run tests.** Expected: all pass (including the unchanged message test).

- [ ] **Step 5: Commit** — `git commit -m "Render wall pictures and apply brightness in display loop"`

### Task 6: Control page — picture, gallery, delete dialog, brightness

**Files:**
- Modify: `wall-display/scripts/led/control.html`
- Modify: `tests/test_control_page.js`

**Interfaces:**
- Consumes: `ImageCrop.create(...)` (Task 3); endpoints (Task 4).
- Produces: page only.

- [ ] **Step 1: Extend the failing test.** The test currently fakes `document.getElementById` over a fixed id list; extend the fake DOM minimally (`createElement` returning stub elements with `append`, `classList`, `addEventListener`, `getContext`; `hidden` flags; a stub `<dialog>` with `showModal`/`close`; stub `ImageCrop.create` whose `toCanvas()` returns a canvas whose `getImageData` yields 128×64 RGBA with R=1,G=2,B=3,A=255; `btoa` from Node `Buffer`). Assertions:
  - Selecting target `matrix` hides the picture and brightness sections; `wall` shows them.
  - Upload send with seconds `45`, keep unchecked, save checked → `POST /api/wall/picture` body `{pixels, seconds: 45, save: true}` where `Buffer.from(pixels, 'base64')` is 24576 bytes repeating `01 02 03`; status `"Picture shown for 45 s. Saved to gallery."`.
  - Keep checked → `seconds: null`; status `"Picture shown until the next control."`.
  - Gallery open → `GET /api/wall/gallery` then one `GET /api/wall/gallery/<id>` per id; picking a tile then send → body `{gallery: id, seconds: …}` (no `save` key).
  - Tile × → dialog `showModal` called, **no** request yet; Cancel → no request; × then Delete → `POST /api/wall/gallery/delete` `{id}` and tile removed.
  - Brightness slider `change` with value `"40"` → `POST /api/wall/brightness` `{brightness: 40}`; status `"Brightness 40."`. Status response initialises the slider value.
  - Existing assertions (mode, messages, error text via `textContent`) still pass.

- [ ] **Step 2: Run** `node .\tests\test_control_page.js`. Expected: fails.

- [ ] **Step 3: Implement** in `control.html`: `<script src="/image-crop.js"></script>` before the inline script; sections and copy exactly as in the spec "control.html" section (default seconds 30, `min=1 max=86400`, keep disables seconds, "Save to gallery" hidden when a gallery picture is picked, "Show on wall" disabled until something is loaded/picked, × buttons ≥ 32 px, `<dialog>` with "Delete this picture?" / Cancel / Delete). RGBA → RGB bytes → base64 in chunks (`String.fromCharCode` over ≤ 8192-byte slices, then `btoa`). Generalise `send()` so the status text comes from a per-call formatter instead of the current `queued`/`enabled` ternary. Gallery tiles draw raw RGB into a 128×64 canvas via `ImageData`. Keep the page responsive at phone width (crop frame 100% width, preview `image-rendering: pixelated`).

- [ ] **Step 4: Run** both JS tests and the Python suite. Expected: all pass.

- [ ] **Step 5: Commit** — `git commit -m "Add picture, gallery and brightness controls to the page"`

### Task 7: README and final verification

**Files:**
- Modify: `README.md` ("Home-network display control" section, API list near line 354, tests table near line 421)

- [ ] **Step 1: Document**: the new endpoints (table from the spec), the per-path body limit (40 KiB picture / 4 KiB others), unsaved pictures are memory-only and a restart shows none, gallery location `/var/lib/displays/wall-gallery` (`0700`, files `0600`, cap 50, ~1.2 MB, not touched by deploy/rollback), brightness persisted in `wall-mode.json` (default 20), and that anyone who can reach the page can view and delete gallery pictures. Add `test_image_crop.js` to the tests section.

- [ ] **Step 2: Verify**: full Python suite (WSL), both Node tests, and the wall package build from Task 4. Expected: all green; report counts and that Python ran on WSL 3.12, not the Pi interpreter.

- [ ] **Step 3: Commit** — `git commit -m "Document wall pictures, gallery and brightness"`

Deployment (`-Action Test` / `Deploy` on the wall) is **not** part of this plan; it needs separate approval from the owner, followed by visual confirmation on the LEDs.
