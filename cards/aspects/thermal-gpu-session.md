---
name: thermal-gpu-session
description: >-
  Use when running a GPU or heavy CPU job on the GPU workstation: VRAM gate, one model at a time, resident service stop/restore, power profile, thermal watch.
owns: [workstation]
owner: Course Producer (moved, not changed)
---
# Aspect card: thermal-gpu-session

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Job command
- Owner approval where the session skill requires it

## Params (house keys)
| Key | What |
| --- | --- |
| `workstation.gpu_vram_gb` | card VRAM |
| `workstation.fan` | fan preset and Balanced decision |
| `workstation.power_profile_during_gpu_jobs` | profile during GPU jobs |
| `workstation.measured` | measured temperatures |
| `workstation.job_rules` | nice, threads, llama-coder |
| `workstation.thermal` | pause, resume and abort temperatures, preflight, worker cap on a shared box |
| `workstation.watch` | watcher sampling, scheduler waits and leases, fan bands and power rules of the governor (`skills/gpu-watch`) |
| `workstation.llama_coder` | local Qwen4 host profile, port isolation, cache RAM cap, memory protection, and `StartLimitBurst` limits |

## Commands
```bash
gpusched decide --name NAME --vram MiB --cpu                                          # skills/gpu-watch: run now on GPU / CPU lane / queue / hold
gpusched run --name NAME --device gpu|cpu --vram MiB --mem MiB -- <job>              # strict FIFO queue per device, protection rules, isolated worker; also: submit, list, cancel
bash skills/gpu-job-on-shared-workstation/scripts/thermal_watch.sh --preflight        # wait until below the pause point
setsid <job> & bash skills/gpu-job-on-shared-workstation/scripts/thermal_watch.sh $!   # pause/resume/abort the whole process tree
bash shared/scripts/workstation_focus_desktop.sh status                                       # inspect desktop contention / swap / Qwen busy state (apply renices Zoom/Chrome/IDEs)
python3 scripts/render_undo_and_swarm_worktree.py preflight --requested-vram-mib N --json     # fail-closed VRAM/thermal/companion check (house keys in shared/house-standards.json)
python3 scripts/render_undo_and_swarm_worktree.py render-tx --stage-dir DIR --store-dir STORE --renders-dir RENDERS --dry-run --json  # immutable vN + atomic rollback
```

## Thermal guard (agy anime-broadcast lessons; `references/house/agy-anime-lessons.md`)
- Thresholds are `workstation.thermal`: pause the job at `pause_c`, resume at `resume_c`, kill it at `abort_c`, and do not launch while the box is above `pause_c` (`--preflight`). The numbers replace the earlier 90 C and 88/78 C values; the laptop reboots at 95-96 C, which is why the abort sits below it.
- **Signal the whole process tree, never the launcher.** A guard that stops only the `sh -c` launcher leaves the forked worker pool and ffmpeg running at 100 % CPU until the abort fires (the agy job hit this; its guard was fixed to walk `pgrep -P` recursively). `thermal_watch.sh` signals the job's process group, falls back to the recursive walk, and always resumes on exit. Start the job with `setsid` so it owns a group (rule and completion wait: `encoding-delivery`, `encode.background_jobs`).
- On a shared box run several worker processes only up to `workstation.thermal` `workers_when_shared`, and keep llama-coder off (`workstation.job_rules`).
- The agy guard also killed jobs on a VRAM overrun; our VRAM gate stays in `vram_guard_run.sh`.

## Fan control during renders
Folded from `skills/workstation-fan-control` (fan worker, 2026-12-11; the skill is now a stub that keeps the scripts). The decision rule is the house key `workstation.fan`; hardware facts below are measured on the asus-wmi workstation under power-saver (firmware "quiet"), no asusctl/asusd, asus-wmi.

**ASR on the GPU** (house profile, key `asr` in the `captions-ar-en` card) is a GPU job like any other: VRAM gate, one model at a time, resident service handling. float16 large-v3 is forbidden because it sits too close to the gate.

**Use when:** a render, ffmpeg or GPU matting job will run for minutes on the GPU workstation and fans, thermals or the Balanced profile are in question. **Not when:** another machine, a light job (idle stays on the quiet firmware curve), or you would need root without the owner's one-time install: stop and report; never ask for or print a password, never route around sudo.

