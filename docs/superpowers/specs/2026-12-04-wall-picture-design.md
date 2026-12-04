# Wall picture, gallery and brightness — design

Date: 2026-12-04. Status: draft for approval.

## Intent

The owner wants to put a picture from their phone or desktop on the 128×64
wall display from the existing control page, for a chosen time or until the
next control action, and have the wall return to exactly what it was doing.
By default a picture is transient and nothing about it stays on the Pi; on
request it is saved to a small gallery on the wall Pi so it can be shown again
with one tap. The crop/scale selector must be a small, self-contained piece
that can be copied into other projects. The page also gets a brightness
control for the wall.

## Goals

- "Picture" section on `control.html`, visible only when the target is
  "Wall": choose a photo or pick one from the gallery, pick the visible part
  in a fixed 2:1 frame, rotate, set a duration, optionally save, send.
- All image work (decode, orientation, rotate, crop, scale) happens in the
  browser. The Pi only ever receives, stores and returns exactly 128×64 RGB
  pixels.
- Gallery of finished pictures with in-page delete confirmation.
- Brightness slider for the wall, applied immediately and remembered.
- Works with touch (drag, pinch) and mouse (drag, wheel), phone and desktop.
- Crop selector is a standalone, dependency-free script reusable elsewhere.

## Non-goals

- No picture or brightness control for the matrix display.
- No storing original photos, no re-cropping saved pictures, no queue of
  pictures, no slideshow.
- No server-side image decoding or resizing.
- No change to the services, entry points, or existing endpoints' behavior.

## Anti-goals (failure even if it "works")

- Picture data written to disk on the Pi when "Save to gallery" is off
  (state file, temp file, cache, log).
- The wall coming back from a restart showing a picture.
- Weakening the security model: HTTP fallback, relaxed host/origin checks, or
  a larger body limit for anything other than the picture endpoint.
- The display loop blocking or stuttering because of picture handling.
- Unbounded disk use by the gallery.

## Behavior (decided by the owner)

- Sending a picture shows it immediately, replacing whatever is on the wall:
  normal rotation (logo / YouTube / clock) or the dark "off" screen.
- When the picture ends, the wall returns to what it was showing: dark if it
  was off; the normal rotation if it was on.
- Duration: a number of seconds, or "keep until the next control".
- A text message does **not** end the picture; it scrolls over it, the same
  way it scrolls over the clock today.
- Every other wall control ends the picture: turning the wall on or off, and
  sending a new picture (which replaces it).
- A restart (service, reboot, power loss) comes back without a picture on
  screen.
- Crop interaction is option **A**: fixed 2:1 frame; the user drags the
  picture under it and zooms with pinch, mouse wheel, or a slider.
- A rotate button turns the picture 90° per press, one direction only.
- "Save to gallery" is optional when sending a new picture. Without it,
  nothing remains on the Pi.
- A "Gallery" button next to the upload opens the saved pictures; picking one
  shows it on the wall with the same duration options.
- The gallery stores the **finished 128×64 picture**, not the original.
- Each gallery picture has a small × that deletes it after an in-page
  confirmation dialog (not the browser's `confirm()`).
- Brightness of the wall is adjustable from the page.

## Design calls (mine — check these)

1. **Matrix controls don't touch the wall picture.** "Other controls" means
   wall controls. "Check mode" (a read) doesn't end it either.
2. **Brightness changes don't end the picture** (you adjust brightness while
   looking at it). Gallery deletes don't either, even of the picture on screen.
3. **Turning on/off always ends the picture**, even if the mode doesn't
   change (e.g. "Turn on" while already on).
4. **The rotation pauses while a picture shows** and resumes at the same
   element and step (it doesn't skip ahead).
5. **Duration range** 1–86400 s (24 h), default 30; the "keep" checkbox
   disables the seconds field. Expiry uses a monotonic clock.
6. **Rotation is clockwise.** Rotating resets the pan/zoom to "fit to cover".
7. **Zoom range:** minimum is "picture just covers the frame" (no empty
   borders ever), maximum 8× that.
8. **Large photos** are downscaled in the browser on load (longest side
   ≤ 2048 px). EXIF orientation is honoured via
   `createImageBitmap(file, {imageOrientation: 'from-image'})`, falling back
   to an `<img>` element, which modern browsers also auto-orient.
9. **Preview** at the wall's real size (128×64, pixelated, scaled up 2× on
   wide screens) updates live while cropping or after picking from the gallery.
10. **Gallery cap: 50 pictures** (≈1.2 MB). Saving when full is refused with
    `409 "gallery full"` and the picture is **not** shown; the page says to
    delete some first.
11. **Gallery order:** newest first. Saved pictures have no names.
12. **Brightness range 1–100** (the `rgbmatrix` range), default 20 (today's
    hard-coded value), stored in the existing wall state file. The slider
    sends on release (`change`), not on every move.
