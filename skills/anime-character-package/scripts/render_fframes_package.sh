#!/usr/bin/env bash
# Render one line of a character package at 60 fps through fframes: codegen -> cargo release build -> render -> mux the voice.
#   render_fframes_package.sh PACKAGE TIMELINE.json VOICE.wav OUT.mp4 [--bg plate.png | --bg-color #rrggbb] [--work DIR]
# fframes draws the character only. It never renders text; composite captions and text cards on the result with Remotion or cairo.
# The voice must already be mastered (house keys loudness.integrated_lufs and loudness.true_peak_max_dbtp); it is muxed, not changed.
# The video is NAME.part.mp4 until ffprobe passes, then renamed with a .done marker (shared/scripts/stage_done.sh).
set -euo pipefail
_FFR_ORIG_ARGS=("$@")
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../../.." && pwd)
HS="$repo/shared/scripts/house_standards.py"
ASR=$(python3 "$HS" get qa_thresholds.audio_sample_rate_hz); ABR=$(python3 -c "import sys; sys.path.insert(0, sys.argv[1]); import house_standards; print(house_standards.audio_bitrate())" "$repo/shared/scripts")   # house qa_thresholds.audio_sample_rate_hz, encode.final.audio
pkg=${1:?package dir}; tl=${2:?timeline.json}; wav=${3:?voice.wav}; out=${4:?out.mp4}; shift 4
bg=(); work=""
while [ $# -gt 0 ]; do
  case "$1" in
    --bg) bg=(--bg "$2"); shift 2;;
    --bg-color) bg=(--bg-color "$2"); shift 2;;
    --work) work=$2; shift 2;;
    *) echo "unknown option $1" >&2; exit 2;;
  esac
done
# shellcheck disable=SC1091
source "$repo/shared/scripts/heavy_build_lock.sh"
ce_heavy_build_reexec "$0" "${_FFR_ORIG_ARGS[@]}" || exit 1
name=$(basename "${out%.*}")
work=${work:-$repo/.chaos-engine-state/anime-render/$name}
mkdir -p "$work" "$(dirname "$out")"
# shellcheck disable=SC1091
source "$here/fframes_env.sh"
python3 "$here/codegen_fframes_package.py" --package "$pkg" --timeline "$tl" --crate "$work/crate" "${bg[@]}"
( cd "$work/crate" && nice -n 10 cargo build --release -j "${RAYON_NUM_THREADS}" 2>&1 | tail -n 5 )
nice -n 10 "$CARGO_TARGET_DIR/release/anime_pkg" render -o "$work/video.mp4"
ffmpeg -y -v error -i "$work/video.mp4" -i "$wav" -map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a "$ABR" -ar "$ASR" -shortest -movflags +faststart "${out%.*}.part.${out##*.}"
bash "$repo/shared/scripts/stage_done.sh" finalize "$out"
