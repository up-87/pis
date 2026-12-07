# Raspberry Pi displays

Source, deployment tooling and tests for two home LED displays, each driven by
its own Raspberry Pi:

| Display | Pi host | Hardware | Normal content | Service |
| --- | --- | --- | --- | --- |
| Wall | `pi@wall-display` | 128×64 RGB panel via `rgbmatrix` (hzeller/rpi-rgb-led-matrix) | Rotating UP87 logo, YouTube subscriber count and clock | `display-wall.service` |
| Matrix | `pi@matrix-display` | MAX7219 LED matrix via `luma.led_matrix` | Pac-Man animation | `display-matrix.service` |

The wall Pi also hosts a small HTTPS page from which a phone or PC on the home
network can switch either display's normal mode off/on or queue a scrolling
message.

Deployment runs from a Windows PC over SSH using explicit per-file allowlists;
no Git checkout or hosting service is needed on the Pis.

## Architecture

```
 phone / PC ──HTTPS (self-signed, no password)──▶ wall Pi :8765
                                                   up87.py ──▶ RGB panel
                                                   └─ wall_control.py (page + /api/*)
                                                         │ HTTPS, pinned CA + inter-Pi token
                                                         ▼
                                                  matrix Pi :8766
                                                   Pac.py ──▶ MAX7219
                                                   └─ matrix_control.py (/status /mode /message)
```

- **Wall** (`wall-display/scripts/led/`): `up87.py` is the entry point. It
  subclasses `ledbase.LedBase` (which configures `RGBMatrix`) and cycles
  through *drawers* (`drawerUP87`, `drawerYouTube`, `drawerClock`), each
  returning a 128×64 PIL image per step. `decoratorText.DecoratorText` overlays
  scrolling text. `wall_control.py` holds the persisted on/off state, the
  bounded message queue and a threaded HTTPS server that serves
  `control.html` and forwards matrix requests.
- **Matrix** (`matrix-display/scripts/`): `starter.sh` runs
  `clock/MatrixCleaner.py` then `clock/Pac.py`. `Pac.py` draws the Pac-Man
  scene with `luma` and, when run as the service, starts
  `clock/matrix_control.py` (state, queue and an HTTPS API that accepts only
  the wall Pi with the shared token).
- **State and secrets** live only on the Pis: `/etc/displays/control.json`,
  TLS keys/certificates and `youtube.env` under `/etc/displays` (root, `0700`
  directory, `0600` files); mode state under `/var/lib/displays/*-mode.json`
  and saved wall pictures under `/var/lib/displays/wall-gallery/`.
- **Deployment** (`deploy/`): `deploy.ps1` packages the files listed in
  `file-lists.json` and runs the root-owned helper `pi_deploy.py` on the Pi,
  which backs up, copies in place, restarts the systemd unit and rolls back on
  failure.

### Repository layout

```
deploy/
  deploy.ps1            Windows entry point: Deploy, Test, Package, ListBackups, Rollback
  pi_deploy.py          Helper installed on each Pi (backup / copy / restart / rollback)
  file-lists.json       Per-target allowlist of deployed files and exclusion globs
  systemd/              display-wall.service, display-matrix.service
  inspection.md         Recorded Pi state and pre-migration backups (2026-12-01)
wall-display/
  scripts/led/          Wall application (deployed to /home/pi/scripts/led)
  video/                Patched video-viewer source, built on the Pi by hand (not deployed)
  rgb-matrix.sh         Adafruit RGB driver installer — never run by deployment
matrix-display/
  scripts/              Matrix application (deployed to /home/pi/scripts)
  scripts/clock/base/   RollingClock variants (inactive)
tests/                  Hardware-independent unittest suites + control-page JS test
docs/superpowers/       Design spec and plan for the display control feature
```

Several scripts are legacy or inactive but still deployed so the Pis match the
source: the FIFO-driven rolling clock (`RollingClockPiper.py`,
`rolling_clock_*.sh`, `LedClock.py`, `backup.py`), `up87piper.py` (retired TCP
5555 listener), `up87message.*`, `minimalclock.py`, `image-scroller.py`,
`matrixApp.py` and `ImgTest.py`.

## Current Pi configuration

The two Pis were inspected and migrated on 2026-12-01. The actual launch
commands were preserved rather than guessing from inactive scripts:

