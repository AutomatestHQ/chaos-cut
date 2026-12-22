#!/usr/bin/env bash
# Full-size still with a labelled y-grid (and a light x-grid) so you can MEASURE the eyes-to-mouth band of this take and layout.
# Do not rely on OpenCV CascadeClassifier: many minimal builds do not ship one. Use this grid, or the glasses template in lookaway_detect.py.
# Usage: grid_frame.sh VIDEO TIME OUT.jpg [STEP=100]
set -euo pipefail
IN=${1:?video}; T=${2:?time}; OUT=${3:?out}; STEP=${4:-100}
FONT=${FONT:-/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf}
read -r W H < <(ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=s=x:p=0 "$IN" | tr x ' ')
FILT=$(python3 - "$W" "$H" "$STEP" "$FONT" <<'PY'
import sys
W,H,step = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]); font=sys.argv[4]
parts = [f"drawgrid=width={step}:height={step}:color=yellow@0.45"]
y=0
while y <= H:
    parts.append(f"drawtext=fontfile={font}:fontsize=28:fontcolor=yellow:box=1:boxcolor=black@0.6:x=8:y={max(0,y-2)}:text='y={y}'")
    y += step
print(",".join(parts))
PY
)
ffmpeg -v error -y -ss "$T" -i "$IN" -frames:v 1 -vf "$FILT" -q:v 2 "$OUT"
echo "grid: $OUT (${W}x${H}, step $STEP)"
