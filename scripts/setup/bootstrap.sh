#!/usr/bin/env bash
# bootstrap.sh: single entry point to set up the video pipeline on a fresh machine from this repo alone.
# Idempotent (every step checks first and skips what is already there), prints its plan before acting.
# Usage: scripts/setup/bootstrap.sh [--profile minimal|gpu|extras|all] [--dry-run] [--allow-sudo] [--skip-models]
#   --dry-run     print every step and command, change nothing
#   --allow-sudo  run the listed 'sudo apt-get install' itself; without it, sudo commands are only PRINTED for you to run
#   --skip-models do not download models/fonts (run scripts/setup/fetch_models.py later)
# Profiles: minimal = box / CPU-only; gpu = minimal + NVIDIA workstation venvs and models; extras = optional routes; all = everything.
# Never deletes anything. Never stores secrets. Accounts (gh, rclone): docs/setup/ACCOUNTS.md.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROFILE=minimal; DRY=0; SUDO_OK=0; SKIP_MODELS=0
while [ $# -gt 0 ]; do case "$1" in
  --profile) PROFILE="$2"; shift 2;; --profile=*) PROFILE="${1#*=}"; shift;;
  --dry-run) DRY=1; shift;; --allow-sudo) SUDO_OK=1; shift;; --skip-models) SKIP_MODELS=1; shift;;
  -h|--help) sed -n '2,9p' "$0"; exit 0;; *) echo "unknown arg $1" >&2; exit 2;; esac; done
case "$PROFILE" in minimal|gpu|extras|all) ;; *) echo "bad --profile $PROFILE" >&2; exit 2;; esac
VPDATA="${VP_DATA_DIR:-$HOME/.local/share/video-producer}"
PENDING_SUDO=0
step(){ echo; echo "== $*"; }
do_run(){ echo "+ $*"; [ "$DRY" = 1 ] || eval "$@"; }
do_sudo(){ if [ "$DRY" = 1 ]; then echo "+ [sudo, would ask] $*"; elif [ "$SUDO_OK" = 1 ]; then echo "+ [sudo] $*"; eval "sudo $*"; else echo "! needs sudo, NOT run (re-run with --allow-sudo or run it yourself): sudo $*"; PENDING_SUDO=1; fi; }
OS="$(uname -s)"; DISTRO=unknown
if [ -r /etc/os-release ]; then DISTRO="$(. /etc/os-release; echo "${ID:-unknown} ${VERSION_ID:-}")"; fi
want(){ case "$PROFILE" in all) return 0;; minimal) [ "$1" = minimal ];; gpu) [ "$1" = minimal ] || [ "$1" = gpu ];; extras) [ "$1" = extras ];; esac; }

APT_MIN="git curl jq ffmpeg fontconfig fonts-dejavu-core util-linux python3 python3-venv ca-certificates unzip libnss3 libatk-bridge2.0-0 libgbm1 libxkbcommon0 libasound2t64|libasound2"
APT_GPU="lm-sensors power-profiles-daemon"
APT_EXTRAS="sox libsox-fmt-all rubberband-cli bc rclone libcairo2 libpango-1.0-0 libpangocairo-1.0-0 clang libclang-dev pkg-config nasm libavcodec-dev libavformat-dev libavutil-dev libswscale-dev libswresample-dev libavfilter-dev libavdevice-dev libx264-dev"

echo "video-producer bootstrap: profile=$PROFILE dry_run=$DRY os=$OS distro=$DISTRO repo=$REPO"
echo "Plan: 1 OS packages  2 uv + Python  3 core venv  4 GPU venvs (gpu/all)  4b extras venv pkgs  4c isolated clearvoice venv  5 Node 24 + Remotion browser  6 Rust (extras/all)  7 models + fonts  8 doctor"

