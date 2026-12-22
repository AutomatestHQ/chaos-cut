---
name: avatar-realistic-synthetic-still
description: Use when a photoreal still of a fictional presenter is needed from local models on a 6 GB GPU (Z-Image Turbo via stable-diffusion.cpp); pipeline, VRAM and timing numbers, licences, and what to do with the still. Not for animating it with local lip-sync.
---
# Synthetic photoreal still (realistic family)

Family: `skills/avatar-realistic-digital-twin`. Measured 2026-12-07 on a 6 GB laptop GPU (RTX 3060 class, 22 GB RAM). GPU rules: `skills/rog-gpu-session`.

## Use when
- You need a believable fictional presenter image (thumbnail, slide, picture-in-picture plate) and the owner approved GPU use.
- You need numbers for a local text-to-image stage in a video pipeline.

## Don't use when
- The goal is a talking head: animating the still with MuseTalk was judged very poor (`skills/avatar-realistic-musetalk-rejected`). Pair the still with voice-over only, or use `skills/anime-portrait-talking-rig`.
- A real person's likeness is needed without their consent footage.

## Pipeline that worked
1. Z-Image Turbo Q4_K GGUF with a Qwen3-4B-Instruct Q4_K_M text encoder and the FLUX VAE, run by stable-diffusion.cpp (built from source with CUDA), 8 steps, cfg 1, 1280x720, `--offload-to-cpu --diffusion-fa -t 7`. First try with a fixed seed gave an excellent still: believable skin, hair, beard, shirt, a boom-arm microphone clearing the mouth, warm lamp and bokeh background.
2. Optional cheap "alive" base video on CPU: a soft-masked head sway/nod (about +-1.5 degrees, a few pixels) with slight breathing scale. No blinks or gestures; reads "alive-ish" and static eyes show after 3-4 s.

Numbers: still step 4,535 MiB peak VRAM, 4.3 GB RAM, 32 s including model load; sway video 16 s on CPU for 10 s. Both GPU stages stay under a 4.8 GB gate.

## Licences (all commercial-use)
Z-Image Turbo weights (GGUF) Apache-2.0; Qwen3-4B-Instruct Apache-2.0; FLUX VAE Apache-2.0; stable-diffusion.cpp MIT; MediaPipe Face Landmarker Apache-2.0. Not used: InsightFace, Sonic, DWPose/mmpose, S3FD.

## Pitfalls
- During CPU-only setup the laptop reset once while compiling at -j6 (CPU about 95-96 C; cause unproven). Compile with fewer jobs and watch temperatures.
- Disk: the local avatar sandbox reached 19 GB (models 10 GB, venvs 6 GB). Check free space first and keep a one-command rollback.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
