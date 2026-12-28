# gpu-watch interfaces (stable)

## Files (state dir `$GPUWATCH_STATE`, default `~/.local/state/gpuwatch`)
| File | Content |
| --- | --- |
| `now.json` | schema `gpuwatch/v1`: `ts`, `state` (ok, degraded, unknown), `reasons`, `gpu` (state ok/suspended/unknown/absent, util, VRAM used/total/free, temp, power, clocks, procs), `cpu` (temp, sensor, load, per-core, loadavg), `mem` (RAM and swap: `ram_total_mib`, `ram_avail_mib`, swap), `sensors` (`cpu_temp_c`, `gpu_temp_c`, `nvme_temp_c`), `sensor_status` (ok/unknown per required sensor) and `sensor_reasons`, `fans` (name, rpm), `power` (platform profile, on_ac, battery), `thermal` (hottest_c, band cool/warm/hot/abort/unknown), `limits` (incl. `limits.protect`, the effective protection levels), `leases` (count, gpu, cpu, `rss` per lease), `protect` (`pause_active`, `pause_reasons`, `abort_reasons`, `unknown_sensors`, `hold_reasons` = why a new GPU job would be held right now, `actions`), `queues` (`gpu`/`cpu`: queued, running, head and its hold reason; `totals`), `governor`, `self` |
| `history.jsonl` | compact line per sample (rotated) |
| `leases.json` | active leases and waiters; each lease: `job_id`, `pid`, `pgid`, `own_group`, `mem_mib`, `vram_mib`, `paused_since`, `abort_at` |
| `queue.json` | the persisted queues: `seq`, `jobs[]` (id, seq, name, device gpu/cpu, argv, cwd, env, vram_mib, mem_mib, threads, state queued/running/done/failed/cancelled, exit_code, reason, hold_reason, submitted/started/finished) |
| `protect.json` | protection state kept across a watcher restart (`pause_active`) |
| `jobs/` | `<id>.log` (job output), `<id>.result.json` (exit code and reason), worker logs |
| `decisions.jsonl` | every scheduler decision with its reason |

