# gpuwatch (installed copy)

Installed from the video-producer repo, `skills/gpu-watch` (commit in INSTALLED_FROM). Docs: that skill's SKILL.md, INSTALL.md and references/.

- Service: `systemctl --user status gpuwatch` (user unit `~/.config/systemd/user/gpuwatch.service`).
- State: `~/.local/state/gpuwatch/now.json` (every workstation.watch.interval_s), `history.jsonl`, `leases.json`, `decisions.jsonl`, `governor.json`.
- Device profile: `~/.config/gpuwatch/device.json` (re-detect: `gpuwatch detect --write`, then `systemctl --user restart gpuwatch`).
- Commands: `gpuwatch now|history|wait-until|doctor|detect|protect`, `gpusched decide|submit|run|list|cancel|acquire|release|leases` (aliases rogwatch, rogsched).
- Queues: `queue.json` in the state dir (strict FIFO per device, survives restarts), job logs in `jobs/`; each job runs in its own `gpujob-<id>` user unit.
- Read API (localhost only): `curl -s 127.0.0.1:<workstation.watch.api_port>/now`.
- Upgrade: run `skills/gpu-watch/scripts/install.sh --prefix <this dir>` from a newer checkout.
