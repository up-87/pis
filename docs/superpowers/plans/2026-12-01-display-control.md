# Home Display Control Implementation Plan

> **For agentic workers:** Implement task by task with `executing-plans`. Steps use checkbox syntax for tracking.

**Goal:** Control both displays from one wall-hosted page while keeping one-time messages and persistent normal-mode switches separate.

**Architecture:** Each existing display process owns its renderer and a small HTTP listener; the wall listener hosts the page and proxies authenticated commands to the matrix listener. Both processes keep their mode state on disk and exchange queued messages with their own render threads.

**Tech Stack:** Python 3.9/3.11 standard library, existing Pillow and luma/rgbmatrix libraries, HTML/JavaScript, PowerShell deployment.

**Spec:** `docs/superpowers/specs/2026-12-01-display-control-design.md`.

## Global Constraints

- Use unencrypted HTTP only on the trusted home network; document that passwords and text are observable and passwords reusable.
- Separate generated secrets for page/API and inter-Pi requests; keep them in restricted files outside the repository and bundles.
- Never deploy or restart the live displays without separate approval; do not make a commit unless requested.
- Preserve systemd worker failure and interrupt behavior, Pi Python 3.9 compatibility, and existing display ownership.
- Switch off persists through restarts, while one-time messages still render; no PC script.
- Configure listeners explicitly; missing configuration leaves them disabled without breaking normal display operation.

## Review Focus

- Credentials absent, malformed, or too short: disable the listener and never accept a default credential (Tasks 1 and 2).
- An unauthenticated, cross-origin, oversized, malformed or slow request: reject it without changing display state or leaking secrets (Tasks 1 and 2).
- Matrix offline, times out, refuses a request, or its queue is full: return an error to the page, not a success (Task 2).
- Mode change persistence fails or the process restarts: report failure without silently changing state; restore the last saved mode (Tasks 1 and 3).
- Special text such as `[date]`, Unicode, and HTML metacharacters: show literal text, never execute a command or HTML (Tasks 1–3).

---

### Task 1: Matrix listener, persistent state and one-time text

**Files:** Create `matrix-display/scripts/clock/matrix_control.py` and `tests/test_matrix_control.py`; modify `matrix-display/scripts/clock/Pac.py`, `deploy/file-lists.json`, and `deploy/deploy.ps1`.

**Interfaces:** `MatrixControl(state_path, queue_size=8)` supplies `get_enabled() -> bool`, `set_enabled(enabled: bool) -> None`, and `enqueue(text: str) -> bool`; `start_server(control, config_path)` returns a stoppable server or `None` when not configured. The matrix endpoint accepts authenticated JSON requests for status, mode, and text; the shared page only reaches it through the wall proxy.

- [ ] Add failing tests for default enabled state, atomic mode persistence and reload, persistence failure without state change, eight queued messages and queue-full rejection, empty/control-character/over-200-character text rejection, literal Unicode and `[date]`, and listener disabled without a valid explicit configuration. Test correct and incorrect tokens, unapproved peers, cross-origin requests, malformed/oversized JSON, and bounded timeouts with loopback HTTP fixtures; no display hardware is used.
- [ ] Add the new test file and source file to the existing test bundle and allowlist. Run `.\deploy\deploy.ps1 -Target matrix -Action Test`; expect failures caused by missing control behavior.
- [ ] Implement the state and a bounded, timed HTTP listener in `matrix_control.py`. Read `/etc/displays/control.json` only if present; require explicit bind address, port, strong token and allowed wall IP, and use constant-time token comparison. Reject requests with invalid peer, origin, content type, size, JSON or fields; do not log secrets or message text. Save mode atomically under `/var/lib/displays/matrix-mode.json`.
- [ ] Integrate the control object into `Pac.py`: render exactly one queued scrolling text at a time in the existing worker, otherwise draw Pac-Man only when enabled and a blank frame when disabled. Ensure text scrolls once, mode changes take effect after current text, and stopping the worker/server remains bounded. Preserve worker failure propagation and no-configuration behavior.
- [ ] Run `.\deploy\deploy.ps1 -Target matrix -Action Test`; expect all tests to pass, including the previous lifecycle regressions.

