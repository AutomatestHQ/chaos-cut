# gpu-watch policy

All numbers are house keys (`workstation.watch.*` in `shared/house-standards.json`) or device-profile values (`limits` in now.json: VRAM gate/guard, pause/resume/abort, CPU worker cap). Nothing below is a literal threshold.

## Watcher
- Samples every `workstation.watch.interval_s`. GPU through libnvidia-ml (ctypes, about 1 ms) or nvidia-smi; everything else from /proc and /sys (no subprocess per sample).
- A GPU in runtime D3 (`power/runtime_status` = suspended) is reported as `suspended` and never woken. After `nvml_release_idle_s` of idle the NVML handle is released so the card can suspend; while released and still awake it is re-read every `idle_poll_s`.
- A failed GPU read gives `state: "unknown"` with the reason (missing binary, NVML error, non-zero exit, unparsable output). The loop never stops on a bad sample.
- Overhead budget: `cpu_overhead_max_pct` of one core; `gpuwatch doctor` fails above it; `now.json.self.cpu_pct` reports it live.

## Protection rules (owner 2026-12-12 10:02)
All keys under `workstation.watch.protect` in `shared/house-standards.json`; the device profile (`protect`) and a `GPUWATCH_OVERRIDES` file may override single keys. `limits.protect` in now.json shows the effective numbers.
| Rule | Level (key) | Effect |
| --- | --- | --- |
| Free RAM | `admission.ram_reserve_mib` plus the job's declared `--mem` (default `admission.default_job_mem_mib`) | new job held |
| RAM budget | sum of lease budgets plus the job above total RAM minus the reserve; budgets already resident are not counted twice | new job held; parallel jobs only while every budget fits |
| CPU | `admission.cpu_avg_pct_max` averaged over `cpu_avg_window_s`; `cpu_free_cores` cores always stay free (busy cores + job threads <= cores - free) | new job held |
| GPU load | `admission.gpu_foreign_util_pct_max`, only when a process without a lease causes it (leased jobs are not "foreign") | new GPU job held |
| Temperature (pause) | `pause.cpu_temp_c`, `pause.gpu_temp_c`, `pause.nvme_temp_c` | new job held; running leases SIGSTOP; resume at the level minus `resume.temp_hysteresis_c` (NVMe `nvme_hysteresis_c`) |
| RAM (pause) | `pause.ram_avail_mib`, lifted to earlyoom's SIGTERM line plus `pause.earlyoom_margin_mib` when that is higher | same; resume above the pause line plus `resume.ram_hysteresis_mib`; still low after `pause.ram_escalate_s` paused: SIGTERM of the newest lease only |
| Temperature (abort) | `abort.cpu_temp_c`, `abort.gpu_temp_c`, `abort.nvme_temp_c` | SIGCONT + SIGTERM, SIGKILL after `abort.grace_s` |
| Fan failure | fan at 0 RPM for `abort.fan_zero_confirm_s` while a temperature it cools is above `abort.fan_zero_temp_c` | abort as above |
| Unknown sensor | any required sensor not readable | new job held; unknown temperature for `pause.unknown_temp_pause_s`: pause |
Every transition is one line in decisions.jsonl with the reason (`protect-state`, `protect-pause`, `protect-resume`, `protect-abort-term`, `protect-abort-kill`, `queue-hold`, `job-start`, `job-done`, `job-failed`, `job-cancel`). Paused jobs are always resumed when the watcher stops.
- earlyoom: the pause line is computed from `/etc/default/earlyoom` (`workstation.watch.protect.earlyoom_config`): `-m A,B` means SIGTERM at A % of available RAM, so the effective pause line is max(configured, A % of RAM + margin). Without earlyoom the configured line applies. The watcher never edits earlyoom.
- Fan failure vs. idle fans: the literal rule "0 RPM while any temperature is above the fan_zero level" is used when the profile has no `sensors.fan_map`; with a map (the GPU workstation profile: cpu_fan cools the CPU, gpu_fan the GPU) a fan is judged only against the sensors it cools, so an idle GPU fan under the stock curve is not a failure.
- Abort at the CPU level equals the laptop's own reboot point; the pause level is the real protection, abort is the last resort before the firmware cuts power.

