---
name: presenter-framing-vertical
description: >-
  Use when a presenter shot in a vertical Short must be framed and kept clear: measure the face-exclusion zone per take and layout, place callouts in a dock, keep headroom, top-anchor crops and split screens, and keep gameplay HUD out of the caption band.
---

# Presenter framing in a vertical Short

> **Rules and numbers live in the aspect card** [`cards/aspects/framing-safe-zones.md`](../../cards/aspects/framing-safe-zones.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- You place callouts, badges or titles on presenter shots.
- The head is clipped by the source, or the chin reaches the caption band.
- A split screen or windowed layout changes the face position.

## Do not use when
- You need to cut the presenter out of a messy room: use `presenter-matting`.
- You set up or render the Remotion project: use `remotion-vertical-short`.
- You check the result on contact sheets: use `video-qa-gate`.

Safe zones: top 180, bottom 420, right 144 px (left margin 64) on 1080x1920.

## Files
Templates (copy, do not edit in place): `templates/PresenterFrame.tsx`, `templates/CalloutDock.tsx` in this folder; theme constants `FACE_ZONE`/`DOCK` are in `remotion-vertical-short/templates/theme.ts`. Measuring tools: `video-qa-gate/scripts/grid_frame.sh`, `presenter-matting/scripts/matte_headroom.py`.

## Presenter framing (hard rules; templates `PresenterFrame`, `CalloutDock`, theme `FACE_ZONE`/`DOCK`)
1. **Face-exclusion zone is per take and per layout, not a constant.** y 210-860 is only a chest-up-selfie default on 1080x1920. A closer take, or the same take inside a 0.9x CRT window, moves the eyes-to-mouth band (measured examples: ~520-940 full-frame, ~760-1165 in that window). Measure it on a grid-lined still (`video-qa-gate/scripts/grid_frame.sh`) or a head track - do not assume OpenCV ships a face cascade (many minimal builds have no CascadeClassifier). Put the measured band in `brand-kit.layoutPx` and draw THAT band on the QA sheet (`FACE_BANDS=`). A generic guide PNG can pass or fail the wrong things. Nothing (callout, badge, title, card) may enter the measured band. `CalloutDock` throws if it overlaps `FACE_ZONE`. Callouts on full-screen B-roll (nobody behind) may go elsewhere. Big infographics live on B-roll only, never repeated over the presenter.
2. **Dock vs mascot:** if the sprite sits in the dock band, `CalloutDock besideSprite` starts at sprite right edge + 22 px; never centre callouts under it.
3. **Headroom and top-anchoring:** first measure whether the source already clips the head (`presenter-matting/scripts/matte_headroom.py`). If it does, >=12 % headroom is impossible: never crop more than the camera did. `PresenterFrame` anchors at `objectPosition 50% 0%` and zooms from `transformOrigin 50% 0%`. Do not shrink the person to fake headroom (exposes the flat clipped edge); a window/bezel frame whose top edge meets the clip line reads naturally. **If the take already has headroom,** switching to `50% 0%` moves the face down by the crop the old framing removed: re-check the chin against split dividers, docks and the caption top.
4. **When the lower dock does not exist:** if the mouth/chin reach the caption band (typical of a close take inside a CRT window), there is no space below the face. Use `CalloutDock placement="above"` - the headroom above the hair - still never over eyes/mouth, and clip falling debris/particles to that dock.
5. **Split screens and seam-straddling captions (`captions.split_seam_clearance_px_max`):** the presenter half is top-anchored too; a centred cover crop of 9:16 into a half-height box removes the forehead and pushes the eyes into the top platform zone. Keep the caption plate on split beats straddling the horizontal split divider seam (`captionLayoutForChunk` / `captionBox(g, "split")` in `layout.ts`), never down in the lower gameplay band where it obscures the B-roll. Compact split callout docks sit cleanly between `faceZone.bottom` and the seam caption top, and the mascot sits below the seam caption inside the safe box on split shots without callouts. qa_gate check: `split_caption_seam`.
6. **Gameplay B-roll (`>= 720p` uncropped):** render full uncropped B-roll frames (`objectFit: "contain"`, never cover-cropped; see `broll-fair-use-sourcing` & `cards/aspects/broll-licensing.md`) and pick clean source spans free of bottom subtitles, prompts, or persistent HUD bars.

## QA checklist
- [ ] Face band measured for this take and layout and drawn on the QA sheet.
- [ ] No callout, badge, title or card in the band; dock below the face, or above the hair when there is no room below.
- [ ] Head not cropped more than the source; split-screen presenter half top-anchored, and split-beat captions straddle the divider seam (`split_caption_seam`).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## CalloutDock face-clearance & transparent-only sprites (Bloodborne v1 review, 2026-12-16)
- **Never place a CalloutDock inside `faceZone` (`y 210..860`)** or straddling the presenter's chin/mouth; lock CalloutDock strictly to `y 930..1170` (or above the seam caption in split beats) with clear separation from the split divider.
- **Zero opaque sprite boxes:** Render `pixel companion` (or any pixel companion) strictly as transparent RGBA artwork - never wrapped inside a bordered opaque rectangle - and keep it clear of the presenter's face and shoulders.
- **50/50 split continuity:** On B-roll beats, keep the presenter in the top half and gameplay in the bottom half (do not drop the presenter to full-screen B-roll) with captions straddling the split seam (`captionBox(g, "split")`).

## Symmetric `(540, 960)` `9:16` Screen-Center & Episode 1-3 Production Gates (2026-12-21)

- **Symmetric Two-Axis Screen-Center Framing (`framing.screen_center_1080x1920`, `shared/scripts/shorts_screen_center_gate.py`):**
  - Align every `1080x1920` Short phase dead-center on `(cx = 540.0 px, cy = 960.0 px)`: horizontal stage `[72 .. 1008]` (`w = 936`, symmetric `72 px` left/right margins; never lopsided `[36 .. 920]`), Cold Open + Main Body + `50/50` Split B-Roll vertical span `[339 .. 1581]` (symmetric `339 px` top/bottom margins), and Spoken Outro vertical span `[430 .. 1491]` (symmetric `430/429 px` top/bottom margins).
  - Center radial backdrop glows at `(0.50, 0.50)`, vertical blueprint grids across `72..1008` (`x = 540` center axis), horizontal grids around `y = 960`, and the 29-bar voice EQ (`x = 126..954`).
- **Mirror-Symmetric Mindmap Clamping:** Use explicit `(+dx, dy)` / `(-dx, dy)` pentagon node offsets with wide bottom-pair separation (`>= 400 px` center-to-center rather than narrow `54 deg / 126 deg` polar angles) and clamp horizontal pill centers to `[sx0 + 36 + half_w .. sx1 - 36 - half_w]` during spring overshoot.
- **Transparent `pixel companion` Alcove & `0 px` Overlap:** Key `#FF00FF` strips with closed-hole + `3 px` boundary despill (`0` magenta fringe pixels, `NEAREST` scaling, zero opaque box), play the 8-frame `6 fps` reaction once on act entrances into `0.5 Hz` `2 px` breathing + periodic blinks/glints (zero 2-frame ping-pong), and reserve the bottom-right stage alcove (`x = 792..984, y = 1159..1351`) while capping lower-row cards at `x <= 772`.
- **Shift-Left `--local-preview` Crosshair Dry-Run & `F00`/`F01` Multi-Seed Take Selection:** Render sample `1080x1920` frames locally with `(540, 960)` crosshairs before dispatching GPU renders, and index `narration_render` `picks.json` strictly by exact chunk IDs (`F00`, `F01`, ...) from `asr/round*.json` when selecting lowest-WER seed takes.
