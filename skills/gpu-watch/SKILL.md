---
name: gpu-watch
description: Use when deciding whether a GPU or heavy CPU job may run now or must queue via gpusched with thermal and VRAM guards.
---
# gpu-watch: watcher, scheduler and fan/power governor

The owner's rule (t80u, 2026-12-12): the GPU is the faster and more accurate option, so it is the default. A watcher feeds every agent fresh telemetry; the agent decides what runs on the GPU now, what waits, what runs on the CPU in parallel, and the fans and energy mode follow the load.

## Inputs
- A job: name, peak VRAM MiB, lanes it can use (GPU, CPU, both), priority, estimated duration, thermal cost (low, med, high).
- The installed watcher (`gpuwatch.service`) on the machine that runs the job. Install it with [INSTALL.md](INSTALL.md).

## Outputs
- `~/.local/state/gpuwatch/now.json` (atomic snapshot every `workstation.watch.interval_s`), `history.jsonl` (rotated), `leases.json`, `queue.json` (the persisted queues), `protect.json`, `jobs/` (job logs and results), `decisions.jsonl` (every decision, hold, pause, abort and job result with its reason), `governor.json`.
- A decision per job: `gpu`, `split`, `cpu`, `queue`, `wait` or `hold`, with the reason ([references/policy.md](references/policy.md)).

## Steps
1. Check the machine: `gpuwatch doctor` (installed) or `skills/gpu-watch/bin/gpuwatch doctor` (repo). It names the device profile, the fan and power controllers it found (or `none` with the reason), and whether the snapshot is fresh.
2. Read the state: `gpuwatch now`, `gpuwatch now --field vram_free`, `gpuwatch history -n 30`, or `curl -s 127.0.0.1:<workstation.watch.api_port>/now` (localhost only; `/history`, `/leases`).
3. Ask before running: `gpusched decide --name asr --vram 2800 --cpu` (dry run, applies the unknown-telemetry wait and the GPU-preferred wait).
4. Queue the job (the normal way to run anything heavy): `gpusched run --name NAME --device gpu|cpu [--vram MiB] [--mem MiB] [--threads N] [--max-wait-s S] -- CMD` (runs CMD here once its turn comes, keeps stdout and the exit code; 75 = not granted in time) or `gpusched submit ... -- CMD` (detached: an isolated worker runs it, prints the job id). `gpusched list [--json]` shows both queues and recent results, `gpusched cancel JOB_ID` cancels a queued job or stops a running one. The job's declared `--device` picks the queue: `gpu` holds a GPU slot and a VRAM budget, `cpu` is CPU-only. Always declare `--mem` for jobs that need more than the default. Frame-processing jobs must declare `--mem` and must stream or use a bounded window; never load every frame of a clip into RAM. Shell wrappers use `scripts/gpu_gate.sh run`. Scripts that manage their own process use `gpusched acquire` / `gpusched release ID` (or `gate.py --lease`).
4a. Queue rules: strict FIFO inside each queue; the two queues are independent, a head job held by a protection rule blocks only its own queue; the queue survives a watcher restart and a reboot; every job runs in its own worker (own cgroup unit via `systemd-run --user` when available, own session otherwise) so one job that fails, crashes or is OOM-killed is recorded (exit code and reason) and never cancels, pauses or slows another job.
5. Wait for a condition: `gpuwatch wait-until 'vram_free>=3000,hottest<80' --timeout 600` (aliases: vram_free, vram_used, gpu_util, gpu_temp, cpu_temp, cpu_load, hottest, leases, gpu_state, state; any dot path into now.json works).
6. Fans and energy mode are the governor's job inside the watcher (policy in [references/policy.md](references/policy.md)); do not switch them by hand while a lease is active.
7. Python callers: `from gpuwatch import sched; sched.advise(sched.Job(name=..., vram_mib=..., cpu=True))` (decision only) or `sched.acquire(...)` / `sched.release(...)`.

