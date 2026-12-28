---
name: gpu-job-on-shared-workstation
description: Use when running single-model GPU jobs safely beside a resident workstation service with rollback.
---

# GPU job on a shared workstation

Use when running single-model GPU jobs safely beside a resident workstation service with rollback.

## Progressive Disclosure

- Full specification: [references/detailed-spec.md](references/detailed-spec.md).

## Linked Cards & Scripts

- [`cards/aspects/thermal-gpu-session.md`](../../cards/aspects/thermal-gpu-session.md)
- [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md)
- [shared/house-standards.json](../../shared/house-standards.json)

## Referenced Files

`skills/workstation-gpu-session`, `templates/ROLLBACK.md`, `scripts/gpu_session.sh`, `skills/gpu-watch`, `skills/gpu-watch/INSTALL.md`, `scripts/vram_guard_run.sh`, `scripts/thermal_watch.sh`, `skills/gpu-job-on-shared-workstation/SKILL.md`, `references/commercial-license-matrix.md`, `references/avatar-voice-dub-license-addendum.md`, `references/workstation-preflight-and-twin-bootstrap.md`, `shared/scripts/digital_twin_runner.py`, `shared/scripts/english_dub_chain/run_english_dub_chain.sh`, `skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md`, `shared/scripts/workstation_gpu_job.sh`, `thermal_watch.sh`, `skills/workstation-fan-control/scripts/fan_session.sh`, `work/stage_matte.sh`, `work/stage_transcribe.py`, `work/.chaos_entry_ok`.

## Inputs

Single GPU workload command, VRAM budget, and resident service health endpoint.

## Outputs

Completed job artifacts, downtime log, verified resident service restore, and `ROLLBACK.md`.

## Steps

Follow the VRAM gate, stop-and-restore, and thermal guard steps in [references/detailed-spec.md](references/detailed-spec.md).
