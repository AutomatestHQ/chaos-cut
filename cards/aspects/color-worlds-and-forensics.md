---
name: color-worlds-and-forensics
description: >-
  Use when designing synthetic motion-graphics stage grounds (OKLab bisquare gradients, anti-banding dither, luminance-gated grain) or gating finished MP4 outputs on container-vs-bitstream BT.709 color integrity, local flashes, pulldown, packet jitter, and AV start skew.
owns: [color_worlds, bitstream_color_gate]
owner: Shorts Director
---
# Aspect card: color-worlds-and-forensics

Clean-room provenance: concepts studied from `Leonxlnx/cinetic` v3.0.0 (MIT); 0 source lines copied.

The single reference for ChaosCut color-world stage primitives and bitstream color/temporal forensics. Owned house keys (`color_worlds`, `bitstream_color_gate`) live in `shared/house-standards.json` without changing locked audio DSP keys.

## Inputs
- Stage background hex for motion-graphics scenes (`ChaosCutWorldPrimitives.tsx`).
- Rendered MP4/MOV/MKV output for bitstream and temporal forensics (`bitstream_color_and_flash_check.py`).

## Params (house keys)
| Key | What |
| --- | --- |
| `color_worlds.dark_floor_min_hex` | Minimum clamped dark floor (`#08090C`), compatible with house `3.8 IRE` `#141820` floor |
| `color_worlds.dark_lift_default` / `dark_lift_max` | Bisquare OKLab dark stage center lift (`0.14`, cap `0.30`) |
| `color_worlds.light_lift_default` / `light_lift_max` | Bisquare OKLab light stage center lift (`0.025`, cap `0.04`) |
| `color_worlds.grain_disable_y709_min` | Rec.709 relative luminance cutoff (`0.60`) disabling grain on bright plates |
| `color_worlds.dither` | 1-octave monochrome `feTurbulence` (`baseFrequency=1.1`, `seed = frame % 48`, overlay opacity `0.07 * amount`) |
| `color_worlds.grain` | 2-octave monochrome `feTurbulence` (`baseFrequency=0.85`, `seed = frame % 8`, default `0.015`) |
| `bitstream_color_gate` | Required `bt709` primaries, transfer, matrix, and limited (`tv` / `video_full_range_flag == 0`) range in both container and elementary SPS VUI |

## Rules
- **Color-world separation:** Build radial stage gradients in OKLab using Ottosson forward/inverse matrices (`srgbToOklab`, `oklabToSrgb`, `mixOklabHex`, `liftOklabHex`) with 9-stop bisquare falloff `w(t) = (1 - t^2)^2`.
- **Dark floor safety:** Clamp pure `#000000` to `#08090C` (default house floor `#141820` at `3.8 IRE`).
- **Grain boundary:** Presenter A-roll plates keep `picture.grain = "none"`. `<AntiBandingDither>` and `<LuminanceGatedGrain>` apply strictly to synthetic motion-graphics stage grounds, and `<LuminanceGatedGrain>` returns `null` whenever `Y709 >= 0.60` so `#FFFFFF` and `#F3F4F6` Automatest Brand v1.1 plates stay spotless.
- **Bitstream color integrity:** Container `colr` (`nclx`/`nclc`) tags, `ffprobe -show_streams` metadata, and elementary H.264/HEVC SPS VUI parsed via `ffmpeg -nostdin -v verbose -threads 2 -i <mp4> -frames:v 1 -c:v copy -bsf:v trace_headers -f null -` must all agree on `bt709 / bt709 / bt709 / tv` (`video_full_range_flag == 0`). Unspecified `(2, 2, 1)` or any layer mismatch fails closed (`exit 1`) with an explicit diff.
- **Temporal forensics (full mode):**
  - `local_flash`: `96x54` area-grayscale `4x4`-block triplet check (`|before-mid| > 15`, `|mid-after| > 15`, `|before-after| < 9`).
  - `pulldown`: binary delta periodicity match against `24->60`, `25->60`, and `30->60` cadences at `fps >= 45`.
  - `pts_jitter`: packet `pts_time` deviation from `1/fps` must stay `<= 0.15/fps` with strictly increasing PTS.
  - `av_start_skew`: `|video.start_time - audio.start_time|` must stay `<= 0.55/fps` when an audio stream exists.
- **Compute constraints:** Pure CPU (`0 MiB` VRAM), cross-platform `nice -n 10`, `-nostdin`, sequential `-threads <= 2` (sum `<= 7`), explicit `timeout=` on every subprocess, zero GPL contrast filters.

## Commands
```bash
python3 skills/video-qa-gate/scripts/bitstream_color_and_flash_check.py final.mp4 --color-only
python3 skills/video-qa-gate/scripts/bitstream_color_and_flash_check.py final.mp4 --json
```

## QA checks
- [ ] `bitstream_color_and_flash_check.py --color-only` exits `0` (container and SPS VUI both `bt709/bt709/bt709/tv`)
- [ ] Full mode exits `0` (0 local flashes, no pulldown, PTS jitter `<= 0.15/fps`, AV start skew `<= 0.55/fps`)
- [ ] Light brand plates (`#FFFFFF`, `#F3F4F6`) render zero grain overlay (`Y709 >= 0.60`)

## Do not use when
- Presenter A-roll plates for film grain (`picture.grain` stays `"none"`; grain applies only to synthetic motion-graphics stage grounds below `Y709 < 0.60`).
- White or light Automatest Brand v1.1 plates (`#FFFFFF`, `#F3F4F6`) for grain overlay (`<LuminanceGatedGrain>` returns `null`).
- Replacing locked `#144` audio DSP keys or running GPU inference (`0 MiB` VRAM pure CPU only).

## Level 3 detail (scripts, templates)
- `skills/video-qa-gate/scripts/bitstream_color_and_flash_check.py`
- `skills/motion-compositing-and-joins/templates/ChaosCutWorldPrimitives.tsx`
- `tests/test_bitstream_color_and_oklab.py`