- `wall-display` runs `/usr/bin/python3 /home/pi/scripts/led/up87.py` through
  `display-wall.service`, as root from `/`.
- `matrix-display` runs `/bin/sh /home/pi/scripts/starter.sh` through
  `display-matrix.service`, as root from `/`; the starter clears the matrix and
  then starts Pac-Man.
- Both services are enabled, and their verified display launch lines are
  commented in `/etc/rc.local`. Each Pi has a restricted pre-migration backup;
  details and checksums are recorded in `deploy/inspection.md`.
- Both application allowlists have now been deployed; the wall passed a real
  rollback test and was returned to the updated source before the matrix update.

For video (2026-12-04, done by hand, not by deployment) the wall Pi
additionally has:

- `libavcodec-dev libavformat-dev libswscale-dev libavutil-dev` (Debian
  libav 5.1) installed with `apt`.
- The patched `video-viewer` from `wall-display/video/` built against the
  existing `/home/pi/rpi-rgb-led-matrix/lib` and installed as
  `/home/pi/rpi-rgb-led-matrix/utils/video-viewer` (root, `0755`; the
  upstream build is kept as `video-viewer.orig`). See
  `wall-display/video/README.md` for the build command. The panel is wired
  through an Adafruit HAT in PWM mode, so the viewer needs
  `--led-gpio-mapping=adafruit-hat-pwm`; `ledbase.VIEWER_PANEL_FLAGS` passes it.
- `yt-dlp` as the official standalone `yt-dlp_linux_aarch64` binary in
  `/usr/local/bin/yt-dlp` (root, `0755`). Debian's package is too old for
  YouTube. Update it by hand when YouTube links stop working:
  `sudo /usr/local/bin/yt-dlp -U`.

The live wall launcher is `up87.py`, not the old `up87piper.py` listener;
TCP 5555 is not listening. The matrix runs Pac-Man, not the FIFO-controlled
clock. The HTTPS changes described below do not become active until configured
and deployed. The old `up87piper.py` listener is retired.

## Prerequisites

- Windows PowerShell, `ssh.exe` and `scp.exe` available on `PATH`.
- SSH access as `pi` to `pi@wall-display` and `pi@matrix-display` with host keys
  already accepted; deployment uses non-interactive SSH and will not weaken
  SSH settings.
- `sudo -n true` must work on the selected Pi. The command stops before any
  service interruption if SSH or non-interactive `sudo` is unavailable.
- The Pis need the existing Python/systemd installations, OpenSSL 1.1.1 or
  newer for TLS certificate generation and tests, and enough free space for a
  staged package and restricted backup. Routine deployment does not
  install dependencies, upgrade Raspberry Pi OS, alter driver/boot settings,
  or run `wall-display/rgb-matrix.sh`.

The inspected runtimes are Python 3.11.2 on `wall-display` (Pillow and the
native `rgbmatrix` binding) and Python 3.9.2 on `matrix-display` (Pillow,
`luma.led_matrix`, and `luma.core`). The helper checks imports using the
service interpreter before stopping anything. Source shared by the matrix
must therefore stay compatible with Python 3.9.

## Deploy an update

Run the command from this project directory and deploy **one target at a time**.
For the first control-page deployment, deploy the matrix first:

```powershell
.\deploy\deploy.ps1 -Target matrix -Action Deploy
```

Check the service and logs, then physically verify the matrix before deploying
the wall:

```powershell
.\deploy\deploy.ps1 -Target wall -Action Deploy
```

The command builds a ZIP from `deploy/file-lists.json`, validates every listed
source path, checks exclusions and checksums, transfers it to a unique staging
path, and runs the root-owned Pi helper. The helper checks service state,
dependencies, disk space, package paths, and an update lock before stopping
anything. It backs up allowlisted files and metadata, records files that were
previously absent, copies only listed files in place, restarts the service, and
checks that it is active. It never silently deletes Pi files not in the
allowlist. If a copy or start fails, it attempts to restore the saved files,
remove only new files recorded for that update, and restart the previous
service; its error reports both the original and any rollback failure.

