#!/usr/bin/env bash
# Optional 2x2 contact sheet for preview stills (house key qa_review.preview_stills.contact_sheet).
# Usage: preview_sheet.sh OUT_PREFIX STILL1.png STILL2.png ...   -> OUT_PREFIX_01.jpg, _02.jpg ... (four stills per sheet, labelled with the file name)
# One still per layout and beat type, rendered by the real renderer; this only lays them out so one look covers four. It never replaces the per-still overlap and safe-zone checks.
set -euo pipefail
OUT=${1:?OUT_PREFIX}; shift; [ $# -gt 0 ] || { echo "preview_sheet: no stills" >&2; exit 2; }
FONT=${FONT:-/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf}
mkdir -p "$(dirname -- "$OUT")"
read -r W H < <(ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=s=x:p=0 "$1" | tr x ' ')
TW=${TILE_W:-540}; TH=$(( (TW * H / W) / 2 * 2 ))
n=0; sheet=0
while [ $n -lt $# ]; do
  sheet=$((sheet+1)); args=(); fc=""; k=0
  for i in 0 1 2 3; do
    idx=$((n+i+1))
    if [ $idx -le $# ]; then
      f=${!idx}; args+=(-i "$f")
      lab=""; [ -f "$FONT" ] && lab=",drawtext=fontfile=$FONT:fontsize=28:fontcolor=yellow:box=1:boxcolor=black@0.7:x=8:y=8:text='$(basename -- "$f" | sed "s/[':\\]/_/g")'"
      fc+="[$k:v]scale=$TW:$TH:force_original_aspect_ratio=decrease,pad=$TW:$TH:(ow-iw)/2:(oh-ih)/2:black$lab[t$i];"
    else
      args+=(-f lavfi -i "color=c=black:s=${TW}x${TH}:d=1:r=1"); fc+="[$k:v]null[t$i];"
    fi
    k=$((k+1))
  done
  fc+="[t0][t1][t2][t3]xstack=inputs=4:layout=0_0|w0_0|0_h0|w0_h0[o]"
  ffmpeg -v error -y "${args[@]}" -filter_complex "$fc" -map "[o]" -frames:v 1 -update 1 -q:v 2 "$(printf '%s_%02d.jpg' "$OUT" "$sheet")"
  n=$((n+4))
done
echo "preview_sheet: $sheet sheet(s) at ${OUT}_NN.jpg"
