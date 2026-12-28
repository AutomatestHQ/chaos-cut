#!/usr/bin/env bash
# Build and render one example composition of a motion skill ON THE GPU WORKSTATION, one job at a time through the watcher queue (gpusched).
# Run it on the GPU workstation, from a checkout of video-producer (VP defaults to this script's repo). Logs go to VP/.chaos-engine-state/logs.
#   bash skills/motion-title-openers/scripts/workstation_example_render.sh [--allow-swangle] motion-title-openers HandjetTitleOpenerExample
#   bash skills/motion-title-openers/scripts/workstation_example_render.sh no-source-documentary-broll CameraBoardExample
#   BRAND=automatest bash ...   (brand kit from skills/brand-kit-manifest/templates/brand-kit.<BRAND>.example.json; default retro)
#   bash ... motion-sfx-transitions OpenerWithSfxExample   (needs $WORK/public/sfx/* and $WORK/public/data/sfx_cues.json first)
# Output: $WORK/renders/<Comp>.mp4 and $WORK/renders/<Comp>_mid.png. WORK defaults to ~/retro-motiongen/<skill> (never dist/build/out).
# The checks (opener_lint, opener_frames_check or camera_move_check) are run by the caller on the result.
set -euo pipefail
ALLOW_SWANGLE="${ALLOW_SWANGLE:-0}"
while [[ $# -gt 0 ]]; do
  case "${1:-}" in
    --allow-swangle) ALLOW_SWANGLE=1; shift ;;
    --) shift; break ;;
    -*) echo "workstation_example_render: unknown flag $1" >&2; exit 2 ;;
    *) break ;;
  esac
done
SKILL=${1:?skill folder name}; COMP=${2:?composition id}
VP=${VP:-$(cd "$(dirname "$0")/../../.." && pwd)}
HS="$VP/shared/scripts/house_standards.py"
STRICT_GPU_FLAG=$(python3 "$HS" strict-gpu)
case "${ALLOW_SWANGLE,,}" in
  1|true|yes) ALLOW_SWANGLE_BOOL=1 ;;
  0|false|no|"") ALLOW_SWANGLE_BOOL=0 ;;
  *) echo "workstation_example_render: invalid ALLOW_SWANGLE value (expected 0/1/true/false/yes/no)" >&2; exit 2 ;;
esac
SWANGLE_OPT_IN=0
if [[ "$ALLOW_SWANGLE_BOOL" -eq 1 || "$STRICT_GPU_FLAG" == "0" ]]; then
  SWANGLE_OPT_IN=1
fi
CRF=$(python3 "$HS" get encode.final.crf)
HAS_NVIDIA=0
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
  HAS_NVIDIA=1
fi
if [[ "$HAS_NVIDIA" -eq 1 ]]; then
  GL_FLAG="angle-egl"
elif [[ "$SWANGLE_OPT_IN" -eq 1 ]]; then
  GL_FLAG="swangle"
else
  echo "workstation_example_render: NVIDIA GPU unavailable for --gl=angle-egl; refusing silent CPU --gl=swangle fallback in production (pass --allow-swangle or CHAOSCUT_ALLOW_CPU_TESTS=1)" >&2
  exit 2