The package excludes secrets, Python caches, the matrix FIFO, the RGB-matrix
driver tree, nested repositories, and other unlisted Pi files. A new source
file is only deployed once it is added to `deploy/file-lists.json`. Do not add
a remote-only file to the allowlist until its differences have been reviewed.
The helper and file list are installed root-owned under `/usr/local`; each Pi
locks updates to prevent overlap. Do not run both targets in parallel.

Optional commands:

```powershell
# Run the fixture and YouTube-key tests on the selected Pi's Python version.
# This stages files temporarily and does not stop or change the display service.
.\deploy\deploy.ps1 -Target wall -Action Test

# Build a local package only (no SSH or Pi changes).
.\deploy\deploy.ps1 -Target matrix -Action Package -OutputPath "$env:TEMP\matrix-display.zip"

# List helper-managed backup IDs for a target.
.\deploy\deploy.ps1 -Target wall -Action ListBackups
```

## Verify and recover

After every update, check the selected service and journal:

```powershell
ssh pi@wall-display "sudo systemctl status --no-pager display-wall.service"
ssh pi@wall-display "sudo journalctl -u display-wall.service -n 50 --no-pager"
```

For `matrix`, use `pi@matrix-display` and `display-matrix.service`. A green
systemd status is not proof that the worker thread or LEDs are functioning;
visually confirm the expected display and any configured subscriber counts.
An active listener/control interface must also be tested separately. The
current live page continues using its previous configuration until this
HTTPS update is configured and deployed; the old wall TCP 5555 listener and
matrix FIFO clock controls are not active.

To roll back to an update backup, first list IDs and then pass the exact ID:

```powershell
.\deploy\deploy.ps1 -Target wall -Action ListBackups
$backupId = Read-Host 'Enter the exact wall backup ID printed above'
.\deploy\deploy.ps1 -Target wall -Action Rollback -BackupId $backupId
```

Use the corresponding `matrix` target and `matrix-...` ID for that Pi. The
rollback action restores files and metadata from a helper-managed backup,
removes only files introduced by that update, and restarts the service. It does
not alter `/etc/rc.local`, the unit file, driver, or external key file. The
initial full pre-deployment archives and `/etc/rc.local` backups are separately
recorded in `deploy/inspection.md`; they are not helper-managed IDs and must
not be passed to the rollback command. The full archives are `files.tar` inside
the target's `*-predeploy-20261201T120445Z` directory and include the previous
`/etc/rc.local` plus application files. Manual restoration of one of these
archives can re-enable an old `rc.local` launch; coordinate service state and
boot behavior first to avoid starting two display processes. Prefer the
helper-managed rollback for routine application recovery. Keep at least one
known-good helper backup on each Pi.

## Home-network display control

The wall Pi hosts one page for both displays. Turn a display's normal mode
off or on, or queue a message. Messages scroll once by default; select Loop to
repeat until another accepted message or either mode button interrupts it.
Queued messages retain their order. Off stays off across restarts; after a
one-time message the display is blank again. When normal mode
is on, wall text overlays the animation and matrix text temporarily replaces
Pac-Man. The page reports that a message was **queued**, not that it has
already finished showing; queues hold at most eight waiting messages, and are
lost on restart. Messages are limited to 200 printable characters; rendering
depends on the fonts available on the displays.

Wall messages can use sizes 15–48 and separate text and bar colors; the bar
grows with the text and stays visible between loop passes. Uncheck **Show text
bar** to draw the text without a background bar. The Matrix JSON API can invert
the display, showing dark text on a lit background; the browser control page
does not expose this option. **Stop text** stops the current message and clears
waiting messages on the selected display, without changing its normal mode or
stopping a wall picture or video.

The JSON message APIs accept `text` (1–200 printable characters) and optional
boolean `loop`; wall messages also accept integer `size` (15–48) and
`text_color` / `bar_color` (`#RRGGBB`) and boolean `bar_visible`, while matrix
messages accept boolean `invert`. Defaults are one pass, wall size 15 with black text on a white bar,
and non-inverted matrix text. Unknown fields and invalid values are rejected;
existing requests containing only `text` remain supported. The body limit is
4 KiB and each queue holds eight waiting messages. Deploy the matrix before
the wall when updating this protocol, with separate approval for each target.
The new `POST /api/wall/message/stop` and `POST /api/matrix/message/stop`
routes accept an empty JSON object. The wall forwards the matrix stop to
`POST /message/stop` using the existing authenticated TLS channel; the wall
host/origin and matrix peer/token checks apply as for other control requests.

