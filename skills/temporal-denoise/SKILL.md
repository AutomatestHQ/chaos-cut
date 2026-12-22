---
name: temporal-denoise
description: >-
  Use when phone or webcam presenter footage shows noise, speckle or "boiling" skin and walls, before matting, grading or sharpening: prefer 4-zone FastDVDnet (character_video_denoise.py, auto-fetching missing locked weights) over legacy fftdnoiz on speaker A-roll.
---

# temporal-denoise (Level 3 stub)

Rules and numbers moved to the aspect card [`cards/aspects/denoise.md`](../../cards/aspects/denoise.md) (REVAMP card restructure, 2026-12-11).

## Character-Focused Selfie & Low-Light Denoise Engine (`scripts/character_video_denoise.py`)

Prefer 4-zone `FastDVDnet` (`fastdvdnet-masked`) over legacy `fftdnoiz` on speaker A-roll. Missing `docs/setup/models.lock.json#fastdvdnet` weights are auto-fetched at runtime via `scripts/setup/fetch_models.py --only fastdvdnet` (set `CHAOSCUT_NO_AUTO_FETCH=1` for offline/test opt-out); production fails fast without silent CPU fallback to `dis-wiener` (pass `--allow-cpu-fallback` or set `CHAOSCUT_ALLOW_CPU_TESTS=1` only for CPU tests). Rules and thresholds stay in [`cards/aspects/denoise.md`](../../cards/aspects/denoise.md) and `shared/house-standards.json` (`picture.character_video_denoise`, `qa_thresholds.character_detail_retention_min`). For the full end-to-end speaker restoration, delighting, colour-grading, and safe-upscale workflow, see [`skills/selfie-cam-restore/SKILL.md`](../selfie-cam-restore/SKILL.md).

```bash
python3 skills/temporal-denoise/scripts/character_video_denoise.py audit-spdx birefnet vitmatte-small fastdvdnet
nice -n 10 python3 skills/temporal-denoise/scripts/character_video_denoise.py denoise-video \
  --in a_roll_cfr.mkv --alpha alpha_ema.mkv --face-boxes face_boxes.json \
  --threads 7 --out plate_char_dn.mkv
```
