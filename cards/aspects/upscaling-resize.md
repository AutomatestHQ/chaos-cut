---
name: upscaling-resize
description: >-
  Use when a plate must be scaled, upscaled or sharpened: Lanczos only on real faces, one sharpen pass last, no AI upscalers or face restorers on the presenter.
owns: [picture.upscale, picture.sharpen_last_vf, picture.sharpen_max]
owner: Shorts Director
---
# Aspect card: upscaling-resize

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Graded lossless plate

## Params (house keys)
| Key | What |
| --- | --- |
| `picture.upscale` | scaler and maximum presenter scale |
| `picture.sharpen_last_vf` | the one sharpen pass |
| `picture.sharpen_max` | sharpen ceiling |

## Rules
- Beyond the maximum scale, frame wider instead of scaling up.
- Non-face archive stills may run `shared/scripts/tile_planner.py` `detail_scale` (Lanczos3 round-trip, RMS <= 1.5/255) before tiling. Generative models keep `shrinks_to_real_detail = False`.
- Uniform tiles use `plan_uniform` so every window shares one shape. Quarter-overlap Hann blends run `blend_hann_drift_corrected` (64 px low-frequency drift subtract) before accumulation.
- Still ingest uses `shared/scripts/still_ingest_resample.py`: neural RGB stays on Lanczos3, non-opaque alpha resamples from the source alpha with Mitchell.

## Commands
```bash
HS="python3 shared/scripts/house_standards.py get"
ffmpeg -i plate_graded.mkv -vf "scale=1080:-2:flags=lanczos,$($HS picture.sharpen_last_vf)" -c:v ffv1 plate_final.mkv
```

## Do not use when
- Illustrated or anime art: `skills/anime-art-upscale-x4` (dataset-clean `libplacebo` Vulkan `ewa_lanczos4sharpest`; stock `Real-ESRGAN` weights are opt-in non-commercial archival repro only via `--allow-unverified-dataset-weights` due to `DIV2K`/`Flickr2K`/`OST` taint, `#176`).
- The plate is not denoised yet.

## QA checks
- [ ] no Real-ESRGAN, GFPGAN or CodeFormer on a real face
- [ ] face speckle still under `qa_thresholds.face_speckle_pct_max` after sharpening

## Level 3 detail (scripts, templates, field lessons)
- `skills/anime-art-upscale-x4` (art only)
- evidence: Real-ESRGAN vs Lanczos face SSIM in the findings
