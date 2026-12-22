#!/usr/bin/env bash
# Master a voice wav to the house integrated loudness, true peak <= the house true-peak ceiling (owner decision 2026-12-11, Shorts Director), 48 kHz mono, with NO speed or pitch change (gain + limiter only).
# Usage: master_audio.sh in.wav out48k.wav [target_lufs=house loudness.integrated_lufs]
set -euo pipefail
IN="$1"; OUT="$2"; HS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../../shared/scripts/house_standards.py"; hs() { python3 "$HS" get "$1"; }   # house numbers: no literal fallback
TGT="${3:-$(hs loudness.integrated_lufs)}"; TP_MAX="$(hs loudness.true_peak_max_dbtp)"; TMP="$(mktemp --suffix=.wav)"; trap 'rm -f "$TMP"' EXIT
meas() { ffmpeg -hide_banner -nostats -i "$1" -af ebur128=peak=true -f null - 2>&1 | awk '/^ *I:/{i=$2} /Peak:/{p=$2} END{print i, p}'; }
ffmpeg -v error -y -i "$IN" -ac 1 -af aresample=$(hs qa_thresholds.audio_sample_rate_hz):resampler=soxr -c:a pcm_s16le "$TMP"
read -r I P <<<"$(meas "$TMP")"; G=$(python3 -c "print(round($TGT-($I),2))")
for k in 1 2 3; do
  ffmpeg -v error -y -i "$TMP" -af "volume=${G}dB,alimiter=limit=0.7943:attack=2:release=80:level=0:asc=0" -c:a pcm_s16le "$OUT"
  read -r I P <<<"$(meas "$OUT")"; echo "pass $k: gain ${G} dB -> I=$I LUFS, TP=$P dBTP" >&2
  D=$(python3 -c "print(round($TGT-($I),2))"); G=$(python3 -c "print(round($G+$D,2))")
  python3 -c "import sys; sys.exit(0 if abs($D)<0.25 and $P<=$TP_MAX else 1)" && break
done
