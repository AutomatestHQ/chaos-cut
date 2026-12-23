---
name: video-matting-flicker-free
description: Use when cutting out a presenter with temporally stable BEN2/BiRefNet and ViTMatte alpha matting.
---

# Video matting, flicker-free

Use when cutting out a presenter with temporally stable BEN2/BiRefNet and ViTMatte alpha matting.

## Progressive Disclosure

- Full specification: [references/detailed-spec.md](references/detailed-spec.md).

## Linked Cards & Scripts

- [`cards/aspects/matting-cutout.md`](../../cards/aspects/matting-cutout.md)
- [`skills/source-ingest`](../source-ingest/SKILL.md)
- [references/drive-original-2026-12-12.md](references/drive-original-2026-12-12.md)
- [baseline](references/baseline-2026-12-12.md)
- [screening summary](references/screening-summary-2026-12-12.md)
- [references/candidates.md](references/candidates.md)
- [references/licence-log.md](references/licence-log.md)
- [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md)
- [shared/house-standards.json](../../shared/house-standards.json)

## Referenced Files

`ingest_probe.py`, `matte_flicker.py`, `edge_halo.py`, `skills/video-qa-gate/scripts/qa_gate.sh`, `render_short.sh`, `gpu_gate.sh`, `docs/setup/models.lock.json`, `matte_edge_cleanup.py`, `matte_stage_gate.py`, `RMBG-1.4/2.0`, `shared/scripts/frame_stream.py`, `scripts/matte_dropout_scan.py`, `tests/test_matting_flicker.py`, `tests/test_matting_flicker_e2e.py`.

## Use when

Use when cutting out a presenter with temporally stable BiRefNet/BEN2 + ViTMatte matting and running the 5 s early flicker gate.
