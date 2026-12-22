#!/usr/bin/env bash
# End to end (one-time Vulkan libplacebo x4 prep if art_x4.png missing; CPU rig render): Rhubarb mouth cues -> faster-whisper word times -> mastering (house loudness, no speed change) -> render (tilt motion, auto blinks).
# Usage: make_clip.sh CONFIG_DIR voice.wav "exact spoken text" out.mp4 [expressions.json] [extra render.py args, e.g. --glances ... --glints ...]
# CONFIG_DIR holds: portrait.json, art.jpg (original), art_x4.png (made once by upscale_x4.py), assets/ (made once by prep.py).
# Env: RHUBARB=/path/to/rhubarb (Rhubarb Lip Sync >= 1.14, MIT). Default x4 supersample uses dataset-clean libplacebo Vulkan ewa_lanczos4sharpest (#176).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
CFG="$1"; WAV="$2"; TEXT="$3"; OUT="$4"; shift 4
EXPR="$CFG/expressions.json"
if [[ "${1:-}" == *.json ]]; then EXPR="$1"; shift; fi
RHUBARB="${RHUBARB:-rhubarb}"
[ -f "$CFG/art_x4.png" ] || python3 "$HERE/upscale_x4.py" "$CFG/art.jpg" "$CFG/art_x4.png"
[ -f "$CFG/assets/geom.json" ] || python3 "$HERE/prep.py" "$CFG/portrait.json" "$CFG/art.jpg" "$CFG/assets"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT; echo "$TEXT" > "$TMP/dialog.txt"
ffmpeg -v error -y -i "$WAV" -ac 1 -c:a pcm_s16le "$TMP/in.wav"
"$RHUBARB" -q -f json -d "$TMP/dialog.txt" --extendedShapes GHX -o "$TMP/mouth.json" "$TMP/in.wav"   # non-English: add --recognizer phonetic
python3 "$HERE/words.py" "$TMP/in.wav" "$TMP/words.json"
bash "$HERE/master_audio.sh" "$WAV" "$TMP/master.wav"
python3 "$HERE/render.py" --portrait "$CFG/portrait.json" --orig "$CFG/art.jpg" --src "$CFG/art_x4.png" --assets "$CFG/assets" \
  --wav "$TMP/master.wav" --cues "$TMP/mouth.json" --words "$TMP/words.json" --expr "$EXPR" --out "$OUT" --blinks auto --motion tilt "$@"
cp "$TMP/mouth.json" "${OUT%.mp4}.mouth.json"; cp "$TMP/words.json" "${OUT%.mp4}.words.json"; cp "$TMP/master.wav" "${OUT%.mp4}.master.wav"
echo "QA: python3 $HERE/qa.py $CFG/portrait.json $OUT ${OUT%.mp4}.mouth.json ${OUT%.mp4}.words.json ${OUT%.mp4}.master.wav 0.4 ${OUT%.mp4}-qa"
