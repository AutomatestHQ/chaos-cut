#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Replaces non-commercial InsightFace buffalo_l with Apache-2.0 CPU MediaPipe Face Landmarker.
set -euo pipefail

VENV_DIR="${DIGITAL_TWIN_VENV:-$HOME/.local/share/uv-envs/digital-twin}"
MP_MODEL_DIR="${MEDIAPIPE_MODEL_DIR:-$HOME/.local/share/mediapipe/models}"
MP_TASK_URL="https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SWAP_SRC="${SCRIPT_DIR}/mediapipe_insightface_swap.py"
LIVEPORTRAIT_DIR=""
DITTO_DIR=""
CHECK_ONLY=0
KEEP_NC_CACHE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --venv) VENV_DIR="$2"; shift 2 ;;
    --liveportrait) LIVEPORTRAIT_DIR="$2"; shift 2 ;;
    --ditto) DITTO_DIR="$2"; shift 2 ;;
    --check) CHECK_ONLY=1; shift ;;
    --keep-nc-cache) KEEP_NC_CACHE=1; shift ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

PYTHON_BIN="${VENV_DIR}/bin/python"
if [[ "${CHECK_ONLY}" -eq 1 ]]; then
  [[ ! -d "$HOME/.insightface/models/buffalo_l" ]] || { echo "BLOCKED: buffalo_l NC cache present" >&2; exit 2; }
  if [[ -x "${PYTHON_BIN}" ]]; then
    "${PYTHON_BIN}" - <<'PY'
import importlib
import sys

for mod in ("mediapipe", "numpy", "cv2", "insightface"):
    importlib.import_module(mod)
import insightface
if not getattr(insightface, "__spdx_commercial_safe__", False):
    print("BLOCKED: insightface shim is not SPDX commercial-safe", file=sys.stderr)
    sys.exit(2)
PY
  fi
  echo "[ok] Commercial-safe MediaPipe detector check passed."
  exit 0
fi

mkdir -p "${MP_MODEL_DIR}"
if [[ "${KEEP_NC_CACHE}" -eq 0 ]]; then
  python3 - <<'PY'
from pathlib import Path
import shutil

nc_cache = Path.home() / ".insightface" / "models" / "buffalo_l"
if nc_cache.exists():
    shutil.rmtree(nc_cache)
PY
fi

if [[ ! -s "${MP_MODEL_DIR}/face_landmarker.task" ]]; then
  MP_DEST="${MP_MODEL_DIR}/face_landmarker.task" MP_URL="${MP_TASK_URL}" python3 - <<'PY'
import os
import urllib.request

req = urllib.request.Request(
    os.environ["MP_URL"],
    headers={"User-Agent": "Mozilla/5.0 (compatible; ChaosCut/4.0; +https://www.automatest.org/; Apache-2.0)"},
)
with urllib.request.urlopen(req, timeout=60) as resp, open(os.environ["MP_DEST"], "wb") as out_f:
    out_f.write(resp.read())
PY
fi

if [[ -x "${PYTHON_BIN}" ]]; then
  if "${PYTHON_BIN}" -m pip --version >/dev/null 2>&1; then
    "${PYTHON_BIN}" -m pip uninstall -y insightface >/dev/null 2>&1 || true
    "${PYTHON_BIN}" -m pip install --upgrade "mediapipe>=0.10.14"
  elif command -v uv >/dev/null 2>&1; then
    uv pip uninstall --python "${PYTHON_BIN}" insightface >/dev/null 2>&1 || true
    uv pip install --python "${PYTHON_BIN}" --upgrade "mediapipe>=0.10.14"
  else
    echo "ERROR: neither pip nor uv available to install mediapipe into ${VENV_DIR}" >&2
    exit 2
  fi
  SITE_PKG="$("${PYTHON_BIN}" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
  install -m 0644 "${SWAP_SRC}" "${SITE_PKG}/mediapipe_insightface_swap.py"
  mkdir -p "${SITE_PKG}/insightface/app"
  printf '__spdx_commercial_safe__ = True\nfrom mediapipe_insightface_swap import Face, FaceAnalysis, MediaPipeFaceAnalysisDIY\n' > "${SITE_PKG}/insightface/__init__.py"
  printf 'from mediapipe_insightface_swap import Face, FaceAnalysis, MediaPipeFaceAnalysisDIY\n' > "${SITE_PKG}/insightface/app/__init__.py"
  printf 'from mediapipe_insightface_swap import Face\n' > "${SITE_PKG}/insightface/app/common.py"
fi

if [[ -n "${LIVEPORTRAIT_DIR}" && -d "${LIVEPORTRAIT_DIR}/src/utils" ]]; then
  install -m 0644 "${SWAP_SRC}" "${LIVEPORTRAIT_DIR}/src/utils/mediapipe_insightface_swap.py"
  printf 'from .mediapipe_insightface_swap import Face, FaceAnalysisDIY, sort_by_direction\n' > "${LIVEPORTRAIT_DIR}/src/utils/face_analysis_diy.py"
fi
if [[ -n "${DITTO_DIR}" && -d "${DITTO_DIR}" ]]; then
  install -m 0644 "${SWAP_SRC}" "${DITTO_DIR}/mediapipe_insightface_swap.py"
fi
echo "[done] Apache-2.0 CPU MediaPipe swap installed."