## Commands
- `gpuwatch now|history|wait-until|detect|doctor|protect|serve`, `gpusched decide|submit|run|list|cancel|acquire|release|leases` (installed into `~/.local/bin`, aliases `rogwatch`, `rogsched`; repo copies in `skills/gpu-watch/bin/`).
- Queue CLI: `gpusched submit --name N [--device gpu|cpu] [--vram MiB] [--mem MiB] [--threads T] [--cwd D] [--env K=V] -- CMD` prints the queued job as JSON (detached, runs in its own worker); `gpusched run ... -- CMD` waits for the turn and runs CMD as a child (exit = CMD's exit code, 75 = not granted within `--max-wait-s`/`workstation.watch.max_wait_s`, 127 = could not start); `gpusched list [--json]`; `gpusched cancel JOB_ID` (exit 1 when no queued or running job has that id). Unknown `VP_GPU_*` variable: stderr error, exit 75.
- Read-only API (127.0.0.1 only, `workstation.watch.api_port`): `/now`, `/history`, `/leases`, `/queue` (public job fields only: never argv or environment), `/protect` (readings, sensor status, protection state, paused leases).
- Exit codes: 0 ok, 2 usage, 3 doctor problems, 75 not scheduled within max wait, 76 hold, 95 thermal abort.

## The one GPU gate: `skills/gpu-watch/scripts/gate.py` (gpu-gate contract)
Implements `skills/transcription/references/gpu-gate-contract.md` (branch ChaosEngine/transcription 82c3a09) for every GPU job (ASR, the TTS chain through workstation_gpu_job.sh, presenter render passes):
```
gate.py --job NAME --vram-mib N --json [--lease --pid PID] [--mem-mib M] [--threads T] [--priority P] [--thermal-cost low|med|high]
stdout (last line): {"decision": "run"|"hold"|"no_gpu", "reason": "...", "retry_after_s": <workstation.watch.gate_retry_after_s>, "source": "gpu-watch", "snapshot": "watcher"|"direct-probe", "lease_id": ..., ...}
exit 0 = run, 75 = hold, 3 = no_gpu; any internal error = hold with reason watcher_error (fail closed, never "use the CPU")
gate.py release LEASE_ID
```
- Discovery by callers: `VP_GPU_WATCH_CMD` (installed copy: `python3 PREFIX/bin/gate.py`), else `skills/gpu-watch/scripts/gate.py`, else `skills/gpu-watch/scripts/gate.py` (this file; the contract lists this path as its third candidate).
- Source: the running watcher's now.json; without the service, one direct probe of this device through its device profile. GPU telemetry unknown = hold. GPU absent = no_gpu.
- Decision = `gpusched.decide` for a GPU-only job (VRAM under the device guard after other leases, pause/abort temperatures, slots, priority) plus FIFO (jobs already queued for the gpu queue go first) and the protection rules (RAM against reserve plus `--mem-mib`, averaged CPU, foreign GPU load, temperatures, unknown sensors; the reasons are listed in `reason`). `--lease` reserves the VRAM and the RAM budget until PID exits, closing the race between "run" and the model load.
- Any `VP_GPU_*` environment variable other than the known ones (`workstation.watch.protect.known_env`) is a stderr error and a hold (`config_error: unknown environment variable ...`), never a silent default.
- Without a running watcher the direct probe has only a 0.5 s CPU window (`cpu_window_s` in the answer); the 30 s average needs the service.

## Shell face: `skills/gpu-watch/scripts/gpu_gate.sh`
- `bash gpu_gate.sh run --name NAME --vram MiB [--mem MiB] [--device cuda|cpu] [--cpu-ok] -- CMD` queues the job (cuda = gpu queue, cpu = cpu queue), waits for its turn in strict FIFO order, runs CMD in an isolated worker context and exits with CMD's exit code (75 = not granted in time, 3 = no GPU without `--cpu-ok`). With `VP_GPU_WATCH_CMD` set (a custom gate command) it uses the gate contract instead: lease, run, release.
- `G=$(bash gpu_gate.sh acquire NAME VRAM_MIB [cpu-ok] [--mem MiB] [--pid PID]); RC=$?; eval "$G"` sets `LANE=gpu|cpu|none LEASE=<id> MANAGED=0|1 REASON=<text>`; exit 0 run (or LANE=cpu on a GPU-less device when the caller passed cpu-ok), 75 hold, 3 no_gpu. It calls `$VP_GPU_WATCH_CMD` or gate.py with `--lease`. `MANAGED=1` = a running gpuwatch governor owns the fans. `gpu_gate.sh release LEASE` frees the lease. A lease taken this way has no worker of its own: pause and abort address the lease process's tree (never its caller's process group).

`shared/scripts/workstation_gpu_job.sh` (English dub chain) submits through the queue: `run --name N --logd D --device cuda --vram MiB [--mem MiB] [--cpu-ok] -- CMD` re-executes itself as a queued job (`gpu_gate.sh run`); the granted copy (`GPUSCHED_JOB` set) runs the thermal preflight and CMD under `thermal_watch.sh` (the governor owns the fans) and under the VRAM guard on cuda. `WORKSTATION_GPU_JOB_NO_QUEUE=1` or a missing gate file keeps the old behaviour. `skills/workstation-gpu-session` uses the same two calls. Their existing arguments, thermal_watch.sh and vram_guard_run.sh stay as they are.

Ready patch for `shared/scripts/workstation_gpu_job.sh` as of branch ChaosEngine/english-dub-chain b5f256d: [workstation_gpu_job.gpu-watch.patch](workstation_gpu_job.gpu-watch.patch) (`git apply skills/gpu-watch/references/workstation_gpu_job.gpu-watch.patch` after both branches are merged). It adds `--vram MiB`, `--mem MiB` and `--cpu-ok` to `run`, queues `--device cuda` jobs in the gpu queue and `--device cpu` jobs in the cpu queue, and keeps every existing flag and exit code (new: 75 hold, 3 no GPU).

## Python
`skills/gpu-watch/scripts/gpuwatch`: `sched.Job`, `sched.decide` (pure), `sched.advise`, `sched.acquire`, `sched.release`, `sched.read_snapshot`.
ASR (`asr_profile.pick`) builds an advisory Job (`advisory=True`: VRAM, temperature and slot rules only; no FIFO and no protection admission, because it starts nothing; the transcription run itself passes the gate or the queue) from `asr.gpu.vram_mib_measured` with the CPU lane allowed, uses the watcher snapshot when fresh, otherwise one direct nvidia-smi reading (retried for `workstation.watch.unknown_wait_s` on transient failures), and picks the CPU only when the scheduler does.
