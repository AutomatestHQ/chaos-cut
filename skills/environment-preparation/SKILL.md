---
name: environment-preparation
description: >-
  Use when a machine or agent session must install ChaosCut tools, download locked weights and fonts, and confirm the setup before any video stage.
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

## Do not

- Do not skip the dry run on a new machine.
- Do not pass `--allow-sudo` unless the owner allowed the install.
- Do not set `CHAOSCUT_NO_AUTO_FETCH=1` on a production machine that is missing a locked weight.
- Do not start a render while `doctor.py` reports FAIL.
- Do not store tokens, passwords, or account cookies in this skill or in the checkout.

## Done when

`doctor.py --profile <profile>` exits 0, and `fetch_models.py --only fastdvdnet --verify-only` prints PASS when the job will denoise speaker footage.
