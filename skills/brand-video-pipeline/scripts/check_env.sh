#!/usr/bin/env bash
# Preflight for the whole pipeline: tools, python modules, disk, GPU-sharing reminder. Read-only. Usage: check_env.sh [PROJECT_DIR=.]
P=${1:-.}; ok(){ echo "OK   $1"; }; no(){ echo "MISS $1"; }
for t in ffmpeg ffprobe node npx yt-dlp python3; do command -v $t >/dev/null && ok "$t $($t --version 2>&1 | head -1 | cut -c1-60)" || no "$t"; done
command -v google-chrome >/dev/null || command -v chromium >/dev/null && ok "chrome/chromium (Remotion --browser-executable)" || no "chrome/chromium"
for m in numpy scipy soundfile onnxruntime PIL faster_whisper torch demucs julius; do python3 -c "import $m" 2>/dev/null && ok "py:$m" || no "py:$m (set PYTHONPATH to the project's tools-py if it lives there)"; done
free -g | awk '/Mem:/{print "RAM total " $2 " GB, available " $7 " GB  (free RAM can overstate what a container may use: whisper large-v3 float32 was OOM-killed on the reference box; default to medium)"}'
df -h "$P" | tail -1 | awk '{print "DISK free " $4 " on " $6 "  (<10 GB: do not start new heavy work; keep drafts text-only)"}'
[ -f "$P/brand/brand-kit.json" ] && ok "brand/brand-kit.json" || no "brand/brand-kit.json (copy ../../brand-kit-manifest/templates/brand-kit.example.json and fill it in)"
HERE_CE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [ -f "$HERE_CE/../../../scripts/setup/fetch_models.py" ]; then
  if python3 "$HERE_CE/../../../scripts/setup/fetch_models.py" --verify-only --only fastdvdnet >/dev/null 2>&1; then
    ok "locked-weight:fastdvdnet"
  else
    no "locked-weight:fastdvdnet (auto-fetches at runtime via fetch_models.py --only fastdvdnet unless CHAOSCUT_NO_AUTO_FETCH=1)"
  fi
fi
if [[ "${SKIP_WORKSTATION_PREFLIGHT:-0}" -ne 0 ]]; then
  echo "WARN [NON-DELIVERABLE]: SKIP_WORKSTATION_PREFLIGHT=${SKIP_WORKSTATION_PREFLIGHT} bypassed shared/scripts/workstation_preflight.py (thermal/scheduler preflight skipped)." >&2
elif [ -f "$HERE_CE/../../../shared/scripts/workstation_preflight.py" ]; then
  python3 "$HERE_CE/../../../shared/scripts/workstation_preflight.py" || exit 1
fi
echo "Reminder: shared GPU machines need the owner's yes per named job; stop-and-restore any resident service. Cloud spend (HeyGen etc.) needs an explicit yes."
