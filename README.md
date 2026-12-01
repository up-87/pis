# Raspberry Pi displays

This project contains two Python display projects: `matrix-display` and
`wall-display`. Deployment uses explicit local file lists and SSH; no Git
repository or hosting service is needed.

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

The live wall launcher is `up87.py`, not the old `up87piper.py` listener;
TCP 5555 is not listening. The matrix runs Pac-Man, not the FIFO-controlled
clock. The control page described below is present in this source tree but
does not become available on the Pis until configured and deployed. The old
`up87piper.py` listener is retired in the new source.

## Prerequisites

- Windows PowerShell, `ssh.exe` and `scp.exe` available on `PATH`.
- SSH access as `pi` to `pi@wall-display` and `pi@matrix-display` with host keys
  already accepted; deployment uses non-interactive SSH and will not weaken
  SSH settings.
- `sudo -n true` must work on the selected Pi. The command stops before any
  service interruption if SSH or non-interactive `sudo` is unavailable.
- The Pis need the existing Python/systemd installations and enough free space
  for a staged package and restricted backup. Routine deployment does not
  install dependencies, upgrade Raspberry Pi OS, alter driver/boot settings,
  or run `wall-display/rgb-matrix.sh`.

The inspected runtimes are Python 3.11.2 on `wall-display` (Pillow and the
native `rgbmatrix` binding) and Python 3.9.2 on `matrix-display` (Pillow,
`luma.led_matrix`, and `luma.core`). The helper checks imports using the
service interpreter before stopping anything.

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
prints, or transfers the environment file.

## Home-network display control

The wall Pi hosts one page for both displays. Turn a display's normal mode
off or on, or queue a one-time message. Off stays off across restarts; a
message still scrolls once, then the display is blank again. When normal mode
is on, wall text overlays the animation and matrix text temporarily replaces
Pac-Man. The page reports that a message was **queued**, not that it has
already finished showing; queues hold at most eight waiting messages, and are
lost on restart. Messages are limited to 200 printable characters; rendering
depends on the fonts available on the displays.

**Security:** this is unencrypted HTTP, by request. Anyone able to observe
or alter traffic can read messages, capture and reuse either password, or
replace the page. Only use a trusted home network: do not port-forward these
ports, expose them to the internet, or allow guest/untrusted devices access.
Bind each listener to its specific home-network IPv4 address, reserve those
addresses in your router, and configure your firewall to allow the wall port
only from trusted clients and the matrix port only from the wall Pi. An
authentication secret is not a substitute for network isolation or HTTPS.
The controlled wall process disables the RGB-matrix driver's normal privilege
drop so it can read the root-only configuration and persist mode state; its
HTTP listener and renderer therefore run as root. A wall-process compromise
could grant root access to that Pi, so keep the page on a trusted LAN and do
not reuse its page password elsewhere.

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
the existing configuration. For new secrets, run the following twice in a
private terminal to generate two **different** 64-character hexadecimal
values. Copy the first into the wall config as `token`, and the second into
both configs as `matrix_token` on the wall and `token` on the matrix. Enter
them only in the protected editor and page, not in command arguments or shell
history. Use SSH or another trusted channel when transferring them.

```sh
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

Example wall `/etc/displays/control.json` (replace all addresses and both
placeholders; do not use these example addresses unchanged):

```json
{
  "bind_address": "192.168.1.10",
  "port": 8765,
  "allowed_hosts": ["192.168.1.10", "wall-display", "wall-display.local"],
  "token": "<page-secret>",
  "matrix_url": "http://192.168.1.11:8766",
  "matrix_token": "<inter-pi-secret>"
}
```

Example matrix `/etc/displays/control.json`:

```json
{
  "bind_address": "192.168.1.11",
  "port": 8766,
  "allowed_peer": "192.168.1.10",
  "token": "<inter-pi-secret>"
}
```

Use the actual wall and matrix IPv4 addresses for `bind_address`,
`allowed_peer`, and `matrix_url`. The names used in the browser must be
present in `allowed_hosts`. The values of the secrets must be 32–128 lowercase
hexadecimal characters, generated randomly; the placeholders are not valid.
The configuration must be a regular file owned by the service user, root,
with no group or other permissions. Check it without displaying its contents:

```sh
sudo stat -c '%a %U:%G %n' /etc/displays/control.json
```

It should show `600 root:root`. Missing or invalid config disables that Pi's
listener; it does not enable an unauthenticated listener. After separate
deployment approval, deploy the matrix first and then the wall using the
commands below. This restarts each display service. Open
`http://<wall-ip>:8765/` on the phone or PC, enter the page secret, select a
display, and use the controls. The secret stays in the page while it is open,
not in the URL or browser storage. Reloading the page requires entering it
again. The wall page is unavailable when the wall Pi is unavailable.

The API uses `X-Display-Token` and JSON: `GET /api/{wall,matrix}/status`,
`POST /api/{wall,matrix}/mode` with `{"enabled": false}` or `true`, and
`POST /api/{wall,matrix}/message` with `{"text": "Hello"}`. Avoid placing
the secret in command-line arguments. A successful message response means
queued; a full queue returns HTTP 429. Test mode switching and message
scrolling physically on both displays after deployment.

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
driver tree, nested repositories, and other unlisted Pi files. Do not add a
remote-only file to the allowlist until its differences have been reviewed.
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
An active listener/control interface must also be tested separately; the
currently confirmed live launchers do not provide the new webpage, the old
wall TCP 5555 listener, or the matrix FIFO clock controls.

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

## Tests

Run the hardware-independent tests on either Pi using `-Action Test`; it tests
both source trees and uses temporary directories and mocked systemd
operations. The YouTube-key-
only suite can also be run where Python is available:

```powershell
python3 -m unittest discover -s tests -p test_youtube_api_key.py
```

With Node.js installed, the control-page JavaScript behavior can also be
checked locally without starting a display:

```powershell
node .\tests\test_control_page.js
```