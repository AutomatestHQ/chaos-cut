# Install gpuwatch on any Linux machine (from this repo alone)

Nothing is assumed about the machine. Every step says what happens when a piece is missing.

## 1. Prerequisites
| Piece | Needed for | Check | When absent |
| --- | --- | --- | --- |
| Linux with systemd user sessions | the service | `systemctl --user status` | run `PREFIX/bin/gpuwatch serve` under your own init or a terminal; `--no-service` |
| Python 3.8+ (stdlib only) | everything | `python3 --version` | install it (table below); no pip packages are required |
| NVIDIA driver with `libnvidia-ml.so.1` | GPU telemetry (fast path, ctypes) | `ldconfig -p \| grep nvidia-ml` | falls back to nvidia-smi |
| `nvidia-smi` | GPU telemetry (fallback) and GPU identity | `nvidia-smi -L` | GPU reported `unknown`/`absent`; scheduler sends CPU-capable jobs to the CPU lane after the wait, holds GPU-only jobs |
| pynvml (`nvidia-ml-py`, optional) | your own tooling only | | not used by gpuwatch; `install.sh --with-pynvml` puts the pinned version from `requirements-optional.txt` in `PREFIX/venv` |
| lm-sensors kernel drivers (k10temp, coretemp, zenpower) | CPU temperature | `ls /sys/class/hwmon/*/name` | CPU temp `null`; thermal decisions use the GPU temperature only; doctor flags it; a sensor that cannot be read holds new jobs |
| power-profiles-daemon (`powerprofilesctl`) or `asusctl` | energy mode control | `powerprofilesctl get` | power controller `none`; the governor skips profile changes |
| `systemd-run --user` (systemd with a user manager) | one cgroup unit per queued job (isolation, optional `MemoryMax`) | `systemd-run --user --wait true` | each job runs in its own session instead (still isolated by process group; no memory cap) |
| earlyoom (optional) | the RAM pause line is kept above its SIGTERM line | `cat /etc/default/earlyoom` | the configured RAM pause line applies |
| Fan helper (`fans-during-jobs` on asus-wmi workstation, see `skills/workstation-fan-control`) | fan presets | `sudo -n /usr/local/sbin/fans-during-jobs status` | fan controller `none`; firmware fans; jobs still run |

## 2. Packages by distro
- Ubuntu / Debian / Linux Mint: `sudo apt install python3 lm-sensors power-profiles-daemon`; NVIDIA: `sudo ubuntu-drivers install` (or `sudo apt install nvidia-driver-<version>`; `nvidia-utils-<version>` provides nvidia-smi).
- Fedora: `sudo dnf install python3 lm_sensors power-profiles-daemon`; NVIDIA from RPM Fusion: `sudo dnf install akmod-nvidia xorg-x11-drv-nvidia-cuda`.
- Arch / Manjaro: `sudo pacman -S python lm_sensors power-profiles-daemon nvidia nvidia-utils`.
- openSUSE: `sudo zypper install python3 sensors power-profiles-daemon`; NVIDIA from the NVIDIA repository (`nvidia-video-G06`, `nvidia-compute-utils-G06`).
- ASUS laptops (optional): asusctl from asus-linux.org (Arch: g14 repository; Fedora: `dnf copr enable lukenukem/asus-linux && dnf install asusctl`). Not required; power-profiles-daemon is enough for energy mode.
- After installing lm-sensors once: `sudo sensors-detect --auto` loads the right CPU sensor module.

## 3. Permissions and udev
- Reading telemetry needs no root: hwmon, /proc, power_supply and the NVIDIA device nodes are world-readable on standard installs.
- `powerprofilesctl set` is allowed for the local active user by polkit on most desktops; from a user service with no session it can be refused, which doctor and the governor report as a failed change (nothing else breaks).
- Fan curves are root-only sysfs writes. Use a preset helper with one sudoers line (`skills/workstation-fan-control/scripts/install-fans-during-jobs.sh`, owner runs it once) and add `fan_control` to the device profile. Never store a password; the governor only uses `sudo -n`.
- NVIDIA runtime power management (optional, saves battery on hybrid laptops): driver option `NVreg_DynamicPowerManagement=0x02` and the udev rule from the NVIDIA README setting `power/control=auto` for the GPU. gpuwatch never wakes a suspended GPU.
- Keep the service alive without a login (headless boxes): `sudo loginctl enable-linger $USER` (optional).

## 4. Install
```bash
git clone <repo> && cd <repo>
bash skills/gpu-watch/scripts/install.sh --prefix ~/.local/share/gpuwatch     # the GPU workstation uses --prefix ~/ai/gpu-watch
```
Flags: `--no-service` (files only), `--with-pynvml`, `--dry-run` (print steps). It copies the package, the device profiles and a snapshot of `shared/house-standards.json`, links `gpuwatch`, `gpusched`, `rogwatch`, `rogsched` into `~/.local/bin`, writes `~/.config/gpuwatch/device.json` (`gpuwatch detect --write`), renders `~/.config/systemd/user/gpuwatch.service` from `templates/gpuwatch.service`, enables it and runs doctor. Upgrade = run it again from a newer checkout.

## 5. First run: device profile
`gpuwatch detect` prints the detected capabilities and the chosen profile. Unknown hardware uses `profiles/generic.json` (VRAM guard from the detected total, conservative thermal thresholds, no fan control). For a new machine add `profiles/<id>.json` ([profiles/README.md](profiles/README.md)), re-run the installer and `gpuwatch detect --write`.

## 6. Verify
```bash
gpuwatch doctor                 # exit 0 = healthy; lists profile, sensors, controllers, snapshot freshness, watcher CPU
gpuwatch now --field state      # "ok" or "degraded"; "unknown" carries the reason
gpusched decide --name smoke --vram 500 --cpu --no-wait
gpuwatch protect                # sensor readings, effective levels, why a new job would be held
gpusched submit --name smoke --device cpu -- sleep 1 && gpusched list
systemctl --user status gpuwatch
```

## 7. Uninstall / rollback
`bash ~/.local/share/gpuwatch/uninstall.sh` (or `PREFIX/uninstall.sh`): disables and stops the unit (the governor restores stock fans and the owner's profile on stop), removes the unit, the `~/.local/bin` links, PREFIX, `~/.config/gpuwatch` and `~/.local/state/gpuwatch`. `--keep-files` stops and unlinks only. `--dry-run` prints the steps. Nothing outside these paths is touched; system packages stay.

## 8. workstation anti-freeze protections (workstation-guard, system level, owner sudo)
The GPU workstation also runs the workstation-guard protections from 2026-12-04: earlyoom tuned for heavy jobs, kernel auto-recovery sysctls, the NVIDIA GPU hang guard (auto-reboot) and the hardware watchdog, plus the user-level `heavy-run.sh` memory-capped job scope. Files, install, verify and rollback: [workstation-guard/README.md](workstation-guard/README.md).

## 9. Live protection check
`scripts/live_protect_check.py` checks pause, resume and abort on a real machine using its own state dir (`GPUWATCH_LIVETEST_DIR`, default `<prefix>/livetest`), so production state is untouched. Set `GPUWATCH_PREFIX` to the install prefix (the GPU workstation uses `~/ai/gpu-watch`). Example overrides file: `templates/livetest-overrides.example.json`.
```bash
GPUWATCH_PREFIX=~/ai/gpu-watch python3 skills/gpu-watch/scripts/live_protect_check.py
```