The control page shows **Message**, **Picture**, and **Video** tabs below the
status message; Message is selected by default, and Matrix offers only Message.
The **Reset** button beside **Turn off** asks for confirmation in an in-page box before restarting
the entire selected Raspberry Pi. The wall accepts `POST /api/wall/reset` and
forwards `POST /api/matrix/reset` to the Matrix over its authenticated TLS
channel; each accepts `{}` and requests `systemctl reboot --no-block`. A 202
response means the reboot was requested, not that it completed, and the page
may disconnect. On-disk mode and brightness settings persist, but queued
messages and active pictures or videos do not resume after reboot. Reset can
help recover a responsive Pi whose display process is stuck, but cannot recover
a Pi or wall control listener that is itself unreachable; it does not diagnose
the cause of intermittent Matrix freezes. Anyone with access to the page can
request a whole-Pi reboot, so keep it restricted to the trusted home network.

The **Shut down** button beside **Reset** also asks for confirmation in the same box, then
powers off the entire selected Raspberry Pi. The wall accepts
`POST /api/wall/shutdown` and forwards `POST /api/matrix/shutdown` to the
Matrix's `POST /shutdown` over its authenticated TLS channel; each accepts `{}`
and requests `systemctl poweroff --no-block`. A 202 response means the
shutdown was requested. The Pi then stays off until its power is unplugged and
reconnected, and nothing on the page can turn it back on; shutting down the wall
also takes the control page offline for both displays. Wait for the activity
LED to stop before unplugging. The same host/origin, peer and token checks apply
as for Reset, so anyone with access to the page can power off either Pi.

For the wall only, the page can also:

- **Show a picture.** Choose a photo (the crop and duration controls appear
  once a picture is picked), drag it inside the 2:1 frame, zoom with
  pinch, mouse wheel or the slider, and rotate it clockwise in 90° steps with
  the ↻ button beside the slider. Set anti-aliasing strength from 0% (crisp
  nearest-neighbor pixels) to 100% (supersampled smoothing, the default); the
  crop frame shows the result immediately and the selected rendering is sent
  to the wall. The visible difference depends on the image, zoom and browser
  resampling. Transparent pixels are shown and sent over black. This control is
  available for uploads, not finished gallery pictures. All
  cropping and scaling happens in the browser (`image-crop.js`, a standalone
  reusable script); the wall receives exactly 128×64 RGB pixels. The picture
  shows for 1–86400 seconds or until the next control, replacing the normal
  rotation or the dark "off" screen; afterwards the wall returns to what it
  showed before (the rotation resumes where it paused). An optional **Effect**
  animates the picture on the wall (`pictureEffect.py`): **Scan** runs the
  UP87 logo's blurred band down it, **Shine** sweeps a soft diagonal light
  across it every few seconds, and **Glitch** keeps it steady with a brief
  burst of shifted slices and split colours now and then. It applies to
  uploads and gallery pictures alike and is not saved with the picture; the
  default is None. Text messages scroll
  over the picture; turning the wall on or off or sending another picture ends
  it. Brightness changes, matrix controls and gallery deletes do not.
- **Save pictures to a gallery** (optional "Save to gallery" checkbox). Without
  it a picture lives only in the wall process's memory: nothing is written to
  disk and no picture is shown after a restart. Saved pictures are the finished
  128×64 images, stored as raw RGB files in `/var/lib/displays/wall-gallery/`
  (directory `0700`, files `0600`, names generated by the Pi, at most 50
  pictures ≈ 1.2 MB). "Gallery" lists them to show again; each has a × that
  deletes it after an in-page confirmation. Saving to a full gallery is refused
  and nothing is shown. Deploy and rollback never touch the gallery.
- **Set the brightness** (1–100, default 20) with the slider or the editable
  percent field next to it, above the Message/Picture/Video tabs. It applies
  immediately and is
  stored with the on/off state in `/var/lib/displays/wall-mode.json`.
