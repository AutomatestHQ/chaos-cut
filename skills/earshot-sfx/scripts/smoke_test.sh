#!/usr/bin/env bash
# Smoke test for the earshot install: render four Shorts sounds, then check each WAV (house checks + ffmpeg astats). Exit 0 = pass.
#   gpusched submit --name earshot-smoke --device cpu --mem 1500 --threads 2 -- bash skills/earshot-sfx/scripts/smoke_test.sh [PROJECT_DIR]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
HOME_DIR="$HOME/ai/tools/earshot"
[ -n "$(printenv EARSHOT_HOME || true)" ] && HOME_DIR="$(printenv EARSHOT_HOME)"
if [ $# -ge 1 ]; then PROJ="$1"; else PROJ="$HOME_DIR/smoke/project"; fi
PY="$HOME_DIR/venv/bin/python"
[ -x "$PY" ] || PY=python3
mkdir -p "$PROJ"
S="$PY $HERE/earshot_sfx.py"
$S where
$S render --id whoosh1 --sound whoosh/fast --role whoosh --project "$PROJ"
$S render --id click1 --sound click/thock --role ui --project "$PROJ"
$S render --id impact1 --sound boom/short --role impact --project "$PROJ"
$S render --id notify1 --sound notify/pair --role ui --project "$PROJ"
$S check "$PROJ"/public/sfx/*.wav --astats
echo "smoke ok: $PROJ"
