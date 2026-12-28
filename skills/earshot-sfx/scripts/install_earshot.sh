#!/usr/bin/env bash
# Install the earshot BASE (no listening add-on, no torch) into its own uv venv, pinned to one commit. Idempotent.
#   bash skills/earshot-sfx/scripts/install_earshot.sh            # default home: ~/ai/tools/earshot (override: EARSHOT_HOME)
# On the GPU workstation run it as a gpusched job (cpu queue), never directly:
#   gpusched submit --name earshot-install --device cpu --mem 1500 --threads 1 -- bash skills/earshot-sfx/scripts/install_earshot.sh
# Size: about 400 MB (numpy, scipy, numba, llvmlite, soundfile, soxr). Rollback: skills/earshot-sfx/ROLLBACK.md
set -euo pipefail
PIN_TAG="v1.0.0"
PIN_COMMIT="7a7f7c5c70d4a763a1eca4b3666af7c77e313f97"
HOME_DIR="$HOME/ai/tools/earshot"
[ -n "$(printenv EARSHOT_HOME || true)" ] && HOME_DIR="$(printenv EARSHOT_HOME)"
mkdir -p "$HOME_DIR"
cd "$HOME_DIR"
[ -x venv/bin/python ] || uv venv --python 3.12 venv
uv pip install --no-cache --python venv/bin/python "earshot @ git+https://github.com/Leonxlnx/earshot@$PIN_COMMIT"
venv/bin/python -c "import earshot; print('earshot import ok', earshot.__file__)"
venv/bin/earshot --version
printf 'earshot %s (%s)\ninstalled %s\n' "$PIN_TAG" "$PIN_COMMIT" "$(date -Is)" > INSTALLED_FROM
echo "ok: $HOME_DIR/venv/bin/earshot"
