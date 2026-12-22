#!/usr/bin/env bash
# Remotion-UI Render (house encode.remotion_raw) + single-gen lossless-WAV-to-AAC BT.709 x264 encode (house encode.final) + linear master + output/ Debug Report
HS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../scripts/house_standards.py"; hs() { python3 "$HS" get "$1"; }   # house numbers: no literal fallback
set -euo pipefail

CONFORM_ONLY=0
TOPIC=""
AUDIO_WAV="${AUDIO_WAV:-}"
AUDIO_WAV_EXPLICIT=0
ALLOW_CPU_FALLBACK="${ALLOW_CPU_FALLBACK:-0}"
ALLOW_SWANGLE="${ALLOW_SWANGLE:-0}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --conform-only) CONFORM_ONLY=1; shift ;;
    --audio-wav) AUDIO_WAV="${2:?--audio-wav value}"; AUDIO_WAV_EXPLICIT=1; shift 2 ;;
    --allow-cpu-fallback) ALLOW_CPU_FALLBACK=1; shift ;;
    --allow-swangle) ALLOW_SWANGLE=1; shift ;;
    -*) echo "Unknown flag: $1" >&2; exit 2 ;;
    *) TOPIC="$1"; shift ;;
  esac
done
if [[ -z "${TOPIC}" ]]; then
  echo "Usage: $0 [--conform-only] [--audio-wav PATH] <TopicName>" >&2
  exit 2
fi
if [[ "$AUDIO_WAV_EXPLICIT" -eq 1 && ! -f "$AUDIO_WAV" ]]; then
  echo "03_render_and_qc_sheet: --audio-wav file not found: $AUDIO_WAV" >&2
  exit 2
fi

export PATH="${VP_BIN_DIR:-$HOME/.local/bin}:$PATH"
mkdir -p output work

detect_browser() {
  if [[ -n "${REMOTION_BROWSER_EXECUTABLE:-}" ]]; then
    echo "${REMOTION_BROWSER_EXECUTABLE}"
    return 0
  fi
  if [[ "$(uname -s)" == "Linux" ]]; then
    if [[ -x "/usr/bin/google-chrome" ]]; then
      echo "/usr/bin/google-chrome"
      return 0
    fi
    for cand in google-chrome chromium chromium-browser; do
      if command -v "$cand" >/dev/null 2>&1; then
        command -v "$cand"
        return 0
      fi
    done
  fi
  return 0
}

BROWSER_EXE="$(detect_browser)"
BROWSER_ARGS=()
if [[ -n "$BROWSER_EXE" ]]; then
  BROWSER_ARGS+=(--browser-executable="$BROWSER_EXE")
fi

T0=$(python3 -c 'import time; print(time.monotonic())')
T_RENDER_SEC="0.0"
STRICT_GPU_FLAG=$(python3 "$HS" strict-gpu)
GL_ARG="${REMOTION_GL:-angle-egl}"
if [[ "$CONFORM_ONLY" -eq 0 && -z "${REMOTION_GL:-}" ]]; then
  if ! command -v nvidia-smi >/dev/null 2>&1 || ! nvidia-smi -L >/dev/null 2>&1; then
    if [[ "$ALLOW_SWANGLE" -eq 1 || "$STRICT_GPU_FLAG" -eq 0 ]]; then
      GL_ARG="swangle"
    else
      echo "03_render_and_qc_sheet: NVIDIA GPU unavailable for --gl=angle-egl; refusing silent CPU --gl=swangle fallback" >&2
      exit 2
    fi
  fi
