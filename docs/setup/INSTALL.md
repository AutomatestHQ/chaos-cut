# Install ChaosCut (by Automatest) on a new machine

Everything here comes from this repo. Nothing is assumed to be preinstalled except a POSIX shell and internet access.
The full dependency table (versions, licences, sizes, sources) is [PREREQUISITES.md](PREREQUISITES.md); machine-readable pins are
[dependencies.json](dependencies.json) and [models.lock.json](models.lock.json). Accounts and secrets (names only): [ACCOUNTS.md](ACCOUNTS.md).

## 0. Pick a profile

| Profile | For | Disk (models) | Needs |
|-|-|-|-|
| `minimal` | box / any CPU-only Linux or macOS: QA gate, CPU captions (faster-whisper medium), Remotion renders, loudness, DFN3 CLI, delivery | ~1.6 GB + ~3 GB toolchains | no GPU |
| `gpu` | full NVIDIA workstation (reference: Linux 6 GB NVIDIA laptop workstation, RTX 3060 Laptop 6 GB, Linux Mint 22.3): adds GPU ASR (large-v3), CTC alignment, BiRefNet + ViTMatte matting, Chatterbox Nano + DFN3 English dub chain | ~9.5 GB more | NVIDIA driver >= 550 |
| `extras` | optional routes: anime rig (Rhubarb, fframes/Rust), Demucs, ClearVoice, BEN2, MediaPipe, earshot (SFX), speaker metrics, sox/rubberband, rclone (opt-in `opt_in_flag` models like stock Real-ESRGAN and `raft-small` require explicit `--only`) | ~1.5 GB more | — |
| `all` | everything | ~11.6 GB | — |

See exact sizes: `python3 scripts/setup/fetch_models.py --list --profile all`.

## 1. One command (Ubuntu / Debian / Mint: primary)

```bash
gh repo clone AutomatestHQ/chaos-cut   # or: git clone https://github.com/AutomatestHQ/chaos-cut.git
cd chaos-cut
scripts/setup/bootstrap.sh --profile minimal --dry-run   # read the plan first; changes nothing
scripts/setup/bootstrap.sh --profile minimal             # sudo steps are PRINTED, not run
scripts/setup/bootstrap.sh --profile gpu --allow-sudo    # lets it run the printed 'sudo apt-get install' itself
python3 scripts/setup/doctor.py --profile gpu            # PASS/FAIL per item with the one-line fix
```

The bootstrap is idempotent: it checks before every step and skips what is already there. It never deletes anything and never stores secrets.
It only uses sudo for `apt-get install`, and only when you pass `--allow-sudo`; otherwise it prints the exact command for you.

## 2. The same, step by step

1. **OS packages** (sudo):
   `sudo apt-get install -y --no-install-recommends git curl jq ffmpeg fontconfig fonts-dejavu-core util-linux python3 python3-venv ca-certificates unzip libnss3 libatk-bridge2.0-0 libgbm1 libxkbcommon0 libasound2t64`
   (Debian 12 / Ubuntu 22.04: `libasound2` instead of `libasound2t64`.) GPU profile adds `lm-sensors power-profiles-daemon`. Extras add
   `sox libsox-fmt-all rubberband-cli bc rclone libcairo2 libpango-1.0-0 libpangocairo-1.0-0` and, for fframes,
   `clang libclang-dev pkg-config nasm libavcodec-dev libavformat-dev libavutil-dev libswscale-dev libswresample-dev libavfilter-dev libavdevice-dev libx264-dev`.
   Check ffmpeg: `ffmpeg -hide_banner -filters | grep -E 'loudnorm|ass|rubberband|zscale'` and `ffmpeg -hide_banner -encoders | grep libx264` (doctor does this).