## Queues and isolation
- Two queues from the job's declared device: `gpu` (a GPU slot, VRAM budget, GPU load and temperature rules) and `cpu` (CPU-only). Strict FIFO inside each (the oldest queued job is the only candidate); a head job held by any rule blocks only its own queue, the other queue keeps running.
- `queue.json` (under the same lock as leases.json) survives a watcher restart and a reboot. A running job whose worker is still alive keeps its lease after a restart (rebuilt if needed); a worker that vanished without a result is recorded as failed ("lost") and the queue moves on. Finished jobs keep exit code and reason (`workstation.watch.queue.result_keep` most recent).
- Isolation: each granted job gets its own worker, a transient `systemd-run --user` unit `gpujob-<id>` (own cgroup; `MemoryMax` = declared RAM x `workstation.watch.queue.mem_max_factor` only when `--mem` was declared) or, without systemd, its own session. The worker runs the command in its own process group and writes a result file; stops and pauses address that group only. A failing, crashing or OOM-killed job is recorded with its exit code and a plain reason (exit code, SIGTERM from earlyoom or a protection abort, SIGKILL, OOM in its own cgroup) and nothing else changes.
- Attached jobs (`gpusched run`) queue first, then run as the caller's child in their own session once granted; the caller keeps stdout and the exit code.
- Cancel: queued = removed; running = SIGTERM to its group (SIGKILL after the grace).

## Scheduler decisions (in order)
1. No fresh snapshot (older than `stale_after_s`) or GPU telemetry unknown: `wait`, retry every `retry_s` for `unknown_wait_s`. Then: `cpu` if the job allows the CPU (reason logged), else `hold`. Unknown VRAM never puts a job on the GPU.
2. Hottest of CPU and GPU at or above the device abort point: `hold`. At or above the pause point: `queue`. A `thermal_cost: high` job starts only below `high_cost_start_below_c`.
2b. FIFO: a job queued earlier for the same device class goes first (`queue`). Then the protection admission rules above (`queue` with every reason listed).
3. GPU fits when job VRAM <= guard - (VRAM used now + reservations of leases whose processes have not allocated yet), fewer than `max_gpu_jobs` GPU leases, the GPU is not above `gpu_busy_util_pct` with a leased job, and no higher-priority (or older equal-priority) job is waiting. Then `gpu`, or `split` when the job declared split and the CPU lane is free.
4. Otherwise `cpu` only if the job allows it, the CPU lane is free (fewer CPU leases than the device `workers_when_shared`, load under `cpu_busy_pct`) and the job has already waited `gpu_wait_s` for the GPU (CPU-only jobs and GPU-less devices skip the wait). Else `queue`; after `max_wait_s` the caller gets exit 75.
- Leases: `leases.json` under `flock`; a lease dies with its pid or after `lease_ttl_s`; waiters expire after `waiter_ttl_s` without a refresh. Every decision is appended to `decisions.jsonl` (rotated at `decisions_max_bytes`).

## Governor (fans and energy mode)
- Starts when a loading lease exists (GPU, split, or CPU with thermal cost above low): records the owner's profile once, sets `power.gpu_job_profile`, fans to the render preset (AC only; stock on battery).
- Hottest at or above `fan.full_at_c`: full speed; back to render only below `full_at_c - hysteresis_c`.
- No loading lease for `fan.idle_hold_s` and hottest at or below `fan.relax_below_c`: stock fans, owner's profile restored. Also on watcher stop (SIGTERM). fans-during-jobs's root dead-man (`fan.dead_man_ttl_s`, renewed at half) restores stock if everything dies.
- Profiles in `power.never_auto` are never chosen (balanced measured hotter than the reboot margin allows, `workstation.measured`); balanced replaces `gpu_job_profile` only if `workstation.fan_measured.render_peak_c` exists and is at most `power.balanced_peak_c_max` (the `workstation.fan` rule). Restoring the owner's own original profile is always allowed.
- Without a fan or power controller the governor reports `none` with the reason and skips; jobs still run.

## Push-back recorded
The brief suggested "performance + high fan above X C". On the GPU workstation, a higher profile raised the CPU peak to 94.6 C (reboot point 95-96 C) for a 20 % gain (`workstation.measured`), so the governor cools with fans and keeps power-saver under load; performance stays manual.
