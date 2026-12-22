#!/usr/bin/env bash
set -euo pipefail
HS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/house_standards.py"; hs() { python3 "$HS" get "$1"; }   # house numbers: no literal fallback
ALLOW_CPU_FALLBACK=0
PRINT_YTDLP=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --print-ytdlp) PRINT_YTDLP=1; shift ;;
    --allow-cpu-fallback) ALLOW_CPU_FALLBACK=1; shift ;;
    --) shift
        if [[ $# -gt 0 ]]; then echo "ERROR: unexpected argument $1" >&2; exit 2; fi
        break ;;
    -*) echo "ERROR: unknown flag $1" >&2; exit 2 ;;
    *) echo "ERROR: unexpected argument $1" >&2; exit 2 ;;
  esac
done
resolve_ytdlp() {
  if [[ -n "${YTDLP_BIN:-}" && -x "${YTDLP_BIN}" ]]; then
    echo "${YTDLP_BIN}"
  elif [[ -x "$HOME/.local/share/uv-envs/video-ai/bin/yt-dlp" ]]; then
    echo "$HOME/.local/share/uv-envs/video-ai/bin/yt-dlp"
  else
    command -v yt-dlp || true
  fi
}
YTDLP_BIN="$(resolve_ytdlp)"
if [[ "$PRINT_YTDLP" -eq 1 ]]; then
  echo "$YTDLP_BIN"
  exit 0
fi
[[ -x "$YTDLP_BIN" ]] || { echo "ERROR: executable yt-dlp not found" >&2; exit 2; }
ENC_EXTRA=()
[[ "$ALLOW_CPU_FALLBACK" -eq 1 ]] && ENC_EXTRA+=(--allow-cpu-fallback)
if ! FINAL_ENC_LINE="$(python3 "$HS" final-encode-args 30 "${ENC_EXTRA[@]}")"; then
  exit 2
fi
read -r -a VENC <<<"$FINAL_ENC_LINE"
AR_HZ="$(hs qa_thresholds.audio_sample_rate_hz)"
AB_RATE="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import house_standards; print(house_standards.audio_bitrate())' "$(dirname "$HS")")"
mkdir -p shared/brand
"$YTDLP_BIN" -f "bestvideo[ext=mp4]+bestaudio[ext=m4a]/mp4" -o "shared/brand/omg_intro_full.mp4" "https://www.youtube.com/watch?v=cQ9Xeo4ERRQ"
VF_STR="scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,scale=out_color_matrix=bt709:out_range=tv"
ffmpeg -y -ss 6.2 -t 1.95 -i shared/brand/omg_intro_full.mp4 \
  -vf "$VF_STR" \
  "${VENC[@]}" -c:a aac -b:a "$AB_RATE" -ar "$AR_HZ" shared/brand/omg_outro_stinger_9x16.mp4
echo "Ready: shared/brand/omg_outro_stinger_9x16.mp4"
