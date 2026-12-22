---
name: matte-temporal-smoothing
description: >-
  Use when a per-frame presenter matte (BiRefNet, ViTMatte) shimmers or crawls at the hair and shoulder edges: apply the motion-gated alpha EMA, a 0.6 px feather and a 2-3 px light wrap, then gate edge shimmer at 3.0 or below.
---

# matte-temporal-smoothing (Level 3 stub)

Rules and numbers moved to the aspect card [`cards/aspects/matting-cutout.md`](../../cards/aspects/matting-cutout.md) (REVAMP card restructure, 2026-12-11). This folder keeps only its files: `scripts/_vio.py`, `scripts/alpha_temporal_ema.py`, `scripts/light_wrap.py`.