2. **uv + Python** (no sudo): `curl -LsSf https://astral.sh/uv/install.sh | sh` then `uv python install 3.12` (gpu: `3.11 3.12 3.13`).
3. **Core venv**: `uv venv --seed --python 3.12 .venv && uv pip install --python .venv/bin/python -c requirements-lock.txt -e '.[test,media]'`.
4. **GPU venvs** (gpu profile):
   - torch stack into .venv: `uv pip install --python .venv/bin/python torch==2.15.0 torchaudio==2.11.1 torchvision==0.29.2 transformers==5.27.1` (PyPI wheels carry CUDA 13.2; CPU-only boxes add `--index-strategy unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu`)
   - DFN3 (Python 3.11; deepfilterlib 0.5.6 has no cp312 wheel): `uv venv --seed --python 3.11 ~/.local/share/video-producer/venvs/dfn3` then
     `uv pip install --python ~/.local/share/video-producer/venvs/dfn3/bin/python --index-strategy unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu -r scripts/setup/requirements/dfn3.txt`
   - Chatterbox Nano (Python 3.13, CUDA 13.2 torch 2.15.0 since 2026-12-14): clone `https://github.com/resemble-ai/chatterbox` to `~/.local/share/video-producer/src/chatterbox`, `git checkout --detach ab55923c27757c90cfcc407baa57dc25a7d25217`, then
     `uv venv --seed --python 3.13 ~/.local/share/video-producer/venvs/nano && uv pip install --python ~/.local/share/video-producer/venvs/nano/bin/python -r scripts/setup/requirements/nano.txt && uv pip install --python ~/.local/share/video-producer/venvs/nano/bin/python --no-deps -e ~/.local/share/video-producer/src/chatterbox` (PyPI wheels, no extra index; CPU-only boxes add `--index-strategy unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu`). The `--no-deps` install is deliberate: chatterbox's own pyproject pins torch 2.6.0, torchaudio 2.6.0, transformers 5.2.0, safetensors 0.5.3 and gradio 6.8.0, which nano.txt overrides (gradio is only used by chatterbox's demo scripts, never by the Nano render path, so it is not installed); `uv pip check` therefore lists those five pins, which is expected. Owner-approved by blind listening 2026-12-14 (docs/setup/ab-records/nano-venv-torch-2.15-blind-2026-12-14.json).
     Then point the dub chain (`shared/scripts/english_dub_chain`, branch ChaosEngine/english-dub-chain) at them: `ENDUB_NANO_PYTHON`, `ENDUB_DFN_PYTHON`, `ENDUB_DFN_MODEL=${VP_MODELS_DIR:-~/.local/share/video-producer/models}/DeepFilterNet3/DeepFilterNet3`; with `HF_HOME` exported, Nano reads the weights fetch_models put in the HF cache.
     Never `pip install chatterbox-tts` (PyPI 0.1.7 has no Nano; upstream retired). The Perth watermark stays on.
   - No system CUDA toolkit is needed: the CUDA runtime and cuDNN come inside the wheels (media-gpu .venv: CUDA 13.2, cuDNN 9.26, driver >= 580; Nano venv: the same CUDA 13.2 / cuDNN 9.26 wheels since 2026-12-14, so driver >= 580 there too). Only the NVIDIA driver is needed (`sudo ubuntu-drivers install`, reboot, then `nvidia-smi`).
5. **Node 24 + Remotion**: Node 24 LTS (user-local: `curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | bash && nvm install 24`). Per project:
   `cp skills/remotion-vertical-short/templates/package.json <project>/remotion/ && cd <project>/remotion && npm install && npx remotion browser ensure`
   (pins remotion 4.0.550, react 19.3.1, typescript 7.1.2). Or use a system Chrome/Chromium and set `REMOTION_BROWSER_EXECUTABLE`.
   **Licence:** Remotion is free for individuals and companies with up to 3 people; larger teams need a company licence.
6. **Rust + fframes** (extras): `curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal` (stable >= 1.85, edition 2024).
   fframes 1.4.4 is a Cargo dependency of the generated crate; build with `export BINDGEN_EXTRA_CLANG_ARGS="-I$(gcc -print-file-name=include)"`. fframes is for anime characters
   and living backgrounds only; subtitles and text cards stay on the Remotion/Python pipeline (Arabic shaping).
