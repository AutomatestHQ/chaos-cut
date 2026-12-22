---
name: gpu-job-on-shared-workstation
description: Use when running ML jobs (TTS, ASR, training, upscaling) on the owner's shared desktop or laptop GPU next to a resident service; VRAM gate under the card limit, one model at a time, a stop-and-restore session for the resident service with a downtime log and health check, thermals, split code/venvs (ext4 home) from large models/caches/outputs (separate drive), and reversible changes with a ROLLBACK.md.
---
# GPU job on a shared workstation

> **Rules and numbers live in the aspect card** [`cards/aspects/thermal-gpu-session.md`](../../cards/aspects/thermal-gpu-session.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Inputs
The owner's OK, the job, a workdir under `~/` (ext4) plus `<large-data-root>/<path-relative-to-home>` for large models, caches, and outputs.

## Outputs
The job output, peak VRAM and downtime logs, a ROLLBACK.md.

Short per-job checklist: `skills/rog-gpu-session`.

The machine is the owner's daily computer. It may run a resident GPU service (for example a local LLM server) that other agents depend on. GPU use needs the owner's approval; downtime windows are agreed in advance.

## Steps
Work through the sections below in order: before the first job, VRAM gate, resident service, thermals, after the job. Per-job checklist: `skills/rog-gpu-session`.

## Before the first job
- **Approval and scope.** Get the owner's OK for GPU use and for the resident service's downtime (how long, how often). Note reserved ports and services you must not touch.
- **Split code from large data:** keep venvs, git clones and worktrees on the Linux home drive (`~/<workdir>/`, ext4; never put venvs or git checkouts on an NTFS partition). Send large models, AI files, caches (`HF_HOME`, `UV_CACHE_DIR`, render `TMPDIR`) and render output to the separate large-data drive (`<large-data-root>/<path-relative-to-home>`) so the home partition never fills up; if legacy paths under `~` are symlinks to it, confirm the drive is mounted before writing. No sudo, no system packages, no driver or unit-file edits.
- **Export env files to child processes:** when a shell wrapper sources an `.env` file before invoking child renders or workers, wrap it in `set -a; . "$env_file"; set +a` so variables propagate instead of staying shell-local.
- **Single-worker VRAM mutex (`<= 4740 MiB` guard):** acquire the workstation GPU session lease before loading CUDA weights; never run concurrent GPU workers on the 6 GB laptop card, and avoid idle cooling start gates that stall job queues between renders (keep fans active during renders and enforce hard emergency abort only on sustained over-temperature).
- **ROLLBACK.md first** (`templates/ROLLBACK.md`): one row per change with its exact undo command, written as you go. Whole-task rollback should be one `rm -rf ~/<workdir>` (plus `<large-data-root>/<path-relative-to-home>` if used).
- **Licences:** record the code AND weights licence of every model before downloading.

## VRAM gate
- Set a hard gate below the card's limit, counting the desktop's own use (`nvidia-smi` total, not only the process). On a 6 GB card: gate 4768 MiB, guard kills at 4740 MiB.
- **One model at a time.** Load sequentially (ASR, then unload; TTS, then unload). Never keep two heavy models resident.
- **Measure with a dry run** (shortest and longest inputs, 20 training steps) before the real run. Pick the largest model that fits with real margin; fall back to the smaller one otherwise.
- Run every job under `scripts/vram_guard_run.sh NAME LIMIT -- cmd` so a spike is killed and the peak is logged. On the reference card, batch 4 training hit 4745 MiB and was killed; batch 2 peaked at 4379 MiB.
- Analysis that does not need the GPU (scoring, ASR QA, speaker embeddings) runs on the CPU while the service is back up.

## Resident service: one stop, always restored
- Use ONE session per task, not one stop per job: `scripts/gpu_session.sh` stops the service at user level (never `disable`), runs a dead-man unit that restores it if the session dies, samples VRAM, waits for an end signal (`touch ~/<workdir>/.session.end`) or a timeout, then restores it and waits for the health check.
- **Always `reset-failed` before `start`.** Incident: four quick stop/start cycles hit systemd's start limit (3 in 5 min) and the service stayed down for about 5 minutes.
- Log every window's downtime (`service_downtime.log`) and report the total. Reference: 7 separate windows on day one; later tasks used one session each, from about 2 minutes (a render) to about 40 minutes (a voice-conversion training run).
- Stages that USE the resident service (for example LLM translation) run while it is up.

## Thermals and desktop headroom
- A compile pushed the CPU to 95-96 C and the machine rebooted. Keep jobs light: `nice`, threads capped at cores minus 1, no parallel heavy jobs, no load tests, no long compiles without a plan.
- **Power profile (REVAMP, measured 2026-12-11 on the ROG, BiRefNet + ViTMatte 90 frames):** power-saver 71.2 s, CPU peak 87.8 C, GPU 57 C; balanced 57.1 s (-20 %), CPU peak 94.6 C (1 C under the reboot point), GPU unchanged (~60 W, 1800 MHz in both). Run GPU jobs on power-saver; the only automatic switch is the `skills/gpu-watch` governor (owner t80u; keeps power-saver under load, never performance, restores when idle); if a profile is ever switched by hand, restore it in `trap 'powerprofilesctl set "$ORIG"' EXIT`.
- Watch temperatures during long runs (`sensors`, `nvidia-smi --query-gpu=temperature.gpu`). `scripts/thermal_watch.sh PID` pauses a job above a threshold and resumes it when cool. It is a new helper and has not yet been run on the reference machine; test it on a short job first.

## After the job
- Service running and healthy, guard unit gone, VRAM back to idle.
- ROLLBACK.md has a "final state" block: what was added, total downtime, and the one-line full rollback.
- Copy deliverables off the machine; leave the machine as you found it apart from logged additions.

## Watcher and scheduler
`skills/gpu-watch` samples GPU/VRAM/temperatures/fans/power every couple of seconds, leases VRAM so parallel agents never overcommit, prefers the GPU and uses the CPU as a deliberate parallel lane, and runs the fan/power governor. It works on any Linux device through device profiles (`skills/gpu-watch/INSTALL.md`).

## Helper files
- `scripts/gpu_session.sh` (env: `WORK`, `SERVICE`, `HEALTH`, `MAXS`, `TAG`)
- `scripts/vram_guard_run.sh`
- `scripts/thermal_watch.sh` (untested on hardware)
- `templates/ROLLBACK.md`

## In video-producer (sync 2026-12-11)
- Single source of truth: `the upstream repository` `skills/gpu-job-on-shared-workstation/SKILL.md` (consolidated prior `bots-brain` shared-GPU rules on 2026-12-21).
- Names in backticks such as `video-qa-gate`, `voice-cleanup-loudness`, `word-captions-arabic-english` and `presenter-matting` refer to the general QA, loudness, caption and matting references maintained in this repo by Shorts Director. Loudness target everywhere: -14 LUFS (house key loudness.integrated_lufs) (see the loudness reference).
- Licences: check every new tool against `references/commercial-license-matrix.md` and `references/avatar-voice-dub-license-addendum.md`.
- GPU workstation facts (RTX 3060 Laptop 6 GB): gate 4768 MiB total `nvidia-smi` (guard 4740 MiB), consistent with this repo's `<= 4.8 GB` pass ceiling. The resident service is `llama-coder` (llama.cpp, user unit) on `127.0.0.1:18080` at `-t 7`; port 8080 is reserved for the course demo app. Stop it with `systemctl --user` only for the GPU window, log downtime, confirm `/health` after restore.
- Thermals: a heavy CPU compile drove the CPU to 95-96 C and the laptop rebooted, and `asus_custom_fan_curve` factory points cap fans near 55-57% even at 98 C. Switch `powerprofilesctl set power-saver` before heavy CPU/FFmpeg work, resolve `asus` / `asus_custom_fan_curve` hwmon nodes dynamically by `name` (owner runs `sudo` fan updates), watch temperatures with `scripts/thermal_watch.sh`, and keep one core free (`nice -n 10`, `-threads 7`). Full ROG field spec: `references/rog-workstation-preflight-and-twin-bootstrap.md`.
- Split code, venvs, and git checkouts on ext4 `~/` from large models, caches, and outputs on `<large-data-root>/<path-relative-to-home>`, with a ROLLBACK.md. Never change agy, Grok or GEMINI_API_KEY config; no reboot, driver change or sudo without the owner (the owner runs sudo steps himself).
- The 4-pass Digital Twin runner (`shared/scripts/rog_digital_twin_runner.py`) already runs one model per process; wrap each real pass in `scripts/vram_guard_run.sh` and `scripts/gpu_session.sh` so the peak is measured, not only planned.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## English dub chain on the ROG (2026-12-12)
The approved English voice chain (`shared/scripts/english_dub_chain/run_english_dub_chain.sh`, reference `skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md`) opens and closes its ROG work through the shared helper `shared/scripts/rog_gpu_job.sh`: thermal preflight and the house `rog.thermal` guard from `thermal_watch.sh`, the render fan preset from `skills/rog-fan-control/scripts/fan_session.sh`, the VRAM guard at the house guard limit on cuda, and a llama-coder state and health log. Unlike step 2 above, the helper never stops or starts llama-coder: the current owner rule keeps llama-coder stopped, and the chain prefers the GPU, and `--device cpu` is a deliberate parallel lane, not a fallback.

## CPU headroom, loopback ports, and flag-drift verification
- **CPU & active-machine boundaries:** Cap CPU threads at `cores - 1` to leave headroom for the desktop. Never run load tests on a workstation the owner is actively using.
- **Loopback port hygiene:** Bind local model servers to `127.0.0.1` on a high, non-reserved port and re-check the reserved-port list before adding any new service.
- **Flag drift & config backups:** Server flags drift across versions - read the current `--help` before copying flags from older notes. Keep a dated backup beside any config before editing it, and record version, commit, flags, context size, measured speed (tok/s), and date in the status file alongside the change.

## Written stage scripts, VRAM sizing, and session entry records
- **One written script file per stage under `work/`:** Write each GPU/ML stage to its own script file under `work/` (for example `work/stage_matte.sh` or `work/stage_transcribe.py`) and submit that file as one `gpusched submit` / `gpusched run` / `gpu_gate.sh run` job instead of inline quoted command strings. Missing, empty (0-byte), or unset script paths are rejected with exit `2` before queueing.
- **Guard VRAM sizing (`rog.vram.peak_ceiling_gb`):** Size `--vram` from `python3 shared/scripts/house_standards.py vram guard_mib` (never hardcode conflicting limits). Requests exceeding the guard limit or unleased available VRAM fail fast with exit `2` showing requested vs available MiB instead of queueing indefinitely.
- **Session-level ChaosEngine entry check record:** Record the initial ChaosEngine entry check once per session in run/session state (for example `work/.chaos_entry_ok` with timestamp and commit SHA) so stage reruns inside the same session skip redundant cold entry checks.

## RAM-offload between takes and opt-in resident GGUF subprocess policy (Owner Directive #3)
- **One-model-at-a-time RAM offload:** Between sequential takes or engine switches, keep at most one heavy model resident in VRAM. Offload weights to CPU RAM or exit the worker process before loading the next engine, and validate requested knobs first (`shared/scripts/narration_render/tts_knob_gate.py:validate_engine_knobs`) so invalid requests fail with HTTP `400` before `evict()` runs and never trigger wasted unload/reload cycles.
- **Opt-in resident GGUF subprocess pattern:** The default remains stopped / one-model-at-a-time. Only when explicitly opted in by the owner for multi-take batching, launch the GGUF runner in an isolated loopback subprocess (`127.0.0.1`, non-reserved port) with bounded `timeout=` on every subprocess call and guaranteed termination on exit.
- **Peak VRAM ceiling:** Both RAM-offload and opt-in resident GGUF modes must keep total `nvidia-smi` peak VRAM `<= 4,740 MiB` guard kill limit, derived from 4.8 GB (house key rog.vram.peak_ceiling_gb) via `python3 shared/scripts/house_standards.py vram guard_mib`. No silent CPU fallback when GPU execution is requested.
