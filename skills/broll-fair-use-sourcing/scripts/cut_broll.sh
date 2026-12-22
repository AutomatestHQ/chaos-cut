#!/usr/bin/env bash
# Cut ONE short, muted, full-quality uncropped B-roll clip (>= 720p, 1080p preferred) from a public video and append a row to the licences log.
# Usage: [--check-hud|--no-check-hud] [--upscale-retro off|auto|pixel|3d|neural-cc0] [--save-ffv1-master PATH] [--allow-game-character-faces] [--allow-cpu-fallback] cut_broll.sh URL START END OUT.mp4 LOG.md "Title as shown on the source" [FPS=30] [GRADE_VF=""]
#   START/END as yt-dlp section syntax, e.g. 1:24 1:27  (keep END-START between 2.0 and 3.0 s; NEVER > 3 s)
# Steps: yt-dlp downloads ONLY the section to a work file (next to OUT, named *.src.mp4: delete it via the delete guard when finished),
#        ffmpeg: audio dropped, full uncropped resolution (>= 720p, or >= 200p only when --upscale-retro != off), optional grade.
# Needs: yt-dlp, ffmpeg. If yt-dlp warns about a missing JS runtime, set YTDLP_EXTRA="--js-runtimes node". Keep the work file out of /tmp and out of dist/build/out/coverage/target/dot-cache folders.
set -euo pipefail
CHECK_HUD="${CHECK_HUD:-1}"
ALLOW_CPU_FALLBACK="${ALLOW_CPU_FALLBACK:-0}"
RETRO_UPSCALE="off"
SAVE_FFV1_MASTER=""
ALLOW_GAME_FACES=0
while [[ $# -gt 0 ]]; do
  case "${1:-}" in
    --crop-bottom-pct)
      echo "cut_broll: B-roll cropping is disabled (broll.allow_cropping=false); pick a cleaner span without cropping" >&2
      exit 2 ;;
    --broll-pos)
      echo "cut_broll: WARNING --broll-pos (${2:?--broll-pos requires a value}) is ignored (broll.fit_mode=contain renders full uncropped frames)" >&2
      shift 2 ;;
    --upscale-retro) RETRO_UPSCALE="${2:?--upscale-retro mode}"; shift 2 ;;
    --save-ffv1-master) SAVE_FFV1_MASTER="${2:?--save-ffv1-master path}"; shift 2 ;;
    --allow-game-character-faces) ALLOW_GAME_FACES=1; shift ;;
    --allow-cpu-fallback) ALLOW_CPU_FALLBACK=1; shift ;;
    --check-hud) CHECK_HUD=1; shift ;;
    --no-check-hud) CHECK_HUD=0; shift ;;
    --) shift; break ;;
    --*) echo "cut_broll: unknown flag $1" >&2; exit 2 ;;
    *) break ;;
  esac
done
URL=${1:?url}; S=${2:?start}; E=${3:?end}; OUT=${4:?out}; LOG=${5:?licences log}; TITLE=${6:?title}
FPS=${7:-30}; GRADE=${8:-}
# Backward compatibility if legacy caller passed PIXEL_W as arg 7 and FPS as arg 8:
if [[ "$FPS" =~ ^[0-9]+$ ]] && [[ "$FPS" -ge 120 ]]; then
  FPS="${8:-30}"; GRADE="${9:-}"
fi
HERE_B=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
HS="$HERE_B/../../../shared/scripts/house_standards.py"
CONFORM_PY="$HERE_B/../../../shared/scripts/broll_fetch/broll_conform.py"
python3 - "$S" "$E" "$HS" "$RETRO_UPSCALE" <<'P'
import json, subprocess, sys
def sec(x):
    p=[float(i) for i in x.split(":")]; return sum(v*60**i for i,v in enumerate(reversed(p)))
d=sec(sys.argv[2])-sec(sys.argv[1])
max_s=float(subprocess.check_output([sys.executable, sys.argv[3], "get", "broll.max_clip_s"], text=True).strip())
if d<=0 or d>max_s: sys.exit(f"clip length {d:.1f}s outside (0, {max_s}]; fair-use rule: short and transformative")
allowed=json.loads(subprocess.check_output([sys.executable, sys.argv[3], "get", "broll.retro_upscale.allowed_modes"], text=True))
mode=sys.argv[4].strip().lower()
if mode not in allowed: sys.exit(f"invalid --upscale-retro mode {sys.argv[4]!r}; expected one of {allowed}")
print(f"clip length {d:.1f}s ok")
P
RETRO_UPSCALE=$(python3 -c 'import sys; print(sys.argv[1].strip().lower())' "$RETRO_UPSCALE")
if [[ "$RETRO_UPSCALE" != "off" && -n "$GRADE" ]]; then
  echo "cut_broll: GRADE_VF is not supported with --upscale-retro ($RETRO_UPSCALE); omit GRADE_VF or post-grade the FFV1 master" >&2
  exit 2