fi
if [[ "$CONFORM_ONLY" -eq 0 ]]; then
  COMPOSITION_ID="${REMOTION_COMPOSITION_ID:-RetroShort}"
  source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/cli_path_guard.sh"
  vp_guard_path "03_render_and_qc_sheet" "composition id" "$COMPOSITION_ID" || exit 2
  TR0=$(python3 -c 'import time; print(time.monotonic())')
  npx remotion render "$COMPOSITION_ID" output/raw_render.mp4 \
    --timeout=90000 --gl="$GL_ARG" "${BROWSER_ARGS[@]}" $(hs encode.remotion_raw.mp4)
  T_RENDER_SEC=$(python3 - "$TR0" <<'PY'
import sys, time
print(round(time.monotonic() - float(sys.argv[1]), 3))
PY
  )
fi

FINAL_OUT="output/retro - ${TOPIC} Short (v1 final).mp4"
TC0=$(python3 -c 'import time; print(time.monotonic())')
VP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# Auto-discover lossless 24-bit PCM master WAV so audio never suffers multi-generation AAC cascading!
if [[ -z "$AUDIO_WAV" ]]; then
  for cand_wav in "public/audio_bus_48k.wav" "public/audio/master_mix_48k.wav" "remotion/public/audio_bus_48k.wav"; do
    if [[ -f "$cand_wav" ]]; then
      AUDIO_WAV="$cand_wav"
      break
    fi
  done
fi

PRE_OUT="work/raw_render.conform.mkv"
CRF_VAL="${CRF:-$(python3 "$VP_ROOT/shared/scripts/house_standards.py" get encode.final.crf)}"
OFPS=$(ffprobe -v error -select_streams v:0 -show_entries stream=r_frame_rate -of csv=p=0 output/raw_render.mp4 | awk -F/ '{printf "%g", $1/($2?$2:1)}')
_enc_flag=()
[[ "$ALLOW_CPU_FALLBACK" -eq 1 ]] && _enc_flag=(--allow-cpu-fallback)
ENC_ARGS_STR=$(python3 "$VP_ROOT/shared/scripts/house_standards.py" final-encode-args "${OFPS:-30}" "${_enc_flag[@]}")
read -r -a VENC_ARGS <<<"$ENC_ARGS_STR"
HWACCEL_ARGS_STR=$(python3 "$VP_ROOT/shared/scripts/house_standards.py" hwaccel-decode-args "${_enc_flag[@]}")
read -r -a HWACCEL_ARGS <<<"$HWACCEL_ARGS_STR"

if [[ -n "$AUDIO_WAV" && -f "$AUDIO_WAV" ]]; then
  AUDIO_SOURCE_MODE="lossless_pcm_wav:${AUDIO_WAV}"
  ffmpeg -y "${HWACCEL_ARGS[@]}" -i output/raw_render.mp4 -i "$AUDIO_WAV" \
    -map 0:v:0 -map 1:a:0 \
    -vf "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p" \
    "${VENC_ARGS[@]}" \
    -c:a pcm_s24le -ar "$(hs qa_thresholds.audio_sample_rate_hz)" \
    "$PRE_OUT"
else
  AUDIO_SOURCE_MODE="remotion_stream_copy"
  ffmpeg -y "${HWACCEL_ARGS[@]}" -i output/raw_render.mp4 \
    -vf "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p" \
    "${VENC_ARGS[@]}" \
    -c:a copy \
    "$PRE_OUT"
fi

bash "$VP_ROOT/skills/loudness-mastering/scripts/master_linear.sh" "$PRE_OUT" "$FINAL_OUT" "output/master_report.txt"
T_CONFORM_SEC=$(python3 - "$TC0" <<'PY'
import sys, time
print(round(time.monotonic() - float(sys.argv[1]), 3))
PY
)

TP0=$(python3 -c 'import time; print(time.monotonic())')
ffprobe -v error -show_format -show_streams "$FINAL_OUT" >/dev/null
EBUR_SUMMARY=$(ffmpeg -i "$FINAL_OUT" -af "ebur128=peak=true" -f null - 2>&1 | tail -n 12 || true)
echo "$EBUR_SUMMARY"
T_PROBE_SEC=$(python3 - "$TP0" <<'PY'
import sys, time
print(round(time.monotonic() - float(sys.argv[1]), 3))
PY
)

