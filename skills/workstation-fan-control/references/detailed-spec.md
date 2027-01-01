# workstation-fan-control - Detailed Specification

# workstation-fan-control

Rules, hardware facts, the older per-session render preset and the Balanced decision are on the aspect card [`cards/aspects/thermal-gpu-session.md`](../../../cards/aspects/thermal-gpu-session.md), section "Fan control during renders" (REVAMP card restructure, 2026-12-11). Decision key: `workstation.fan` in `shared/house-standards.json`. Where that card or `workstation.fan` still describes the temperature-based governor or the `render` curve as the job fan mode, the policy below (owner, 2026-12-12) takes precedence.

## Policy: fans at 100% during gpusched jobs and sustained CPU/Runner.Worker thermal load
- Whenever any gpusched watcher job is running or holds a lease, OR when sustained CPU/Runner.Worker thermal load is detected outside gpusched, both fans run at 100% (`fans-during-jobs full`). When idle and cooled, the fans return to the default: `fans-during-jobs stock`, which leaves the asus hwmon `pwm1_enable` and `pwm2_enable` at 2 (firmware automatic).
- The gpu-watch governor remains disabled on the GPU workstation; the companion `scripts/fans_during_jobs.py` (systemd `--user` unit `retro-fans-during-jobs.service`) owns the full/stock switch.
- It polls `http://127.0.0.1:18790/queue` and `/leases` AND local sysfs/proc sensors every 2 s (falls back to gpusched state files if the API is down, keeps its last decision if gpusched state is unreadable while still honoring fail-closed thermal triggers):
  - **Engage `full`** (`sudo -n /usr/local/sbin/fans-during-jobs full --ttl 120`, renewed every 45 s) when ANY of:
    1. Any gpusched job is `running`/`starting`/`granted` or a lease is held (existing gpusched priority).
    2. `cpu_c >= 72 C` (`FANS_CPU_ENGAGE_C`, read dynamically by hwmon driver name: `k10temp` Tctl, `zenpower`, `coretemp`, `cpu_thermal`, or `acpitz`).
    3. An active GitHub Actions `Runner.Worker` process is detected in `/proc` (`FANS_RUNNER_WORKER_ENGAGE=1`).
    4. Sustained high CPU load: `loadavg_1m >= 4.0` (`FANS_LOAD_ENGAGE`) continuously for `>= 10 s` (`FANS_LOAD_SUSTAIN_S`).
  - **Fail-closed zero-RPM guard**: if `cpu_c >= 72 C` and both `fan1_input` and `fan2_input` read `0 RPM`, forces `full` immediately (even if gpusched is unreachable) and emits a `THERMAL_FAIL_CLOSED` alert.
  - **Hysteresis release to `stock`** (`sudo -n /usr/local/sbin/fans-during-jobs stock`): only after `cpu_c <= 60 C` (`FANS_CPU_RELEASE_C`) continuously for `>= 45 s` (`FANS_RELEASE_HOLD_S`) AND no gpusched job/lease is held AND no `Runner.Worker` or sustained load trigger is active. Holding at e.g. `65 C` stays `full` without flapping.
  - **EC-gating alert**: if `/sys/firmware/acpi/platform_profile` is `quiet` and `gpu_fan` (`fan2_input`) reads `0 RPM` during active dGPU (`power/runtime_status=active`) or active CPU/Runner.Worker load, logs and writes `EC_GATE_QUIET_GPU_FAN_ZERO` to `status.json`.
  - If the fan-mode readback drifts from the wanted mode it re-applies. On stop it restores stock. The root dead-man timer (`fans-during-jobs-deadman`) returns to stock within TTL if the companion dies while fans are full.
  - Readback: asus `pwm*_enable` 2,2 counts as stock; custom curve off (2,2) with asus 0,0 counts as full.

## fans-during-jobs stock fix (2026-12-13)
The previous `stock` applied the safe stock curve but left asus `pwm*_enable` at 0 after a `full`, so the CPU fan stayed at about 8200 RPM when idle. `stock` now also writes 2 to asus `pwm1_enable` and `pwm2_enable`, returning both fans to firmware automatic control. The patched script was installed by the owner on 2026-12-13 at 03:52 Cairo; `scripts/fans-during-jobs` in this folder is byte-identical to that installed `/usr/local/sbin/fans-during-jobs`. The companion readback treats asus 2,2 as stock so it does not fight the patched stock.