- **Choose the rotation.** The "Wall rotation" tick boxes below the brightness
  switch the UP87 logo, the YouTube subscriber count of each channel (UP87,
  UP87 Freizeitparks) and the Clock on or off. Normal mode cycles only through
  the ticked items; the YouTube drawer shows the ticked channels in turn and is
  skipped when neither is ticked. Unticking the item on screen leaves it at once. At least one stays on: the last ticked box is locked, and the
  wall rejects a request that turns every drawer off (use **Turn off** for a
  dark wall). The choice is stored in the same state file; a file without it
  means all drawers on.
- **Play video.** "Choose video" converts a clip in the browser
  (`video-encode.js`, WebCodecs, faster than real time): the first 60 s, up
  to 30 fps, centre-cropped to 2:1 and scaled to 128×64, written as a small
  Matroska/WebM file (VP8, else VP9, else H.264). Browsers without WebCodecs
  say so; there is no fallback. Alternatively paste a YouTube link. "Loop
  until the next control" repeats the video; without it the video plays once
  and the wall returns to what it showed before. Text messages wait until a
  once-video ends; a message ends a looping video and then scrolls. Turning
  the wall on or off, a picture, another video and "Stop video" end a video;
  brightness changes (applied after the video), matrix controls and gallery
  deletes do not. A restart never resumes a video.
- **Save clips to the gallery** next to the pictures (tiles with ▶). Saved
  clips are in `/var/lib/displays-video/clips/` (`root:daemon 0750`, files
  `0640`, at most 20 clips and 40 MiB). Unsaved clips are written to RAM only
  (`/run/displays-video/`) and deleted after playing.

While a video plays, `up87.py` releases the panel and runs `video-viewer` as a
child process, then takes the panel back. The control page stays reachable.

**Security:** the page has no password: anyone who can reach it can control
both displays. Both connections use HTTPS, but the browser will warn about the
self-signed wall certificate. Bypassing that warning does not authenticate the
wall Pi: an attacker on the network could impersonate it and read or change
traffic. Only use a trusted home network: do not port-forward these ports,
expose them to the internet, or allow guest/untrusted devices access.
Bind each listener to its specific home-network IPv4 address, reserve those
addresses in your router, and configure your firewall to allow the wall port
only from trusted clients and the matrix port only from the wall Pi. The wall
verifies the matrix certificate and uses a separate inter-Pi secret; neither is
a substitute for network isolation.
Anyone who can reach the page can also show, view, save and delete gallery
pictures. The wall never decodes uploaded image files: it accepts only
base64-encoded raw 128×64 RGB pixels, checked for exact length.
Video files are different: uploaded clips and YouTube streams are decoded by
libav inside `video-viewer`. It starts as root only to set up the panel's GPIO
and switches to the `daemon` user before it opens any file or URL; uploaded
clips must start with the Matroska magic bytes and are opened with the
Matroska demuxer forced (no content probing). YouTube links are reduced to
their 11-character video id before anything else sees them; `yt-dlp` runs as
`daemon` with a 30 s timeout and only ever receives
`https://www.youtube.com/watch?v=<id>`. Anyone who can reach the page can
make the wall fetch any public YouTube video.
The controlled wall process disables the RGB-matrix driver's normal privilege
drop so it can read the root-only configuration and persist mode state; its
HTTP listener and renderer therefore run as root. A wall-process compromise
could grant root access to that Pi, so keep the page on a trusted LAN.

### Configuration before an approved deployment

These steps modify the Pis; perform them only when ready to deploy. No secret
or configuration file is included in the repository or deployment package.
Both services run as root. On each Pi, use the existing root-owned
`/etc/displays` directory (mode `0700`). If `/etc/displays/control.json` does
not already exist, create an empty root-owned file with mode `0600`:

```sh
sudo install -m 600 -o root -g root /dev/null /etc/displays/control.json
sudoedit /etc/displays/control.json
```

Do not run the `install` command if the file already exists: it would erase
the existing configuration. Keep the existing inter-Pi secret when upgrading.
For a new installation, generate one 64-character hexadecimal secret in a
private terminal and copy it to `matrix_token` on the wall and `token` on the
matrix. Enter it only in the protected editor, not in command arguments or
shell history. Use SSH or another trusted channel when transferring it.