### Task 2: Wall API, shared browser page and matrix forwarding

**Files:** Create `wall-display/scripts/led/wall_control.py`, `wall-display/scripts/led/control.html`, and `tests/test_wall_control.py`; modify `wall-display/scripts/led/up87piper.py`, `deploy/file-lists.json`, and `deploy/deploy.ps1`.

**Interfaces:** `WallControl(state_path, queue_size=8)` provides `get_enabled()`, `set_enabled(enabled)`, `enqueue(text)` with Task 1 semantics. `start_server(control, config_path)` serves the page and `/api/{wall,matrix}/status`, `/mode`, and `/message`, and returns a stoppable server or `None` without configuration. For matrix requests it forwards to Task 1's API using the separate inter-Pi token and a short timeout.

- [ ] Add failing loopback tests for the page and authenticated API: correct/wrong token, rejected cross-origin/oversized/slow/malformed requests, no config, literal text including HTML and `[date]`, full queue, mode persistence, both target selections, and remote unavailable/timeout/full responses. Verify the page uses `textContent` for response text, does not persist the token, and reports accepted messages as queued rather than shown.
- [ ] Add source, page and test file to the deployment and test allowlists. Run `.\deploy\deploy.ps1 -Target wall -Action Test`; expect failures for the missing wall control.
- [ ] Implement bounded state and listener in `wall_control.py`, using `/etc/displays/control.json` with explicit bind address/port, strong page token, fixed matrix URL and separate matrix token; persist under `/var/lib/displays/wall-mode.json`. Restrict requests to configured listener interfaces, validate the HTTP Host and browser Origin, require a custom token header and JSON for commands, avoid logging secrets/text, and return meaningful status codes. Forward only fixed API paths, never follow redirects, and apply a short timeout.
- [ ] Implement a mobile-friendly `control.html` with target selection, password input, one-time text form, on/off controls, and visible success/error feedback. Do not store credentials or insert server text as HTML.
- [ ] Retire the unauthenticated TCP 5555 listener in `up87piper.py` so running the legacy entry point cannot expose it; direct users to the new configured service. Run `.\deploy\deploy.ps1 -Target wall -Action Test` and expect all tests to pass.

### Task 3: Wall renderer integration and operations

**Files:** Modify `wall-display/scripts/led/up87.py`, `wall-display/scripts/led/decoratorText.py`, `tests/test_display_regressions.py`, and `README.md`.

**Interfaces:** Use `WallControl` from Task 2 in the existing wall display worker; pass a literal-text flag to `DecoratorText` for submitted messages while retaining the legacy `[date]` behavior for internal callers.

- [ ] Add failing hardware-independent tests proving enabled wall messages overlay the current animation; disabled mode skips normal drawers and is blank except for a queued one-time message; completion returns to blank or the normal mode; mode survives restart; `[date]` is literal when submitted; stopping and worker failure still reach the supervisor.
- [ ] Integrate wall control and listener into the existing worker and lifecycle. The render loop must never run another hardware-driving process, must stop the server during shutdown, and must preserve the default sequence when control is not configured.
- [ ] Document exact root-owned `0600` configuration paths and sample field names without actual credentials, secret generation without placing secrets on command lines, explicit LAN bind/firewall settings, start/restart requirements, page usage, plaintext risk, one-time queue semantics and physical verification. Explain the old listener is retired and do not claim the feature is already deployed.
- [ ] Run `.\deploy\deploy.ps1 -Target wall -Action Test` and `.\deploy\deploy.ps1 -Target matrix -Action Test`; expect the complete suite to pass on Python 3.11 and 3.9 respectively. Build local packages for both targets and verify required source/page files are included, with no secrets. Do not deploy or restart either service.