6b. **earshot** (extras, optional: realistic foley, UI, whoosh and impact sounds for course, Automatest and tutorial videos; MIT, CPU, rendered by code; base install only, no torch, about 400 MB, own venv): `bash skills/earshot-sfx/scripts/install_earshot.sh` (pinned to commit 7a7f7c5c70d4a763a1eca4b3666af7c77e313f97; creates ~/ai/tools/earshot/venv, override with EARSHOT_HOME; on the GPU workstation run it as a gpusched cpu job). Check: `bash skills/earshot-sfx/scripts/smoke_test.sh`. Remove: skills/earshot-sfx/ROLLBACK.md. Never `pip install earshot` (that PyPI name is another project).
7. **Models, binaries, fonts**: `python3 scripts/setup/fetch_models.py --profile <p>` (or `--only id1,id2`). Every file is checked against its sha256 (or size + git revision for small text files);
   a mismatch is never used. Fonts go to `~/.local/share/fonts/video-producer` and `fc-cache` runs. Hugging Face models are also placed in the HF cache at the pinned revision.
8. **Doctor**: `python3 scripts/setup/doctor.py --profile <p>`. Exit 0 = no FAIL.

## 3. Fonts and brand kits

Each brand kit declares its fonts (`fonts.latin`, `fonts.arabic`, `fonts.mono`; retro today: Press Start 2P, Pixelify Sans, Handjet in `shared/brand/brand.json`).
Every family a brand kit names must have an entry in `models.lock.json` `fonts[]` with source URL, sha256 and licence, or be bundled under `shared/brand/fonts/`.
`doctor.py` fails on any brand-kit font that is not declared or not installed, and `tests/test_setup_selfcontained.py` fails in CI on undeclared ones.
Arabic must render with connected glyphs: install the Arabic font from the lock (Handjet / Cairo / Noto Sans Arabic) before rendering.

## 4. Other platforms

- **Fedora/RHEL**: `dnf install git curl jq fontconfig dejavu-sans-mono-fonts util-linux python3` plus ffmpeg from RPM Fusion (`ffmpeg`, not `ffmpeg-free`, which lacks libx264). Then steps 2-8.
- **Arch**: `pacman -S git curl jq ffmpeg fontconfig ttf-dejavu python` (+ `lm_sensors power-profiles-daemon sox rubberband rclone clang nasm x264`). Then steps 2-8.
- **macOS** (minimal + extras only; no NVIDIA): `brew install git jq ffmpeg fontconfig uv node@24` (+ `sox rubberband rclone cairo pango llvm pkg-config nasm x264 flock`). Rhubarb has a macOS zip in the lock. Torch uses CPU/MPS wheels; the gpu profile and workstation fan/power tools do not apply.
- **WSL2 (Windows 11)**: use Ubuntu 24.04 in WSL2 and follow section 1. For the gpu profile install the NVIDIA Windows driver only (never a Linux driver inside WSL); `nvidia-smi` then works in WSL. lm-sensors, power-profiles-daemon and fan control do not work in WSL.

## 5. workstation / shared workstation rules

Before any GPU job on a shared machine read `skills/gpu-job-on-shared-workstation`, `skills/workstation-gpu-session` and `skills/workstation-fan-control` (VRAM guard, thermals, stop-and-restore of resident services).
The GPU watcher, VRAM-lease scheduler and fan/power governor live in `skills/gpu-watch` (branch `ChaosEngine/gpu-watch`, pending merge): install with `bash skills/gpu-watch/scripts/install.sh`; full steps for Ubuntu/Debian/Mint, Fedora, Arch and openSUSE are in `skills/gpu-watch/INSTALL.md`. It needs only Python 3.8+, the NVIDIA driver (or nvidia-smi), lm-sensors and power-profiles-daemon; the ASUS `fans-during-jobs` helper is optional and installed by the owner with sudo.

## 6. Keeping pins current

