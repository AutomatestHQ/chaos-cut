---
name: camera-moves
description: >-
  Use when a Short needs camera work on a plate: a slow push-in or pull-out, a zoom in or out, a spring punch-in on a stressed word, an angle change (cuts between framings of one camera, or between two cameras), a slide or an impact shake, with real rigid motion only, zoom and upscale caps, eye-line and headroom kept, and a check on the rendered video.
---

# camera-moves (Level 3 skill; rules in the aspect card)

Rules and numbers live in [`cards/aspects/camera-moves.md`](../../cards/aspects/camera-moves.md) and `shared/house-standards.json` (key `camera`). This page is the workflow and the file map. Owner request pt91u (2026-12-12): camera angles, zoom in and zoom out as reusable effects; **real motion, no image-distortion or warping fakery, no upscaling past the quality cap**.

## Use when
- You add a zoom, push, pull, punch-in, angle cut, slide or shake to a presenter, B-roll or background plate.
- A review says the camera is static, jumpy, soft, or the face sinks or loses its hair.

## Do not use when
- The motion belongs to a character or sprite (see `avatar-pixel-companion` and the sprite motion rule).
- You want a transition between scenes: `motion-graphics-beats` and `pixel-transform-intro`.
- You want a living background: the ambient background package.

## The model (one plan per plate)
A **camera plan** (`camera-plan/1`, example `templates/camera-plan.example.json`) lists moves on ONE plate. Every move is a rigid transform of the whole plate: uniform scale about a fixed origin plus a translation. Nothing rotates, skews, adds perspective, blurs or warps.

| Move | What it does | Typical use |
| --- | --- | --- |
| `hold` | nothing moves | let a line land |
| `push_in` / `zoom_in` | eased ramp to a larger scale | slow emphasis on a claim |
| `pull_out` / `zoom_out` | eased ramp to a smaller scale | release, reveal, end of a thought |
| `punch_in` | spring up by an amount, hold, spring back | stressed word or beat (the v4 Control punch-in) |
| `angle_cut` | instant new framing (scale and origin) | fake a second camera from one take; alternate wide and close on sentence boundaries |
| `pan` | eased slide of the whole plate | small drift, never a bend |
| `shake` | seeded translation that decays | impact hit, deterministic across renders |

**Angle changes.** Single camera: `angle_cut` between framings that differ visibly (scale ratio at least `camera.angle_cut.min_scale_ratio`, or a moved origin), spaced at least `camera.angle_cut.min_hold_s`, on sentence boundaries or stressed words, alternating wide and close. A flipped plate (`plate.mirror`) is a cheap extra angle for B-roll with no text, logo or HUD. Two real cameras: one plan per camera plate, the cut is a `<Sequence>` switch; every rule here applies to each plate, and the eye line must match across the cut.

**Zoom limits.** The gate reads the PEAK of the scale track, spring overshoot included (never an extrapolated value). Presenter peak zoom stays at or under `qa_thresholds.presenter_zoom_max`; fit scale times zoom stays at or under `camera.effective_upscale_max` for every plate. `PresenterFrame` clamps at its end value for the same reason.

**Framing.** With `plate.geometry` (eye and hair-top fractions at scale 1) the checker predicts the eye line and the headroom on every frame against `framing.eye_line` and `framing.headroom.full_frame`. Pick the origin so the eyes stay in the band: an origin at the eyes (`camera.punch_in.origin_y_frac`) keeps them fixed, an origin at the top edge pushes them down.

**Layers.** The rig wraps the PLATE only. Captions, chips, logo, sprite and HUD stay outside it so the safe zones (`safe_zones_1080x1920`) never move.

## Files
| File | Purpose |
| --- | --- |
| `scripts/camera_moves.py` | evaluate, sample, **check** a plan against the house rules, `qa-plan` fragment for the video-qa-gate zoom check |
| `scripts/camera_qa.py` | measure the real camera in a plate-only render: rigid fit per frame, zoom trace, cap, smear, duplicate frames |
| `templates/camera_math.ts` | dependency-free twin of the evaluator (identical to Python frame by frame, checked in CI) |
| `templates/CameraRig.tsx` | Remotion wrapper: `<CameraRig plan={plan}>plate</CameraRig>`; copy next to `camera_math.ts` |
| `templates/camera-plan.example.json` | a plan that passes every check |
| `scripts/gen_remotion_goldens.mjs`, `scripts/camera_math_eval.mjs` | regenerate Remotion goldens; run the TS twin in plain Node |
| `qa.yaml` | this skill's QA items for the dynamic checklist |

## Commands
```bash
python3 skills/camera-moves/scripts/camera_moves.py check my-plan.json        # PASS/FAIL per rule, exit 1 on FAIL
python3 skills/camera-moves/scripts/camera_moves.py qa-plan my-plan.json      # {"presenter":[{"zoom_max":..}]} for qa_gate.sh PLAN_JSON
python3 skills/camera-moves/scripts/camera_qa.py plate_only.mp4 --plan my-plan.json
cp skills/camera-moves/templates/{camera_math.ts,CameraRig.tsx} remotion/src/    # then <CameraRig plan={plan}> around the plate
```

## How v4 used the camera (what this skill generalises)
`RerenderV4.tsx` `Punch`: a spring punch-in of 0.10 with a 45 frame hold and a critically damped release, origin at the top edge, plus an 8 frame decaying shake (amplitude 10). The cold open used a 0.06 punch-in at origin 50% 22% and an 18 amplitude shake. B-roll panels ran a linear 1.00 to 1.08 push over the clip. The house defaults (`camera.punch_in`) are the Beats prototype numbers; the v4 values are reproducible by passing `amount`, `hold_frames` and `release_frames` on the move.

## QA
The items are in `qa.yaml`. The effects add no loudness or caption rules. Ending freeze: give the plan `static_from_frame`.

## C1 compositing helpers and BiDi word firewall
For motion compositing and joins, see:
- [`../motion-compositing-and-joins/templates/camera_math.ts`](../motion-compositing-and-joins/templates/camera_math.ts): dependency-free TS helpers for critically damped settle (`settleCriticallyDamped`, `followTargets`), monotone C1 cubic Hermite chains (`fritschCarlsonChain`), cut velocity carry (`carryCutVelocity`), fps-normalized dual-sine idle with micro log-push (`liveNonHarmonicIdle`), power-law stagger (`powerLawStagger`), bowed cursor choreography (`cursorAt`), the typed `JOINS` contract, and `isWhitespaceIsolatedArabicToken`.
- [`../motion-compositing-and-joins/scripts/bidi_anchor_lint.py`](../motion-compositing-and-joins/scripts/bidi_anchor_lint.py): BiDi word-level firewall lint (exit 1 on per-glyph Arabic splits, non-zero Arabic tracking/`letterSpacing`, connected-form Arabic `SharedWord` morphs, or non-Latin/numeral `opening()` camera zoom-through; supports `--with-opener-lint` for compatibility with [`../motion-title-openers/scripts/opener_lint.py`](../motion-title-openers/scripts/opener_lint.py)).
