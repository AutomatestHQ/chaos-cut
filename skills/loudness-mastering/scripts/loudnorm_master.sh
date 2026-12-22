#!/usr/bin/env bash
# Two-pass (measured) loudnorm of the audio track, video stream-copied, AAC at the house bitrate/sample rate, faststart, then an ebur128 report.
# Usage: [FORCE_DYNAMIC=0] loudnorm_master.sh IN.mp4 OUT.mp4 REPORT.txt [TARGET_I=house loudness.integrated_lufs] [TARGET_TP=house loudness.true_peak_max_dbtp]
set -euo pipefail
usage() { echo "Usage: loudnorm_master.sh IN.mp4 OUT.mp4 REPORT.txt [TARGET_I] [TARGET_TP]" >&2; }
case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  --) shift ;;
  -*) echo "loudnorm_master: unknown option $1" >&2; usage; exit 2 ;;
esac
[[ $# -ge 3 ]] || { usage; exit 2; }
IN=$1; OUT=$2; REP=$3
HERE_LM=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$HERE_LM/../../../shared/scripts/cli_path_guard.sh"
vp_guard_io "loudnorm_master" "$IN" "$OUT" "$REP" || { usage; exit 2; }
HS="$HERE_LM/../../../shared/scripts/house_standards.py"; hs() { python3 "$HS" get "$1"; }   # house numbers: no literal fallback
TI=${4:-$(hs loudness.integrated_lufs)}; TTP=${5:-$(hs loudness.true_peak_max_dbtp)}
if [[ -z "$(ffprobe -v error -select_streams a:0 -show_entries stream=codec_type -of csv=p=0 "$IN" || true)" ]]; then
  echo "ERROR: input has no audio stream: $IN" >&2
  exit 2
fi
RAW_ERR=$(ffmpeg -hide_banner -nostats -i "$IN" -af "loudnorm=I=$TI:TP=$TTP:LRA=9:print_format=json" -f null - 2>&1 || true)
J=$(python3 - "$RAW_ERR" <<'PY'
import json, re, sys
txt = sys.argv[1]
matches = re.findall(r"\{\s*\"input_i\"[\s\S]*?\}", txt)
if not matches:
    sys.stderr.write("ERROR: loudnorm pass-1 JSON summary missing from ffmpeg output.\n")
    sys.exit(2)
d = json.loads(matches[-1])
print(json.dumps(d))
PY
)
python3 - "$J" <<'PY'
import json, os, sys
d = json.loads(sys.argv[1])
t = d.get("normalization_type", "")
print("pass1 normalization_type=%s input_i=%s input_tp=%s" % (t, d.get("input_i"), d.get("input_tp")))
if t == "dynamic" and os.environ.get("FORCE_DYNAMIC", "0") != "1":
    sys.stderr.write("FAIL: loudnorm switched to dynamic (input TP + needed gain exceeds the TP target). Cut the PLR or use master_linear.sh (one linear gain + 4x-oversampled limiter). Set FORCE_DYNAMIC=1 to apply anyway.\n")
    sys.exit(2)
PY
MI=$(python3 - "$J" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
print(":".join(f"measured_{k}={d['input_' + k]}" for k in ["i", "tp", "lra", "thresh"]) + f":offset={d['target_offset']}")
PY
)
ffmpeg -v error -y -i "$IN" -c:v copy -af "loudnorm=I=$TI:TP=$TTP:LRA=9:$MI,aresample=$(hs qa_thresholds.audio_sample_rate_hz)" -c:a aac -b:a $(hs encode.final.audio | awk '{print $2}') -ar $(hs qa_thresholds.audio_sample_rate_hz) -movflags +faststart "$OUT"
{ echo "file: $OUT"; echo "pass1: $J"
  ffmpeg -hide_banner -nostats -i "$OUT" -af ebur128=peak=true -f null - 2>&1 | sed -n '/Summary/,$p' | grep -vE '^\[out|^frame='
  ffprobe -v error -show_entries format=duration:stream=codec_name,pix_fmt,width,height,r_frame_rate,sample_rate -of compact "$OUT"; } > "$REP"
grep -E "I:|Peak:|duration" "$REP"
