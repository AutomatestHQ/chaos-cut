---
name: workstation-gpu-session
description: Use when running a GPU job on the GPU workstation with llama-coder disabled by default.
---
# workstation GPU session

> **Rules and numbers live in the aspect card** [`cards/aspects/thermal-gpu-session.md`](../../cards/aspects/thermal-gpu-session.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Inputs
- The owner's OK for GPU use and the downtime window; the job command; a workdir under `~/` (ext4) plus `<large-data-root>/<path-relative-to-home>` for large models, caches, and outputs.

## Outputs
- The job output (under `<large-data-root>/<path-relative-to-home>`), a peak-VRAM log, a downtime line in `~/<workdir>/logs/`, a ROLLBACK.md row for any change.

## Steps
0. Ask the watcher first (owner t80u: GPU preferred, agent schedules): `gpusched decide --name NAME --vram MiB [--cpu]`, then run the job through the queue: `gpusched run --name NAME --device gpu --vram MiB --mem MiB -- <cmd>` (strict FIFO per device; RAM, CPU, GPU-load and temperature protection; one failing job never touches another) or `skills/gpu-watch/scripts/gpu_gate.sh run ... -- <cmd>`, or for a script that keeps its own process `gpu_gate.sh acquire|release` (contract: `skills/gpu-watch/references/interface.md`; `shared/scripts/workstation_gpu_job.sh` uses the same gate). Per Owner Decision #7 Option A (2026-12-29), `llama-coder.service` is disabled by default (`systemctl --user is-enabled llama-coder.service == disabled`, manual on-demand start only with `gpu-watch` pre-flight, never assumed resident); leave it stopped unless the owner explicitly asks.
1. Keep venvs, git clones and worktrees on the Linux home drive (`~/<workdir>/`, ext4; never on NTFS). Send large models, AI files, caches (`HF_HOME`, `UV_CACHE_DIR`, render `TMPDIR`) and render output to the separate large-data drive (`<large-data-root>/<path-relative-to-home>`); if legacy paths under `~` are symlinks to it, verify the drive is mounted before writing. No sudo, no system packages, no driver or unit edits; the owner runs sudo steps himself. Never change external agent-harness configs or API key env vars; no reboot without his yes.
2. Only if the owner explicitly started `llama-coder.service` on-demand before the GPU window (never when it is already inactive/disabled): stop it with `systemctl --user stop llama-coder.service` so it stays stopped after the job (default under Decision #7 Option A). Use `WORK=~/<workdir> SERVICE=llama-coder.service HEALTH=http://127.0.0.1:18080/health MAXS=3000 nohup bash skills/gpu-job-on-shared-workstation/scripts/gpu_session.sh &` (ending with `touch ~/<workdir>/.session.end`) **only** when the owner explicitly requests restoring `llama-coder.service` at session end, because `gpu_session.sh` unconditionally restarts `$SERVICE` on exit and via its dead-man unit. Port 8080 is reserved for the course demo app; never auto-start or enable `llama-coder.service`.
3. Run the job under the guard: `LOGD=~/<workdir>/logs bash skills/gpu-job-on-shared-workstation/scripts/vram_guard_run.sh NAME 4740 -- <cmd>`. Gate 4768 MiB `nvidia-smi` total (desktop included); one model per process, unload before the next. For staged renders, wrap the run with `scripts/render_undo_and_swarm_worktree.py` (`preflight`, `render-tx`, `verify-versions`) to enforce immutable `vN` outputs, atomic off-index rollback, and undisturbed resident companion services (`chaos-vr-companion`, `chaos-terminal`, `chaos-control-desktop`, `chaos-hub-tunnel`).
4. Thermals: `bash skills/gpu-job-on-shared-workstation/scripts/thermal_watch.sh <job PID>` alongside (pauses the job when hot; thresholds are the house `workstation.thermal` values, `HOT_C`/`COOL_C` only for a measured override); no load tests; keep one core free (a heavy compile hit 95-96 C and rebooted the laptop).
5. After the job: report peak VRAM, and only if `llama-coder.service` was explicitly active beforehand and restored on owner request, confirm `/health` OK and report downtime seconds.

## Linux Mint GPU workstation pre-flight learnings (2026-12-11)
- **Thermal & fan-curve gate:** Check `top -bn1 | head -n 15`, `sensors`, and `nvidia-smi` before heavy CPU/FFmpeg or GPU runs. If `powerprofilesctl=performance` and `asus_custom_fan_curve` caps fans near 55-57% at 98 C, switch to `powerprofilesctl set power-saver` (EPP `power`, no sudo; verified drop from 92-97 C to 77-83 C) and have the owner adjust `asus_custom_fan_curve` / `asus` pwm nodes (resolved dynamically by `name`, never hardcoded `hwmon` index). Keep `nice -n 10` and `-threads 7`. Stay on power-saver for GPU jobs (balanced measured 94.6 C CPU vs 87.8 C, only 20 % faster; see `gpu-job-on-shared-workstation`); no ad-hoc switching by agents (REVAMP, marked); the only automatic switch is the `skills/gpu-watch` governor (owner t80u), which keeps power-saver under load, never picks performance and restores the owner's profile when idle.
- **Repo, Drive & YouTube pulls:** Use `gh repo clone` (HTTPS) when `~/.ssh` has no SSH key; use `shared/scripts/gdrive_episode_lifecycle.py` with `~/.config/retro/gdrive_oauth.json` when `rclone` has an empty token; run `UV_CACHE_DIR=<large-data-root>/<path-relative-to-home>/.uv-cache uvx --from yt-dlp yt-dlp` if `/usr/bin/yt-dlp` fails with HTTP 400.
- **Bootstrap venvs:** `shared/scripts/00_bootstrap_workstation_linux_mint.sh` seeds `pip` (`uv venv --seed`) and `patch_ditto_liveportrait_mediapipe.sh` falls back to `uv pip` when `pip` is absent.

## Related
Live telemetry, VRAM leases, GPU/CPU lanes and the fan/power governor: `skills/gpu-watch` (install on any device: `skills/gpu-watch/INSTALL.md`).
Fans while rendering (render curve, restore on exit, measured A/B): `skills/workstation-fan-control`.
Full background, Qwen4 host co-existence (`skills/gpu-job-on-shared-workstation/references/qwen4-host-coexistence.md`), and rollback template: `skills/gpu-job-on-shared-workstation`.
Desktop contention helper (renice/ionice heavy desktop apps without killing them): `shared/scripts/workstation_focus_desktop.sh`.
Detailed hardware, thermal, media-pull & bootstrap spec: `references/workstation-preflight-and-twin-bootstrap.md`.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## English dub chain on the GPU workstation (2026-12-12)
The approved English voice chain (`shared/scripts/english_dub_chain/run_english_dub_chain.sh`, reference `skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md`) opens and closes its workstation work through the shared helper `shared/scripts/workstation_gpu_job.sh`: thermal preflight and the house `workstation.thermal` guard from `thermal_watch.sh`, the render fan preset from `skills/workstation-fan-control/scripts/fan_session.sh`, the VRAM guard at the house guard limit on cuda, and a llama-coder state and health log. Unlike step 2 above, the helper never stops or starts llama-coder: the current owner rule keeps llama-coder stopped, and the chain prefers the GPU, and `--device cpu` is a deliberate parallel lane, not a fallback.