```sh
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

#### One-time TLS setup

Generate a separate self-signed certificate on each Pi using its actual,
reserved IPv4 address. Run the following on the **wall** Pi, replacing
`192.168.1.10` with its address. The command refuses to overwrite an existing
key or certificate:

```sh
sudo sh -c 'umask 077; test ! -e /etc/displays/wall.key && test ! -e /etc/displays/wall.crt && openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -keyout /etc/displays/wall.key -out /etc/displays/wall.crt -subj /CN=192.168.1.10 -addext subjectAltName=IP:192.168.1.10'
```

Run the following on the **matrix** Pi, replacing `192.168.1.11` with its
address. It must match the IP address in the wall's `matrix_url`:

```sh
sudo sh -c 'umask 077; test ! -e /etc/displays/matrix.key && test ! -e /etc/displays/matrix.crt && openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -keyout /etc/displays/matrix.key -out /etc/displays/matrix.crt -subj /CN=192.168.1.11 -addext subjectAltName=IP:192.168.1.11'
```

Copy only the public matrix certificate to the wall over authenticated SSH.
From Windows PowerShell, run (this refuses to overwrite an existing copy):

```powershell
ssh 'pi@matrix-display' 'sudo cat /etc/displays/matrix.crt' | ssh 'pi@wall-display' "sudo sh -c 'umask 077; test ! -e /etc/displays/matrix-ca.crt && cat > /etc/displays/matrix-ca.crt'"
```

Compare the SHA-256 fingerprints printed by these two commands; they must
match before continuing:

```powershell
ssh 'pi@matrix-display' 'sudo openssl x509 -in /etc/displays/matrix.crt -noout -fingerprint -sha256'
ssh 'pi@wall-display' 'sudo openssl x509 -in /etc/displays/matrix-ca.crt -noout -fingerprint -sha256'
```

Keep private keys root-owned and mode `0600`; never copy them between Pis or
into this repository. Certificates expire and must be renewed before the
10-year validity period ends. If the matrix certificate is replaced, copy
and verify the replacement on the wall too, then restart the services after
separate approval. An IP address change requires a new matching certificate.

#### Control configuration

Example wall `/etc/displays/control.json` (replace addresses and the
placeholder; do not use these example addresses unchanged):

```json
{
  "bind_address": "192.168.1.10",
  "port": 8765,
  "allowed_hosts": ["192.168.1.10", "wall-display", "wall-display.local"],
  "matrix_url": "https://192.168.1.11:8766",
  "matrix_token": "<inter-pi-secret>",
  "matrix_ca": "/etc/displays/matrix-ca.crt",
  "tls_cert": "/etc/displays/wall.crt",
  "tls_key": "/etc/displays/wall.key"
}
```

Example matrix `/etc/displays/control.json`:

```json
{
  "bind_address": "192.168.1.11",
  "port": 8766,
  "allowed_peer": "192.168.1.10",
  "token": "<inter-pi-secret>",
  "tls_cert": "/etc/displays/matrix.crt",
  "tls_key": "/etc/displays/matrix.key"
}
```

Use the actual wall and matrix IPv4 addresses for `bind_address`,
`allowed_peer`, and `matrix_url`. The names used in the browser must be
present in `allowed_hosts`. The inter-Pi secret must be 32–128 lowercase
hexadecimal characters, generated randomly; the placeholder is not valid.
The configuration must be a regular file owned by the service user, root,
with no group or other permissions. Check it without displaying its contents:

```sh
sudo stat -c '%a %U:%G %n' /etc/displays/control.json
```

It should show `600 root:root`. Missing or invalid TLS configuration disables
that Pi's listener; it never falls back to HTTP. Existing wall `token` fields
are ignored and may be removed; the matrix `token` must be retained. Before
editing an existing configuration, preserve a root-only backup without
overwriting any earlier backup. After separate deployment approval, configure
and deploy the matrix first, then configure and deploy the wall using the
commands in [Deploy an update](#deploy-an-update). During this transition the
matrix controls will be unavailable until the wall is updated. A restart of
old wall code with the new wall config also disables its listener; restoring
the old software after a rollback requires restoring the old config as well.

Open `https://<wall-ip>:8765/` on the phone or PC, bypass the self-signed
certificate warning, pick the Wall or Matrix tab, and use the controls without a
password. The wall page is unavailable when the wall Pi is unavailable.

### API

