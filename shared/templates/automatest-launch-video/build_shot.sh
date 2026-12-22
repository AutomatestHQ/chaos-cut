#!/usr/bin/env bash
# Build one shot end to end: direct -> MC passes (+ QA passes) -> avatar track -> composite -> mix -> SRT -> QA. The provenance stamp is applied once to the assembled final (RUNBOOK), not per shot.
# Usage: bash build_shot.sh <shot> <avatar_t0> <avatar_t1> <expr.json>   (env from local.env)
# The shot window comes from the shot spec's word cues (director.py); nothing here hard-codes seconds.
# Working folders: shot-work/<shot>/ (director output) and shot-delivery/<shot>/ (renders, mix, QA). Both are ignored by git.
set -euo pipefail
cd "$(dirname "$0")"
if [ -f local.env ]; then set -a; . ./local.env; set +a; fi
SHOT=$1; AT0=$2; AT1=$3; EXPR=$4
RUN=${RUN_WRAPPER:-}          # optional compute wrapper (see RUNBOOK "Compute policy")
WORK=${WORK_DIR:-shot-work}/$SHOT; DELIV=${DELIVER_DIR:-shot-delivery}/$SHOT   # env-configurable; names avoid the box-volatile build/ and out/
mkdir -p "$WORK" "$DELIV"
python3 director.py --spec "shots/$SHOT.json" --words "$WORDS_JSON" --out "$WORK"
read -r T0 T1 DUR <<< "$(python3 -c 'import json, sys; c = json.load(open(sys.argv[1])); print(c["t0"], c["t1"], round(c["t1"] - c["t0"], 6))' "$WORK/cues.json")"
cp "$WORK/cues.json" "mc-launch/src/cues/$SHOT.json"
HALF=$(python3 -c 'import sys; print(round(float(sys.argv[1]) / 2, 3))' "$DUR")
(cd mc-launch && bash render_passes.sh "$SHOT" a back front gfx && CHUNK_SPLIT="$HALF" bash render_passes.sh "$SHOT" b back front)
(P="$PWD/render_presenter.py"; cd "$AVATAR_DIR" && $RUN python3 "$P" --pkg package --wav "$VOICE_WAV" --t0 "$AT0" --t1 "$AT1" --text-from "$WORDS_JSON" --expr "$EXPR" --mouth-timing mouths-integrated/mouth_timing.json --out "render-$SHOT")
$RUN python3 composite.py --back "mc-launch/output/$SHOT-back-a" --front "mc-launch/output/$SHOT-front-a" --layout "$WORK/layout.json" --avatar "$AVATAR_DIR/render-$SHOT/avatar_rgba.mkv" --avatar-t0 "$AT0" --out "$DELIV/video.mp4"
$RUN python3 composite.py --graphics-only --back "mc-launch/output/$SHOT-gfx-a" --front "mc-launch/output/$SHOT-gfx-a" --layout "$WORK/layout.json" --out "$DELIV/gfx.mp4"
[ -f "shots/$SHOT.sfx.json" ] && python3 sfx.py --spec "shots/$SHOT.sfx.json" --dur "$DUR" --out "$DELIV/sfx.wav"
SR=$(python3 ../../scripts/house_standards.py get qa_thresholds.audio_sample_rate_hz)
ffmpeg -v error -y -ss "$T0" -t "$DUR" -i "$VOICE_WAV" -ar "$SR" -ac 2 -c:a pcm_s16le "$DELIV/voice.wav"
if [ -f "$DELIV/sfx.wav" ]; then ffmpeg -v error -y -i "$DELIV/voice.wav" -i "$DELIV/sfx.wav" -filter_complex "[0:a][1:a]amix=inputs=2:normalize=0:duration=first[m]" -map "[m]" -c:a pcm_s16le "$DELIV/mix.wav"; else cp "$DELIV/voice.wav" "$DELIV/mix.wav"; fi
# mux guard: -shortest must never trim the audio. The video must be at least as long as the mix (within half a frame).
VD=$(ffprobe -v error -select_streams v:0 -show_entries stream=duration -of csv=p=0 "$DELIV/video.mp4")
AD=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$DELIV/mix.wav")
python3 -c 'import sys; v, a = float(sys.argv[1]), float(sys.argv[2]); sys.exit(0 if v >= a - 1 / 120 else print("MUX_GUARD: video %.3f s shorter than audio %.3f s; -shortest would trim the audio" % (v, a)) or 4)' "$VD" "$AD"
ffmpeg -v error -y -i "$DELIV/video.mp4" -i "$DELIV/mix.wav" -map 0:v -map 1:a -c:v copy -c:a aac -b:a 320k -shortest -movflags +faststart "$DELIV/$SHOT.mp4"
python3 make_srt.py --words "$WORDS_JSON" --t0 "$T0" --t1 "$T1" --out "$DELIV/$SHOT.en.srt"
set +e
python3 qa_g2.py --video "$DELIV/$SHOT.mp4" --mix "$DELIV/mix.wav" --voice "$DELIV/voice.wav" --source-voice "$DELIV/voice.wav" \
  --layout "$WORK/layout.json" --cues "$WORK/cues.json" --director-report "$WORK/director_report.json" --sfx-spec "shots/$SHOT.sfx.json" \
  --back-a "mc-launch/output/$SHOT-back-a" --back-b "mc-launch/output/$SHOT-back-b" --front-a "mc-launch/output/$SHOT-front-a" --front-b "mc-launch/output/$SHOT-front-b" \
  --back-chunks "mc-launch/output/$SHOT-back-b-chunk0" "mc-launch/output/$SHOT-back-b-chunk1" --front-chunks "mc-launch/output/$SHOT-front-b-chunk0" "mc-launch/output/$SHOT-front-b-chunk1" \
  --gfx "$DELIV/gfx.mp4" \
  --logo mc-launch/src/assets/chaosengine-lockup-dark.svg --logo-sums "$LOGO_SUMS" --licences licences.csv --out "$DELIV/qa" --t0 "$T0"
QA=$?
set -e
echo "BUILD_SHOT_DONE qa_exit=$QA"
exit $QA
