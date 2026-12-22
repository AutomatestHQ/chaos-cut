# gpuwatch rollback

| Change | Undo |
| --- | --- |
| user unit `~/.config/systemd/user/gpuwatch.service` enabled and running | `systemctl --user disable --now gpuwatch.service && rm ~/.config/systemd/user/gpuwatch.service && systemctl --user daemon-reload` |
| this directory (package, profiles, house snapshot, launchers) | `rm -r <this dir>` |
| links `~/.local/bin/{gpuwatch,gpusched,rogwatch,rogsched}` | `rm ~/.local/bin/{gpuwatch,gpusched,rogwatch,rogsched}` |
| `~/.config/gpuwatch/device.json` | `rm -r ~/.config/gpuwatch` |
| `~/.local/state/gpuwatch/` (snapshots, leases, logs) | `rm -r ~/.local/state/gpuwatch` |
| queued or running jobs (`queue.json`, `jobs/`, units `gpujob-*`) | `gpusched list` then `gpusched cancel ID` per job; stopping the watcher does NOT stop running jobs (separate units): `systemctl --user stop 'gpujob-*'` stops them all |
| protection pauses (SIGSTOP) | the watcher resumes every paused job when it stops; by hand: `kill -CONT -- -<pgid>` or `gpuwatch protect` to see what is paused |
| fans / power profile changed by the governor | restored automatically when the unit stops; by hand: `sudo -n /usr/local/sbin/fans-during-jobs stock` and `powerprofilesctl set <your profile>` |

All of it in one step: `bash <this dir>/uninstall.sh` (`--dry-run` to preview, `--keep-files` to only stop and unlink).
Pause without removing: `systemctl --user stop gpuwatch`. Nothing here relaunches any other application; no system file is changed.

## Install notes: protection rules and queues (2026-12-12)
| Change | Undo |
| --- | --- |
| gpuwatch.service re-rendered from the new template (StartLimit keys moved to [Unit], KillMode=process); previous unit copy kept next to the prefix as `gpuwatch.service.before-bb998c5` | copy it back to `~/.config/systemd/user/gpuwatch.service`, `systemctl --user daemon-reload`, `systemctl --user restart gpuwatch` |
| `<prefix>/livetest/` (live check script, overrides file, its own state dir; production state untouched) | remove `<prefix>/livetest` only once the check is no longer wanted |
| `queue.json`, `jobs/` and `protect.json` in `~/.local/state/gpuwatch` | `gpusched list`; `gpusched cancel ID`; stopping the watcher does not stop running jobs (units `gpujob-*`) |