## Preventing GA401QM `rog-thermal-cap` quiet-profile EC-gating of `gpu_fan`
On ASUS ROG Zephyrus G14 (`GA401QM`), writing `quiet` to `/sys/firmware/acpi/platform_profile` causes the EC to gate `gpu_fan` (`fan2`) to `0 RPM` even when `asus_pwm2_enable=0` (`fans-during-jobs full`) and the NVIDIA dGPU is `active` (shared heat pipes). Running `performance` with `DISABLE_BOOST=1` (`cpufreq/boost=0`) and PPT PL1/PL2 caps (`35 W / 45 W`) keeps thermals bounded while allowing `fan2` to spin freely.

- Template config: `templates/rog-thermal-cap.default` (for `/etc/default/rog-thermal-cap`) adds `PLATFORM_PROFILE` (`performance | preserve | balanced | quiet`, defaulting to `performance`). Use `PLATFORM_PROFILE=preserve` if you want `rog-thermal-cap.sh` to apply PPT/boost caps without overwriting `/sys/firmware/acpi/platform_profile`.
- Reference script: `scripts/rog-thermal-cap.sh` validates config bounds fail-closed, supports `--dry-run`, never hardcodes `quiet`, and warns clearly on stderr if `PLATFORM_PROFILE=quiet` is explicitly configured.
- **Owner-only execution**: agents NEVER auto-run `sudo` or overwrite `/usr/local/sbin/*` or `/etc/default/*`. Owners inspect and run the dry-run snippet below first.

### Owner-runnable dry-run install and verify snippet
```bash
# 1. Zero-sudo syntax check and dry-run preview (safe for owners and CI)
bash -n skills/workstation-fan-control/scripts/rog-thermal-cap.sh
ROG_THERMAL_CAP_CONFIG=skills/workstation-fan-control/templates/rog-thermal-cap.default \
  bash skills/workstation-fan-control/scripts/rog-thermal-cap.sh --dry-run

# 2. Owner-only install with dated backups (run manually with sudo, never by an agent)
STAMP=$(date +%F)
[ -e /etc/default/rog-thermal-cap ] && sudo cp -a /etc/default/rog-thermal-cap "/etc/default/rog-thermal-cap.bak-${STAMP}"
[ -e /usr/local/sbin/rog-thermal-cap.sh ] && sudo cp -a /usr/local/sbin/rog-thermal-cap.sh "/usr/local/sbin/rog-thermal-cap.sh.bak-${STAMP}"
sudo install -o root -g root -m 0644 skills/workstation-fan-control/templates/rog-thermal-cap.default /etc/default/rog-thermal-cap
sudo install -o root -g root -m 0755 skills/workstation-fan-control/scripts/rog-thermal-cap.sh /usr/local/sbin/rog-thermal-cap.sh

# 3. Verify (dry-run against installed config, then apply and inspect profile + fans)
/usr/local/sbin/rog-thermal-cap.sh --dry-run
sudo /usr/local/sbin/rog-thermal-cap.sh
cat /sys/firmware/acpi/platform_profile /sys/devices/system/cpu/cpufreq/boost
sudo -n /usr/local/sbin/fans-during-jobs status
```

