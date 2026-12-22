#!/usr/bin/env bash
# 2x zoom crop of a RENDERED frame, to inspect joined Arabic glyphs, the Arabic/Latin boundary gap and baseline, and emphasis colours.
# Usage: caption_crop.sh VIDEO.mp4 TIME OUT.jpg [X=0] [Y=1100] [W=1080] [H=420]   (default window = the caption band of a 1080x1920 frame)
# Always crop from the rendered video, never from HTML/caption source: shaping bugs only show in the render.
set -euo pipefail
IN=${1:?video}; T=${2:?time}; OUT=${3:?out}; X=${4:-0}; Y=${5:-1100}; W=${6:-1080}; H=${7:-420}
ffmpeg -v error -y -ss "$T" -i "$IN" -frames:v 1 -vf "crop=$W:$H:$X:$Y,scale=iw*2:ih*2:flags=neighbor" -q:v 2 "$OUT"
echo "$OUT"
