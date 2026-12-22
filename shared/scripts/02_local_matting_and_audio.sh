#!/usr/bin/env bash
# Formula v4.1.0 - Studio Presenter Voice Isolation, Spectral De-Reverb & Vocal-Pocket BGM + Unified Telemetry
HS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../scripts/house_standards.py"; hs() { python3 "$HS" get "$1"; }   # house numbers: no literal fallback
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RAW_CLIP="${1:?Usage: $0 <raw_presenter.mp4> [bgm_raw.m4a]}"
BGM_RAW="${2:-}"

export PATH="${VP_BIN_DIR:-$HOME/.local/bin}:$PATH"
mkdir -p work/podcast_audio audio output
PYTHON_BIN="${VIDEO_AI_PYTHON:-$(command -v python3)}"
if [[ -x "$HOME/.local/share/uv-envs/video-ai/bin/python" ]]; then
  PYTHON_BIN="$HOME/.local/share/uv-envs/video-ai/bin/python"
fi

TELEM_REPORT="${TELEMETRY_REPORT:-output/episode.debug_report.json}"

"$PYTHON_BIN" "$SCRIPT_DIR/podcast_voice_isolator.py" \
  "$RAW_CLIP" \
  "audio/presenter_voice_natural_studio_14lufs.wav" \
  --workdir "work/podcast_audio" \
  --studio-dereverb \
  --telemetry-report "$TELEM_REPORT"

cp -f "audio/presenter_voice_natural_studio_14lufs.wav" "audio/presenter_voice_podcast_isolated_14lufs.wav"

if [[ -n "$BGM_RAW" && -f "$BGM_RAW" ]]; then
  T_BGM0=$(python3 -c 'import time; print(time.monotonic())')
  BGM_PRE="work/podcast_audio/bgm_eq.wav"
  ffmpeg -y -i "$BGM_RAW" -vn \
    -af "highpass=f=$(hs bgm.highpass_hz),$(hs bgm.vocal_pocket_eq)" \
    -ar $(hs qa_thresholds.audio_sample_rate_hz) -ac 2 -acodec pcm_s24le "$BGM_PRE"
  bash "$SCRIPT_DIR/../../skills/loudness-mastering/scripts/master_linear.sh" \
    "$BGM_PRE" "audio/bgm_vocal_pocket.wav" "work/podcast_audio/bgm_master_report.txt" \
    "$(hs bgm.under_voice_lufs)" "$(hs loudness.limiter_dbfs)"
  T_BGM_SEC=$(python3 -c "import sys,time; print(round(time.monotonic()-float(sys.argv[1]),3))" "$T_BGM0")
  python3 "$SCRIPT_DIR/pipeline_telemetry.py" record-stage \
    --report "$TELEM_REPORT" \
    --stage "bgm_vocal_pocket_master" \
    --duration-s "$T_BGM_SEC" \
    --backend "ffmpeg-vocal-pocket-linear" >/dev/null || true
fi
echo "[ok] Studio Presenter Voice Isolated & De-Reverbed -> audio/presenter_voice_podcast_isolated_14lufs.wav (debug: $TELEM_REPORT)"
