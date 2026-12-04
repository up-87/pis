# Looping Text Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add optional looping messages to both displays, wall text styling, and matrix inversion.

**Architecture:** Extend the existing bounded message APIs with validated optional settings and preserve plain-text requests. Display loops interrupt on a later accepted message or mode command; rendering stays frame-based and non-blocking.

**Tech Stack:** Python 3.9+, Pillow, existing HTTPS APIs, vanilla JavaScript.

**Spec:** The user-approved description in this conversation.

## Global Constraints

- No new dependencies, service entry point changes, secrets, or Pi connections without explicit approval.
- Preserve existing TLS, authorization, body size, printable text and queue limits.
- One-time text remains the default; mode changes persist as before.

## Review Focus

- Invalid option types, unsupported fields, and oversized text must be rejected.
- An accepted message interrupts a loop without discarding queued one-time messages.
- Either mode command interrupts a loop, including a command repeating the current mode.
- A looping wall bar remains visible while the message returns and fits the font size.
- Video interaction, legacy literal text, and old clients retain existing behavior.

### Task 1: Protocol and display behavior

**Files:** `wall-display/scripts/led/wall_control.py`, `wall-display/scripts/led/up87.py`, `wall-display/scripts/led/decoratorText.py`, `matrix-display/scripts/clock/matrix_control.py`, `matrix-display/scripts/clock/Pac.py`, and corresponding Python tests.

- [ ] Add tests for default messages, option validation, forwarding, queue-full behavior, repeated loop frames, interruption, wall bar geometry and colors, and matrix inversion.
- [ ] Run the targeted tests with WSL Python and confirm new tests fail for missing behavior.
- [ ] Implement validated optional `loop` (boolean) on both APIs, `invert` (boolean) on matrix, and `size` (integer 15–48), `text_color` and `bar_color` (`#RRGGBB`) on wall. Preserve existing `{"text": ...}` clients and existing queue semantics.
- [ ] Implement frame-based looping and interruption; leave existing non-loop messages queued in order. Use white bar and black text and size 15 by default; matrix default remains white text on black.
- [ ] Run the targeted tests and fix failures.

### Task 2: Control page and documentation

**Files:** `wall-display/scripts/led/control.html`, `tests/test_control_page.js`, `README.md`.

- [ ] Add page tests for target-specific settings, request payloads, defaults and tab visibility; confirm they fail before implementation.
- [ ] Add loop, wall size/color controls, and matrix invert control; send only options applicable to the selected display.
- [ ] Update README usage, API schema, interruption behavior, and matrix-before-wall deployment guidance.
- [ ] Run the JavaScript suite, Python suite using WSL, and local package builds for both targets; report any environment failures accurately.

### Completion

- [ ] Review the final diff and tests, without deploying or committing unless separately authorized.