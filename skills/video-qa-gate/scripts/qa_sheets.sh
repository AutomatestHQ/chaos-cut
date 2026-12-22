#!/usr/bin/env bash
# QA pack: per-time stills + N-up contact sheets WITH and WITHOUT guides drawn by ffmpeg (no guide PNG needed).
# Usage: [TIMES="0.3 1.0 ..."] [COLS=4] [TOP=180 BOTTOM=420 RIGHT=144 LEFT=64] [FACE_TOP=210 FACE_BOTTOM=860] [FACE_BANDS="t:top:bottom ..."] qa_sheets.sh VIDEO.mp4 OUTDIR
# The face-exclusion band is PER TAKE and PER LAYOUT, not a constant (210-860 is only a chest-up-selfie default on 1080x1920).
# Measure it on a grid-lined still (grid_frame.sh) or a head track, then pass FACE_BANDS="1.0:520:940 5.0:760:1165 8.0:0:0"
# (0:0 = no band: cold open / B-roll / outro). A generic guide PNG or a single FACE_TOP/FACE_BOTTOM on every frame can pass or fail the wrong things.
# Set FACE_TOP=0 and leave FACE_BANDS empty to skip the face sheet.
# Output: OUTDIR/frames/fNN_tT.jpg, contact_sheet_noguide.jpg, contact_sheet_safezone.jpg (red = platform UI), contact_sheet_face_guide.jpg (red + pink measured band).
set -euo pipefail
IN=${1:?video}; Q=${2:?outdir}; mkdir -p "$Q/frames"
TIMES_USER="${TIMES:-}"
FACE_TOP=${FACE_TOP:-210}; FACE_BOTTOM=${FACE_BOTTOM:-860}; FACE_BANDS=${FACE_BANDS:-}
COLS=${COLS:-4}; TOP=${TOP:-180}; BOTTOM=${BOTTOM:-420}; RIGHT=${RIGHT:-144}; LEFT=${LEFT:-0}
FONT=${FONT:-/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf}
read -r W H < <(ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=s=x:p=0 "$IN" | tr x ' ')
if [ -n "$TIMES_USER" ]; then
  TIMES="$TIMES_USER"
else
  DUR=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$IN" | tr -d '\r')
  TIMES=$(python3 - "$DUR" <<'P'
import sys
d = float(sys.argv[1] or 0)
if d >= 23.0:
    print("0.30 1.00 2.60 4.80 7.00 9.20 11.50 13.40 15.20 17.60 20.90 22.60")
else:
    n = 12 if d >= 4.0 else max(4, min(8, int(d * 3) or 4))
    hi = max(0.05, d - 0.08)
    lo = min(0.08, hi * 0.25)
    print(" ".join(f"{lo + (hi - lo) * i / max(1, n - 1):.2f}" for i in range(n)))
P
)
fi
i=0; for t in $TIMES; do i=$((i+1)); ffmpeg -v error -y -ss "$t" -i "$IN" -frames:v 1 -q:v 2 "$Q/frames/f$(printf %02d $i)_t$t.jpg"; done
N=$i; ROWS=$(( (N + COLS - 1) / COLS ))
GUIDE="drawbox=x=0:y=0:w=iw:h=$TOP:color=red@0.35:t=fill,drawbox=x=0:y=ih-$BOTTOM:w=iw:h=$BOTTOM:color=red@0.35:t=fill,drawbox=x=iw-$RIGHT:y=0:w=$RIGHT:h=ih:color=red@0.35:t=fill"
[ "$LEFT" != 0 ] && GUIDE="$GUIDE,drawbox=x=0:y=0:w=$LEFT:h=ih:color=red@0.35:t=fill"
lab="drawtext=fontfile=$FONT:fontsize=40:fontcolor=yellow:box=1:boxcolor=black@0.7:x=10:y=$((H-60)):text"
args=(); j=0
for p in "$Q"/frames/f*.jpg; do args+=(-i "$p"); j=$((j+1)); done
LAYOUT=$(python3 - "$N" "$COLS" "$W" "$H" <<'P'
import sys
n,c,w,h=map(int,sys.argv[1:]); tw=360; th=round(tw*h/w/2)*2
print("|".join(f"{(i%c)*tw}_{(i//c)*th}" for i in range(n)))
P
)
sheet(){ # $1 = output jpg, $2 = ffmpeg filter fragment applied to every frame ("" = none)
  local fc="" ins="" k=0 t
  for p in "$Q"/frames/f*.jpg; do t=$(basename "$p" .jpg | sed 's/.*_t//')
    fc+="[$k:v]${2:+$2,}$lab='t=${t}s',scale=360:-2[a$k];"; ins+="[a$k]"; k=$((k+1)); done
  ffmpeg -v error -y "${args[@]}" -filter_complex "${fc}${ins}xstack=inputs=$N:layout=$LAYOUT[v]" -map "[v]" -frames:v 1 -q:v 3 "$1"; }