## Protection rules (sensors, hold, pause, abort)
Every sample reads CPU utilisation (overall and per core, averaged over `workstation.watch.protect.admission.cpu_avg_window_s`), RAM and swap, GPU utilisation and VRAM, fan RPM, CPU Tctl/Tdie, GPU and NVMe temperature, from sysfs/hwmon, /proc and NVML only. A sensor that cannot be read is `unknown` with a reason: it never passes silently, new jobs are held, and an unreadable temperature pauses running jobs after `pause.unknown_temp_pause_s` (fail safe). All levels live in `workstation.watch.protect` and can be overridden per device in the profile (`protect`) or in a file (`GPUWATCH_OVERRIDES`). Details and the order of checks: [references/policy.md](references/policy.md).
- **Admission (a new job is held, exit 75 / retry_after):** free RAM below the reserve plus the job's declared RAM; the summed RAM budgets of the leases above the guard; averaged CPU above the limit or no core left free; the GPU busy beyond the limit from a process that holds no lease; any temperature at its pause level; an unknown sensor; a protection pause in force. Parallel jobs are admitted only while every budget (RAM, VRAM, CPU threads, slots) still fits.
- **Pause (SIGSTOP of the lease's own process group, SIGCONT with hysteresis):** CPU, GPU or NVMe temperature at the pause level, or free RAM below the RAM pause line. The RAM line sits above earlyoom's SIGTERM line (read from its config) plus a margin, so the pause fires first. RAM that does not recover while paused ends in a SIGTERM of the newest lease only.
- **Abort (SIGTERM, grace, SIGKILL):** CPU, GPU or NVMe temperature at the abort level, or a fan reading 0 RPM while a temperature it cools is above `abort.fan_zero_temp_c` (debounced; the profile's `fan_map` says which fan cools which sensor, because the workstation's GPU fan idles at 0 RPM by design).
- Signals go only to the lease's own group or process tree, never to pid 1, the watcher or protected daemons (earlyoom, systemd).
- **Atomic render & companion protection:** Use `scripts/render_undo_and_swarm_worktree.py` (`preflight`, `render-tx`, `verify-versions`) for fail-closed VRAM/thermal/Decision #7 `llama-coder.service` checks, immutable `vN` output versioning, and atomic off-index rollback. Never stop or disturb protected resident companion services (`chaos-vr-companion`, `chaos-terminal`, `chaos-control-desktop`, `chaos-hub-tunnel`).
- Read it live: `gpuwatch protect`, `curl -s 127.0.0.1:<workstation.watch.api_port>/protect` (and `/queue`, `/now`).

## Device independence
Every device-specific value (VRAM limit, thermal thresholds, sensors, fan and power control) lives in a device profile ([profiles/](profiles/README.md)); the GPU workstation G14 is one example profile that points at the house keys `workstation.vram` and `workstation.thermal`. Unknown hardware gets `generic.json`. House defaults (sampling, waits, leases, fan bands, power rules) are `workstation.watch` in `shared/house-standards.json`. Missing NVML, nvidia-smi, sensors, fan or power controllers degrade to `unknown` / `none` with a reason, never a crash.

## Interfaces kept stable
- One gate for every GPU job: `scripts/gate.py --job NAME --vram-mib N --json` (gpu-gate contract of `skills/transcription`: exit 0 run, 75 hold, 3 no GPU, error = hold; callers find it by `VP_GPU_WATCH_CMD` or path). The gate also applies the protection rules and strict FIFO (a job queued earlier in the gpu queue goes first), and an unknown `VP_GPU_*` environment variable is a stderr error and a hold. Shell wrappers (`skills/workstation-gpu-session`, `shared/scripts/workstation_gpu_job.sh`) use `scripts/gpu_gate.sh` (`run` = through the queue) and keep their command lines. Contract: [references/interface.md](references/interface.md).
- ASR pick (`skills/word-captions-arabic-english/scripts/asr_profile.py`) asks the scheduler (see the interface doc).

## Related
`skills/workstation-gpu-session` (per-job checklist), `skills/workstation-fan-control` (fans-during-jobs presets the governor calls), `skills/gpu-job-on-shared-workstation` (background), card `cards/aspects/thermal-gpu-session.md`.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
