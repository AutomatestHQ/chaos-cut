# ROLLBACK (everything is under ~/ai/voice/english-dub-chain unless noted)

Created 2026-12-12 by Course Producer. No sudo, no system packages, no external agent-harness configs or API key env vars touched, nothing started permanently, port 8080 and llama-coder untouched.

## Full removal (reversible by re-running install_envs.sh + fetch_nano_weights.py)
    rm -rf ~/ai/voice/english-dub-chain          # ~9.6 GB, includes both venvs, weights, src, archive, outputs
Outside that folder only two things were added by this work:
1. uv-managed Python 3.13.18 and 3.11.18 (both fetched by uv for this work; symlinks ~/.local/bin/python3.13 and python3.11): remove with  uv python uninstall 3.13 3.11  (check first that no other venv uses them: uv python list --only-installed)
2. uv package cache entries in ~/.cache/uv (safe to clear with  uv cache clean )
The HF cache for this chain lives inside models/hf (HF_HOME is set by the scripts); the pre-existing ~/.cache/huggingface was not touched.

## Partial
- Free 5.9 GB: rm -rf venv-nano   (rebuild: ./install_envs.sh). CPU-only Nano would need a CPU torch wheel instead.
- Free 455 MB weights: rm -rf models/hf   (rebuild: venv-nano/bin/python fetch_nano_weights.py, verifies the pinned revision)

## Provenance of what was copied from the box
transfer/cb-work-bundle.tgz sha256 3e49473a2d5dab8526147036e1442c0ac8bf661b84aace75b9d222b3312a3685
transfer/dfn3-checkpoint.tgz sha256 e89a3bf22b664fc2ef95b91e98573469cd88350495b6903bcd7ee6efc330ded8
Excluded on purpose: Turbo weights, Turbo takes (cbt/), dfn-venv, hf cache (re-downloaded at the pinned revision, 10/10 sha256 match), src (re-cloned at ab55923c), assets.tgz (already on this workstation as ~/voice-env/cb-transfer/assets.tgz, identical sha256 37b12f41...).
The box copy of cb-work (under the shared box workspace) is still present until the owner pastes a delete-guard code.

Repo note: this is the GPU workstation copy of ROLLBACK.md (read 2026-12-12). Removal is a delete: run the delete guard first and get the owner's code. The repo copy of the scripts is removed with git revert, not by deleting the install.

## 2026-12-14: Nano venv moved to torch 2.15.0 (ab-record nano-venv-torch-2.15-blind-2026-12-14)
- New venv: venv-nano-t215 (Python 3.13; built from scripts/setup/requirements/nano.txt, then chatterbox with --no-deps). The `venv-nano` path stays valid for every script that hard-codes it (the narration scripts, finish_chain.py, render_chunks.py, tests): on the GPU workstation it is now a symlink to venv-nano-t215, and the previous torch 2.6.0 venv was moved (renamed, nothing deleted) to venv-nano-torch2.6.0, where it still imports and runs. venv-nano-active is a second symlink to venv-nano-t215; the single-line driver reads ENDUB_NANO_PYTHON, default venv-nano-active/bin/python.
- Roll back, either way: (a) one run: ENDUB_NANO_PYTHON=$HERE/venv-nano-torch2.6.0/bin/python ./run_english_dub_chain.sh ... (the narration scripts honour the same variable); (b) permanently: ln -sfn venv-nano-torch2.6.0 venv-nano; ln -sfn venv-nano-torch2.6.0 venv-nano-active. Restore the previous scripts from run_english_dub_chain.sh.bak-2026-12-14 and chain_audio.py.bak-2026-12-14 only if the driver edit itself must be undone (the true-peak fix in chain_audio.py is independent of the venv).
- Disk: venv-nano-t215 is about 6 GB (hardlinked from the uv cache where possible); remove it only with the delete guard and an owner code.