band_for(){ # $1=time -> prints top bottom (0 0 = none)
  if [ -n "$FACE_BANDS" ]; then
    local s tt a b
    for s in $FACE_BANDS; do IFS=: read -r tt a b <<<"$s"; [ "$tt" = "$1" ] && { echo "$a $b"; return; }; done
    echo "0 0"
  else
    echo "$FACE_TOP $FACE_BOTTOM"
  fi
}
sheet "$Q/contact_sheet_noguide.jpg" ""
sheet "$Q/contact_sheet_safezone.jpg" "$GUIDE"
if [ "$FACE_TOP" != 0 ] || [ -n "$FACE_BANDS" ]; then
  fc=""; ins=""; k=0
  for p in "$Q"/frames/f*.jpg; do
    t=$(basename "$p" .jpg | sed 's/.*_t//'); read -r ft fb <<<"$(band_for "$t")"
    Z="$GUIDE"
    if [ "$fb" != 0 ]; then
      Z="$Z,drawbox=x=0:y=$ft:w=iw:h=$((fb-ft)):color=magenta@0.18:t=fill,drawbox=x=0:y=$ft:w=iw:h=$((fb-ft)):color=magenta@0.9:t=3"
    fi
    fc+="[$k:v]$Z,$lab='t=${t}s band ${ft}-${fb}',scale=360:-2[a$k];"; ins+="[a$k]"; k=$((k+1))
  done
  ffmpeg -v error -y "${args[@]}" -filter_complex "${fc}${ins}xstack=inputs=$N:layout=$LAYOUT[v]" -map "[v]" -frames:v 1 -q:v 3 "$Q/contact_sheet_face_guide.jpg"
fi
PREVIEW_SRC="$Q/contact_sheet_safezone.jpg"
[ -f "$Q/contact_sheet_face_guide.jpg" ] && PREVIEW_SRC="$Q/contact_sheet_face_guide.jpg"
for qv in 6 8 10 14 18 24; do
  ffmpeg -v error -y -i "$PREVIEW_SRC" -vf "scale=900:-1" -frames:v 1 -q:v "$qv" "$Q/contact_sheet_preview.jpg"
  sz=$(wc -c < "$Q/contact_sheet_preview.jpg")
  [ "$sz" -lt 204800 ] && break
done
if [ "${sz:-204800}" -ge 204800 ]; then
  ffmpeg -v error -y -i "$PREVIEW_SRC" -vf "scale=720:-1" -frames:v 1 -q:v 24 "$Q/contact_sheet_preview.jpg"
  sz=$(wc -c < "$Q/contact_sheet_preview.jpg")
  [ "$sz" -lt 204800 ] || echo "WARN qa_sheets: contact_sheet_preview.jpg size ${sz}B >= 204800B" >&2
fi
echo "done: $N frames, ${COLS}x${ROWS} sheets in $Q"