The page API uses JSON without a token: `GET /api/{wall,matrix}/status`,
`POST /api/{wall,matrix}/mode` with `{"enabled": false}` or `true`, and
`POST /api/{wall,matrix}/message` with `{"text": "Hello"}`. The wall forwards
matrix calls to the matrix API (`GET /status`, `POST /mode`, `POST /message`),
which still requires its secret. A successful message response means queued; a
full queue returns HTTP 429.

Picture, gallery, brightness, drawer and video endpoints are wall-only
(`/api/matrix/...` equivalents return 404). `<pixels>` is
base64 of exactly 24576 bytes (128×64 RGB, row-major); `seconds` is 1–86400 or
`null` (until the next control).

| Method and path | Body | Response |
| --- | --- | --- |
| `GET /api/wall/status` | — | `{"enabled": true, "brightness": 20, "drawers": {"up87": true, "youtube_up87": true, "youtube_freizeitparks": true, "clock": true}, "video": null, "videoError": null}`; `video` is `{"state": "starting"\|"playing", "loop": bool, "source": "clip"\|"youtube"}` while one runs |
| `POST /api/wall/reset` or `/api/matrix/reset` | `{}` | 202 `{"rebooting": true}`; 500 if the reboot request fails |
| `POST /api/wall/shutdown` or `/api/matrix/shutdown` | `{}` | 202 `{"shuttingDown": true}`; 500 if the poweroff request fails |
| `POST /api/wall/brightness` | `{"brightness": 40}` (1–100) | `{"brightness": 40}` |
| `POST /api/wall/drawers` | `{"drawers": {"up87": false, "youtube_up87": true, "youtube_freizeitparks": false, "clock": true}}` (all four, booleans, at least one `true`) | `{"drawers": {…}}`; 400 otherwise |
| `POST /api/wall/picture` | `{"pixels": <pixels>, "seconds": 30, "save": false}` | `{"picture": true, "seconds": 30, "saved": null}` or the new gallery id; 409 when the gallery is full |
| `POST /api/wall/picture` | `{"gallery": "<id>", "seconds": null}` | `{"picture": true, "seconds": null}`; 404 for an unknown id |
| | Either picture body may add `"effect": "none"\|"scan"\|"shine"\|"glitch"` (default `"none"`) | 400 for any other effect |
| `GET /api/wall/gallery` | — | `{"pictures": ["<id>", …], "items": [{"id": "<id>", "type": "picture"\|"clip"}, …]}`, newest first |
| `GET /api/wall/gallery/<id>` | — | `{"pixels": <pixels>}` (a clip's thumbnail for clips) |
| `POST /api/wall/gallery/delete` | `{"id": "<id>"}` | `{"deleted": true}` (picture, or clip and thumbnail); 404 for an unknown id |
| `POST /api/wall/video` | `{"clip": <base64 Matroska>, "thumb": <pixels>, "loop": false, "save": false}` | `{"video": "playing", "loop": false, "saved": null}` or the new gallery id; 409 when the clip gallery is full |
| `POST /api/wall/video` | `{"gallery": "<id>", "loop": true}` | `{"video": "playing", "loop": true}`; 404 for an unknown id |
| `POST /api/wall/video` | `{"youtube": "https://youtu.be/<id>", "loop": false}` | 202 `{"video": "starting"}`; 400 if it is not a YouTube video link |
| `POST /api/wall/video/stop` | `{}` | `{"video": null}` |

Request bodies are limited to 4 KiB, except `POST /api/wall/picture`, which
accepts up to 40 KiB, and `POST /api/wall/video`, which accepts up to
4.25 MiB (a clip of at most 3 MiB); the limit is chosen from the path before
the body is read. The page also loads `GET /image-crop.js` and
`GET /video-encode.js` from the wall.
Test pictures, gallery, brightness, the rotation tick boxes and text over a picture physically on the
wall after deployment, and video: a clip once and looping, a gallery clip, a
YouTube link, a message during a video, and "Stop video". Test mode switching
and message scrolling physically on both displays after deployment.

## Configure the YouTube API key

The API key previously embedded in the source files must be considered
exposed. There was no Git repository or commit history to clean; the updated
subscriber fetchers now read the key from the process environment, while old
copies remain in root-restricted backups. At your request, the existing key
was copied locally on each Pi into its protected environment file; it was not
transferred to this computer or printed. Because it was present in project
files and backups, it was accessible to anyone with read access to those
copies. Rotating it remains advisable: create a replacement key in Google
Cloud Console, restrict it to the YouTube Data API v3, and revoke the old key
only after it is configured on both Pis and the wall's subscriber counts have
been verified. The matrix currently runs Pac-Man; its clock fetcher behavior is
covered by the hardware-independent tests until that clock is selected.

The updated scripts read `YOUTUBE_API_KEY` from the process environment. Do
not put the key in this project, in a README, in a command-line argument, or in
a checked-in `.env` file. If the variable is missing or empty,
subscriber fetching is skipped and the scripts keep their existing
unavailable-count behavior. The services read `/etc/displays/youtube.env`;
the file is outside the copied project tree and is root-owned with mode `0600`
inside a root-owned mode-`0700` directory. It currently contains the reused
key on both Pis.

On each Pi, configure the replacement without placing it in shell history or
the deployment package:

1. Run `sudoedit /etc/displays/youtube.env` on the Pi.
2. Set `YOUTUBE_API_KEY=` to the replacement key in the editor, then save and
   exit. Do not paste the key into a command or support message.
3. Check only the file metadata with `sudo stat -c '%a %U:%G %n' /etc/displays/youtube.env`;
   it must remain `600 root:root`.
4. After the environment-key source files have been deployed, restart the
   corresponding service with `sudo systemctl restart display-wall.service`
   or `sudo systemctl restart display-matrix.service`. Verify subscriber
   counts on the wall; the current matrix Pac-Man launcher does not use the
   inactive clock's YouTube fetcher.

The first source deployment removes embedded key literals from the application
files; the services continue using the protected environment value. If the key
is missing or invalid, counts fall back to the existing unavailable-count
behavior while the display animation continues. Deployment never reads,
prints, or transfers the environment file. The deploy helper also refuses
packages containing anything that looks like an embedded Google API key.

## Tests

The test suites are hardware-independent: they load modules by path, replace
PIL, `rgbmatrix` and `luma` with fakes, generate throwaway TLS certificates
(needs `openssl` on `PATH`) and mock systemd. Run them all on either Pi's
interpreter with `-Action Test` (see above), or locally where Python 3.9+ is
available:

```powershell
python3 -m unittest discover -s tests -p "test_*.py" -v
```

| Suite | Covers |
| --- | --- |
| `test_pi_deploy.py` | Deploy helper: archive validation, backup, rollback, locking, disk checks |
| `test_wall_control.py` | Wall state, brightness, pictures, gallery, queue, reset, shutdown, HTTPS server and endpoints, host/origin checks, matrix forwarding, display loop |
| `test_wall_video.py` | Clip storage and caps, YouTube link parsing and `yt-dlp` call, video state and message rules, video endpoints, panel hand-over to `video-viewer` |
| `test_matrix_control.py` | Matrix state, queue, reset, shutdown, HTTPS server, token and peer checks |
| `test_display_regressions.py` | Date/text rendering, privilege drop, worker exit and interrupt handling |
| `test_youtube_api_key.py` | Environment-based YouTube key handling, per-channel selection |
| `test_picture_effect.py` | Picture effects (scan, shine, glitch) with real Pillow; skipped where Pillow is missing |

With Node.js installed, the control-page JavaScript behavior can also be
checked locally without starting a display:

```powershell
node .\tests\test_control_page.js
node .\tests\test_image_crop.js
node .\tests\test_video_encode.js
```

The browser conversion itself (`VideoEncode.convert`) needs WebCodecs and is
checked by hand in a browser; Node covers its crop geometry and the
Matroska writer.

## Further documentation

- `deploy/inspection.md` — recorded state of each Pi and the pre-migration
  backups.
- `docs/superpowers/specs/2026-12-01-display-control-design.md` and
  `docs/superpowers/plans/2026-12-01-display-control.md` — design and plan of
  the control feature (written for the original HTTP design; the README
  describes the current HTTPS behavior).
- `docs/superpowers/specs/2026-12-04-wall-picture-design.md` and
  `docs/superpowers/plans/2026-12-04-wall-picture.md` — wall pictures, gallery
  and brightness.
- `AGENTS.md` — instructions for coding agents working on this repository.