fi
if [[ "$RETRO_UPSCALE" == "off" && -n "$SAVE_FFV1_MASTER" ]]; then
  echo "cut_broll: --save-ffv1-master requires --upscale-retro != off" >&2
  exit 2
fi
MIN_H=$(python3 "$HS" get broll.min_height_px)
PREF_H=$(python3 "$HS" get broll.preferred_height_px)
SRC="${OUT%.mp4}.src.mp4"
if [[ "$RETRO_UPSCALE" != "off" ]]; then
  RETRO_MIN_H=$(python3 "$HS" get broll.retro_upscale.min_src_height_px)
  FMT="bv*[height>=${RETRO_MIN_H}][height<=${PREF_H}][ext=mp4]/bv*[height>=${RETRO_MIN_H}][height<=${PREF_H}]/bv*[height>=${RETRO_MIN_H}]"
else
  FMT="bv*[height>=${MIN_H}][height<=${PREF_H}][ext=mp4]/bv*[height>=${MIN_H}][height<=${PREF_H}]/bv*[height>=${MIN_H}][ext=mp4]/bv*[height>=${MIN_H}]"
fi
yt-dlp -q ${YTDLP_EXTRA:-} --no-playlist --download-sections "*${S}-${E}" --force-keyframes-at-cuts \
  -f "$FMT" \
  -o "$SRC" "$URL"
CH=$(yt-dlp --no-playlist --print channel "$URL" 2>/dev/null | head -1 || true)
if [[ "$RETRO_UPSCALE" != "off" ]]; then
  EXTRA_ARGS=(--upscale-retro "$RETRO_UPSCALE" --fps "$FPS")
  [[ -n "$SAVE_FFV1_MASTER" ]] && EXTRA_ARGS+=(--save-ffv1-master "$SAVE_FFV1_MASTER")
  [[ "$ALLOW_GAME_FACES" -eq 1 ]] && EXTRA_ARGS+=(--allow-game-character-faces)
  [[ "$ALLOW_CPU_FALLBACK" -eq 1 ]] && EXTRA_ARGS+=(--allow-cpu-fallback)
  python3 "$CONFORM_PY" "$SRC" "$OUT" "${EXTRA_ARGS[@]}"
else
  VF="setsar=1,fps=${FPS},scale=out_color_matrix=bt709:out_range=tv:sws_dither=none,format=yuv420p"
  [ -n "$GRADE" ] && VF="${GRADE},${VF}"
  # Conforms with house encode.final caps via final-encode-args (never downscales below source / 720p)
  CPU_ARG=()
  [[ "$ALLOW_CPU_FALLBACK" -eq 1 ]] && CPU_ARG=(--allow-cpu-fallback)
  ENC_ARGS=$(python3 "$HS" final-encode-args "$FPS" "${CPU_ARG[@]}")
  # shellcheck disable=SC2086
  nice -n 10 ffmpeg -nostdin -v error -y -threads 7 -filter_threads 7 -i "$SRC" -an -threads 7 -sws_dither none -vf "$VF" \
    -color_primaries bt709 -color_trc bt709 -colorspace bt709 -color_range tv $ENC_ARGS "$OUT"
fi
if [[ "$CHECK_HUD" -eq 1 ]]; then
  FC_ARGS=(--check-quality --uncropped-hud --check-freeze --json)
  if [[ "$RETRO_UPSCALE" == "off" ]]; then
    FC_ARGS+=(--check-luma)
    FAIL_LABEL="B-roll quality (>= ${MIN_H}p uncropped) / freeze / luma check"
  else
    echo "cut_broll: NOTE skipping full-frame --check-luma on --upscale-retro padded 4:3 output (black pillarboxes lower mean_YAVG)" >&2
    FAIL_LABEL="B-roll quality (retro 1080p padded) / freeze check"
  fi
  python3 "$HERE_B/../../../shared/scripts/broll_fetch/broll_frame_check.py" "$OUT" "${FC_ARGS[@]}" || {
    echo "cut_broll: ${FAIL_LABEL} FAILED for $OUT" >&2
    exit 1
  }
fi
[ -f "$LOG" ] || printf '| File | Source video | Source span | Channel | Use |\n|---|---|---|---|---|\n' > "$LOG"
USE_DESC="muted, commentary context, fair-use excerpt"
if [[ "$RETRO_UPSCALE" != "off" ]]; then
  USE_DESC="${USE_DESC}; retro_upscale=${RETRO_UPSCALE}"
  [[ -n "$SAVE_FFV1_MASTER" ]] && USE_DESC="${USE_DESC}; ffv1_master=${SAVE_FFV1_MASTER}"
  [[ "$ALLOW_GAME_FACES" -eq 1 ]] && USE_DESC="${USE_DESC}; face_firewall_bypassed=true"
fi
printf '| %s | %s ("%s") | %s-%s | %s | %s |\n' "$(basename "$OUT")" "$URL" "$TITLE" "$S" "$E" "${CH:-?}" "$USE_DESC" >> "$LOG"
echo "wrote $OUT; logged to $LOG"
