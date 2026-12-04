# Agent instructions

Read `README.md` first: it is the operator manual and describes the current,
verified state of both Pis. This file covers how to work on the code safely.

## Project in one paragraph

Two Raspberry Pi LED displays. `wall-display/scripts/led/up87.py` drives a
128×64 RGB panel (`rgbmatrix`, Python 3.11) and hosts an HTTPS control page
(`wall_control.py`, `control.html`). `matrix-display/scripts/starter.sh` runs
`clock/MatrixCleaner.py` then `clock/Pac.py` on a MAX7219 matrix (`luma`,
Python 3.9), whose `clock/matrix_control.py` accepts commands forwarded from
the wall. `deploy/deploy.ps1` (Windows) packages allowlisted files and runs
`deploy/pi_deploy.py` on the Pi to back up, copy, restart and roll back.

## Hard rules

- **Never touch the real Pis without explicit approval for that action.** This
  includes `deploy.ps1 -Action Deploy|Rollback|Test`, `ssh`, `scp`, service
  restarts and edits under `/etc/displays`. `-Action Package` is local and
  safe. Approval for one target or step does not extend to the next.
- Deploy one target at a time, matrix before wall when the control protocol
  changes; never in parallel.
- **No secrets in the repo, packages, commands or output.** The YouTube key
  comes only from `YOUTUBE_API_KEY` (`/etc/displays/youtube.env`); control
  tokens and TLS keys live in `/etc/displays`. Never read, print, copy or log
  these files. `.gitignore` and the deploy exclusions block `*.key`, `.env*`,
  `*secret*` and `control.json`; the helper rejects `AIza…` key literals.
- Do not change what the services launch (`deploy/systemd/*.service`,
  entry points `up87.py` / `starter.sh` → `Pac.py`) unless asked. Do not
  revive the retired `up87piper.py` TCP 5555 listener or the FIFO clock.
- Do not run, edit for execution or package `wall-display/rgb-matrix.sh`
  (driver installer) or the `rpi-rgb-led-matrix` tree. Deployment must not
  install packages or change OS, boot or driver settings.
- Do not weaken the control security model: TLS only (no HTTP fallback),
  listener disabled on missing/invalid config, config must be `0600` and owned
  by the service user, host/origin checks on the wall, peer + token checks on
  the matrix, 4 KiB body limit, messages 1–200 printable chars, queue size 8.
  Document any security-relevant behavior change in the README.
- `deploy/inspection.md` is a historical record of the 2026-12-01 inspection;
  only append to it with facts actually observed on the Pis.

## Code conventions

- Match the surrounding style. Legacy display code uses camelCase modules and
  classes (`drawerClock.py`, `DrawerClock`) and sparse comments; newer modules
  (`wall_control.py`, `matrix_control.py`, `pi_deploy.py`) use snake_case,
  standard library only, and explicit validation with `ValueError`.
- Matrix code (and anything both Pis run, e.g. the deploy helper) must run on
  **Python 3.9**: no `match`, no `X | Y` type unions, no 3.10+ stdlib APIs.
- Runtime dependencies are only what is already on the Pis: Pillow plus
  `rgbmatrix` (wall) or `luma.led_matrix`/`luma.core` (matrix). Don't add
  third-party packages.
- Services run as root from working directory `/`: resolve assets relative to
  `__file__` (see `Pac.py`'s `path`), never relative to the CWD.
- Drawers return a 128×64 PIL `RGB` image per step (or `False` to skip).
  Keep the main display loops non-blocking; network/API work belongs in
  background threads, and display failures must exit non-zero so systemd
  restarts the service.
- State writes are atomic (temp file + `fsync` + `os.replace`), as in
  `WallControl.set_enabled`.

## Adding or removing deployed files

Deployment copies **only** paths listed in `deploy/file-lists.json`
(relative to each target's `sourceRoot`). When you add a file the Pi needs,
add it there; when you remove one, note that the helper never deletes Pi files
outside the allowlist. Never add `__pycache__`, secrets, the matrix `pipe`
FIFO or nested repos. Verify with a local package build:

```powershell
.\deploy\deploy.ps1 -Target wall -Action Package -OutputPath "$env:TEMP\wall.zip"
```

## Testing

Tests are hardware-independent: they load modules by file path, stub PIL,
`rgbmatrix` and `luma`, generate temporary TLS certificates with `openssl`,
and mock systemd. Add or update tests alongside every behavior change
(test-first for bug fixes).

```powershell
python3 -m unittest discover -s tests -p "test_*.py" -v   # needs Python 3.9+ and openssl
node .\tests\test_control_page.js                         # control.html JS behavior
```

Python may not be installed on the Windows workstation; if not, say so rather
than claiming the suite passed. The authoritative run is on the Pi
interpreters via `deploy.ps1 -Target <wall|matrix> -Action Test`, which needs
user approval because it connects to the Pi (it does not stop the service).

## Verification and reporting

A green `systemctl status` does not prove the display works. After any
deployment, report the service/journal state and ask the user to visually
confirm the LEDs, subscriber counts, mode switching and message scrolling.
Report test results faithfully, including which interpreter/host ran them.

## Environment notes

- Workstation is Windows (PowerShell); deployment uses `ssh.exe`/`scp.exe`
  with non-interactive auth to `pi@wall-display` and `pi@matrix-display`.
- Planning/design notes live in `docs/superpowers/`; `.junie/`, `.superpowers/`
  and `.idea/` are local tool state and are git-ignored.
