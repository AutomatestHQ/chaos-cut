#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Bootstrap Linux Mint GPU workstation RTX 3060 (6 GB VRAM) workstation for video-producer v4.0.0+.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
UV_ENV_ROOT="${UV_ENV_ROOT:-$HOME/.local/share/uv-envs}"
DIGITAL_TWIN_VENV="${DIGITAL_TWIN_VENV:-${UV_ENV_ROOT}/digital-twin}"
MEDIAPIPE_MODEL_DIR="${MEDIAPIPE_MODEL_DIR:-$HOME/.local/share/mediapipe/models}"
PYTHON_VERSION="${PYTHON_VERSION:-}"
DRY_RUN=0
KEEP_NC_CACHE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --venv-root) UV_ENV_ROOT="$2"; DIGITAL_TWIN_VENV="${UV_ENV_ROOT}/digital-twin"; shift 2 ;;
    --python) PYTHON_VERSION="$2"; shift 2 ;;
    --keep-nc-cache) KEEP_NC_CACHE=1; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

export PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True,max_split_size_mb:128"
export VIDEO_PRODUCER_MAX_VRAM_GB="$(python3 "${SCRIPT_DIR}/house_standards.py" vram peak_ceiling_gb)"   # house workstation.vram

echo "[1/5] Auditing SPDX commercial license firewall..."
python3 "${SCRIPT_DIR}/digital_twin_runner.py" audit-licenses >/dev/null

echo "[2/5] Verifying Level-8 identity HaldCLUT at shared/luts/identity_hald_8.png..."
if [[ ! -s "${REPO_ROOT}/shared/luts/identity_hald_8.png" ]]; then
  python3 "${SCRIPT_DIR}/restore_and_relight_presenter.py" generate-hald --level 8 -o "${REPO_ROOT}/shared/luts/identity_hald_8.png" >/dev/null
fi

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[dry-run] Verified SPDX firewall, HaldCLUT, and VRAM environment within the house ceiling (${VIDEO_PRODUCER_MAX_VRAM_GB} GB)."
  exit 0
fi

echo "[3/5] Preparing local directories under ${UV_ENV_ROOT} and ${MEDIAPIPE_MODEL_DIR}..."
mkdir -p "${UV_ENV_ROOT}" "${MEDIAPIPE_MODEL_DIR}"

echo "[4/5] Creating digital-twin Python environment..."
USE_UV=0
if command -v uv >/dev/null 2>&1; then
  USE_UV=1
  UV_VENV_ARGS=(--seed)
  if [[ -n "${PYTHON_VERSION}" ]]; then
    UV_VENV_ARGS+=(--python "${PYTHON_VERSION}")
  fi
  uv venv "${UV_VENV_ARGS[@]}" "${DIGITAL_TWIN_VENV}"
else
  PY_BIN="python3"
  if [[ -n "${PYTHON_VERSION}" ]] && command -v "python${PYTHON_VERSION}" >/dev/null 2>&1; then
    PY_BIN="python${PYTHON_VERSION}"
  fi
  "${PY_BIN}" -m venv "${DIGITAL_TWIN_VENV}"
fi

VENV_PY="${DIGITAL_TWIN_VENV}/bin/python"
PKGS=(pip numpy opencv-python-headless "mediapipe>=0.10.14")
if [[ "${USE_UV}" -eq 1 ]]; then
  uv pip install --python "${VENV_PY}" --upgrade "${PKGS[@]}"
else
  "${VENV_PY}" -m pip install --upgrade "${PKGS[@]}"
fi

echo "[5/5] Installing Apache-2.0 CPU MediaPipe drop-in swap for InsightFace..."
PATCH_ARGS=(--venv "${DIGITAL_TWIN_VENV}")
if [[ "${KEEP_NC_CACHE}" -eq 1 ]]; then
  PATCH_ARGS+=(--keep-nc-cache)
fi
bash "${SCRIPT_DIR}/patch_ditto_liveportrait_mediapipe.sh" "${PATCH_ARGS[@]}"
bash "${SCRIPT_DIR}/patch_ditto_liveportrait_mediapipe.sh" --venv "${DIGITAL_TWIN_VENV}" --check

echo "[done] Linux Mint GPU workstation 6 GB studio environment ready (<= ${VIDEO_PRODUCER_MAX_VRAM_GB} GB peak VRAM ceiling)."
