---
name: short-cold-open
description: >-
  Use when a vertical Short must open with an animated title or episode card before the presenter speaks, at least 3 s long, readable, with no voice from frame 0.
---

# Cold open before the voice

> **Rules and numbers live in the aspect card** [`cards/aspects/retention-editing.md`](../../cards/aspects/retention-editing.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- The owner wants an opening animation or title so the voice does not start at frame 0.
- An existing cold open is too short to read, or frame 0 is blank.

## Do not use when
- The Short is voice-first with a title slam at frame 0: see `remotion-vertical-short` (composition structure).
- You set up or render the project: use `remotion-vertical-short`.

## Files
Template (copy, do not edit in place): `templates/ColdOpen.tsx` in this folder.

## Rules
`ColdOpen` + `Sequence from=` around the presenter timeline: **at least 3 s (house key cold_open.min_s)** total = build-in <= 0.3 s, **>= 2 s readable hold** with light motion (gentle bob, kinetic speed streaks, subtle distant corner glow over `AnimatedStudioBg`), then a 0.15-0.3 s **cross-zoom/dissolve** into the presenter. Use **frameless typography (`cold_open.frameless_title`)** over a soft radial contrast vignette rather than wrapping the title inside a rigid dark bordered box, and **never ship a frozen static background plate** (`qa_thresholds.background_motion_min_mean_abs_diff`, checked by `no_static_plate` in `qa_gate.sh`). No voice, no full-screen checkerboard/block wipe, no second title box over the presenter afterwards (a title-area-only re-cover reads as a stray box). Arabic/RTL titles need the long hold: people must read the name. All word/beat data stays presenter-relative; regenerate the BGM for the new length and measure the cold-open loudness separately (SFX hits dominate it). **Frame 0 is the platform thumbnail:** if the title builds from covered cells, start with part of it already revealed (cells with a negative start) so frame 0 is not blank; fully built by about frame 7.

- When a no-voice cold open replaces a voice-first hook, undo earlier hook workarounds such as a greeting sped up with `atempo` (3.14x became about 1.4x) and flag it for a human listen.

## QA checklist
- [ ] at least 3 s (house key cold_open.min_s) total (aim 3.2 s), readable hold >= 2 s, short cross-zoom into the presenter.
- [ ] No voice from frame 0; frame 0 shows part of the title (not blank).
- [ ] Cold-open loudness measured separately (`loudness-mastering`).
- [ ] Frameless title lockup over an animated studio background (no rigid card box, passes `no_static_plate`).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
