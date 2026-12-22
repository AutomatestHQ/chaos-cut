#!/usr/bin/env bash
# Make the "under voice" BGM stem: highpass + 2.4 kHz vocal-pocket dip (or 15 ms lookahead dynamic 1.6-3.4 kHz syllable pocket when --voice-ref VOICE.wav is given),
# then set its integrated loudness with a LINEAR gain (no loudnorm pumping).
# Use the raw BGM only where there is no voice (cold open, outro swell) and crossfade the two sample-aligned stems in the composition.
# Usage: [--voice-ref VOICE.wav] [--] bgm_vocal_pocket.sh BGM_RAW.wav OUT_POCKET.wav [TARGET_LUFS=house bgm.under_voice_lufs] [DIP_DB=-4.5] [HPF_HZ=120]
set -euo pipefail
usage() { echo "Usage: [--voice-ref VOICE.wav] [--] bgm_vocal_pocket.sh BGM_RAW.wav OUT_POCKET.wav [TARGET_LUFS] [DIP_DB=-4.5] [HPF_HZ=120]" >&2; }
VOICE_REF=""
VAD_ARGS=()
while [[ $# -gt 0 ]]; do
  case "${1:-}" in
    --voice-ref) VOICE_REF="${2:?--voice-ref value}"; shift 2 ;;
    --use-silero-vad) VAD_ARGS+=(--use-silero-vad); shift ;;
    --silero-onnx) VAD_ARGS+=(--silero-onnx "${2:?--silero-onnx value}"); shift 2 ;;
    --silero-sha256) VAD_ARGS+=(--silero-sha256 "${2:?--silero-sha256 value}"); shift 2 ;;
    -h|--help) usage; exit 0 ;;
    --) shift; break ;;
    -*) echo "bgm_vocal_pocket: unknown option $1" >&2; usage; exit 2 ;;
    *) break ;;
  esac
done
[[ $# -ge 2 ]] || { usage; exit 2; }
IN=$1; OUT=$2
HERE_BVP=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$HERE_BVP/../../../shared/scripts/cli_path_guard.sh"
vp_guard_io "bgm_vocal_pocket" "$IN" "$OUT" || { usage; exit 2; }
HS="$HERE_BVP/../../../shared/scripts/house_standards.py"; hs() { python3 "$HS" get "$1"; }   # house numbers: no literal fallback
TGT=${3:-$(hs bgm.under_voice_lufs)}; DIP=${4:--4.5}; HPF=${5:-120}

if [[ -z "$VOICE_REF" && ${#VAD_ARGS[@]} -gt 0 ]]; then
  echo "bgm_vocal_pocket: --use-silero-vad / --silero-* require --voice-ref" >&2
  exit 2
fi
if [[ -n "$VOICE_REF" ]]; then
  vp_guard_path "bgm_vocal_pocket" "voice ref" "$VOICE_REF" || { usage; exit 2; }
  python3 "$HERE_BVP/dynamic_vocal_pocket.py" "$IN" "$OUT" --voice-ref "$VOICE_REF" --target-lufs "$TGT" --pocket-db "$DIP" "${VAD_ARGS[@]}"
  ffmpeg -hide_banner -nostats -i "$OUT" -af ebur128=peak=true -f null - 2>&1 | sed -n '/Summary/,$p' | grep -E " I:|Peak:"
  exit 0
fi

EQ="highpass=f=$HPF,equalizer=f=2400:width_type=o:width=1.8:g=$DIP"
L=$(ffmpeg -hide_banner -nostats -i "$IN" -af "$EQ,ebur128=peak=true" -f null - 2>&1 | sed -n '/Summary/,$p' | awk '/ I:/{print $2; exit}')
G=$(python3 -c "print(round($TGT-($L),2))")
ffmpeg -v error -y -i "$IN" -af "$EQ,volume=${G}dB" -ar $(hs qa_thresholds.audio_sample_rate_hz) "$OUT"
echo "pocket stem: eq-only I=$L LUFS, gain ${G} dB -> target $TGT LUFS"
ffmpeg -hide_banner -nostats -i "$OUT" -af ebur128=peak=true -f null - 2>&1 | sed -n '/Summary/,$p' | grep -E " I:|Peak:"
