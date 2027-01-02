---
name: workstation-fan-control
description: Use when applying quiet or render thermal fan profiles around workstation GPU jobs.
---

# workstation-fan-control

Use when applying quiet or render thermal fan profiles around workstation GPU jobs.

## Progressive Disclosure

- Full specification: [references/detailed-spec.md](references/detailed-spec.md).

## Linked Cards & Scripts

- [`cards/aspects/thermal-gpu-session.md`](../../cards/aspects/thermal-gpu-session.md)

## Referenced Files

`scripts/fans_during_jobs.py`, `scripts/fans-during-jobs`, `scripts/rog-thermal-cap.sh`, `templates/rog-thermal-cap.default`, `/usr/local/sbin/fans-during-jobs`, `/usr/local/sbin/rog-thermal-cap.sh`, `/etc/default/rog-thermal-cap`, `run_cpu.sh`, `scripts/install-fans-during-jobs-update.sh`, `templates/fans-during-jobs.sudoers`, `systemd/retro-fans-during-jobs.service`, `scripts/install-fans-during-jobs.sh`, `scripts/fan_session.sh`, `scripts/fan_bench.sh`, `scripts/fanlog.sh`, `scripts/load_gpu.py`, `/etc/sudoers.d/fans-during-jobs`, `/etc/fans-during-jobs/product.allow`, `skills/gpu-watch/profiles/linux-laptop-rtx3060-6gb.json`, `shared/scripts/english_dub_chain/run_english_dub_chain.sh`, `skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md`, `shared/scripts/workstation_gpu_job.sh`, `thermal_watch.sh`, `skills/workstation-fan-control/scripts/fan_session.sh`, `skills/gpu-watch`, `skills/gpu-watch/INSTALL.md`.

## Use when

Use when managing Linux GPU workstation fan presets and thermal guardrails around heavy GPU/CPU renders (updated 2026-12-13; see [references/detailed-spec.md](references/detailed-spec.md)).
