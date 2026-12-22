#!/usr/bin/env bash
# Formula v9.1 Private-Git-First Bootstrap (native ffmpeg + Remotion stack):
# 1) Symlinks the repo skills into local coding agents
# 2) Checks the native stack (ffmpeg, ffprobe, node)
# 3) Installs Python media deps and checks DeepFilterNet / deep-filter fallback without swallowing failures silently
# 4) Verifies local ~/.config/retro/ Google Drive OAuth token
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VIDEO_AI_PY="${VIDEO_AI_PY:-$HOME/.local/share/uv-envs/video-ai/bin/python}"
export PATH="$HOME/.local/bin:$PATH"

bash "$REPO_ROOT/shared/scripts/install_local_skill.sh"
python3 "$REPO_ROOT/shared/scripts/produce_unified_episode.py" doctor

if [[ -x "$VIDEO_AI_PY" ]]; then
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$VIDEO_AI_PY" --quiet nara_wpe clearvoice pymatting soundfile scipy
    if command -v cargo >/dev/null 2>&1; then
      uv pip install --python "$VIDEO_AI_PY" --quiet deepfilternet
    elif ! "$VIDEO_AI_PY" -c "import df" >/dev/null 2>&1; then
      if command -v deep-filter >/dev/null 2>&1; then
        echo "[warn] cargo not found; skipped deepfilternet Python wheel build and verified prebuilt deep-filter CLI at $(command -v deep-filter)" >&2
      else
        echo "ERROR: cargo not found to build deepfilternet wheel and no prebuilt deep-filter binary is available on PATH." >&2
        exit 2
      fi
    fi
  fi
fi

mkdir -p "$HOME/.config/retro" "$HOME/.config/gws"
if [[ -s "$HOME/.config/retro/gdrive_oauth.json" ]]; then
  echo "[ok] Existing Google Drive OAuth token ready at ~/.config/retro/gdrive_oauth.json"
else
  python3 "$REPO_ROOT/shared/scripts/gdrive_episode_lifecycle.py" auth
fi