## Files
| File | Purpose |
| --- | --- |
| `scripts/fans-during-jobs` | root helper, presets only: `status`, `stock`, `full`, `render` (`--ttl SEC`). Installed to `/usr/local/sbin/fans-during-jobs`; fails closed unless `/sys/class/dmi/id/product_name` matches a line in `/etc/fans-during-jobs/product.allow`. |
| *(not shipped)* | owner, sudo: first install of the root `fans-during-jobs` helper plus the sudoers line is machine-specific and lives in the private setup; see Install step 1 for the generic equivalent. |
| `scripts/install-fans-during-jobs-update.sh` | owner, sudo: update an installed `fans-during-jobs` to the repo copy with a dated backup and a verify step. `--dry-run` shows what it would do. |
| `templates/fans-during-jobs.sudoers` | the sudoers line form: `<user> ALL=(root) NOPASSWD: /usr/local/sbin/fans-during-jobs` |
| `scripts/rog-thermal-cap.sh` | owner-only reference script for `/usr/local/sbin/rog-thermal-cap.sh` supporting `--dry-run` and `PLATFORM_PROFILE` (`performance` default, `preserve` supported) so `gpu_fan` is not EC-gated to `0 RPM`. |
| `templates/rog-thermal-cap.default` | template for `/etc/default/rog-thermal-cap` (`PPT_PL1=35`, `PPT_PL2=45`, `DISABLE_BOOST=1`, `PLATFORM_PROFILE=performance`). |
| `scripts/fans_during_jobs.py` | the companion poller (user level). Polls gpusched + CPU thermal/Runner.Worker/loadavg sensors with hysteresis and EC-gate alerts. State and log: `~/.local/state/retro-fans-during-jobs/` (or under `$XDG_STATE_HOME`; override with `FANS_DURING_JOBS_DIR`). |
| `systemd/retro-fans-during-jobs.service` | the systemd `--user` unit template (`@LIB@` is filled by the installer). |
| `scripts/install-fans-during-jobs.sh` | user level, no sudo: installs the companion and enables the unit. `--uninstall` stops and disables it. |
| `scripts/fan_session.sh`, `scripts/fan_bench.sh`, `scripts/fanlog.sh`, `scripts/load_gpu.py` | older per-session preset wrapper, preset benchmark, fan log and GPU load (see the card). |

## Install
All sudo steps are run by the owner in a terminal on the laptop. Agents never run sudo and never ask for or store the password.

1. First install of the root helper, DMI allowlist, and sudoers line (owner, sudo): a machine-specific step. The root installer for a personal machine is not shipped in this repository; it lives in the owner's private setup. On a supported ASUS laptop the owner runs that private installer once with sudo. Generic equivalent, from `scripts/`, after `bash -n fans-during-jobs` passes:
   ```bash
   sudo install -o root -g root -m 0755 scripts/fans-during-jobs /usr/local/sbin/fans-during-jobs
   sudo install -d -o root -g root -m 0755 /etc/fans-during-jobs
   cat /sys/class/dmi/id/product_name | sudo tee /etc/fans-during-jobs/product.allow >/dev/null
   sudo chmod 0644 /etc/fans-during-jobs/product.allow
   # then write templates/fans-during-jobs.sudoers with <user> replaced, check it with visudo -cf, and install it as
   # /etc/sudoers.d/fans-during-jobs (root:root 0440); verify with: sudo -n fans-during-jobs status
   ```
   It installs `/usr/local/sbin/fans-during-jobs` (root:root 0755), `/etc/fans-during-jobs/product.allow` (root:root 0644, non-symlink fail-closed DMI allowlist), and `/etc/sudoers.d/fans-during-jobs` (root:root 0440, checked with `visudo -cf`).
2. Update an already installed `fans-during-jobs` (owner, sudo), from the repo root. This is the line the owner ran on 2026-12-13, generalised to the repo path with a dated backup:
   ```bash
   P=skills/workstation-fan-control/scripts; B=/usr/local/sbin/fans-during-jobs.bak-$(date +%F); sudo cp -a /usr/local/sbin/fans-during-jobs "$B" && sudo install -m 0755 -o root -g root $P/fans-during-jobs /usr/local/sbin/fans-during-jobs && diff -q /usr/local/sbin/fans-during-jobs $P/fans-during-jobs && echo INSTALLED
   ```
   or the same steps as a script: `sudo bash skills/workstation-fan-control/scripts/install-fans-during-jobs-update.sh`.
3. Companion and user unit (user level, no sudo), from the repo root:
   ```bash
   bash skills/workstation-fan-control/scripts/install-fans-during-jobs.sh
   ```
   It copies the companion to `~/.local/share/retro-fans-during-jobs/`, writes `~/.config/systemd/user/retro-fans-during-jobs.service`, then runs `systemctl --user daemon-reload` and `systemctl --user enable --now retro-fans-during-jobs.service`. Existing copies are backed up with a dated suffix first.
