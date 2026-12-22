#!/usr/bin/env bash
# Remove a stinger's flat grey/dark plate so it can be laid over your own backdrop with mix-blend-mode: screen (black = transparent under screen).
# Usage: key_stinger.sh IN.mp4 OUT.mp4 [LO=80] [HI=255] [WIDTH=1080] [HEIGHT=1920]
# Levels-stretch on luma: everything <= LO becomes pure black, LO..HI is stretched to 0..255, so the white ring/lockup survives and the grey plate vanishes.
# Pick LO just ABOVE the brightest plate pixel: sample with  ffmpeg -ss 0.7 -i IN -frames:v 1 -vf scale=270:480 f.png  and read corner pixels (the reference plate was grey 31..69 -> LO=80).
# Chroma is untouched (neutral plates stay neutral); for a COLOURED plate use  colorkey=0xRRGGBB:0.18:0.08  then  overlay onto color=black  instead.
# mp4 has no alpha: do not expect transparency outside screen-blend. Audio is dropped (mute stingers in a Short; use your own SFX).
# After keying you MUST still check contrast of the brand text on the new backdrop - see remotion-vertical-short "end card contrast plate".
set -euo pipefail
IN=${1:?in}; OUT=${2:?out}; LO=${3:-80}; HI=${4:-255}; W=${5:-1080}; H=${6:-1920}
ffmpeg -v error -y -i "$IN" -an -vf "scale=${W}:${H}:force_original_aspect_ratio=increase,crop=${W}:${H},lutyuv=y='clip((val-${LO})*255/(${HI}-${LO}),0,255)',format=yuv420p" -c:v libx264 -crf 14 -pix_fmt yuv420p "$OUT"
ffprobe -v error -show_entries stream=width,height,pix_fmt,r_frame_rate,duration -of compact "$OUT"
