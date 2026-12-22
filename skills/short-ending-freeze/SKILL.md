---
name: short-ending-freeze
description: >-
  Use when a presenter's take ends with looking down, looking away or reaching to stop the recording, and the ending must cut cleanly on the last live moving frame before that (never freeze presenter frames).
---

# Clean ending cut on the last live moving frame (zero presenter freeze)

> **Rules and numbers live in the aspect card** [`cards/aspects/retention-editing.md`](../../cards/aspects/retention-editing.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- Near the end the presenter looks down or moves a hand to stop recording.
- A reviewer gives a rounded timestamp for the ending and it must be verified on frames.

## Do not use when
- You build the end card after the freeze: use `end-card-stinger`.
- You set up or render the project: use `remotion-vertical-short`.

## Files
`scripts/lookaway_detect.py`, `scripts/map_edit_frames.py` (in this folder). **Never freeze presenter frames:** `PresenterFrame.tsx`, `export_overlays.ts`, `alpha_compositor.py`, and `qa_gate.sh` forbid `freezeStill`/`freezeAtFrame`/`<Freeze>` and fail any static presenter run exceeding `qa_thresholds.presenter_freeze_max_s`.

If the take ends with the presenter looking down or reaching for the phone, find the exact last live moving frame before cutting:
```bash
python3 $VP/skills/short-ending-freeze/scripts/lookaway_detect.py src.mp4 --ref-frame N --roi X Y W H --strip strip.jpg --roi-crop work/roi_crop.jpg
python3 $VP/skills/short-ending-freeze/scripts/map_edit_frames.py remotion/public/aroll/aroll_edit.mp4 inputs/take.mp4 --frames 0,MID,LAST
```
Always inspect `--roi-crop` at full size (a ROI picked on a thumbnail strip can hit the hair and move the onset by several frames). Name the cut in **source** frames, then confirm the edit index with `map_edit_frames.py`: fps conform in `build_edit.py` can add a frame (e.g. 680 vs 679). Then check the last word's end and voice energy (the last word must end before the cut). **Cut cleanly to B-roll, the end card, or a clean trim on the last live moving frame** (never hold/freeze a still presenter frame), fade the voice out in the last frames, and transition into the end card. A reviewer's rounded timestamp, or a parent's paraphrase ("turns off the camera"), is not evidence: on one reference the claimed cut was already after the head moved 55 px, and a "camera-off" was a look-down plus hand reach, not black frames (verify with `video-qa-gate/scripts/luma_scan.sh`).

## QA checklist
- [ ] ROI checked on a full-size crop; last live moving frame mapped from source to edit.
- [ ] Last word ends before the cut; zero frozen/held presenter frames and no look-away frames shown; clean transition to B-roll or end card.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
