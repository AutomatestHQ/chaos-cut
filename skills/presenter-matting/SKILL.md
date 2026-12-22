---
name: presenter-matting
description: >-
  Use when a presenter shot on a phone in a messy room must be cut out and
  placed over a brand background (a "studio" look) with the commercial-safe
  BEN2/BiRefNet + ViTMatte route, or when deciding between that and a zero-ML
  framing fast path.
---

# Presenter matting (default: BEN2/BiRefNet + ViTMatte; zero-ML framing path as fallback)

> **Rules and numbers live in the aspect card** [`cards/aspects/matting-cutout.md`](../../cards/aspects/matting-cutout.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- A presenter shot in a messy room must be cut out and placed over a brand background.
- You must decide between the zero-ML framing fast path and the studio path, or measure headroom from the matte.

## Do not use when
- You only need to frame or place callouts: use `presenter-framing-vertical`.
- You need the full 12-stage restoration pipeline (legacy name; no relight stage): see `skills/omg-shorts/references/hd-video-restoration-and-matting.md`.

Inputs: the **conformed** A-roll (`aroll_edit.mp4` from `aroll-edit-conform/scripts/build_edit.py`, already 1080x1920/30 fps), a background PNG at 1080x1920 (brand kit `assets.studioBackground`).
Outputs: `aroll_studio.mp4` (presenter composited over the background) and optionally `aroll_matte.mp4` (gray alpha) for later use in Remotion.

## Licence rule (read first)
The repo's licence audit (`shared/scripts/rog_digital_twin_runner.py audit-licenses`) **blocks RobustVideoMatting (RVM, GPL-3.0)**. The default route is therefore the repo's approved matting stack:
**BEN2 Base (`MIT`) or BiRefNet (`MIT`) + ViTMatte Small (`Apache-2.0`)**, with `7px` foreground RGB decontamination. RVM is **blocked by owner decision (2026-12-11)** (see the end of this page).

## Choose the path first
- **Fast path (zero ML, no model licence at all):** Lanczos upscale (720x1280 -> 1080x1920), mild grade, then hide the room with a framing overlay (CRT/bezel/HUD frame from the kit) or a tight crop + punch-ins. Use when the background is plain, time/disk is short, or the presenter is mostly framed by overlays.
- **Studio path (default, this skill):** use when a distracting background element is visible (e.g. a red cooler in a café) or the brand wants the presenter in its own set.

## Studio path: BEN2/BiRefNet + ViTMatte (default)
1. Extract frames of the conformed A-roll: `mkdir -p work/frames_raw && ffmpeg -i remotion/public/aroll/aroll_edit.mp4 work/frames_raw/f_%05d.png`.
2. Matte with the repo's native streaming worker (no Crafting Apps): `python3 $VP/shared/scripts/stream_matte.py --in work/frames_raw --out work/frames_clean_rgba` (sequential `BiRefNet (batch=1)` -> unload -> `ViTMatte-Small fp16` frame by frame, low RAM and VRAM). Then clean the edge and composite with `skills/matte-temporal-smoothing/scripts/light_wrap.py` (foreground-colour estimation, choke, no coloured rim); rules in `cards/aspects/matting-cutout.md`.
3. Encode the RGBA frames to the presenter plate Remotion expects (`presenter_relit_rgba.webm`, VP9 with alpha) and, if wanted, a gray matte video at low CRF (<= 12).
4. If the matting models are unavailable, do **not** silently fall back to RVM: use the zero-ML fast path, or ask the owner.
This route was not re-run by Nova on the reference episodes (those used RVM on CPU, which is now blocked by owner decision); check the edges on 3 stills before trusting it.

## Quality checks (on frames, not on the log)
Hair/shoulder edges, hands near the camera, glasses glare, and the first 10 frames. Compare 3 stills at 100% crop. Colour-match by exposure and white balance of the whole foreground only; never tint the edge: no warm, orange or accent rim (card `matting-cutout`).
Edge shimmer: refine the SAVED matte on CPU, about 1.5 min for 40 s: `python3 $S/refine_matte.py src_rgb.mp4 aroll_matte.mp4 bg.png aroll_studio.mp4` = temporal EMA (0.6 new / 0.4 previous, but keep jumps > 0.35 so fast hands do not ghost) + 1 px erode + 5x5 feather. `refine_matte.py` and `matte_headroom.py` work with any alpha matte, whatever produced it. Other fixes: halo -> bigger erode; missing arm -> fast path for that shot only.

## Headroom check (before framing)
`python3 $S/matte_headroom.py aroll_matte.mp4` counts person pixels on row 0 (`S=$VP/skills/presenter-matting/scripts`). If the source already clips the head (it did in every sample on the reference phone take), >=12 % headroom is impossible: frame top-anchored and never crop more than the camera did (`presenter-framing-vertical`). Do not shrink the matted person onto the background to fake it: the flat clipped hair edge and hard side edges show.

## Blocked by owner decision (2026-12-11): RobustVideoMatting
`scripts/rvm_composite.py` is kept for reference only. It **always refuses to run** (exit 1) and points to the default route; there is no override flag. Do not use RVM and do not fall back to it.

## Licences and logging
Log the matting model(s) and versions in `notes/licences.md` (`asset-licences-log`): BEN2/BiRefNet (MIT), ViTMatte (Apache-2.0). RVM (GPL-3.0) is blocked by owner decision (2026-12-11) and must not appear in a delivered episode.

## Pitfalls
- Feeding a non-1080x1920 source: upscale/grade before so the matte sees final detail.
- Running matting before the edit conform: you waste time on cut frames.
- GPU providers: do not use a shared GPU machine without the owner's approval (see the GPU skills owned by Omar); CPU is enough.
- Presenter with a branded mascot: the mascot is a Remotion overlay (`remotion-vertical-short`), not part of the matte.

## QA checklist
- [ ] Default route used (BEN2/BiRefNet + ViTMatte) or the zero-ML fast path; RVM not used (blocked by owner decision, 2026-12-11).
- [ ] Edges clean at 100% crop on 3 stills (start, middle, hands raised).
- [ ] No room elements leaking through the matte.
- [ ] Frame count equals the edited A-roll frame count.
- [ ] Matte saved at CRF <= 12; headroom measured; shimmer strips checked after refining.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## REVAMP order
Rules and numbers: [`cards/aspects/matting-cutout.md`](../../cards/aspects/matting-cutout.md) (owner card).