**What the hardware does**
- Two hwmon devices, found by name never by number: `asus` (fan RPM; `pwmN_enable` 0 = full speed, 2 = firmware auto) and `asus_custom_fan_curve` (8 points per fan; fan1 = CPU on Tctl, fan2 = GPU on GPU temp; `pwmN_enable` 1 = custom on, 3 = reset to firmware default). Root-writable only. Curves are per power profile: switch the profile first, then apply a preset.
- Under CPU+GPU matting the stock curve already runs the CPU fan at its ceiling (8200 RPM) from about 80 C Tctl while the GPU fan sits near 55 % because it follows the cooler GPU temperature; the headroom is the GPU fan and an earlier ramp.
- With the GPU idle (CPU-only job) the stock GPU fan stops although Tctl is 75-85 C; the heat pipes are shared, so that wastes cooling.
- The CPU boosts until its thermal limit, so better cooling mostly buys clocks; peak stays near the limit under Balanced (measured 94.6 C, reboot at 95-96 C). A fan change alone is not a reason to switch to Balanced.

**Steps**
1. One-time, by the owner (sudo): `sudo bash skills/workstation-fan-control/scripts/install-fans-during-jobs.sh` installs two root-owned files only (`/usr/local/sbin/fans-during-jobs` and a one-line `/etc/sudoers.d/fans-during-jobs`, `visudo -cf` checked), nothing at boot. Undo with `--uninstall`.
2. Run with fans: `bash skills/workstation-fan-control/scripts/fan_session.sh --fan render --name NAME -- <cmd>` (`--profile balanced` only for the measured test). It switches the profile, applies the preset, runs the job under `thermal_watch.sh` (house `workstation.thermal` thresholds), logs 2 s samples, and restores stock fans and the previous profile on exit, INT, TERM and job end. `fans-during-jobs` arms a root dead-man (default 7200 s, max 14400) that restores stock if the wrapper dies. Without the helper it warns and runs on stock fans.
3. Presets (`sudo -n fans-during-jobs status|stock|full|render [--ttl S]`): `render` = every point at or above the firmware curve, CPU fan 100 % from 75 C, GPU fan 55 % from 44 C and 100 % from 60 C GPU temp (also covers CPU-only jobs); `full` = both fans at full speed (loudest; fallback if `render` cannot enable); `stock` = firmware control. Idle stays on stock.
4. Measure before trusting a preset: `bash skills/workstation-fan-control/scripts/fan_bench.sh -p power-saver -m "stock render full stock"` (same load, same start temperature, ABBA); the Balanced test (`-p balanced -m "stock render"`) only if the power-saver run showed at least 4 C lower peak. It aborts at 92 C.
5. Decision: follow `workstation.fan` (Balanced for renders only if the measured peak with `render` stays within the key's limit; otherwise power-saver). Record new measurements in `shared/house-standards.json` (`workstation.fan_measured`), not here.

**Trade-offs and rollback:** noise is the main cost; fan wear is minor; more airflow collects dust faster (blow out the vents every few months); do not use `render` on battery. Rollback: `sudo -n fans-during-jobs stock` or `--uninstall`; fans return to firmware control after any reboot.

**Install note:** the owner asked for and approved the `fans-during-jobs` install himself (2026-12-11). It adds one passwordless sudoers line for `/usr/local/sbin/fans-during-jobs` only. Since 22:49 Cairo `fans-during-jobs stock` re-applies the original firmware curve with a 0-RPM failsafe, so the wrapper restoring `stock` on exit is correct. Dated hardware status lives in the ops log, not in this card.

## Do not use when
- Box (CPU-only) jobs.

## QA checks
- [ ] CPU and GPU stayed under `workstation.thermal` `pause_c` (or the guard paused the WHOLE tree and resumed it)
- [ ] resident service state restored as the owner wants it; protected resident companion services (`chaos-vr-companion`, `chaos-terminal`, `chaos-control-desktop`, `chaos-hub-tunnel`) were never stopped or disturbed, and `llama-coder.service` stayed disabled by default (Decision #7)
- [ ] failed renders rolled back via `scripts/render_undo_and_swarm_worktree.py` with prior immutable `vN` outputs verified intact
- [ ] power profile switched only by the gpu-watch governor (owner t80u): `workstation.watch.power` rules, restored when idle, never `never_auto` profiles

## Level 3 detail (scripts, templates, field lessons)
- `skills/workstation-fan-control` (stub; scripts `fans-during-jobs`, `fan_session.sh`, `fan_bench.sh`, `fanlog.sh`, `install-fans-during-jobs.sh`, `load_gpu.py`)
- `skills/workstation-gpu-session`
- `skills/gpu-job-on-shared-workstation/references/qwen4-host-coexistence.md`: Qwen4 `llama-coder` tuning, swap/page-cache safety, `StartLimitBurst`, and `voice-env` CPU thermal `97 C` abort findings
- `skills/gpu-watch` (watcher, scheduler, governor; device profiles; INSTALL.md)