4. Turn off the gpu-watch governor on the GPU workstation so nothing scales the fans: in the installed gpu-watch house standards set `workstation.watch.governor_enabled` to `false`, and in the GPU workstation device profile set `"governor": false`; then restart `gpuwatch` only while `gpusched list` shows nothing running. (The repo copies of those two settings still say `true`; see the note at the end.)

## Verify
```bash
diff -q /usr/local/sbin/fans-during-jobs skills/workstation-fan-control/scripts/fans-during-jobs && echo fans-during-jobs-matches-repo
sudo -n /usr/local/sbin/fans-during-jobs status
systemctl --user is-enabled retro-fans-during-jobs.service; systemctl --user is-active retro-fans-during-jobs.service
cat ~/.local/state/retro-fans-during-jobs/status.json; echo
gpusched list
```
Expected: while `gpusched list` shows a running job or a held lease, status shows `want` `full`, `readback` `full`, and asus `pwm1_enable`/`pwm2_enable` 0,0. When idle, `want` `stock`, `readback` `stock`, and asus `pwm1_enable`/`pwm2_enable` 2,2, with the fans at their firmware-automatic speed.

## Rollback
Nothing is deleted by these commands.
1. Stop the companion (it restores stock when it stops): `bash skills/workstation-fan-control/scripts/install-fans-during-jobs.sh --uninstall`
2. Put the fans back on stock: `sudo -n /usr/local/sbin/fans-during-jobs stock && sudo -n /usr/local/sbin/fans-during-jobs status`
3. Undo the stock fix (owner, sudo), where DATE is the backup suffix: `sudo install -o root -g root -m 0755 /usr/local/sbin/fans-during-jobs.bak-DATE /usr/local/sbin/fans-during-jobs && sudo /usr/local/sbin/fans-during-jobs stock`
4. Remove the root helper and sudoers line completely (owner, sudo): `sudo bash skills/workstation-fan-control/scripts/install-fans-during-jobs.sh --uninstall`
5. Re-enable the governor only if the owner asks: restore the governor settings backed up before step 4 of Install and restart `gpuwatch` while idle.

## Repo note (2026-12-13)
The repo copies now match the workstation's live, working gpu-watch settings (owner request 2026-12-13, applied in the INPUT-LIMITED follow-up PR): `workstation.watch.governor_enabled` is `false` and `fan_zero_temp_c` is `55` in `shared/house-standards.json`, and the GPU workstation profile `skills/gpu-watch/profiles/linux-laptop-rtx3060-6gb.json` has `"governor": false` and `cpu` in the GPU fan's sensors. Installed on the GPU workstation: `~/ai/gpu-watch/lib/house-standards.json` and `~/ai/gpu-watch/profiles/linux-laptop-rtx3060-6gb.json`. The installed house-standards copy is older than the repo for unrelated keys, so check the `workstation` subtree and the profile, not the whole file: `diff <(python3 -c 'import json;print(json.dumps(json.load(open("shared/house-standards.json"))["workstation"],indent=1,sort_keys=True))') <(python3 -c 'import json;print(json.dumps(json.load(open("$HOME/ai/gpu-watch/lib/house-standards.json"))["workstation"],indent=1,sort_keys=True))')`.

## English dub chain on the GPU workstation (2026-12-12)
The approved English voice chain (`shared/scripts/english_dub_chain/run_english_dub_chain.sh`, reference `skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md`) opens and closes its workstation work through the shared helper `shared/scripts/workstation_gpu_job.sh`: thermal preflight and the house `workstation.thermal` guard from `thermal_watch.sh`, the render fan preset from `skills/workstation-fan-control/scripts/fan_session.sh`, the VRAM guard at the house guard limit on cuda, and a llama-coder state and health log. The helper never stops or starts llama-coder: the current owner rule keeps llama-coder stopped, and the chain prefers the GPU, and `--device cpu` is a deliberate parallel lane, not a fallback.

## Live telemetry and scheduling
Ask `skills/gpu-watch` before a GPU job: `gpusched decide|run|acquire` (VRAM leases, GPU preferred, CPU as a deliberate parallel lane) on top of the `gpuwatch` snapshot. Install on any device: `skills/gpu-watch/INSTALL.md`.