13. **Status text** after sending: "Picture shown for 30 s." / "Picture shown
    until the next control." (+ " Saved to gallery." when saved);
    "Brightness 40." after a brightness change.

## API and security

All new endpoints are on the existing wall server: same TLS-only listener,
same host/origin checks, same socket timeouts and headers. None are
forwarded to the matrix; `/api/matrix/picture`, `/api/matrix/gallery…` and
`/api/matrix/brightness` are `404`.

`<pixels>` is always base64 (standard alphabet, padded) of exactly 24 576
bytes: 128×64 RGB, row-major. The Pi decodes strictly
(`base64.b64decode(value, validate=True)`), checks the length, and never
parses an image file format.

| Method / path | Body | Response |
|---|---|---|
| `POST /api/wall/picture` | `{"pixels": <pixels>, "seconds": 30, "save": false}` | `200 {"picture": true, "seconds": 30, "saved": null}` or `"saved": "<id>"`; `409` gallery full |
| `POST /api/wall/picture` | `{"gallery": "<id>", "seconds": null}` | `200 {"picture": true, "seconds": null}`; `404` unknown id |
| `GET /api/wall/gallery` | — | `200 {"pictures": ["<id>", …]}` newest first |
| `GET /api/wall/gallery/<id>` | — | `200 {"pixels": <pixels>}`; `404` unknown id |
| `POST /api/wall/gallery/delete` | `{"id": "<id>"}` | `200 {"deleted": true}`; `404` unknown id |
| `POST /api/wall/brightness` | `{"brightness": 40}` | `200 {"brightness": 40}` |
| `GET /api/wall/status` | — | now `{"enabled": true, "brightness": 20}` |
| `GET /image-crop.js` | — | the script, `text/javascript; charset=utf-8` |

- `seconds`: integer 1–86400 or `null`; `bool` rejected. `save`: boolean.
  Each body has exactly the listed keys (picture: either the
  `pixels`/`seconds`/`save` form or the `gallery`/`seconds` form); anything
  else is `400`.
- Gallery ids are server-generated `secrets.token_hex(8)` (16 lowercase hex
  chars), validated with `[0-9a-f]{16}` before any filesystem use; files are
  `<id>.rgb` in the gallery directory. No user-supplied names ever reach the
  filesystem.
- **Body limit:** only `POST /api/wall/picture` accepts up to 40 KiB (base64
  payload is 32 768 chars plus JSON overhead). Every other path keeps the
  4 KiB limit; the limit is chosen from the path *before* reading the body.
  Larger → `413`.
- README "Home-network display control" section documents the new endpoints,
  the per-path body limit, that unsaved pictures are memory-only, where the
  gallery lives and its cap, and that anyone who can reach the page can view
  and delete gallery pictures (same trust model as the rest of the page).

## Server side

### `wall_control.py`

Stays standard-library only. `WallControl(state_path, gallery_dir=None,
queue_size=8)`; when `gallery_dir` is `None` it defaults to a `wall-gallery`
directory next to the state file (in production
`/var/lib/displays/wall-gallery`, created `0700`).

- State file `{"enabled": bool, "brightness": int}`; a missing `brightness`
  reads as 20 (existing files stay valid). Writes stay atomic (temp file +
  `fsync` + `os.replace`); one private helper writes both fields.
- `get_brightness()` / `set_brightness(value)` — `int` 1–100, `bool`
  rejected, persisted.
- `show_picture(pixels, seconds)` — validates `pixels` (bytes, length 24576)
  and `seconds` (`int` 1–86400 or `None`), stores the bytes and a monotonic
  deadline (or `None`) in memory. Raises `ValueError` on bad input.
- `current_picture()` — returns the bytes, or `None` once expired (clears
  them on expiry).
- `set_enabled(...)` clears the picture (after a successful state write).
  Messages and brightness don't.
- Gallery: `gallery_list()` (newest first by mtime), `gallery_load(id)`,
  `gallery_save(pixels)` → id (refuses at 50 with a dedicated exception the
  handler maps to `409`), `gallery_delete(id)`. Saves are atomic (temp file
  in the gallery dir + `fsync` + `os.replace`), files `0600`. Unknown ids
  raise `KeyError` → `404`. Ids are validated before building paths.
- The handler for the pixels form validates everything and, if `save`, saves
  first; only then shows the picture, so a full gallery shows nothing.

### `up87.py`

