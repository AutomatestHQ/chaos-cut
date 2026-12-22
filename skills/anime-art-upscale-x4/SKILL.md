---
name: anime-art-upscale-x4
description: Use when an illustrated or anime portrait must be sharpened once before rigging or animation, with a dataset-clean commercial-safe libplacebo Vulkan ewa_lanczos4sharpest 4x supersample sampled back down.
---
# Anime art upscale (one-time x4)

## Inputs
- The ORIGINAL portrait (keep it untouched; it may carry a C2PA manifest). Never overwrite in place (`upscale_x4.py` fails closed when `input == output`).
- FFmpeg with `libplacebo` (Vulkan GPU, `LGPL-2.1+`, zero pretrained weights; A/B record: `docs/setup/ab-records/anime-upscale-x4-spdx-2026-12-20.json`). Legacy stock `RealESRGAN_x4plus_anime_6B.pth` weights carry `DIV2K`/`Flickr2K`/`OST` academic-dataset taint and are blocked unless `--allow-unverified-dataset-weights` is passed explicitly for non-commercial archival repro.

## Outputs
- `art_x4.png`, a 4x image used only as a sampling source.

## Steps
1. Record provenance of the original first (`skills/ai-generated-asset-provenance`).
2. `gpusched run --dev gpu -- python3 skills/anime-portrait-talking-rig/scripts/upscale_x4.py art.jpg art_x4.png` (caps CPU threads `<= 7`; pass `--allow-cpu-fallback` only for explicit CPU fallback per Owner Directive #3).
3. Render the crop by sampling DOWN from the x4 image with `cv2.INTER_AREA`, never by upscaling the JPEG with Lanczos.
4. Re-trace any drawn lines (lip line) on the x4 image, not the original.

## Evidence
- Blind 2-way A/B (`docs/setup/ab-records/anime-upscale-x4-spdx-2026-12-20.json`, pick **B**): `libplacebo` Vulkan `ewa_lanczos4sharpest` beat `ewa_lanczossharp` + `cas=0.35` on smoother flat cel skin tones, cleaner glasses rims, lower JPEG-halo amplification, and higher round-trip `INTER_AREA` fidelity (`41.21 dB` vs `39.47 dB`; `31 MiB` VRAM, `39 C`).
- Never use `--face_enhance` (`GFPGAN` / `CodeFormer` are non-commercial). Stock `Real-ESRGAN` weights are `BSD-3-Clause` code only with `DIV2K`/`Flickr2K`/`OST` academic-dataset taint (`#176`).

## Related
Whole rig: `skills/anime-portrait-talking-rig`. Other avatar families: `skills/avatar-realistic-digital-twin`, `skills/avatar-pixel-companion`.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
