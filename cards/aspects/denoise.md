---
name: denoise
description: >-
  Use when phone or webcam footage shows noise, speckle or boiling skin and walls: temporal denoise on the full frame before matting, grading or sharpening; no added grain.
owns: [picture.temporal_denoise_vf, picture.temporal_denoise_dark_take_sigma, picture.grain, picture.deband_vf, picture.deband_rule, picture.video_denoise, picture.character_video_denoise, cpu_failover_hd]
owner: Shorts Director
---
# Aspect card: denoise

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- CFR-conformed lossless plate (colour-correction card)

## Params (house keys)
| Key | What |
| --- | --- |
| `picture.temporal_denoise_vf` | house temporal denoise |
| `picture.temporal_denoise_dark_take_sigma` | sigma for dark takes |
| `picture.grain` | grain rule |
| `picture.deband_vf` | deband filter |
| `picture.deband_rule` | when deband is allowed |
| `picture.video_denoise` | AI video denoiser decision: what was rejected, what is untested |
| `picture.character_video_denoise` | 4-zone character-aware semantic + DIS optical-flow temporal denoiser & pore coring lock for poor selfie-cam takes |
| `cpu_failover_hd` | Formula v9.3 cloud-CPU 4-zone broadcast-HD presenter restoration, 4096-bin linear LUT, rim yellow despill & CAS parameters (`shared/scripts/cloud_vm_omg_producer.py`) |

## Rules
- Prefer 4-zone `FastDVDnet` (`skills/temporal-denoise/scripts/character_video_denoise.py`, `picture.character_video_denoise`) over legacy `fftdnoiz` on speaker A-roll (`picture.temporal_denoise_vf` is for quick non-character conform plates only). Missing locked weights (`docs/setup/models.lock.json#fastdvdnet`) auto-fetch at runtime via `scripts/setup/fetch_models.py --only fastdvdnet` (set `CHAOSCUT_NO_AUTO_FETCH=1` for offline/test opt-out); production fails fast without silent CPU fallback to `dis-wiener` (pass `--allow-cpu-fallback` or set `CHAOSCUT_ALLOW_CPU_TESTS=1` only for CPU tests). Uniform unmasked `FastDVDnet` remains rejected (`picture.video_denoise`: waxy skin and softer beard/shirt detail when run without 4-zone masking). `JingyunLiang/RVRT` (`CC-BY-NC-4.0`) is banned in `BLOCKED_NONCOMMERCIAL`.
- Order: conform -> denoise -> matte -> grade -> sharpen last. Full-reference metrics punish good denoising, so also judge by eye. Before a restored plate is accepted, compare the restored face box with the raw face box on every selfie check window. A missing or much wider restored box is a failed window, even if a locked raw box would pass.

## Commands
```bash
HS="python3 shared/scripts/house_standards.py get"
# Speaker A-roll (preferred: auto-fetches fastdvdnet locked weights unless CHAOSCUT_NO_AUTO_FETCH=1)
nice -n 10 python3 skills/temporal-denoise/scripts/character_video_denoise.py denoise-video \
  --in a_roll_cfr.mkv --out plate_dn.mkv --threads 7
# Quick non-character conform plate only:
ffmpeg -i a_roll_cfr.mkv -vf "$($HS picture.temporal_denoise_vf)" -c:v ffv1 plate_dn.mkv
python3 skills/video-qa-gate/scripts/vqmetrics.py plate_dn.mkv --roi face:X:Y:W:H --roi wall:X:Y:W:H
```

## Do not use when
- Clean screen recordings or game capture.
- The plate is already denoised (one pass only).
- Voice noise: voice-cleanup card.

## QA checks
- [ ] face speckle under `qa_thresholds.face_speckle_pct_max`
- [ ] wall boil under `qa_thresholds.static_boil_tdiff_hp_max`
- [ ] by eye: no waxy skin, no trails behind hands, no banding

## Level 3 detail (scripts, templates, field lessons)
- `skills/temporal-denoise/scripts/character_video_denoise.py` (4-zone character-focused temporal denoiser + coherent pore lock)
- `skills/selfie-cam-restore` (opt-in end-to-end selfie-cam speaker restoration, A0 delight & QA gate)
- `skills/video-qa-gate/scripts/vqmetrics.py`
