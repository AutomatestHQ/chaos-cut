# workstation-guard: anti-freeze and auto-recovery protections for the GPU workstation (set up 2026-12-04)

Copied from the working workstation setup (`~/ai/workstation-guard/` and the installed system files) on 2026-12-13. Home paths are generalised.
These protections keep heavy video, test and model jobs from freezing the laptop or taking the desktop down with them.

## Why
On 2026-12-04 a runaway test grew to about 20 GB of RAM while other heavy work ran; swap filled, the kernel OOM killer stopped it, and because it ran inside the desktop assistant's app scope the whole app was stopped. Under the same pressure the NVIDIA GPU hung (Xid 119, then "Error while waiting for GPU progress" every few seconds) and the desktop stayed frozen until a hard reset.

## Files
| Repo file | Installed as | Purpose |
| --- | --- | --- |
| `heavy-run.sh` | `~/ai/workstation-guard/heavy-run.sh` (user level) | runs a command in its own systemd user scope under `heavy.slice` with `MemoryMax` / `MemorySwapMax` caps and `oom_score_adj=900`, so a runaway job is killed alone. Defaults 10G RAM / 2G swap. |
| `system/earlyoom.default` | `/etc/default/earlyoom` | earlyoom: SIGTERM at RAM avail <= 8% AND swap free <= 70%; SIGKILL at 4% / 40%; prefers heavy jobs, avoids the desktop, ssh and system daemons. |
| `system/90-workstation-guard.conf` | `/etc/sysctl.d/90-workstation-guard.conf` | sysrq=1, panic=10, panic_on_oops=1, softlockup_panic=1, hardlockup_panic=1, nmi_watchdog=1. |
| `system/gpu-hang-guard.sh` | `/usr/local/sbin/workstation-gpu-hang-guard` | follows the kernel log; >= 12 "GPU progress" errors in 120 s or Xid 79: wall warning, 60 s grace, recheck, then reboot (sysrq fallback). Pause it with `sudo touch /etc/workstation-guard/gpu-guard.disabled`. |
| `system/workstation-gpu-hang-guard.service` | `/etc/systemd/system/workstation-gpu-hang-guard.service` | the system unit for the GPU hang guard. |
| `system/install-system.sh` | owner install script | installs earlyoom, the sysctls, the hang guard, and the hardware watchdog if `sp5100_tco` works (effective at the next boot). |
| `system/uninstall-system.sh` | owner rollback script | undoes the system install and restores the saved sysctl values. |
| `system/sysctl-before.reference.txt` | reference only | the sysctl values recorded before the 2026-12-04 install on the GPU workstation. The installer saves the live values itself to `~/ai/workstation-guard/backup-system/sysctl-before.txt`. |

## Install
User level (no sudo):
```bash
install -m 0755 skills/gpu-watch/workstation-guard/heavy-run.sh ~/ai/workstation-guard/heavy-run.sh
~/ai/workstation-guard/heavy-run.sh -n NAME -m 8G -s 1G -- CMD ...
```

System level (owner only, sudo, from the repo root; does not reboot and does not touch llama-coder or app config):
```bash
sudo bash skills/gpu-watch/workstation-guard/system/install-system.sh
```
> Migration note: hosts with a legacy `*-gpu-hang-guard` unit should disable/uninstall it before enabling `workstation-gpu-hang-guard.service` so two hang-guard daemons do not run concurrently.

## Verify
```bash
systemctl is-active earlyoom workstation-gpu-hang-guard
sysctl kernel.sysrq kernel.panic kernel.panic_on_oops kernel.softlockup_panic kernel.hardlockup_panic kernel.nmi_watchdog
cmp /etc/default/earlyoom skills/gpu-watch/workstation-guard/system/earlyoom.default && echo earlyoom-matches-repo
cmp /etc/sysctl.d/90-workstation-guard.conf skills/gpu-watch/workstation-guard/system/90-workstation-guard.conf && echo sysctl-matches-repo
cmp /usr/local/sbin/workstation-gpu-hang-guard skills/gpu-watch/workstation-guard/system/gpu-hang-guard.sh && echo hang-guard-matches-repo
cmp /etc/systemd/system/workstation-gpu-hang-guard.service skills/gpu-watch/workstation-guard/system/workstation-gpu-hang-guard.service && echo hang-unit-matches-repo
cat /etc/systemd/system.conf.d/90-workstation-guard-watchdog.conf   # hardware watchdog, only if sp5100_tco was usable
```
On the GPU workstation on 2026-12-13 all four `cmp` checks matched and both services were active.

## Rollback (owner, sudo)
```bash
sudo bash skills/gpu-watch/workstation-guard/system/uninstall-system.sh
```
It stops and disables the hang guard, removes its unit and `/usr/local/sbin/workstation-gpu-hang-guard`, removes the sysctl file and restores the values saved before install, removes the watchdog drop-ins, restores a pre-existing `/etc/default/earlyoom`, and removes earlyoom only if workstation-guard installed it.

## Not included
- The Grok Bot relaunch watchdog and its `no-relaunch` flag: removed on 2026-12-10 at the owner's request (not on the GPU workstation any more).
- `decode-check.sh` and the llama-coder thread drop-in: local model serving, not video tooling.
- `eo-test/`: an extracted earlyoom package used for the dry run.
