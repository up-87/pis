# Raspberry Pi deployment inspection

Inspected on 2026-12-01 over non-interactive SSH. During initial inspection no process was stopped and no application file was changed. The existing API key was not displayed or copied into this document.

## `wall-display`

- `/etc/rc.local` launches `sudo python3 /home/pi/scripts/led/up87.py`; the running Python process has working directory `/` and UID/GID `1:1` after the root launch. Preserve root as the service launch user unless a hardware-verified alternative is established.
- The active entry point is `up87.py`, not `up87piper.py`. No display-related service or listener on TCP 5555 was observed. Do not silently switch to the message-listening entry point as part of deployment.
- Runtime: `/usr/bin/python3` 3.11.2; the active root/UID-1 interpreter imports Pillow 9.4.0 and `rgbmatrix` from `/usr/local/lib/python3.11/dist-packages`. Other installed packages observed: pyzmq 24.0.1 and psutil 5.9.4.
- Active files and assets are under `/home/pi/scripts/led` and `/home/pi/scripts/led/pix`. `/home/led` does not exist. A `__pycache__` directory is present and must not be packaged.
- Hashes of Pi and computer files matched except `drawerYouTube.py` and `ytStats.py`; those Pi copies still differ from the computer's environment-key implementation. The replacement key itself was not read or recorded.

## `matrix-display`

- `/etc/rc.local` launches `/home/pi/scripts/starter.sh &`. The observed process is `python3 /home/pi/scripts/clock/Pac.py`, launched as root with working directory `/`. `starter.sh` first runs `MatrixCleaner.py`, then `Pac.py`; invoke it through `/bin/sh` in a unit because it has no shebang.
- The active entry point is Pac-Man, not the clock starter. `/home/pi/scripts/clock/pipe` does not exist, and no display-related service was observed.
- Runtime: `/usr/bin/python3` 3.9.2; root imports Pillow 10.2.0, luma.led_matrix 1.7.1 and luma.core 2.4.1. `feedparser` 6.0.11 is installed only in `pi`'s user site, not visible to root; the current Pac-Man launch does not import it. Do not switch startup to the inactive clock as part of deployment.
- The application files and Pac-Man assets are under `/home/pi/scripts`. A `__pycache__` directory is present and must not be packaged.
- Hashes of Pi and computer files matched except `clock/RollingClockPiper.py` and `clock/base/RollingClockTicker.py`; those Pi copies still differ from the computer's environment-key implementation. The replacement key itself was not read or recorded.

## Restricted pre-deployment backups

Both backups are on their respective Pis under `/var/backups/pis-display-deploy`, with a root-owned mode-`0700` directory and mode-`0600` archive. The archives include the existing `/etc/rc.local` and application directory tree, retaining the old credential only inside this restricted backup.

| Target | Backup ID | Restricted archive | SHA-256 |
| --- | --- | --- | --- |
| wall | `wall-predeploy-20261201T120445Z` | `/var/backups/pis-display-deploy/wall-predeploy-20261201T120445Z/files.tar` | `ec1220830a52e5e5cdec12a6a88e3e8160cd10222371bd852a5099bc67e27f011` |
| matrix | `matrix-predeploy-20261201T120445Z` | `/var/backups/pis-display-deploy/matrix-predeploy-20261201T120445Z/files.tar` | `861dbcb4b29a2c7b3f4966e131a17db6df4f9b26304a348d69cb16b33fca445f` |
| wall `/etc/rc.local` | `/var/backups/pis-display-deploy/wall-rc.local-before-systemd` | root-owned, mode `0600` |
| matrix `/etc/rc.local` | `/var/backups/pis-display-deploy/matrix-rc.local-before-systemd` | root-owned, mode `0600` |

`file-lists.json` is the explicit allowlist for deployment. It includes the source scripts and assets for each project, and excludes caches, secrets, the clock FIFO, driver trees, nested repositories, and other files not listed. Preserve files outside those allowlists on the Pis.

## Prepared systemd configuration

- `display-wall.service` and `display-matrix.service` have been installed on their respective Pis and pass `systemd-analyze verify`. Both services are active and enabled.
- Each unit uses `/usr/bin/python3` or `/bin/sh` as established above, runs as root from `/`, and uses the existing display launch command. The wall unit invokes `up87.py`; the matrix unit invokes `starter.sh` through `/bin/sh`.
- Both Pis have `/etc/displays/youtube.env`, root-owned mode `0600` in a root-owned mode-`0700` directory. At the user's request, each Pi now has its existing key copied locally from the two subscriber fetchers into that file; the key value was not printed or transferred to this computer. The updated subscriber fetchers read that external variable; the active matrix Pac-Man launcher does not use its clock fetchers. Old embedded copies remain only in restricted backups.
- The wall's original process stopped cleanly before `display-wall.service` was started. Its journal reports a successful start, one process is running from `/`, and no listener is bound to TCP 5555. The user confirmed the wall display was showing normally before reboot.
- The matrix's original Pac-Man process ignored `SIGINT` as inherited from the boot startup chain. After confirming the exact PID, owner, command and signal mask, it was stopped with `SIGTERM`; only then was `display-matrix.service` started. Its journal shows `MatrixCleaner.py` completed and Pac-Man started, with one Pac-Man process under the service. The user confirmed the physical matrix display was showing normally before reboot.
- After migration, both current display processes have a `SIGINT` handler and do not ignore `SIGINT`, so the unit's configured stop signal reaches the running application. The ignored signal disposition applied only to the original matrix process launched from `rc.local`.
- Each `/etc/rc.local` display launch line is commented out with a byte-preserving one-line edit after taking the corresponding restricted backup above. All other startup bytes were preserved. Wall TCP 5555 and the matrix FIFO control path are not active because the confirmed entry points do not provide those controls.
- Both services were rechecked as active and enabled, each with exactly one display process. Both key files now contain the reused legacy key and remain root-owned mode `0600`.
- The wall Pi rebooted at 2026-12-01 13:17 CET. SSH returned; `display-wall.service` is active and enabled, the boot journal shows the service start, one process is running, and the old `rc.local` launch remains commented. The user confirmed the wall display is working normally after reboot.
- The matrix Pi rebooted at 2026-12-01 12:22 GMT. SSH returned; `display-matrix.service` is active and enabled, the boot journal shows the cleaner and Pac-Man start, one Pac-Man process is running, and the old `rc.local` launch remains commented. The user confirmed the matrix is showing the expected animation after reboot.

## In-place application deployments

- `wall` was deployed from the computer's explicit 24-file allowlist. Backup `wall-20261201T130219Z` was used for the real rollback test; the restored source started and was physically verified. The updated source was then re-deployed with backup `wall-20261201T132905Z`; the service is active, the user confirmed the wall sequence and subscriber counts, and that update remains active.
- `matrix` was deployed from its explicit 33-file allowlist with backup `matrix-20261201T134147Z`. The cleaner completed, `Pac.py` started, the service tracks one Pac-Man process, and the user confirmed the animation. The active behavior remains Pac-Man; the environment-key clock code is not selected by the current launcher.
- The YouTube and deployment fixture suites pass 16/16 on matrix Python 3.9.2 and 16/16 on wall Python 3.11.2. The embedded-key regression is included; its red run failed as expected before the package/helper guard was added.
- Both displays are running the updated source under their enabled systemd services. The old `rc.local` launches remain disabled; no application files outside the allowlists were deleted.