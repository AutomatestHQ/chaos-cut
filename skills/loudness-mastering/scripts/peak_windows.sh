#!/usr/bin/env bash
# Sample-peak of WINDOW-second hops on any audio/video file. Read-only.
# In a voice-led Short the true peak usually comes from SFX (shatter/fanfare/click) landing on a voice peak, not from the music.
# Scan the mix (or an audio-only Remotion wav) BEFORE touching the master; lower those SFX or offset them, then remaster.
# Usage: peak_windows.sh FILE [WINDOW=0.25] [TOP=8] [REPORT.txt]
set -euo pipefail
usage() { echo "Usage: peak_windows.sh FILE [WINDOW=0.25] [TOP=8] [REPORT.txt]" >&2; }
case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  --) shift ;;
  -*) echo "peak_windows: unknown option $1" >&2; usage; exit 2 ;;
esac
[[ $# -ge 1 ]] || { usage; exit 2; }
IN=$1; WIN=${2:-0.25}; TOP=${3:-8}; REP=${4:-}
HERE_PW=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$HERE_PW/../../../shared/scripts/cli_path_guard.sh"
vp_guard_path "peak_windows" "input" "$IN" || { usage; exit 2; }
[[ -f "$IN" ]] || { echo "peak_windows: input file not found: $IN" >&2; exit 2; }
if [[ -n "$REP" ]]; then
  vp_guard_path "peak_windows" "report" "$REP" || { usage; exit 2; }
fi
SR=$(python3 "$(dirname "$0")/../../../shared/scripts/house_standards.py" get qa_thresholds.audio_sample_rate_hz)   # house sample rate
OUT=$(SR="$SR" python3 - "$IN" "$WIN" "$TOP" <<'PY'
import sys, os, subprocess, numpy as np
SR = os.environ["SR"]
path, win, top = sys.argv[1], float(sys.argv[2]), int(sys.argv[3])
raw = subprocess.check_output(["ffmpeg","-v","error","-i",path,"-vn","-ac","1","-ar",SR,"-f","f32le","-"], stderr=subprocess.DEVNULL)
x = np.frombuffer(raw, np.float32)
sr = int(SR); hop = max(1, int(win * sr)); n = len(x) // hop
rows = []
for i in range(n):
    sl = x[i*hop:(i+1)*hop]
    if sl.size: rows.append((i * win, 20*np.log10(max(float(np.max(np.abs(sl))), 1e-12))))
if len(x) > n * hop:
    sl = x[n*hop:]; rows.append((n * win, 20*np.log10(max(float(np.max(np.abs(sl))), 1e-12))))
rows.sort(key=lambda r: -r[1])
print("window=%.2fs samples=%d top_peaks:" % (win, len(x)))
for t, p in rows[:top]:
    print("  t=%6.2fs  peak=%6.1f dBFS" % (t, p))
PY
)
echo "$OUT"
[ -n "$REP" ] && echo "$OUT" > "$REP" || true
