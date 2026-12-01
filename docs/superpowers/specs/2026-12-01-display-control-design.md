# Home display controls

## Purpose

Control both existing displays from a phone or PC on the home network. The
wall Pi hosts one small web page and a corresponding API. The matrix Pi
accepts commands forwarded by the wall Pi; no separate PC script is needed.

## Behavior

- Select the wall or matrix display, send a one-time text, and turn its normal
  mode on or off. Report errors rather than claiming delivery when a display
  is unavailable or its queue is full.
- Switching a normal mode off leaves it off until explicitly enabled, even
  across service restarts. A one-time message can still be displayed while the
  normal mode is off; afterwards the display returns to blank. When enabled,
  the wall keeps its existing scrolling text decoration over the running
  animation; the matrix temporarily displays scrolling text and then resumes
  Pac-Man.
- The wall Pi hosts the shared page. Its unavailability also makes that page
  unavailable; the matrix continues its own normal display behavior.
- The current wall listener on port 5555 is not used or exposed. The existing
  display services remain responsible for their hardware, so two processes
  must not drive the same display at the same time.

## Security and deployment

- The user has chosen unencrypted HTTP on a trusted home network instead of
  installing certificates. Passwords and text can therefore be observed and
  altered by network peers, and a captured password can be reused. Do not
  expose either listener to the internet or an untrusted/guest network. This
  is stronger than the old unauthenticated listener, but is not secure against
  a hostile network peer.
- Require a strong independently generated secret for the web/API client and
  for wall-to-matrix communication. Keep secrets in restricted files outside
  the repository and deployment bundles. Never embed defaults or log secrets;
  leave listeners disabled until explicitly configured. The page asks for its
  secret without placing it in the URL or browser storage.
- Authenticate state-changing requests, reject cross-origin browser requests,
  constrain request sizes and message lengths, bound message queues and
  request timeouts, and return meaningful failures. Treat display text as text,
  not HTML or a command. Limit network exposure to the configured home
  interfaces and document firewall requirements.
- Preserve existing display service ownership and failure/restart behavior.
  Deployment must include all needed source and tests without packaging
  credentials. Do not deploy or restart either live display without separate
  confirmation.

## Verification

- Add hardware-independent tests for authentication and malformed requests,
  cross-origin rejection, queue limits, forwarding and unavailable targets,
  mode persistence, text rendering and resumption, and the browser page.
- Exercise the test bundle on the supported Pi Python versions where feasible.
  Document configuration, startup, usage, limitations, and physical display
  checks; actual hardware verification requires a separately approved deploy.