step "1. OS packages"
pkgs=""; if want minimal; then pkgs="$pkgs $APT_MIN"; fi; if want gpu; then pkgs="$pkgs $APT_GPU"; fi; if want extras; then pkgs="$pkgs $APT_EXTRAS"; fi
if [ "$OS" = Linux ] && command -v apt-get >/dev/null 2>&1; then
  miss=""
  for alt in $pkgs; do ok=0; for p in ${alt//|/ }; do if dpkg -s "$p" >/dev/null 2>&1; then ok=1; break; fi; done
    [ $ok = 1 ] || miss="$miss ${alt%%|*}"; done
  if [ -n "$miss" ]; then do_sudo "apt-get update && sudo apt-get install -y --no-install-recommends$miss"; else echo "all apt packages present"; fi
  if want gpu; then if command -v nvidia-smi >/dev/null 2>&1; then echo "nvidia-smi present"; else echo "! NVIDIA driver missing: on Ubuntu/Mint run 'sudo ubuntu-drivers install' and reboot (not automated: needs a reboot)"; fi; fi
elif [ "$OS" = Darwin ]; then
  echo "macOS: brew install git jq ffmpeg fontconfig uv node@24 (extras: sox rubberband rclone cairo pango llvm pkg-config nasm x264); the gpu profile is NVIDIA/Linux only."
else
  echo "Non-Debian Linux: install the equivalents of:$pkgs (docs/setup/INSTALL.md, 'Other distros')"
fi

step "2. uv and Python"
if command -v uv >/dev/null 2>&1; then echo "$(uv --version)"; else do_run "curl -LsSf https://astral.sh/uv/install.sh | sh"; export PATH="$HOME/.local/bin:$PATH"; fi
pys="3.12"; if want gpu; then pys="3.11 3.12 3.13"; fi
do_run "uv python install $pys"

step "3. core venv (.venv, Python 3.12, pinned by requirements-lock.txt)"
if [ -x "$REPO/.venv/bin/python" ]; then echo ".venv present"; else do_run "uv venv --seed --python 3.12 '$REPO/.venv'"; fi
do_run "uv pip install --python '$REPO/.venv/bin/python' -c '$REPO/requirements-lock.txt' -e '$REPO[test,media]'"

if want gpu; then
  step "4. GPU venvs"
  idx=pypi   # GPU: PyPI torch 2.15.0 wheels carry CUDA 13.2 for the core .venv and the Nano venv (since 2026-12-14)
  if ! command -v nvidia-smi >/dev/null 2>&1; then idx=https://download.pytorch.org/whl/cpu; echo "no nvidia-smi: using CPU torch wheels"; fi
  tidx=""; [ "$idx" = https://download.pytorch.org/whl/cpu ] && tidx="--index-strategy unsafe-best-match --extra-index-url $idx"   # GPU: PyPI torch 2.15.0 wheels carry CUDA 13.2
  do_run "uv pip install --python '$REPO/.venv/bin/python' $tidx torch==2.15.0 torchaudio==2.11.1 torchvision==0.29.2 transformers==5.27.1"
  [ -x "$VPDATA/venvs/dfn3/bin/python" ] || do_run "uv venv --seed --python 3.11 '$VPDATA/venvs/dfn3'"
  do_run "uv pip install --python '$VPDATA/venvs/dfn3/bin/python' --index-strategy unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu -r '$REPO/scripts/setup/requirements/dfn3.txt'"
  [ -d "$VPDATA/src/chatterbox/.git" ] || do_run "git clone https://github.com/resemble-ai/chatterbox '$VPDATA/src/chatterbox'"
  do_run "git -C '$VPDATA/src/chatterbox' checkout --detach ab55923c27757c90cfcc407baa57dc25a7d25217"
  [ -x "$VPDATA/venvs/nano/bin/python" ] || do_run "uv venv --seed --python 3.13 '$VPDATA/venvs/nano'"
  do_run "uv pip install --python '$VPDATA/venvs/nano/bin/python' $tidx -r '$REPO/scripts/setup/requirements/nano.txt'"
  do_run "uv pip install --python '$VPDATA/venvs/nano/bin/python' --no-deps -e '$VPDATA/src/chatterbox'"   # --no-deps: chatterbox pins torch 2.6.0 / transformers 5.2.0 / gradio 6.8.0; nano.txt owns the stack
fi
if want extras; then
  step "4b. extras Python packages (demucs, julius, matplotlib==3.11.2, mediapipe; speechbrain optional)"
  [ -x "$REPO/.venv/bin/python" ] || do_run "uv venv --seed --python 3.12 '$REPO/.venv'"
  do_run "uv pip install --python '$REPO/.venv/bin/python' demucs==4.1.0 julius==0.2.8 matplotlib==3.11.2 'mediapipe>=0.10.14'"
  step "4c. isolated clearvoice venv (clearvoice==0.1.2 conflicts with core numpy/soundfile/opencv-headless lock)"
  [ -x "$VPDATA/venvs/clearvoice/bin/python" ] || do_run "uv venv --seed --python 3.12 '$VPDATA/venvs/clearvoice'"
  do_run "uv pip install --python '$VPDATA/venvs/clearvoice/bin/python' clearvoice==0.1.2"
fi

step "5. Node 24 + Remotion browser"
if command -v node >/dev/null 2>&1; then echo "node $(node -v)"; else echo "! Node missing: install Node 24 LTS (user-local: nvm, see docs/setup/INSTALL.md)"; fi
echo "Remotion is installed per project: cp skills/remotion-vertical-short/templates/package.json <project>/remotion/ && (cd <project>/remotion && npm install && npx remotion browser ensure)"

if want extras; then
  step "6. Rust toolchain (fframes)"
  if command -v cargo >/dev/null 2>&1; then echo "$(cargo --version)"; else do_run "curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal"; fi
  echo "fframes builds need: export BINDGEN_EXTRA_CLANG_ARGS=\"-I\$(gcc -print-file-name=include)\""
fi

step "7. models, binaries, fonts"
py="$REPO/.venv/bin/python"; [ -x "$py" ] || py=python3
if [ "$SKIP_MODELS" = 1 ]; then echo "skipped (--skip-models)"
elif [ "$DRY" = 1 ]; then "$py" "$REPO/scripts/setup/fetch_models.py" --profile "$PROFILE" --dry-run || true
else do_run "'$py' '$REPO/scripts/setup/fetch_models.py' --profile $PROFILE"; fi

step "8. doctor"
if [ "$DRY" = 1 ]; then echo "+ $py scripts/setup/doctor.py --profile $PROFILE"; else "$py" "$REPO/scripts/setup/doctor.py" --profile "$PROFILE" || true; fi
if [ "$PENDING_SUDO" = 1 ]; then echo "NOTE: some steps need sudo and were only printed above."; fi
echo "bootstrap done (profile=$PROFILE dry_run=$DRY)"
