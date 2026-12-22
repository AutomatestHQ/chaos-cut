#!/usr/bin/env bash
# Linear master that keeps the mixed section balance: measure integrated loudness, apply ONE gain to hit TARGET_I,
# catch the few remaining inter-sample peaks with a 4x-oversampled limiter at LIMIT dBFS, AAC at the house bitrate and sample rate, video stream-copied, then ebur128 report.
# Use this when loudnorm_master.sh exits 2 (normalization_type=dynamic): a two-pass loudnorm would reshape no-voice sections.
# Usage: master_linear.sh IN.mp4 OUT.mp4 REPORT.txt [TARGET_I] [LIMIT_DB]   (defaults: shared/house-standards.json)
# House target (owner decision 2026-12-11): true peak <= the house true-peak ceiling on the final file; the default LIMIT -2.0 dBFS leaves margin.
# Judge the REPORT of the final encoded file. True peaks often come from SFX landing on voice peaks (see peak_windows.sh) — lower those SFX before raising the limiter.
HS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../../shared/scripts/house_standards.py"; hs() { python3 "$HS" get "$1"; }   # house numbers: no literal fallback
set -euo pipefail
usage() {
  echo "Usage: master_linear.sh IN.mp4 OUT.mp4 REPORT.txt [TARGET_I] [LIMIT_DB]" >&2
  echo "   or: master_linear.sh --in IN --out OUT --report REPORT.txt [--target-i TI] [--limit-db LIM]" >&2
}
IN=""; OUT=""; REP=""; TI=""; LIM=""
if [[ "${1:-}" == --* ]]; then
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --in) IN=${2:?--in value}; shift 2 ;;
      --out) OUT=${2:?--out value}; shift 2 ;;
      --report) REP=${2:?--report value}; shift 2 ;;
      --target-i) TI=${2:?--target-i value}; shift 2 ;;
      --limit-db) LIM=${2:?--limit-db value}; shift 2 ;;
      -h|--help) usage; exit 0 ;;
      *) echo "master_linear: unknown option $1" >&2; usage; exit 2 ;;
    esac
  done
else
  IN=${1:-}; OUT=${2:-}; REP=${3:-}; TI=${4:-}; LIM=${5:-}
fi
if [ -z "$IN" ] || [ -z "$OUT" ] || [ -z "$REP" ]; then usage; exit 2; fi
if [[ "$REP" =~ ^-?[0-9]+(\.[0-9]+)?$ || "$REP" == -* ]]; then
  echo "master_linear: invalid REPORT path '$REP' (looks numeric or flag-like; did you omit REPORT.txt?)" >&2
  usage; exit 2
fi
if [ ! -f "$IN" ]; then echo "master_linear: input file not found: $IN" >&2; exit 2; fi
if [ "$IN" = "$OUT" ]; then echo "master_linear: IN and OUT must differ ($IN)" >&2; exit 2; fi
TI=${TI:-$(python3 "$HS" get loudness.integrated_lufs)}
LIM=${LIM:-$(python3 "$HS" get loudness.limiter_dbfs 2>/dev/null || echo -2.0)}
python3 - "$TI" "$LIM" <<'PY' || exit 2
import math, sys
try:
    ti, lim = float(sys.argv[1]), float(sys.argv[2])
except ValueError as e:
    print(f"master_linear: non-numeric TARGET_I/LIMIT_DB: {e}", file=sys.stderr)
    sys.exit(2)
if not (math.isfinite(ti) and -40.0 <= ti <= 0.0):
    print(f"master_linear: TARGET_I={ti} out of bounds [-40, 0]", file=sys.stderr)
    sys.exit(2)
if not (math.isfinite(lim) and -12.0 <= lim <= 0.0):
    print(f"master_linear: LIMIT_DB={lim} out of bounds [-12, 0]", file=sys.stderr)
    sys.exit(2)
PY
mkdir -p "$(dirname "$OUT")" "$(dirname "$REP")"
I=$(ffmpeg -hide_banner -nostats -i "$IN" -af ebur128 -f null - 2>&1 | sed -n '/Summary/,$p' | awk '/ I:/{print $2; exit}')
G=$(python3 -c "print(round($TI-($I),2))"); L=$(python3 -c "print(round(10**($LIM/20),4))")
case "$OUT" in *.wav) ACOD=(-c:a pcm_s24le);; *) ACOD=(-c:v copy -c:a aac -b:a $(hs encode.final.audio | awk '{print $2}') -movflags +faststart);; esac  # WAV in -> WAV out (REVAMP: used by the twin and dub scripts)
ffmpeg -v error -y -i "$IN" -af "volume=${G}dB,aresample=192000,alimiter=limit=$L:attack=1:release=40:level=disabled:asc=1,aresample=$(hs qa_thresholds.audio_sample_rate_hz)" "${ACOD[@]}" -ar $(hs qa_thresholds.audio_sample_rate_hz) "$OUT"
{ echo "file: $OUT"; echo "master: linear gain ${G} dB (input I=$I LUFS), 4x-oversampled limiter at $LIM dBFS, $(case "$OUT" in *.wav) echo "PCM 24-bit WAV";; *) echo "AAC $(hs encode.final.audio | awk '{print $2}')";; esac)"
  ffmpeg -hide_banner -nostats -i "$OUT" -af ebur128=peak=true -f null - 2>&1 | sed -n '/Summary/,$p' | grep -vE '^\[out|^frame='
  ffprobe -v error -show_entries format=duration:stream=codec_name,pix_fmt,width,height,r_frame_rate,sample_rate -of compact "$OUT"; } > "$REP"
grep -E "master:|I:|Peak:" "$REP"
