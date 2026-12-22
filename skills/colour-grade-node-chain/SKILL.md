---
name: colour-grade-node-chain
description: >-
  Use when grading a presenter plate or matching shots: apply the professional node order (balance, look, skin secondary, finish) in ffmpeg, keep the face bright and skin on the vectorscope skin line, and verify with skinhue.py.
---

# colour-grade-node-chain (Level 3 stub)

Rules and numbers moved to the aspect card [`cards/aspects/colour-grading.md`](../../cards/aspects/colour-grading.md) (REVAMP card restructure, 2026-12-11). This folder keeps only its files (none).

- Never pair `-loop 1` or `-stream_loop -1` with `maskedmerge`, `overlay`, or other multi-input FFmpeg filters without `shortest=1:eof_action=endall`, explicit `-t`/`-frames:v`, and a bounded wall-clock `timeout` (output-level `-shortest` alone can loop infinitely).
- For masked still/luma boosts, use `shared/scripts/ffmpeg_safe.py` (`apply_masked_still` / `run_ffmpeg_safe`) instead of raw ad-hoc `maskedmerge` commands.
