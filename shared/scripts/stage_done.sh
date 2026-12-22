#!/usr/bin/env bash
# Atomic stage output with a done marker (house key encode.done_marker; agy Retrospective Session rule).
#   stage_done.sh run FINAL.mp4 [--no-audio] -- CMD ARG...   run CMD with every literal {} replaced by FINAL's .part path, then finalize
#   stage_done.sh finalize FINAL.mp4 [--no-audio]            verify NAME.part.EXT, rename it atomically to FINAL, write FINAL.done
#   stage_done.sh check FINAL.mp4                            exit 0 only when FINAL and its .done marker both exist
# The part file lives next to FINAL (same filesystem, so the rename is atomic) and keeps the extension (ffmpeg picks the muxer from it).
# A failed command or a failed ffprobe check leaves the .part for inspection, writes NO marker and NO final. A rerun first drops the old marker.
# Waiting for a job: wait on its PID (`wait PID` or `tail --pid=PID -f /dev/null`), then `check`; never poll with sleep.
set -euo pipefail
mode=${1:?run|finalize|check}; final=${2:?FINAL file}; shift 2
dir=$(dirname -- "$final"); base=$(basename -- "$final"); ext=${base##*.}; stem=${base%.*}
part="$dir/$stem.part.$ext"; marker="$final.done"
need_audio=1
verify(){ # video stream and a duration above zero, plus an audio stream unless --no-audio
  local f=$1 d v a
  [ -s "$f" ] || { echo "stage_done: $f is missing or empty" >&2; return 1; }
  v=$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_type -of csv=p=0 "$f" 2>/dev/null | head -1)
  d=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$f" 2>/dev/null | head -1)
  [ "$v" = video ] || { echo "stage_done: $f has no video stream" >&2; return 1; }
  python3 -c "import sys; sys.exit(0 if float(sys.argv[1]) > 0 else 1)" "${d:-0}" 2>/dev/null || { echo "stage_done: $f has no duration" >&2; return 1; }
  if [ "$need_audio" = 1 ]; then
    a=$(ffprobe -v error -select_streams a:0 -show_entries stream=codec_type -of csv=p=0 "$f" 2>/dev/null | head -1)
    [ "$a" = audio ] || { echo "stage_done: $f has no audio stream (use --no-audio for a silent stage)" >&2; return 1; }
  fi
  echo "$d"
}
finalize(){
  local d; d=$(verify "$part") || return 1
  mv -f -- "$part" "$final"   # same directory, so the rename is atomic
  printf '{"file":"%s","duration_s":%s,"bytes":%s}\n' "$base" "$d" "$(stat -c %s -- "$final")" > "$marker.tmp" && mv -f -- "$marker.tmp" "$marker"
  echo "stage_done: $final done (${d}s)"
}
case "$mode" in
  check) [ -s "$final" ] && [ -f "$marker" ];;
  finalize) [ "${1:-}" = --no-audio ] && need_audio=0; finalize;;
  run)
    [ "${1:-}" = --no-audio ] && { need_audio=0; shift; }
    [ "${1:-}" = -- ] || { echo "usage: stage_done.sh run FINAL [--no-audio] -- CMD..." >&2; exit 2; }
    shift; [ $# -gt 0 ] || { echo "stage_done: no command" >&2; exit 2; }
    rm -f -- "$marker"   # a stale marker must never vouch for a rerun
    cmd=(); for a in "$@"; do cmd+=("${a//\{\}/$part}"); done
    "${cmd[@]}"
    finalize;;
  *) echo "usage: stage_done.sh run|finalize|check FINAL ..." >&2; exit 2;;
esac
