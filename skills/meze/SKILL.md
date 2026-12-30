---
name: meze
description: >-
  Coordinate with the MEZE floating voice & screen HUD: read PrivacyShield-filtered screen
  context, draw click-through E.D.I.T.H. target highlights, announce concise spoken alerts, and
  save zero-token deterministic macros.
---

# MEZE Companion Operating Guide

Use the MEZE plugin tools whenever the user is interacting through the floating HUD or asks
about what is currently on their screen.

## Tools

1. `meze_screen_context` — Check the active window, selected text, and Accessibility tree
   **first** (0 vision tokens). Only set `request_frame: true` when visual layout pixels are
   actually required.
2. `meze_hud_highlight` — Prefer drawing a click-through E.D.I.T.H. targeting box over exact
   `@ (x, y)` coordinates from `meze_screen_context` instead of verbally describing button locations.
3. `meze_hud_notify` — Push quiet visual progress or status cards without interrupting audio.
4. `meze_speak` — Announce concise (1–2 sentence) completion summaries or urgent alerts aloud.
   Never pass raw code blocks, stack traces, or long URLs to `meze_speak`.
5. `meze_macro` — Save repeatable multi-step routines so future triggers execute in <15 ms with
   zero LLM tokens.

## Safety & Privacy Boundaries

- **PrivacyShield is authoritative:** If `meze_screen_context` reports `sensitive: true`, never
  ask the user to disable PrivacyShield for passwords, banking, or private keys.
- **E.D.I.T.H. approvals stay in Hermes:** Never attempt to auto-approve or bypass confirmation
  prompts. When an approval is needed, guide the user clearly to confirm in Hermes.
