# workstation Workstation Pre-Flight, Thermals, Media Pull & Digital-Twin Bootstrap Spec

Field-verified operational specification for the owner's Linux Mint GPU workstation (AMD Ryzen + NVIDIA RTX 3060 Laptop 6 GB VRAM), derived from live twin-handoff verification on 2026-12-11.

## 1. Pre-Flight Thermal, Power & workstation Fan Control

### Observed Failure Mode
- Under `powerprofilesctl=performance` (`amd_pstate=active`, `energy_performance_preference=balance_performance`, `cpufreq/boost=1`), CPU cores boost to `4.34-4.42 GHz` on routine background bursts (e.g., store indexing, `mount.ntfs-3g` FUSE I/O, hook launches).
- On workstation firmware exposing `asus_custom_fan_curve` (`hwmon` name `asus_custom_fan_curve`), the factory auto curve (`pwm1_enable=2`, `pwm2_enable=2`) was capped at `98 C -> pwm 142/255 (55%)` on CPU and `147/255 (57%)` on GPU.
- Combined with shared iGPU (`amdgpu`) + dGPU heat, CPU `Tctl` spiked to `90.6-97.4 C` (past the `95-96 C` hardware reboot threshold).

### Required Pre-Flight & Mitigation
1. **Check thermals and top load before heavy CPU/FFmpeg/GPU work:**
   - Run `top -bn1 | head -n 15`, `sensors`, and `nvidia-smi --query-gpu=memory.used,memory.total,temperature.gpu --format=csv`.
   - Gate: do not start heavy encoding/inference if CPU `Tctl > 85 C`. Pause, resume and abort thresholds are the house `workstation.thermal` values (`thermal_watch.sh` reads them).
   - Always run CPU encodes/pulls with `nice -n 10` and at most `7` threads (`-threads 7` / `-x264-params threads=7`).
2. **Switch power profile to `power-saver` (`EPP=power`, no `sudo`):**
   - `powerprofilesctl set power-saver` (undo: `powerprofilesctl set performance`).
   - Verified effect: dropped CPU `Tctl` from `92-94 C` down to `77.5-83.2 C` idle and `79-81 C` during `libx264 -preset slow -threads 7` + MediaPipe execution.
3. **Owner-run `sudo` fan curve & max-fan override (dynamic `hwmon` lookup, never hardcode indices):**
   - `hwmonN` indices can renumber across boots; resolve by `cat /sys/class/hwmon/hwmon*/name` (`asus` and `asus_custom_fan_curve`).
   - Note that `asus_custom_fan_curve` uses plain Celsius integers (`40..85`), and writing `pwm1_enable=0` on `asus` pins the CPU fan to max (`~8300 RPM`) while resetting `asus_custom_fan_curve` `pwm*_enable` back to `2`.
   - Undo back to auto: `echo 2 | sudo tee .../pwm1_enable .../pwm2_enable`.

## 2. Resident `llama-coder.service` & 6 GB VRAM Gate

- `llama-coder.service` (`systemd --user`, `Qwen4-35B-A3B` on `127.0.0.1:18080`) holds `~5318 MiB` VRAM (`5373-5422 MiB / 6144 MiB` total with Xorg/desktop).
- **Stop cleanly via `systemctl --user stop llama-coder.service`** (never raw `kill`, which `systemd` restarts). Verified idle VRAM after stop: `96 / 6144 MiB`.
- **Restore via `systemctl --user reset-failed llama-coder.service && systemctl --user start llama-coder.service`**, then confirm `http://127.0.0.1:18080/health`.
- Port `8080` stays reserved for the course demo app; peak VRAM gate stays `<= 4.8 GB` (`4768 MiB` ceiling, `4740 MiB` guard).

## 3. Repo Clone, Drive OAuth & `yt-dlp` Media Pull

- **GitHub access:** If `~/.ssh` has no SSH key, SSH git clone (`ssh://github`) fails with `Permission denied (publickey)`. Use `gh repo clone the upstream repository` (HTTPS via authenticated `gh` keyring).
- **Google Drive pull:** When `rclone gdrive:` reports an empty token, use `shared/scripts/gdrive_episode_lifecycle.py` (`resolve_access_token` + `DriveClient`) against `~/.config/retro/gdrive_oauth.json` (never print or commit token/secret contents).
- **YouTube `yt-dlp`:** System `/usr/bin/yt-dlp` (`2024.04.09`) fails on YouTube `ios`/`android` player APIs with HTTP 400 (`Precondition check failed`) and falls back to throttled `360p` on `mweb`. Use current `yt-dlp` ephemerally via `UV_CACHE_DIR=<workdir>/.uv-cache uvx --from yt-dlp yt-dlp` (logged in `ROLLBACK.md` so `rm -rf <workdir>` remains a full rollback), pulling only `--download-sections` with `--force-keyframes-at-cuts`, then normalise to `1920x1080`, `30 fps` CFR, `yuv420p` (`-threads 7`).

## 4. Digital-Twin Venv Bootstrap & MediaPipe Swap

- **Root cause fixed in `00_bootstrap_workstation_linux_mint.sh` & `patch_ditto_liveportrait_mediapipe.sh`:**
  - `uv venv` creates a virtual environment without `pip` unless `--seed` is passed, causing `python -m pip install` to fail with `No module named pip`.
  - Both scripts now support `uv venv --seed` and `uv pip` fallback (`--python` flag optional via `PYTHON_VERSION`), and `--check` verifies `mediapipe`, `numpy`, `cv2`, and `insightface.__spdx_commercial_safe__` import cleanly when the venv exists.
- **Verified Python `3.14.10` + `mediapipe==1.3.0` baseline:**
  - `MediaPipeFaceAnalysisDIY().prepare()` + `.get(img)` on a `1920x1080` presenter still (`still_Xc_WBStvdmY_t152.5.jpg`) executed on CPU XNNPACK (`0 MB` GPU VRAM) and detected `1` face with `kps (5, 2)` and `landmark_2d_106 (106, 2)` landmarks.
  - Note: downstream GPU PyTorch/Ditto/LivePortrait wheels may still require `--python 3.12` (`pyproject.toml` targets `>=3.10`).

## 5. `bake-plates` & Owner MuseTalk Quality Verdict

- Per `skills/avatar-realistic-musetalk-rejected/SKILL.md` (owner verdict 2026-12-07: mouth repaint on realistic footage is very poor), `digital_twin_runner.py bake-plates` excludes `musetalk-1.5` and `musetalk.scripts.realtime_inference` by default (`--include-musetalk-latents` opts in only if the owner explicitly re-approves).
- `bake-plates` respects `--dry-run` (when omitted, it runs `restore_and_relight_presenter.py plan-12stage` and writes `<plateId>_12stage_plan.json` into `--out-dir`).
- Verified 16:9 twin-handoff baseline (`Xc_WBStvdmY` + Drive stills/refs): `neutral-front.mp4` (`12.00 s`), `emphasis-gesture.mp4` (`11.01 s`), `voice_ref_ar_eg.wav` (`19.02 s`, `24 kHz` mono), `voice_ref_en_c09_mohab_real.wav` (`11.96 s`, `24 kHz` mono), 3 `1920x1080` stills. Missing slots pending raw camera capture: `6` remaining `16:9` plates (`explain-left`, `explain-right`, `emphasis-nod`, `listening-loop`, `thoughtful-pause`, `closing-cta`) and all `8` `9:16` vertical plates.