# Emit both legacy work telemetry and unified output/*.debug_report.{json,md} for automatic Google Drive upload!
TELEMETRY_JSON="${TELEMETRY_JSON:-output/retro - ${TOPIC} Short (v1 final).telemetry.json}"
DEBUG_REPORT_JSON="${DEBUG_REPORT_JSON:-output/retro - ${TOPIC} Short (v1 final).debug_report.json}"
TOTAL_SEC=$(python3 -c "import sys,time; print(round(time.monotonic()-float(sys.argv[1]),3))" "$T0")

python3 - "$TELEMETRY_JSON" "$CONFORM_ONLY" "$BROWSER_EXE" "$T_RENDER_SEC" "$T_CONFORM_SEC" "$T_PROBE_SEC" "$TOTAL_SEC" "$FINAL_OUT" "$AUDIO_SOURCE_MODE" <<'PY'
import json, sys
from pathlib import Path
out_p = Path(sys.argv[1])
out_p.parent.mkdir(parents=True, exist_ok=True)
payload = {
    "schema": "retro.stage_timing_telemetry.v1",
    "conformOnly": bool(int(sys.argv[2])),
    "browserExecutable": sys.argv[3] or None,
    "remotionRenderSec": float(sys.argv[4]),
    "ffmpegConformSec": float(sys.argv[5]),
    "probeSec": float(sys.argv[6]),
    "totalElapsedSec": float(sys.argv[7]),
    "audioSourceMode": sys.argv[9],
    "finalOutput": sys.argv[8],
}
out_p.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
PY

if [[ "$CONFORM_ONLY" -eq 0 ]]; then
  BROWSER_SETTINGS_JSON=$(python3 -c 'import json,sys; print(json.dumps({"browser": sys.argv[1]}))' "$BROWSER_EXE")
  python3 "$VP_ROOT/shared/scripts/pipeline_telemetry.py" record-stage \
    --report "$DEBUG_REPORT_JSON" --episode "$TOPIC" --final-output "$FINAL_OUT" \
    --stage "remotion_render" --duration-s "$T_RENDER_SEC" --backend "remotion-chromium" \
    --settings-json "$BROWSER_SETTINGS_JSON" >/dev/null
fi
CONFORM_SETTINGS_JSON=$(python3 -c 'import json,sys; print(json.dumps({"crf": int(sys.argv[1]) if sys.argv[1].lstrip("-").isdigit() else float(sys.argv[1]), "audio_source_mode": sys.argv[2]}))' "$CRF_VAL" "$AUDIO_SOURCE_MODE")
CONFORM_ENC_BACKEND="h264_nvenc-single-gen-aac"
if [[ " $ENC_ARGS_STR " == *" libx264 "* ]]; then CONFORM_ENC_BACKEND="libx264-single-gen-aac"; fi
python3 "$VP_ROOT/shared/scripts/pipeline_telemetry.py" record-stage \
  --report "$DEBUG_REPORT_JSON" --episode "$TOPIC" --final-output "$FINAL_OUT" \
  --stage "x264_conform_and_linear_master" --duration-s "$T_CONFORM_SEC" --backend "$CONFORM_ENC_BACKEND" \
  --settings-json "$CONFORM_SETTINGS_JSON" >/dev/null
python3 "$VP_ROOT/shared/scripts/pipeline_telemetry.py" record-stage \
  --report "$DEBUG_REPORT_JSON" --episode "$TOPIC" --final-output "$FINAL_OUT" \
  --stage "ffprobe_and_ebur128_verify" --duration-s "$T_PROBE_SEC" --backend "ffprobe+ebur128" \
  --total-s "$TOTAL_SEC" >/dev/null

echo "Delivered (ffmpeg + Remotion-UI): $FINAL_OUT (debug report: $DEBUG_REPORT_JSON)"
