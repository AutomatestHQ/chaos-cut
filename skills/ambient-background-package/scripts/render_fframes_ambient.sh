#!/usr/bin/env bash
# Render an ambient background at 60 fps through fframes: codegen -> cargo release build -> render -> faststart copy (no audio).
#   render_fframes_ambient.sh PACKAGE TIMELINE.json OUT.mp4 [--seconds S] [--work DIR]
# fframes draws the background only. It never renders text; composite captions and text cards on the result with Remotion or cairo.
# The video is NAME.part.mp4 until ffprobe passes, then renamed with a .done marker (shared/scripts/stage_done.sh).
set -euo pipefail
_FFR_ORIG_ARGS=("$@")
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../../.." && pwd)
pkg=${1:?package dir}; tl=${2:?timeline.json}; out=${3:?out.mp4}; shift 3
secs=(); work=""
while [ $# -gt 0 ]; do
  case "$1" in
    --seconds) secs=(--seconds "$2"); shift 2;;
    --work) work=$2; shift 2;;
    *) echo "unknown option $1" >&2; exit 2;;
  esac
done
# shellcheck disable=SC1091
source "$repo/shared/scripts/heavy_build_lock.sh"
ce_heavy_build_reexec "$0" "${_FFR_ORIG_ARGS[@]}" || exit 1
name=$(basename "${out%.*}")
work=${work:-$repo/.chaos-engine-state/ambient-render/$name}
mkdir -p "$work" "$(dirname "$out")"
# shellcheck disable=SC1091
source "$repo/skills/anime-character-package/scripts/fframes_env.sh"
python3 "$here/codegen_fframes_ambient.py" --package "$pkg" --timeline "$tl" --crate "$work/crate" "${secs[@]}"
( cd "$work/crate" && nice -n 10 cargo build --release -j "${RAYON_NUM_THREADS}" 2>&1 | tail -n 5 )
nice -n 10 "$CARGO_TARGET_DIR/release/ambient_pkg" render -o "$work/video.mp4"
ffmpeg -y -v error -i "$work/video.mp4" -c copy -an -movflags +faststart "${out%.*}.part.${out##*.}"
bash "$repo/shared/scripts/stage_done.sh" finalize "$out" --no-audio
