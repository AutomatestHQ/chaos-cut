---
name: presenter-plate-cleanup
description: Use when a presenter plate must be cleaned up (conform, denoise, correct, grade, matte, composite) or when the licence matrix and digital-twin plan references are needed; rules live in the aspect cards. Renamed from ai-video-restore-relight on 2026-12-11.
---
# Presenter plate cleanup (formerly ai-video-restore-relight): legacy AI Video Restoration, OkLCh Grading & 6 GB VRAM Digital Twin Lip-Sync

> **Rules and numbers live in the aspect card** [`cards/aspects/denoise.md`](../../cards/aspects/denoise.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

Transforms indoor/mobile presenter clips into cinematically graded studio masters (no relight stage) and drives **100% commercial-free local Digital Twins, lip-sync, Cinema Studio optics, and frosted-pill captions** within **`<= 4.8 GB` peak VRAM**, tracked in `the upstream repository` (`skills/presenter-plate-cleanup/`; retired alias `ai-video-restore-relight` recorded in `retired_skills.json`).

## Bundled References & Scripts

- SPDX commercial-free allowlist vs. 16 blocked NC/copyleft traps: [references/commercial-license-matrix.md](references/commercial-license-matrix.md)
- 4-pass `<= 4.8 GB` VRAM Digital Twin & Lip-Sync pipeline, CPU `MediaPipe` swap for `InsightFace`, and Cinema Studio optics: [references/digital-twin-lipsync-and-cinema-optics.md](references/digital-twin-lipsync-and-cinema-optics.md)
- Reference planner, license gate, and HaldCLUT generator: [../../shared/scripts/restore_and_relight_presenter.py](../../shared/scripts/restore_and_relight_presenter.py)

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## REVAMP decisions (override the stages below)
Rules and numbers: [`denoise`](../../cards/aspects/denoise.md), [`colour-correction`](../../cards/aspects/colour-correction.md), [`colour-grading`](../../cards/aspects/colour-grading.md), [`upscaling-resize`](../../cards/aspects/upscaling-resize.md), [`matting-cutout`](../../cards/aspects/matting-cutout.md), [`lighting-capture`](../../cards/aspects/lighting-capture.md). Removed by test: Real-ESRGAN on real faces, synthetic rim/Rembrandt key, CAS 0.40, grain, HaldCLUT on the presenter.