- In `run()`, per frame: if `control.current_picture()` returns bytes, build
  the image with `Image.frombytes("RGB", (128, 64), raw)` (cached against the
  bytes object so it's built once per picture), draw a **copy** for this
  frame, apply `decorate()` (text scrolls over it), and do **not** advance
  `step`/`element`. Otherwise the existing enabled/off logic runs unchanged.
- Brightness: when `control.get_brightness()` differs from the last applied
  value, set it on the matrix (and on the frame canvas if the binding
  requires it — the builder verifies against the installed `rgbmatrix`
  Python binding). Applied once at start too, overriding `ledbase`'s 20.
  `ledbase.py` itself is unchanged.

## Front end

### `image-crop.js` (reusable)

New file `wall-display/scripts/led/image-crop.js`, plain browser script, no
dependencies, nothing wall-specific. Exposes one global factory:

```js
const crop = ImageCrop.create(containerElement, {
  width: 128, height: 64,          // output size; frame aspect = width/height
  maxZoom: 8,                      // optional
  onChange: () => {}               // optional, after any pan/zoom/rotate/load
});
await crop.load(file);             // File/Blob → shown "cover"-fitted
crop.rotate();                     // +90° clockwise
crop.toCanvas();                   // → <canvas width×height> of the selection
crop.hasImage();                   // boolean
crop.clear();                      // back to empty
crop.destroy();                    // removes listeners and DOM it added
```

It builds its own DOM inside the container: the frame (a `<canvas>` sized to
the container width at the frame aspect, device-pixel-ratio aware) and a zoom
slider. Input via Pointer Events (one pointer = drag, two = pinch), `wheel`
(with `preventDefault`) for desktop zoom, and `touch-action: none` on the
frame so the page doesn't scroll while cropping. Pan is clamped so the
picture always covers the frame. Minimal scoped CSS is injected once with a
class prefix (`imgcrop-`). The file input, the rotate button (calling
`crop.rotate()`) and sending belong to the host page. Works as a classic
`<script src>` (also attaches `module.exports` when present, for the Node
test). Geometry (cover fit, clamping, zoom limits, rotation, output mapping)
lives in pure functions exposed for testing.

### `control.html`

- Loads `<script src="/image-crop.js">`.
- **Brightness** (wall only): range slider 1–100, initialised from
  `GET /api/wall/status`, sends `POST /api/wall/brightness` on `change`.
- **Picture section** (wall only):
  - "Choose picture" (file input, `accept="image/*"`) and "Gallery" button.
  - Crop container, "Rotate ↻" button, live 128×64 preview canvas.
  - Seconds input (1–86400, default 30), "Keep until the next control"
    checkbox, "Save to gallery" checkbox (only for a new upload), "Show on
    wall" button (disabled until a picture is loaded or picked).
  - New upload send: `crop.toCanvas()` → `getImageData` → RGB bytes →
    base64 → `POST /api/wall/picture` with `pixels`/`seconds`/`save`.
- **Gallery** panel: grid of 128×64 canvases (pixelated) drawn from
  `GET /api/wall/gallery/<id>`. Tapping one selects it (crop area hidden,
  preview shows it, "Show on wall" sends the `gallery` form). Each tile has a
  small × button (≥ 32 px touch target) opening an in-page `<dialog>` via
  `showModal()`: "Delete this picture?" with Cancel / Delete. Delete calls
  `POST /api/wall/gallery/delete`, then removes the tile.
- All server text is inserted with `textContent`, never `innerHTML`.

### Serving and deployment

`_Handler.do_GET` serves `GET /image-crop.js` from next to
`wall_control.py`. `deploy/file-lists.json` gains `image-crop.js` for the
wall target. The gallery directory is runtime data under `/var/lib/displays`
and is never deployed, backed up by, or deleted by the deploy helper.

## Tests

- `tests/test_wall_control.py`:
  - State: old `{"enabled": …}` files load with brightness 20; brightness
    validation (range, bool, type) and persistence; picture validation
    (length, types, bool seconds, range); expiry with a patched monotonic
    clock; `None` = no expiry; `set_enabled` clears the picture; messages and
    brightness don't; with `save` off nothing new appears in the state or
    gallery directories.
  - Gallery: save/list order/load/delete, cap of 50 → full error, id
    validation (path traversal attempts like `../x`, uppercase, wrong length
    → `400`/`404` without touching the filesystem), file mode `0600`.
  - HTTP: each endpoint's success and error codes from the table; picture
    body > 40 KiB → `413`; other paths still `413` above 4 KiB; bad base64 /
    wrong length / extra or mixed keys → `400`; full gallery → `409` and no
    picture shown; matrix variants → `404`; `GET /image-crop.js` served with
    host/origin checks.
- `tests/test_display_regressions.py`: `UP87Matrix.run` with stubs shows the
  picture, doesn't advance the rotation, still decorates text over it, and
  resumes afterwards; off + picture → picture → dark; brightness change is
  applied to the (stub) matrix.
- `tests/test_control_page.js`: picture and brightness sections hidden for
  matrix; upload send builds the right body (stub `ImageCrop`); keep sends
  `null`; save flag; gallery pick sends the `gallery` form; delete only after
  confirming in the dialog; brightness posts on change; status texts.
- `tests/test_image_crop.js` (new): pure geometry — cover fit, pan clamping,
  zoom limits, rotate swaps dimensions, output mapping.

## Left to the builder

Exact CSS and layout, element IDs, helper names, how the geometry helpers are
factored inside `image-crop.js`, and error message wording.
