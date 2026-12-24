---
name: environment-preparation
description: Use when preparing a machine or session by installing ChaosCut tools, locked model weights, fonts, and running doctor checks.
---

# Environment preparation

Any agent can bring a checkout to a working ChaosCut setup from this repo alone. Do not invent package names, model URLs, or hashes. The pins live in `docs/setup/dependencies.json` and `docs/setup/models.lock.json`. The step-by-step install is `docs/setup/INSTALL.md`. Accounts are names only in `docs/setup/ACCOUNTS.md`. Never write a secret into the repo, a log, or a chat.

## Pick the profile

| Profile | Use it for |
| --- | --- |
| `minimal` | CPU-only box: QA, captions, Remotion, loudness, delivery |
| `gpu` | NVIDIA workstation, including speaker denoise with FastDVDnet |
| `extras` | Optional routes such as the anime rig, Demucs, and earshot |
| `all` | Every locked tool, weight, and font |

On the ROG, use `gpu` unless the job also needs an extras route. Then use `all`.

## Steps

Run these from the checkout root. `export VP=$PWD` first.

1. Read the plan. This changes nothing:
   `scripts/setup/bootstrap.sh --profile gpu --dry-run`
2. Install and configure the tools. The script is idempotent and never deletes. Without `--allow-sudo` it prints any `sudo apt-get` line and does not run it. Pass `--allow-sudo` only when the owner has allowed that install on this machine:
   `scripts/setup/bootstrap.sh --profile gpu`
3. Download every locked model, binary, and font for that profile. Each file is checked against its sha256. A mismatch is never used:
   `python3 scripts/setup/fetch_models.py --profile gpu`
4. Speaker denoise needs FastDVDnet even when a later stage would auto-fetch it. Fetch and verify that weight by name:
   `python3 scripts/setup/fetch_models.py --only fastdvdnet`
   `python3 scripts/setup/fetch_models.py --only fastdvdnet --verify-only`
   The locked file is `${VP_MODELS_DIR:-$HOME/.local/share/video-producer/models}/fastdvdnet/model.pth`.
5. Check the machine. Exit 0 means no FAIL. A WARN may continue. A FAIL stops the job; run the one-line fix the doctor prints, then run the doctor again:
   `python3 scripts/setup/doctor.py --profile gpu`
6. To see what is already on disk without downloading:
   `python3 scripts/setup/fetch_models.py --profile gpu --verify-only`

## Model & weight inventory

`docs/setup/models.lock.json` is the single source of truth for every ChaosCut model, binary, and font (exact revision, SHA-256, size, licence, `weights_licence`, `dataset_provenance`, profile, and `used_by` skills). Every locked ChaosCut weight can be deleted safely and re-downloaded anytime via `fetch_models.py`.

- List all locked weights and exact sizes:
  `python3 scripts/setup/fetch_models.py --list --profile all`
- Verify what is already on disk without downloading:
  `python3 scripts/setup/fetch_models.py --profile gpu --verify-only`
- Managed roots only: `${VP_MODELS_DIR:-$HOME/.local/share/video-producer/models}`, `${VP_TOOLS_DIR:-$HOME/.local/share/video-producer/tools}`, `${VP_FONTS_DIR:-$HOME/.local/share/fonts/video-producer}`, `${TORCH_HOME:-$HOME/.cache/torch}/hub/checkpoints`, and (opt-in) `${HF_HOME:-$HOME/.cache/huggingface}/hub`.
- External LLM weights (such as `Swift-Qwen4` under `~/ai/models/`) are **outside** ChaosCut and are never managed, modified, or deleted by `fetch_models.py` or `cleanup_models.py`.

## Cleanup & housekeeping

After a render batch, model upgrade, or disk migration, reclaim stale/unlocked ChaosCut caches safely (dry-run is always the default):

1. Preview unlocked weights and partial `.part`/`.tmp`/`.incomplete` files:
   `python3 scripts/setup/cleanup_models.py --profile gpu`
2. Preview including Hugging Face hub cache (unlocked repos, stale non-pinned revisions, unreferenced blobs):
   `python3 scripts/setup/cleanup_models.py --profile gpu --prune-hf-cache`
3. Only after inspecting the dry-run list, delete:
   `python3 scripts/setup/cleanup_models.py --profile gpu --apply`
   `python3 scripts/setup/cleanup_models.py --profile gpu --prune-hf-cache --apply`
4. Re-verify active weights and environment health after cleanup:
   `python3 scripts/setup/fetch_models.py --profile gpu --verify-only && python3 scripts/setup/doctor.py --profile gpu`

`cleanup_models.py` never touches `${VP_BIN_DIR}` (`~/.local/bin`), never follows symlinks outside its managed roots, and never touches external LLM model directories.

## Do not

- Do not skip the dry run on a new machine or before `cleanup_models.py --apply`.
- Do not pass `--allow-sudo` unless the owner allowed the install.
- Do not set `CHAOSCUT_NO_AUTO_FETCH=1` on a production machine that is missing a locked weight.
- Do not start a render while `doctor.py` reports FAIL.
- Do not point cleanup at external LLM weight directories (e.g. `~/ai/models/`).
- Do not store tokens, passwords, or account cookies in this skill or in the checkout.

## Done when

`doctor.py --profile <profile>` exits 0, and `fetch_models.py --only fastdvdnet --verify-only` prints PASS when the job will denoise speaker footage. After housekeeping, `cleanup_models.py --profile <profile>` reports 0 reclaimable items for managed roots and `fetch_models.py --profile <profile> --verify-only` exits 0.
