---
name: camera-moves
description: >-
  Use when a Short needs camera work on a plate: push-in, pull-out, zoom in or out, spring punch-in, angle cuts between framings, a slide or an impact shake, with only real rigid motion and the zoom, upscale, eye-line and headroom limits kept.
owns: [camera]
owner: Shorts Director
---
# Aspect card: camera-moves

The ONLY place this aspect's rules live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get camera`); cite the key, do not copy the value. Workflow and files: [`skills/camera-moves`](../../skills/camera-moves/SKILL.md).

## Inputs
- A camera plan (`camera-plan/1`) per plate: fps, frame size, plate kind (presenter, B-roll, background), source size and fit box, optional eye and hair-top fractions, start scale and origin, moves, optional `static_from_frame`.
- For the render check: the plate-only render (no captions or overlays).

## Params (house keys)
| Key | What |
| --- | --- |
| `camera.effective_upscale_max` | most source pixels a plate may be magnified on screen (fit scale times camera zoom) |
| `qa_thresholds.presenter_zoom_max` | peak zoom of a presenter shot (owned by the QA gate card; this card applies it to the PEAK, spring overshoot included) |
| `camera.punch_in` | punch-in amount, its limit, hold and release frames, spring config, release damping, origin height |
| `camera.ramp` | shortest push or pull, default ease and the allowed ease names |
| `camera.angle_cut` | smallest scale ratio that reads as a new angle, shortest hold between cuts |
| `camera.shake` | longest shake, largest amplitude, decay constant |
| `camera.rigid_only` | what a camera move may and may not do |
| `camera.measure` | limits of the rendered-video check (fit error, rotation, inliers, zoom trace, smear, repeated frames) |
| `framing.eye_line`, `framing.headroom` | bands the predicted eye line and headroom must stay in (owned by the framing card) |
| `safe_zones_1080x1920` | keep-out strips the overlays stay inside (owned by the framing card) |

## Rules
- **Rigid only.** A move is uniform scale about a fixed origin plus a translation of the whole plate. No rotation, skew, perspective, non-uniform scale, lens or displacement warp, or blur on the plate (owner rule 2026-12-12). A background may take a light even blur behind a foreground subject, but that belongs to the living-background rule, not to a camera move.
- **Real frames.** A moving camera changes the picture on every frame; repeated frames inside a move fail. Motion is driven by `useCurrentFrame()` only.
- **Caps.** The zoom gate reads the peak of the scale track, overshoot included. Presenter shots stay at or under the presenter zoom cap and every plate stays under the effective-upscale cap. A ramp or punch that would pass it is shortened, not clamped silently. Camera limits stay interim until the owner confirms them. A source head-bob that the raw take already has is shoot feedback, not a camera-move failure.
- **Eased, not mechanical.** Ramps use a named ease; punch-ins use the spring of `camera.punch_in`; exits are quicker than entrances (`motion` keys). One scale move at a time on a plate.
- **Angles.** Cut between visibly different framings (scale ratio or moved origin) on sentence boundaries or stressed words; never cut twice inside the minimum hold; keep the eye line continuous across the cut. A mirrored plate is for B-roll with no text, logo or HUD.
- **Framing.** Eye line and headroom stay in their bands on every frame; hair is never cut. Choose the origin accordingly (origin at the eyes keeps them fixed).
- **Layers.** Only the plate moves. Captions, chips, logo, sprite and HUD stay outside the rig and inside the safe zones.
- **Ending.** No camera move through the ending freeze.
- **GPU.** None needed: plans and checks are CPU only; Remotion renders on the CPU.

## Commands
```bash
python3 skills/camera-moves/scripts/camera_moves.py check PLAN.json
python3 skills/camera-moves/scripts/camera_moves.py qa-plan PLAN.json
python3 skills/camera-moves/scripts/camera_qa.py PLATE_ONLY.mp4 --plan PLAN.json
```

## Do not use when
- Moving a sprite or character (sprite motion rule), or a scene transition (motion-graphics-beats, pixel-transform-intro).
- A static, held shot is the intent (just omit the plan).

## QA checks
- [ ] `camera_moves.py check` passes for every plan; `qa-plan` feeds the zoom check of the QA gate
- [ ] predicted eye line and headroom stay in band on every frame (`plate.geometry` filled in)
- [ ] `camera_qa.py` on the plate-only render: rigid on every frame, zoom follows the plan, no smear, no repeated frames
- [ ] overlays outside the rig, inside the safe zones at the peak-zoom frame; 2x crops show no stretch or warp
- [ ] camera static through the ending freeze
