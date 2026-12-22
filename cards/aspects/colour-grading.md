---
name: colour-grading
description: >-
  Use when a corrected plate needs its creative grade in professional node order (balance, look, skin secondary, finish) with skin on the vectorscope skin line.
owns: [picture.order, picture.grade_look_vf, picture.grade_skin_vf, picture.grade_finish_vf, picture.skin_hue_target_deg, picture.luts, picture.vignette_rule]
owner: Shorts Director
---
# Aspect card: colour-grading

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Denoised, corrected plate (lossless)

## Params (house keys)
| Key | What |
| --- | --- |
| `picture.order` | full picture-chain order |
| `picture.grade_look_vf` | look node |
| `picture.grade_skin_vf` | skin secondary |
| `picture.grade_finish_vf` | finish node (vignette, sharpen last) |
| `picture.skin_hue_target_deg` | skin hue window (atan2 Cr,Cb) |
| `picture.luts` | where LUTs are allowed |
| `picture.vignette_rule` | vignette dither rule |

## Rules
- Node order: balance -> look -> skin secondary -> finish; sharpen is the last node.
- Run `A0` delight (`apply_a0_delight_ycrcb`) + the `0/0` 4-node grade (`picture.grade_balance_vf` + `picture.grade_look_vf` + `picture.grade_skin_vf` + `picture.grade_finish_vf`, targeting `picture.skin_hue_target_deg`); never substitute a raw `eq=gamma=1.14` flat lift.
- Keep blacks anchored cleanly at `0/0` (`picture.grade_look_vf`, zero `0/0.02` pedestal lift) so dark hair, eyebrows, frames, and black clothing stay deep black rather than milky/cloudy while keeping skin inside `picture.face_luma_target_8bit`.
- LUTs only on backgrounds and B-roll.

- **No scope app:** FilmCraft and the other ArtCraft Crafting Apps are removed (owner decision 2026-12-11). Scopes are ffmpeg `signalstats`, `vectorscope` and `waveform`.

## Commands
```bash
HS="python3 shared/scripts/house_standards.py get"
VF="$($HS picture.grade_balance_vf),$($HS picture.grade_look_vf),$($HS picture.grade_skin_vf),$($HS picture.grade_finish_vf)"
ffmpeg -i plate_dn.mkv -vf "$VF" -c:v ffv1 plate_graded.mkv
python3 skills/video-qa-gate/scripts/skinhue.py plate_graded.mkv --crop 200:160:440:430
```

## Do not use when
- Technical correction (CFR, HDR, white balance): colour-correction card.
- Game B-roll: grade separately; LUTs allowed there after a face check.

## QA checks
- [ ] skin hue inside `picture.skin_hue_target_deg`
- [ ] every `vignette` follows `picture.vignette_rule`
- [ ] wall boil under `qa_thresholds.static_boil_tdiff_hp_max`

## Level 3 detail (scripts, templates, field lessons)
- `skills/colour-grade-node-chain` (stub, history)
- `skills/video-qa-gate/scripts/skinhue.py`
