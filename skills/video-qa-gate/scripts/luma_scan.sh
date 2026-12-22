#!/usr/bin/env bash
# Per-frame luma scan: min/avg luma, frames darker than a threshold (black / camera-off / dead frames) and the biggest frame-to-frame jumps (flashes, hard cuts).
# Usage: [--split-panel-floor] luma_scan.sh VIDEO.mp4 [DARK_Y=25] [REPORT.txt]
set -euo pipefail
usage() { echo "Usage: [--split-panel-floor] luma_scan.sh VIDEO.mp4 [DARK_Y=25] [REPORT.txt]" >&2; }
SPLIT_FLOOR=0
while [[ $# -gt 0 ]]; do
  case "${1:-}" in
    --split-panel-floor) SPLIT_FLOOR=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --) shift; break ;;
    -*) echo "luma_scan: unknown option $1" >&2; usage; exit 2 ;;
    *) break ;;
  esac
done
[[ $# -ge 1 ]] || { usage; exit 2; }
F=$1; DARK=${2:-25}; REP=${3:-}
HERE_LS=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$HERE_LS/../../../shared/scripts/cli_path_guard.sh"
vp_guard_path "luma_scan" "video" "$F" || { usage; exit 2; }
[[ -f "$F" ]] || { echo "ERROR: file not found: $F" >&2; exit 2; }
if [[ -n "$REP" ]]; then
  vp_guard_path "luma_scan" "report" "$REP" || { usage; exit 2; }
fi
OUT=$(ffmpeg -v error -i "$F" -vf "signalstats,metadata=mode=print:file=-" -f null - | python3 -c '
import re, sys
dark_thresh = float(sys.argv[1])
split_floor = int(sys.argv[2])
y, y_low, y_high = [], [], []
for line in sys.stdin:
    m = re.search(r"lavfi\.signalstats\.YAVG=([0-9.+-eE]+)", line)
    if m:
        y.append(float(m.group(1)))
    m_lo = re.search(r"lavfi\.signalstats\.YLOW=([0-9.+-eE]+)", line)
    if m_lo:
        y_low.append(float(m_lo.group(1)))
    m_hi = re.search(r"lavfi\.signalstats\.YHIGH=([0-9.+-eE]+)", line)
    if m_hi:
        y_high.append(float(m_hi.group(1)))
if not y:
    sys.stderr.write("ERROR: no video frames decoded for signalstats luma scan\n")
    sys.exit(2)
n = len(y)
mn = min(y)
mean_y = sum(y) / n
fr = y.index(mn)
dark = sum(v < dark_thresh for v in y)
jumps = sorted(((abs(y[i] - y[i - 1]), i) for i in range(1, n)), reverse=True)[:5]
spread = (sum(h - l for h, l in zip(y_high, y_low)) / len(y_high)) if (y_high and len(y_high) == len(y_low)) else 0.0
print(f"frames {n} mean_luma {mean_y:.1f} min_luma {mn:.1f} at_frame {fr} frames_below_{int(dark_thresh) if dark_thresh.is_integer() else dark_thresh} {dark} spread {spread:.1f}")
print("top jumps (delta@frame): " + ", ".join(f"{d:.1f}@{i}" for d, i in jumps))
if split_floor and (mean_y < 45.0 or mn < 38.0 or (y_high and spread < 28.0)):
    sys.stderr.write(f"FAIL split_panel_floor: mean_YAVG={mean_y:.1f} min_YAVG={mn:.1f} spread={spread:.1f}\n")
    sys.exit(1)
' "$DARK" "$SPLIT_FLOOR"
)
echo "$OUT"
if [[ -n "$REP" ]]; then
  echo "$OUT" > "$REP"
fi
