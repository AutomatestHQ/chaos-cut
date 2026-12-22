---
name: colour-correction
description: >-
  Use when a presenter or B-roll plate needs its technical correction before any look: CFR conform, phone-HDR tone-map, BT.709 tags, white balance on skin and face exposure.
owns: [picture.conform_vf, picture.hdr_tonemap_vf, picture.grade_balance_vf, picture.face_luma_target_8bit]
owner: Shorts Director
---
# Aspect card: colour-correction

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Raw camera file (never a rendered draft)
- ffprobe `color_transfer`, `r_frame_rate`

## Params (house keys)
| Key | What |
| --- | --- |
| `picture.conform_vf` | VFR to CFR conform, lossless out |
| `picture.hdr_tonemap_vf` | only when the source is HLG/PQ |
| `picture.grade_balance_vf` | balance node (gamma, contrast, saturation, skin white balance) |
| `picture.face_luma_target_8bit` | face mean Y window |

## Rules
- Correct once, at ingest; tag BT.709 everywhere.
- Retain 10-bit (`yuv444p10le`) or `float32` precision across denoise, delight, and grade stages until the final NVENC encode, and pass `-sws_dither none` (`sws_dither=none`) on every `10-bit -> yuv420p` conversion so error-diffusion dither never re-injects grain or chroma speckle.
- White-balance on skin with small red/blue moves; never darken the face (a LUT did, see evidence).
- Evidence: `references/house/revamp-quality-findings.md` sections 3, 4.

## Commands
```bash
V=$($HS picture.conform_vf)   # HS="python3 shared/scripts/house_standards.py get"
ffprobe -v error -show_entries stream=color_transfer,r_frame_rate -of csv=p=0 raw.mp4
ffmpeg -i raw.mp4 -vf "$V" -c:v ffv1 -color_primaries bt709 -color_trc bt709 -colorspace bt709 a_roll_cfr.mkv
# balance node runs after denoise (see denoise card): -vf "$($HS picture.grade_balance_vf)"
```

## Do not use when
- The plate is not denoised yet when you are about to grade: denoise first (denoise card).
- Creative look or skin secondary: colour-grading card.
- Log/ACES camera footage: needs an OpenColorIO input transform first (not in our ffmpeg builds).

## QA checks
- [ ] BT.709 4-tuple tagged at every stage
- [ ] `-sws_dither none` on every `10-bit -> yuv420p` conversion before final encode
- [ ] face mean Y inside `picture.face_luma_target_8bit` (`vqmetrics.py`)
- [ ] no LUT on the face

## Level 3 detail (scripts, templates, field lessons)
- `skills/presenter-plate-cleanup` (history of the old 12-stage stack)
- `skills/video-qa-gate/scripts/vqmetrics.py`
