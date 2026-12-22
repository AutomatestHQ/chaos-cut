---
name: aroll-edit-conform
description: >-
  Use when a presenter's raw take must be conformed to an edit decision list (cuts, speed-ups) into 1080x1920/30 fps A-roll plus the matching voice track, with short fades at every joint.
---

# A-roll edit conform

> **Rules and numbers live in the aspect card** [`cards/aspects/colour-correction.md`](../../cards/aspects/colour-correction.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- You have `data/edl.json` and the raw take and need `aroll_edit.mp4` and `voice_edit.wav`.
- Cuts click at joints.

## Do not use when
- You need to clean the voice first: use `voice-cleanup-loudness`.
- You need the frame mapping between edit and source: use `short-ending-freeze` (`map_edit_frames.py`).

## Files
`scripts/build_edit.py` (in this folder).

```bash
python3 $VP/skills/aroll-edit-conform/scripts/build_edit.py --edl data/edl.json --video inputs/take.mp4 --voice audio/voice_clean.wav \
  --out-video remotion/public/aroll/aroll_edit.mp4 --out-voice remotion/public/audio/voice_edit.wav
```

- Cuts get 10 ms fades at every joint (the script does it) or you get clicks.
- An fps conform can add a frame (e.g. 680 vs 679): confirm edit-to-source frames with `short-ending-freeze/scripts/map_edit_frames.py`.
- Run before matting, so CPU is not spent on cut frames.
- Stage-0 pre-conform (`shared/scripts/stage0_preconform.py`) packs takes, drops filler words, writes a timeline view, and applies 30 ms cut fades. It does not change locked voice DSP defaults.

## QA checklist
- [ ] Output 1080x1920, 30 fps; picture and voice the same length; no clicks at joints.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