- **Pins are verified and dated; replacing a verified one needs a passing A/B record**: [DEPENDENCY-POLICY.md](DEPENDENCY-POLICY.md). Report upstream changes with `python3 scripts/setup/check_updates.py` (report only).
- Change a pin in `dependencies.json` / `models.lock.json`, then `python3 scripts/setup/render_prereqs.py` (CI fails when PREREQUISITES.md is stale).
- Core Python lock: `uv pip compile pyproject.toml --extra test --extra media --python-version 3.12 -o requirements-lock.txt`.
- A new import or tool in any script fails `tests/test_setup_selfcontained.py` until it is declared.

## 7. Exporting portable skill bundles (cross-host imports)

To package all active skills into MIME-safe, self-contained multi-file bundles under the 100-skill quota:

```bash
python3 scripts/setup/export_portable_skills.py --out <export-dir> --target portable --zip --verify
```

This consolidates the modular skills into 17 bundles (<= 80 files each), deduplicates `skills/video-producer`, excludes the `ai-video-restore-relight` redirect stub, remaps non-allowlisted extensions (`.ts`/`.tsx`/`.mjs`/`.patch`/`.service`/extensionless), strips `__pycache__`, and bundles referenced `cards/`, `references/`, and `shared/` files with rewritten local links.

## 8. CI runner failover (`CHAOSCUT_RUNNER`)

All jobs in `.github/workflows/ci.yml` resolve their runner via:

```yaml
runs-on: ${{ (github.event_name != 'pull_request' || github.event.pull_request.head.repo.full_name == github.repository) && vars.CHAOSCUT_RUNNER || 'ubuntu-latest' }}
```

- When the repository variable `CHAOSCUT_RUNNER` is unset, jobs run on GitHub-hosted `ubuntu-latest`. Fork PRs always stay isolated on `ubuntu-latest`.
- If hosted-runner spending limits block CI runs, the repository owner may set repository variable `CHAOSCUT_RUNNER` (for example `self-hosted` for a registered workstation runner such as `workstation-chaoscut`) under **Settings -> Secrets and variables -> Actions -> Variables** to fail over to a self-hosted runner using isolated per-job venvs. Unsetting `CHAOSCUT_RUNNER` reverts immediately to `ubuntu-latest`.
- Opt-in failover (CLI): `gh variable set CHAOSCUT_RUNNER --repo AutomatestHQ/chaos-cut --body <registered-runner-label>` (neutral example label: `workstation-chaoscut`, or `self-hosted`; always copy the active label from **Settings -> Actions -> Runners** so jobs do not queue). Keep `CHAOSCUT_RUNNER` unset by default so GitHub-hosted `ubuntu-latest` remains the default.
- Rollback (CLI): `gh variable delete CHAOSCUT_RUNNER --repo AutomatestHQ/chaos-cut`.
- Note (`#62`): All code items (`tsc --noEmit` on `shared/remotion*`, import-cycle audit, contrast and RGB checks, hardened CLIs, `scripts/__init__.py`) are merged on `main` (PRs `#67`, `#74`, `#110`). The optional 4x oversampled pure-stdlib true-peak estimator beyond `master_linear.sh` is deferred.

## 9. Cleaning up models and caches

`docs/setup/models.lock.json` is the single source of truth for every ChaosCut model, binary, and font. All locked ChaosCut weights can be deleted and re-downloaded anytime via `fetch_models.py`.

```bash
python3 scripts/setup/cleanup_models.py --profile gpu                     # dry-run: managed roots + partials
python3 scripts/setup/cleanup_models.py --profile gpu --prune-hf-cache    # dry-run: also check HF_HOME/hub
python3 scripts/setup/cleanup_models.py --profile gpu --apply             # delete after inspecting dry-run
python3 scripts/setup/cleanup_models.py --profile gpu --prune-hf-cache --apply
```

`cleanup_models.py` never touches `${VP_BIN_DIR}` (`~/.local/bin`), never follows symlinks outside managed ChaosCut roots, and never touches external LLM weights (such as `~/ai/models/`). After cleanup, verify with `python3 scripts/setup/fetch_models.py --profile gpu --verify-only && python3 scripts/setup/doctor.py --profile gpu`.
