#!/usr/bin/env bash
# Measure integrated loudness, LRA, true peak and (optionally) the noise floor of any audio/video file. Read-only.
# Usage: measure_loudness.sh FILE [REPORT.txt]
# Prints: I (LUFS), LRA, true peak (dBTP), and the RMS trough (a cheap "is the background bed still there?" check).
set -euo pipefail
usage() { echo "Usage: measure_loudness.sh FILE [REPORT.txt]" >&2; }
case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  --) shift ;;
  -*) echo "measure_loudness: unknown option $1" >&2; usage; exit 2 ;;
esac
[[ $# -ge 1 ]] || { usage; exit 2; }
IN=$1; REP=${2:-}
HERE_ML=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$HERE_ML/../../../shared/scripts/cli_path_guard.sh"
vp_guard_path "measure_loudness" "input" "$IN" || { usage; exit 2; }
[[ -f "$IN" ]] || { echo "measure_loudness: input file not found: $IN" >&2; exit 2; }
if [[ -n "$REP" ]]; then
  vp_guard_path "measure_loudness" "report" "$REP" || { usage; exit 2; }
fi
OUT=$(ffmpeg -hide_banner -nostats -i "$IN" -af ebur128=peak=true -f null - 2>&1 | sed -n '/Summary/,$p' | grep -vE '^\[out|^frame=')
echo "$OUT" | grep -E "I:|LRA:|Peak:"
# "RMS trough" = quietest 50 ms window. Informational only: digital silence prints -inf, so also listen and look at a spectrogram; on the reference voice the cafe bed sat near -24 dBFS before Demucs and near -63 dBFS after.
ffmpeg -hide_banner -nostats -i "$IN" -af astats=length=0.05 -f null - 2>&1 | grep -E "RMS trough dB" | tail -1 || true
[ -n "$REP" ] && { echo "file: $IN"; echo "$OUT"; } > "$REP" || true