fi
WORK=${WORK:-$HOME/retro-motiongen/$SKILL}
LOGD="$VP/.chaos-engine-state/logs"; mkdir -p "$LOGD" "$WORK/src" "$WORK/public/fonts" "$WORK/public/brand" "$WORK/renders"
TPL="$VP/skills/$SKILL/templates"; OPEN="$VP/skills/motion-title-openers/templates"; VS="$VP/skills/remotion-vertical-short/templates"
systemctl --user is-active gpuwatch.service >/dev/null || { echo "gpuwatch.service is not active: stop"; exit 3; }
systemctl --user is-active llama-coder.service >/dev/null 2>&1 && { echo "llama-coder is running: it must stay off"; exit 3; }
BRAND=${BRAND:-retro}; KITF="$VP/skills/brand-kit-manifest/templates/brand-kit.$BRAND.example.json"
cp "$OPEN/brandFont.ts" "$VS/bidiRuns.ts" "$WORK/src/"
case "$SKILL" in motion-title-openers|motion-sfx-transitions) cp "$OPEN/openerMath.ts" "$OPEN/HandjetTitleOpener.tsx" "$WORK/src/";; esac
[ "$SKILL" = motion-sfx-transitions ] && { mkdir -p "$WORK/public/data"; cp "$TPL/SfxTrack.tsx" "$WORK/src/"; cp "$TPL/example/opener_lines.json" "$WORK/public/data/"; }
[ "$SKILL" = no-source-documentary-broll ] && cp "$TPL/cameraMath.ts" "$TPL/CameraBoard.tsx" "$WORK/src/"
cp "$TPL/example/Root.tsx" "$TPL/example/index.ts" "$WORK/src/"
cp "$VS/package.json" "$VS/tsconfig.json" "$VS/remotion.config.ts" "$WORK/"
cp "$KITF" "$WORK/public/brand/brand-kit.json"; cp "$VP/shared/house-standards.json" "$WORK/public/brand/"
python3 -c "import json,sys; [print(r[1]) for r in json.load(open(sys.argv[1]))['fonts']['files']]" "$KITF" | while read -r f; do cp "$VP/shared/fonts/$(basename "$f")" "$WORK/public/fonts/"; done
cd "$WORK"
run() { local n=$1 dev=$2 thr=$3 mem=$4 vram=$5; shift 5
  gpusched run --name "motiongen-$n" --device "$dev" --threads "$thr" --mem "$mem" $([ "$dev" = gpu ] && echo --vram "$vram") --max-wait-s 1800 -- "$@" 2>&1 | tee -a "$LOGD/motiongen-$n.log"; return ${PIPESTATUS[0]}; }
[ -d node_modules ] || run npm cpu 2 1500 0 nice -n 10 npm install --no-audit --no-fund
run tsc cpu 2 1500 0 nice -n 10 npx tsc --noEmit
CHROME=$(command -v google-chrome || command -v chromium || true)
render() { run render gpu 4 3000 1024 nice -n 10 npx remotion render src/index.ts "$COMP" "renders/$COMP.mp4" ${CHROME:+--browser-executable="$CHROME"} --concurrency=${CONC:-2} --codec=h264 --pixel-format=yuv420p --crf="$CRF" "$@"; }
render --gl="$GL_FLAG" || {
  if [[ "$GL_FLAG" == "angle-egl" && "$SWANGLE_OPT_IN" -eq 1 ]]; then
    echo "workstation_example_render: gl=angle-egl failed; explicit swangle opt-in active, retrying --gl=swangle" >&2
    GL_FLAG="swangle"
    render --gl=swangle
  elif [[ "$GL_FLAG" == "angle-egl" ]]; then
    echo "workstation_example_render: render failed with --gl=$GL_FLAG; refusing silent CPU --gl=swangle fallback in production (pass --allow-swangle or CHAOSCUT_ALLOW_CPU_TESTS=1)" >&2
    exit 1
  else
    echo "workstation_example_render: render failed with --gl=$GL_FLAG" >&2
    exit 1
  fi
}
still() { run still gpu 2 2000 512 nice -n 10 npx remotion still src/index.ts "$COMP" "renders/${COMP}_mid.png" --frame=60 ${CHROME:+--browser-executable="$CHROME"} "$@"; }
still --gl="$GL_FLAG" || {
  if [[ "$GL_FLAG" == "angle-egl" && "$SWANGLE_OPT_IN" -eq 1 ]]; then
    echo "workstation_example_render: still gl=angle-egl failed; explicit swangle opt-in active, retrying --gl=swangle" >&2
    GL_FLAG="swangle"
    still --gl=swangle
  elif [[ "$GL_FLAG" == "angle-egl" ]]; then
    echo "workstation_example_render: still render failed with --gl=$GL_FLAG; refusing silent CPU --gl=swangle fallback in production (pass --allow-swangle or CHAOSCUT_ALLOW_CPU_TESTS=1)" >&2
    exit 1
  else
    echo "workstation_example_render: still render failed with --gl=$GL_FLAG" >&2
    exit 1
  fi
}
echo "done: $WORK/renders/$COMP.mp4"
