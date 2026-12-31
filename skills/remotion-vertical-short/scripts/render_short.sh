#!/usr/bin/env bash
# Render the Remotion composition (raw: house encode.remotion_raw), conform in ONE pass with house encode.final.ffmpeg_args,
# master with master_linear.sh, render the overlay-free CLEAN pass (props {"overlays": false}) the same way, then run qa_gate.sh
# and exit non-zero when the gate FAILs. Every number comes from shared/house-standards.json; a missing key stops the script.
# DRAFT=1 uses house encode.draft (h264_nvenc, or its libx264 fallback) for drafts and QA previews only; finals default to house encode.final (h264_nvenc HQ; libx264 only via explicit --allow-cpu-fallback or CHAOSCUT_ALLOW_CPU_TESTS=1).
# Usage: [--conform-only] [--preflight] [--skip-preflight] [--full-only] [--reuse-cached-passes] [--force-all-passes]
#        [--remotion-dir DIR] [--audio-wav PATH] [--audio-remux] [--layered] [--subtitles-only] [--no-ffmpeg-alpha]
#        [--allow-cpu-fallback] [--allow-swangle] [CQ=house|CRF=house] [MASTER=linear|loudnorm] [DRAFT=0|1] [CONCURRENCY=house] render_short.sh COMP_ID RAW_OUT.mp4 FINAL_OUT.mp4 REPORT.txt [TARGET_I] [TARGET_TP]
# Gate inputs are EXPORTED here, not typed by hand: a third render pass (props {"pass":"alpha"}, or parity-gated FFmpeg alpha_compositor.py)
# draws every presenter shot from its matte with the same PresenterFrame placement = ALPHA_VIDEO in final-frame coords; export_overlays.ts
# writes FINAL.overlays.json / .captions.json / .plan.json / .alpha_timeline.json, and SPLIT_PANEL / SPLIT_BEATS come from the plan.
# Layered rendering (--layered / --subtitles-only):
#   Layer 1 = clean textless base visual (CLEAN_RAW / CLEAN_RENDER)
#   Layer 2 = transparent subtitle/overlay ProRes 4444 alpha layer (pass: "overlays")
#   Layer 3 = independent 24-bit PCM audio master (--audio-wav / --audio-remux, single-gen AAC)
# ONE render at a time: a flock on RENDER_LOCK serialises renders on the shared box (parallel renders crashed Chrome: 'target closed').
# Retry: an OffthreadVideo 'delayRender ... not cleared after 28000ms' on a long A-roll is load, not a broken file -> re-runs once with --timeout=120000 and --concurrency=2.
# Chrome: honors REMOTION_BROWSER_EXECUTABLE; otherwise leaves unset on Linux so Remotion uses its bundled chrome-headless-shell (avoids host Chrome SIGTRAP under --gl=angle-egl).
set -euo pipefail
_RS_ORIG_ARGS=("$@")

CONFORM_ONLY="${CONFORM_ONLY:-0}"
PREFLIGHT_ONLY="${PREFLIGHT_ONLY:-0}"
SKIP_PREFLIGHT="${SKIP_PREFLIGHT:-0}"
AUTO_PREFLIGHT="${AUTO_PREFLIGHT:-1}"
FULL_ONLY="${FULL_ONLY:-0}"
REUSE_CACHED_PASSES="${REUSE_CACHED_PASSES:-0}"
FORCE_ALL_PASSES="${FORCE_ALL_PASSES:-0}"
REMOTION_DIR="${REMOTION_DIR:-remotion}"
AUDIO_WAV="${AUDIO_WAV:-}"
AUDIO_REMUX="${AUDIO_REMUX:-0}"
LAYERED_RENDER="${LAYERED_RENDER:-0}"
SUBTITLES_ONLY="${SUBTITLES_ONLY:-0}"
USE_FFMPEG_ALPHA="${USE_FFMPEG_ALPHA:-1}"
SINGLE_PASS_OVERLAY="${SINGLE_PASS_OVERLAY:-0}"
BASE_PLATE="${BASE_PLATE:-}"
ALLOW_CPU_FALLBACK="${ALLOW_CPU_FALLBACK:-0}"
ALLOW_SWANGLE="${ALLOW_SWANGLE:-0}"

while [[ $# -gt 0 ]]; do
  case "${1:-}" in
    --conform-only) CONFORM_ONLY=1; shift ;;
    --preflight) PREFLIGHT_ONLY=1; shift ;;
    --skip-preflight) SKIP_PREFLIGHT=1; shift ;;
    --full-only) FULL_ONLY=1; shift ;;
    --reuse-cached-passes) REUSE_CACHED_PASSES=1; shift ;;
    --force-all-passes) FORCE_ALL_PASSES=1; shift ;;
    --remotion-dir) REMOTION_DIR="${2:?--remotion-dir value}"; shift 2 ;;
    --audio-wav) AUDIO_WAV="${2:?--audio-wav value}"; shift 2 ;;
    --audio-remux) AUDIO_REMUX=1; shift ;;
    --layered) LAYERED_RENDER=1; shift ;;
    --subtitles-only) SUBTITLES_ONLY=1; LAYERED_RENDER=1; shift ;;
    --no-ffmpeg-alpha) USE_FFMPEG_ALPHA=0; shift ;;
    --single-pass-overlay) SINGLE_PASS_OVERLAY=1; LAYERED_RENDER=1; shift ;;
    --base-plate) BASE_PLATE="${2:?--base-plate value}"; shift 2 ;;
    --allow-cpu-fallback) ALLOW_CPU_FALLBACK=1; shift ;;
    --allow-swangle) ALLOW_SWANGLE=1; shift ;;
    -h|--help)
      echo "Usage: render_short.sh [FLAGS] [--] COMP_ID RAW_OUT.mp4 FINAL_OUT.mp4 REPORT.txt [TARGET_I] [TARGET_TP]" >&2
      exit 0 ;;
    --) shift; break ;;
    --*) echo "render_short: unknown flag $1" >&2; exit 2 ;;
    *) break ;;
  esac
done

HERE=$(cd "$(dirname "$0")" && pwd); HS="$HERE/../../../shared/scripts/house_standards.py"
source "$HERE/../../../shared/scripts/cli_path_guard.sh"
if [[ $# -lt 4 ]]; then
  echo "Usage: render_short.sh [FLAGS] [--] COMP_ID RAW_OUT.mp4 FINAL_OUT.mp4 REPORT.txt [TARGET_I] [TARGET_TP]" >&2
  exit 2
fi
COMP=$1; RAW=$2; FINAL=$3; REP=$4
vp_guard_path "render_short" "composition id" "$COMP" || exit 2
vp_guard_path "render_short" "raw out" "$RAW" || exit 2
vp_guard_path "render_short" "final out" "$FINAL" || exit 2
vp_guard_path "render_short" "report" "$REP" || exit 2
if [[ "$RAW" == "$FINAL" ]]; then
  echo "render_short: RAW_OUT and FINAL_OUT must differ ($RAW)" >&2
  exit 2
fi
source "$HERE/../../../shared/scripts/heavy_build_lock.sh"
ce_heavy_build_reexec "$0" "${_RS_ORIG_ARGS[@]}" || exit 1
if [ -n "${VP_PYTHON:-}" ]; then VP_PY="$VP_PYTHON"
elif [ -x "$HERE/../../../.venv/bin/python3" ]; then VP_PY="$HERE/../../../.venv/bin/python3"
elif [ -n "${HOME:-}" ] && [ -x "$HOME/.local/share/uv-envs/video-ai/bin/python3" ]; then VP_PY="$HOME/.local/share/uv-envs/video-ai/bin/python3"
else VP_PY=$(command -v python3 2>/dev/null || echo python3); fi

abspath() {
  "$VP_PY" -c 'import os,sys; print(os.path.abspath(sys.argv[1]))' "$1"
}
REMOTION_DIR=$(abspath "$REMOTION_DIR")
if [ ! -d "$REMOTION_DIR" ]; then
  echo "render_short: remotion directory not found: $REMOTION_DIR" >&2
  exit 2
fi
EP_ROOT=$(dirname "$REMOTION_DIR")
if [ -f "$HERE/../../../shared/scripts/worktree_symlink_guard.py" ]; then
  "$VP_PY" "$HERE/../../../shared/scripts/worktree_symlink_guard.py" "$EP_ROOT" || exit 2
fi
RAW=$(abspath "$RAW")
FINAL=$(abspath "$FINAL")
REP=$(abspath "$REP")
if [ -n "$AUDIO_WAV" ]; then
  AUDIO_WAV=$(abspath "$AUDIO_WAV")
  if [ ! -f "$AUDIO_WAV" ]; then
    echo "render_short: --audio-wav file not found: $AUDIO_WAV" >&2
    exit 2
  fi
elif [[ "$AUDIO_REMUX" -eq 0 ]]; then
  for _cand_bus in "$REMOTION_DIR/public/audio_bus_48k.wav" "$REMOTION_DIR/public/audio/master_mix_48k.wav"; do
    if [[ -f "$_cand_bus" ]]; then
      AUDIO_WAV=$(abspath "$_cand_bus")
      echo "render_short: auto-discovered lossless PCM audio bus $AUDIO_WAV (single-gen AAC)"
      break
    fi
  done
fi
mkdir -p "$(dirname "$RAW")" "$(dirname "$FINAL")" "$(dirname "$REP")"

hs(){ local v; if ! v=$("$VP_PY" "$HS" get "$1"); then echo "render_short: house key $1 missing" >&2; kill -TERM $$; fi; echo "$v"; }
TI=${5:-$(hs loudness.integrated_lufs)}; TTP=${6:-$(hs loudness.true_peak_max_dbtp)}; LIM=${LIMIT_DB:-$(hs loudness.limiter_dbfs)}
LOUD_DIR="$HERE/../../loudness-mastering/scripts"; MASTER=${MASTER:-linear}; DRAFT=${DRAFT:-0}; CONCURRENCY=${CONCURRENCY:-$(hs encode.remotion_concurrency)}
CRF_EXPLICIT="${CRF:-}"; CQ_EXPLICIT="${CQ:-}"
CRF=${CRF:-$(hs encode.final.crf)}; CQ=${CQ:-$(hs encode.final.cq)}
read -r -a RAW_MP4 <<<"$(hs encode.remotion_raw.mp4)"; read -r -a RAW_MOV <<<"$(hs encode.remotion_raw.mov)"; LOCK=${RENDER_LOCK:-${CHAOSCUT_QUEUE_LOCK_PATH:-$HOME/.cache/chaos-cut/episode_queue.lock}}
STRICT_GPU_FLAG=$("$VP_PY" "$HS" strict-gpu)
CPU_OPT_IN=$(( ALLOW_CPU_FALLBACK == 1 || STRICT_GPU_FLAG == 0 ? 1 : 0 ))
SWANGLE_OPT_IN=$(( ALLOW_SWANGLE == 1 || STRICT_GPU_FLAG == 0 ? 1 : 0 ))

detect_browser() {
  if [[ -n "${REMOTION_BROWSER_EXECUTABLE:-}" ]]; then
    echo "${REMOTION_BROWSER_EXECUTABLE}"
    return 0
  fi
  # Leave empty on Linux so Remotion uses its bundled chrome-headless-shell;
  # newer system Chrome builds can SIGTRAP at Bundling 6% under --gl=angle-egl.
  return 0
}
CHROME="$(detect_browser)"
mkdir -p "$REMOTION_DIR/public/brand" && cp "$HERE/../../../shared/house-standards.json" "$REMOTION_DIR/public/brand/house-standards.json"   # one safe-zone source for theme.ts
if [[ -f "$REMOTION_DIR/public/data/storyboard.json" ]]; then
  "$VP_PY" "$HERE/prepare_broll_frames.py" --remotion-dir "$REMOTION_DIR" || { echo "render_short: B-roll frame cache FAILED" >&2; exit 2; }
fi

# Linux NVIDIA: enforce --gl=angle-egl for hardware rasterization; refuse silent --gl=swangle fallback unless explicitly opted in.
HAS_NVIDIA=0
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
  HAS_NVIDIA=1
fi
GL_FLAG="${REMOTION_GL:-}"
if [[ "$CONFORM_ONLY" -eq 0 && "$AUDIO_REMUX" -eq 0 ]]; then
  if [[ -n "$GL_FLAG" ]]; then
    :
  elif [[ "$HAS_NVIDIA" -eq 1 ]]; then
    GL_FLAG="angle-egl"
  elif [[ "$SWANGLE_OPT_IN" -eq 1 ]]; then
    GL_FLAG="swangle"
  else
    echo "render_short: NVIDIA GPU unavailable for --gl=angle-egl; refusing silent CPU --gl=swangle fallback in production (pass --allow-swangle or CHAOSCUT_ALLOW_CPU_TESTS=1)" >&2
    exit 2
  fi
fi
# Scratch is allocated only after the strict GPU refusal, so a missing GPU still exits 2
# even when the episode directory lives under /tmp.
if [ -z "${TMPDIR:-}" ]; then
  TMPDIR="$("$VP_PY" "$HERE/../../../shared/scripts/render_scratch.py" default-tmpdir --episode-dir "$EP_ROOT")"
  export TMPDIR
  mkdir -p "$TMPDIR"
fi
case "$TMPDIR" in
  /|/tmp|/tmp/*)
    if [[ "${CHAOSCUT_ALLOW_CPU_TESTS:-0}" != "1" ]]; then
      echo "render_short: refusing root-disk scratch TMPDIR=$TMPDIR; set CHAOSCUT_SCRATCH_DIR on the data drive" >&2
      exit 2
    fi
    ;;
esac
"$VP_PY" "$HERE/../../../shared/scripts/render_scratch.py" guard --episode-dir "$EP_ROOT" --scratch "$TMPDIR" || exit $?
render(){
  local out=$1; shift
  mkdir -p "$(dirname "$out")"
  (
    cd "$REMOTION_DIR" && npx remotion render src/index.ts "$COMP" "$out" \
      --timeout=90000 \
      ${CHROME:+--browser-executable="$CHROME"} \
      $(case "$out" in *.mov) echo "${RAW_MOV[@]}";; *) echo "${RAW_MP4[@]}";; esac) \
      --concurrency="$CONCURRENCY" ${GL_FLAG:+--gl="$GL_FLAG"} "$@"
  ) || {
    if [[ "${GL_FLAG:-}" == "angle-egl" && "$SWANGLE_OPT_IN" -eq 1 ]]; then
      echo "render_short: gl=angle-egl failed; explicit swangle opt-in active, retrying --gl=swangle" >&2
      GL_FLAG="swangle"
      (
        cd "$REMOTION_DIR" && npx remotion render src/index.ts "$COMP" "$out" \
          --timeout=90000 \
          ${CHROME:+--browser-executable="$CHROME"} \
          $(case "$out" in *.mov) echo "${RAW_MOV[@]}";; *) echo "${RAW_MP4[@]}";; esac) \
          --concurrency="$CONCURRENCY" --gl="swangle" "$@"
      )
    else
      echo "render_short: Remotion render failed with --gl=${GL_FLAG:-default}; refusing silent CPU --gl=swangle fallback in production (pass --allow-swangle or CHAOSCUT_ALLOW_CPU_TESTS=1)" >&2
      return 1
    fi
  }
}

PREFLIGHT_DIR="${FINAL%.mp4}.preflight"
PREFLIGHT_EXTRA_ARGS=()
[[ "$ALLOW_SWANGLE" -eq 1 ]] && PREFLIGHT_EXTRA_ARGS+=(--allow-swangle)
[[ "$ALLOW_CPU_FALLBACK" -eq 1 ]] && PREFLIGHT_EXTRA_ARGS+=(--allow-cpu-fallback)
# Layout solver must see the head envelope. MATTE_FACE_BOXES stays the inset YuNet file for the matte flicker gate.
if [[ -n "${LAYOUT_FACE_BOXES:-}" ]]; then
  [[ -f "$LAYOUT_FACE_BOXES" ]] || { echo "render_short: LAYOUT_FACE_BOXES missing: $LAYOUT_FACE_BOXES" >&2; exit 2; }
  PREFLIGHT_EXTRA_ARGS+=(--face-boxes "$LAYOUT_FACE_BOXES")
fi
if [[ "$PREFLIGHT_ONLY" -eq 1 ]]; then
  "$VP_PY" "$HERE/../../../shared/scripts/workstation_preflight.py" || exit 1
  mkdir -p "$PREFLIGHT_DIR"
  set +e
  "$VP_PY" "$HERE/../../video-qa-gate/scripts/preflight_render.py" --remotion-dir "$REMOTION_DIR" --comp "$COMP" --out-dir "$PREFLIGHT_DIR" "${PREFLIGHT_EXTRA_ARGS[@]}" --json | tee "$PREFLIGHT_DIR/preflight_report.json"
  _PF_RC=${PIPESTATUS[0]}
  set -e
  exit "$_PF_RC"
fi
if [[ ( "$SKIP_PREFLIGHT" -eq 1 || "$AUTO_PREFLIGHT" -eq 0 ) && "$AUDIO_REMUX" -eq 0 && "$CONFORM_ONLY" -eq 0 ]]; then
  _SKIP_REASON="SKIP_PREFLIGHT=1"
  [[ "$SKIP_PREFLIGHT" -eq 0 && "$AUTO_PREFLIGHT" -eq 0 ]] && _SKIP_REASON="AUTO_PREFLIGHT=0"
  echo "WARNING render_short: ${_SKIP_REASON} active -- output is NON-DELIVERABLE (writing ${FINAL}.preflight_skipped.json)" >&2
  mkdir -p "$(dirname "$FINAL")"
  "$VP_PY" -c 'import json, os, sys; print(json.dumps({"non_deliverable": True, "reason": sys.argv[1], "final": os.path.basename(sys.argv[2])}))' "$_SKIP_REASON" "$FINAL" > "${FINAL}.preflight_skipped.json"
fi
if [[ "$AUDIO_REMUX" -eq 0 && "$CONFORM_ONLY" -eq 0 && "$SKIP_PREFLIGHT" -eq 0 ]]; then
  # E8: TMPDIR must stay on ext4/tmpfs (NTFS/fuseblk breaks headless Chrome sockets/locks)
  if [ -n "${TMPDIR:-}" ] && command -v df >/dev/null 2>&1; then
    _TMP_FSTYPE=$(df -T "$TMPDIR" 2>/dev/null | awk 'NR==2{print tolower($2)}')
    case "${_TMP_FSTYPE:-}" in
      ntfs|ntfs3|fuseblk|vfat|exfat)
        echo "render_short: FAIL — TMPDIR ($TMPDIR) is on non-POSIX filesystem '$_TMP_FSTYPE' (breaks headless Chrome). Point TMPDIR to ext4/tmpfs." >&2
        exit 2
        ;;
    esac
  fi
  PACK_CHECK_SCRIPT="$HERE/../../episode-pack-contract/scripts/pack_check.py"
  if [[ "${PACK_CHECK_DISABLE:-0}" -ne 0 ]]; then
    echo "WARNING render_short: PACK_CHECK_DISABLE=1 -- episode-pack-contract check skipped; output is NON-DELIVERABLE" >&2
    mkdir -p "$(dirname "$FINAL")"
    _PC_REASON="PACK_CHECK_DISABLE=1"
    [[ "$AUTO_PREFLIGHT" -eq 0 ]] && _PC_REASON="AUTO_PREFLIGHT=0;PACK_CHECK_DISABLE=1"
    "$VP_PY" -c 'import json, os, sys; print(json.dumps({"non_deliverable": True, "reason": sys.argv[1], "final": os.path.basename(sys.argv[2])}))' "$_PC_REASON" "$FINAL" > "${FINAL}.preflight_skipped.json"
  fi
  if [[ -f "$PACK_CHECK_SCRIPT" && -d "$EP_ROOT" && "${PACK_CHECK_DISABLE:-0}" -eq 0 ]]; then
    "$VP_PY" "$PACK_CHECK_SCRIPT" --pack-dir "$EP_ROOT" --stage pre-render --generate || {
      echo "render_short: episode-pack-contract pack_check FAILED; generate or supply missing pack inputs before render" >&2
      exit 2
    }
  fi
  "$VP_PY" "$HERE/../../../shared/scripts/workstation_preflight.py" || {
    echo "render_short: workstation thermal/scheduler preflight FAILED; fix before running render" >&2
    exit 1
  }
  PLAN_CHECK_PATH="${PLAN_YAML:-$EP_ROOT/plan/plan.yaml}"
  LOGO_REG_PATH="$HERE/../../../shared/brand-logos/registry.json"
  LOGO_AUTH_SCRIPT="$HERE/../../brand-kit-manifest/scripts/brand_logo_authenticity_check.py"
  if [[ -f "$PLAN_CHECK_PATH" && -f "$LOGO_REG_PATH" && -f "$LOGO_AUTH_SCRIPT" ]]; then
    "$VP_PY" "$LOGO_AUTH_SCRIPT" --registry "$LOGO_REG_PATH" --pack-dir "$EP_ROOT" --plan "$PLAN_CHECK_PATH" || {
      echo "render_short: official brand logo authenticity check FAILED; fix stand-ins/placeholders before render" >&2
      exit 2
    }
  else
    _logo_skip_missing=()
    [[ -f "$PLAN_CHECK_PATH" ]] || _logo_skip_missing+=("plan=$PLAN_CHECK_PATH")
    [[ -f "$LOGO_REG_PATH" ]] || _logo_skip_missing+=("registry=$LOGO_REG_PATH")
    [[ -f "$LOGO_AUTH_SCRIPT" ]] || _logo_skip_missing+=("script=$LOGO_AUTH_SCRIPT")
    _logo_waiver=""
    if [[ -f "$PLAN_CHECK_PATH" ]]; then
      _logo_waiver=$("$VP_PY" -c 'import sys, yaml
d = yaml.safe_load(open(sys.argv[1], encoding="utf-8")) or {}
w = (d.get("waivers") or {}).get("brand_logo_authenticity") if isinstance(d, dict) else None
r = w.get("reason") if isinstance(w, dict) else None
print(r.strip() if isinstance(r, str) and r.strip() else "")' "$PLAN_CHECK_PATH" 2>/dev/null || true)
    fi
    if [[ -n "$_logo_waiver" ]]; then
      echo "WAIVED render_short: brand_logo_authenticity ($_logo_waiver)"
    else
      echo "FAIL render_short: official brand logo authenticity check cannot run (missing ${_logo_skip_missing[*]}); generate missing inputs or declare waivers.brand_logo_authenticity.reason in plan" >&2
      exit 2
    fi
  fi
fi
if [[ "$AUDIO_REMUX" -eq 0 && "$CONFORM_ONLY" -eq 0 && "$AUTO_PREFLIGHT" -eq 1 && "$SKIP_PREFLIGHT" -eq 0 ]]; then
  mkdir -p "$PREFLIGHT_DIR"
  set +e
  "$VP_PY" "$HERE/../../video-qa-gate/scripts/preflight_render.py" --remotion-dir "$REMOTION_DIR" --comp "$COMP" --out-dir "$PREFLIGHT_DIR" "${PREFLIGHT_EXTRA_ARGS[@]}" --json | tee "$PREFLIGHT_DIR/preflight_report.json"
  PREFLIGHT_RC=${PIPESTATUS[0]}
  set -e
  if [[ "$PREFLIGHT_RC" -ne 0 ]]; then
    echo "render_short: shift-left preflight FAILED; fix before running Pass 1" >&2
    exit 1
  fi
  if [[ "${PACK_CHECK_DISABLE:-0}" -eq 0 ]]; then
    [[ -f "${FINAL}.preflight_skipped.json" ]] && "$VP_PY" -c "import pathlib,sys; pathlib.Path(sys.argv[1]).unlink(missing_ok=True)" "${FINAL}.preflight_skipped.json"
  else
    echo "render_short: PACK_CHECK_DISABLE=1 -- keeping non-deliverable taint marker ${FINAL}.preflight_skipped.json" >&2
  fi
fi

T0=$("$VP_PY" -c 'import time; print(time.monotonic())')
T_RENDER_SEC="0.0"
PASS_FULL_STATUS="skipped"
PASS_CLEAN_STATUS="skipped"
PASS_ALPHA_STATUS="skipped"
PASS_OVERLAY_STATUS="skipped"
CLEAN_RAW="${RAW%.*}.clean.${RAW##*.}"   # Layer 1: clean textless base visual pass
CLEAN_RENDER="${FINAL%.mp4}.clean.mp4"
ALPHA_RAW="${RAW%.*}.alpha.${RAW##*.}"   # presenter alpha in final-frame coords for face keep-out / framing / split-headroom gates
OVERLAY_RAW="${RAW%.*}.overlays.mov"    # Layer 2: transparent ProRes 4444 subtitle/overlay alpha layer
PASS_CACHE="$HERE/pass_cache.py"

# Export geometry & alpha_timeline early so FFmpeg alpha_compositor can run immediately
EXP="$REMOTION_DIR/src/export_overlays.ts"; [ -f "$EXP" ] || EXP="$HERE/../templates/export_overlays.ts"
EXP_ARGS=()
[[ "$SUBTITLES_ONLY" -eq 1 ]] && EXP_ARGS+=(--subtitles-only)
node --experimental-strip-types "$EXP" "$REMOTION_DIR" "${FINAL%.mp4}" "${EXP_ARGS[@]}" || { echo "render_short: export_overlays failed; the gate cannot check face keep-out, captions or the plan" >&2; exit 2; }
if [[ "$AUDIO_REMUX" -eq 0 && "$CONFORM_ONLY" -eq 0 && "$SUBTITLES_ONLY" -eq 0 && "$SKIP_PREFLIGHT" -eq 0 ]]; then
  _PRE_PLAN="${FINAL%.mp4}.plan.json"
  _PRE_OV="${FINAL%.mp4}.overlays.json"
  _PRE_KIT="$REMOTION_DIR/public/brand/brand-kit.json"
  if [[ ! -f "$_PRE_KIT" ]]; then
    echo "render_short: brand kit is missing: $_PRE_KIT" >&2
    exit 1
  fi
  _PRE_KIT_ARGS=(--brand-kit "$_PRE_KIT")
  "$VP_PY" "$HERE/../../video-qa-gate/scripts/end_card_check.py" "$_PRE_PLAN" --short || { echo "render_short: pre-render end_card_check FAILED" >&2; exit 1; }
  "$VP_PY" "$HERE/../../video-qa-gate/scripts/sprite_motion_check.py" "$_PRE_PLAN" "${_PRE_KIT_ARGS[@]}" --public-dir "$REMOTION_DIR/public" || { echo "render_short: pre-render sprite_motion_check FAILED" >&2; exit 1; }
  "$VP_PY" "$HERE/../../video-qa-gate/scripts/motion_density_check.py" "$_PRE_PLAN" --overlays "$_PRE_OV" "${_PRE_KIT_ARGS[@]}" --profile short || { echo "render_short: pre-render motion_density_check FAILED" >&2; exit 1; }
  _PRE_SB="$REMOTION_DIR/public/data/storyboard.json"
  _PRE_WORDS="$REMOTION_DIR/public/data/words.json"
  _PRE_REG="${FINAL%.mp4}.text_regions.json"
  _PLAN_GATE_ARGS=(--plan "$_PRE_PLAN" --overlays "$_PRE_OV" --profile short --root "$HERE/../../.." --render-short-export)
  [[ -f "$_PRE_KIT" ]] && _PLAN_GATE_ARGS+=(--brand-kit "$_PRE_KIT")
  [[ -f "$_PRE_SB" ]] && _PLAN_GATE_ARGS+=(--storyboard "$_PRE_SB")
  [[ -f "$_PRE_WORDS" ]] && _PLAN_GATE_ARGS+=(--words "$_PRE_WORDS")
  [[ -f "$_PRE_REG" ]] && _PLAN_GATE_ARGS+=(--text-regions "$_PRE_REG")
  set +e
  _PLAN_GATE_ARGS+=(--stamp "${FINAL%.mp4}.plan_gate.stamp.json")
  if [ -f "${FINAL%.mp4}.plan_gate.stamp.json" ]; then
    if ! "$VP_PY" "$HERE/../../video-qa-gate/scripts/plan_gate.py" --check-stamp "${FINAL%.mp4}.plan_gate.stamp.json" --plan "$_PRE_PLAN" ${_PRE_SB:+--storyboard "$_PRE_SB"}; then
      echo "render_short: plan gate stamp is stale; re-running plan checks before Pass 1" >&2
    fi
  fi
  "$VP_PY" "$HERE/../../video-qa-gate/scripts/plan_gate.py" "${_PLAN_GATE_ARGS[@]}" --json | tee "${FINAL%.mp4}.plan_gate.json"
  _PG_RC=${PIPESTATUS[0]}
  set -e
  if [[ "$_PG_RC" -ne 0 ]]; then
    echo "render_short: plan_gate FAILED (rc=$_PG_RC); fix plan before Pass 1" >&2
    exit 1
  fi
fi

if [[ "$AUDIO_REMUX" -eq 1 ]]; then
  PRE="${FINAL%.mp4}.pre.mp4"
  if [[ ! -s "$PRE" ]]; then
    echo "render_short: --audio-remux requires existing conformed video $PRE" >&2
    exit 2
  fi
  if [[ -z "$AUDIO_WAV" ]]; then
    echo "render_short: --audio-remux requires --audio-wav PATH" >&2
    exit 2
  fi
elif [[ "$CONFORM_ONLY" -eq 0 ]]; then
  TR0=$("$VP_PY" -c 'import time; print(time.monotonic())')
  if [[ "${CHAOSCUT_QUEUE_LOCK_HELD:-0}" -ne 1 ]]; then
    mkdir -p "$(dirname "$LOCK")"
    exec 9>"$LOCK"; flock 9
  fi
  RENDER_LEASE_ID=""
  if [[ "$HAS_NVIDIA" -eq 1 && -z "${GPUSCHED_JOB:-}" && -z "${GPUSCHED_LEASE_ID:-}" ]] && command -v gpusched >/dev/null 2>&1 && command -v systemctl >/dev/null 2>&1 && [[ "$(systemctl --user is-active gpuwatch.service 2>/dev/null || true)" == "active" ]]; then
    set +e
    ACQ_JSON=$(gpusched acquire --name render_short --vram 1536 --cpu --pid "$$" 2>/dev/null)
    ACQ_RC=$?
    set -e
    if [[ "$ACQ_RC" -ne 0 ]]; then
      echo "render_short: gpusched acquire held/failed (rc=$ACQ_RC): ${ACQ_JSON:-wait for GPU headroom or inspect with 'gpuwatch protect'}" >&2
      exit "$ACQ_RC"
    fi
    RENDER_LEASE_ID=$("$VP_PY" -c 'import json,sys; print((json.loads(sys.argv[1].strip().splitlines()[-1]) or {}).get("lease_id") or "")' "$ACQ_JSON" 2>/dev/null || true)
    if [[ -n "$RENDER_LEASE_ID" ]]; then
      trap 'gpusched release "$RENDER_LEASE_ID" >/dev/null 2>&1 || true' EXIT
    fi
  fi

  # Layer 1 (Clean Base) — needed for face_keepout AND for layered compositing (skipped when --single-pass-overlay provides --base-plate)
  NEED_CLEAN=1
  if [[ "$SINGLE_PASS_OVERLAY" -eq 1 && -n "$BASE_PLATE" && -f "$BASE_PLATE" ]]; then
    NEED_CLEAN=0; PASS_CLEAN_STATUS="base_plate_direct_10bit"
    CLEAN_RAW=$(abspath "$BASE_PLATE")
    echo "render_short: --single-pass-overlay using 10-bit base plate $CLEAN_RAW"
  elif [[ "$FORCE_ALL_PASSES" -eq 0 ]]; then
    if [[ "$FULL_ONLY" -eq 1 || "$SUBTITLES_ONLY" -eq 1 ]]; then
      if [[ -s "$CLEAN_RAW" ]]; then
        NEED_CLEAN=0; PASS_CLEAN_STATUS="reused"
        echo "render_short: reusing existing Layer 1 clean base $CLEAN_RAW"
      else
        echo "render_short: --full-only/--subtitles-only requires existing $CLEAN_RAW" >&2; exit 2
      fi
    elif [[ "$REUSE_CACHED_PASSES" -eq 1 ]] && "$VP_PY" "$PASS_CACHE" check --remotion-dir "$REMOTION_DIR" --comp "$COMP" --pass clean --cache-file "${CLEAN_RAW}.digest.json" --output-file "$CLEAN_RAW" >/dev/null 2>&1; then
      NEED_CLEAN=0; PASS_CLEAN_STATUS="reused"
      echo "render_short: clean pass cache HIT -> reusing $CLEAN_RAW"
    fi
  fi
  if [[ "$NEED_CLEAN" -eq 1 ]]; then
    render "$CLEAN_RAW" --props='{"overlays":false}' || { CONCURRENCY=2 render "$CLEAN_RAW" --props='{"overlays":false}' --timeout=120000; }
    "$VP_PY" "$PASS_CACHE" write --remotion-dir "$REMOTION_DIR" --comp "$COMP" --pass clean --cache-file "${CLEAN_RAW}.digest.json" >/dev/null || true
    PASS_CLEAN_STATUS="rendered"
  fi

  if [[ "$LAYERED_RENDER" -eq 1 ]]; then
    # Layer 2: Transparent Subtitle/Overlay ProRes 4444 alpha layer (`pass: "overlays"`)
    OV_PROPS='{"pass":"overlays"}'
    if [[ "$SUBTITLES_ONLY" -eq 1 ]]; then
      OV_PROPS='{"pass":"overlays","subtitlesOnly":true}'
    fi
    # RAW_MOV applies --codec=prores --prores-profile=4444 for *.mov outputs
    render "$OVERLAY_RAW" --props="$OV_PROPS" --image-format=png --pixel-format=yuva444p10le --muted || {
      CONCURRENCY=2 render "$OVERLAY_RAW" --props="$OV_PROPS" --image-format=png --pixel-format=yuva444p10le --muted --timeout=120000
    }
    OV_PIX=$(ffprobe -v error -select_streams v:0 -show_entries stream=pix_fmt -of csv=p=0 "$OVERLAY_RAW" 2>/dev/null | head -1 | tr -d ',\r')
    if [[ "$OV_PIX" != yuva* ]]; then
      echo "render_short: OVERLAY_RAW $OVERLAY_RAW pix_fmt='$OV_PIX' lacks alpha (expected yuva*); verify --codec=prores --prores-profile=4444" >&2
      exit 2
    fi
    PASS_OVERLAY_STATUS="rendered"
  else
    render "$RAW" || { echo "render failed once; retrying with --timeout=120000 --concurrency=2"; CONCURRENCY=2 render "$RAW" --timeout=120000; }
    PASS_FULL_STATUS="rendered"
  fi

  NEED_ALPHA=1
  if [[ "$FORCE_ALL_PASSES" -eq 0 ]]; then
    if [[ "$FULL_ONLY" -eq 1 || "$SUBTITLES_ONLY" -eq 1 ]]; then
      if [[ -s "$ALPHA_RAW" ]]; then
        NEED_ALPHA=0; PASS_ALPHA_STATUS="reused"
        echo "render_short: reusing existing $ALPHA_RAW"
      else
        echo "render_short: --full-only/--subtitles-only requires existing $ALPHA_RAW" >&2; exit 2
      fi
    elif [[ "$REUSE_CACHED_PASSES" -eq 1 ]] && "$VP_PY" "$PASS_CACHE" check --remotion-dir "$REMOTION_DIR" --comp "$COMP" --pass alpha --cache-file "${ALPHA_RAW}.digest.json" --output-file "$ALPHA_RAW" >/dev/null 2>&1; then
      NEED_ALPHA=0; PASS_ALPHA_STATUS="reused"
      echo "render_short: alpha pass cache HIT -> reusing $ALPHA_RAW"
    fi
  fi
  if [[ "$NEED_ALPHA" -eq 1 ]]; then
    ALPHA_TL="${FINAL%.mp4}.alpha_timeline.json"
    if [[ "$USE_FFMPEG_ALPHA" -eq 1 && -f "$ALPHA_TL" ]] && "$VP_PY" "$HERE/synthesize_qa_passes.py" synth-alpha --timeline "$ALPHA_TL" --public-dir "$REMOTION_DIR/public" --out "$ALPHA_RAW" --remotion-dir "$REMOTION_DIR" >/dev/null 2>&1; then
      "$VP_PY" "$PASS_CACHE" write --remotion-dir "$REMOTION_DIR" --comp "$COMP" --pass alpha --cache-file "${ALPHA_RAW}.digest.json" >/dev/null || true
      PASS_ALPHA_STATUS="ffmpeg_synthesized"
      echo "render_short: FFmpeg alpha_compositor synthesized $ALPHA_RAW (parity-gated)"
    else
      render "$ALPHA_RAW" --props='{"overlays":false,"pass":"alpha"}' || { CONCURRENCY=2 render "$ALPHA_RAW" --props='{"overlays":false,"pass":"alpha"}' --timeout=120000; }
      "$VP_PY" "$PASS_CACHE" write --remotion-dir "$REMOTION_DIR" --comp "$COMP" --pass alpha --cache-file "${ALPHA_RAW}.digest.json" >/dev/null || true
      PASS_ALPHA_STATUS="rendered"
    fi
  fi

  T_RENDER_SEC=$("$VP_PY" - "$TR0" <<'PY'
import sys, time
print(round(time.monotonic() - float(sys.argv[1]), 3))
PY
  )
fi

PRE="${FINAL%.mp4}.pre.mp4"
TC0=$("$VP_PY" -c 'import time; print(time.monotonic())')
HWACCEL_DEC=()
if [[ "$HAS_NVIDIA" -eq 1 ]]; then
  _hw_flag=()
  [[ "$ALLOW_CPU_FALLBACK" -eq 1 ]] && _hw_flag=(--allow-cpu-fallback)
  read -r -a HWACCEL_DEC <<<"$("$VP_PY" "$HS" hwaccel-decode-args "${_hw_flag[@]}")"
fi
NICE_PFX=()
command -v nice >/dev/null 2>&1 && NICE_PFX=(nice -n 10)
if [ "$DRAFT" = 1 ] && [[ "$HAS_NVIDIA" -eq 1 ]] && ffmpeg -nostdin -hide_banner -encoders 2>/dev/null | grep -q "$(hs encode.draft.codec)"; then
  VENC=(-c:v "$(hs encode.draft.codec)" -preset "$(hs encode.draft.preset)" -rc vbr -cq "$(hs encode.draft.cq)" -b:v 0 -pix_fmt yuv420p)
elif [ "$DRAFT" = 1 ]; then
  if [[ "$CPU_OPT_IN" -eq 1 ]]; then
    read -r -a VENC <<<"$(hs encode.draft.fallback) -pix_fmt yuv420p"
  else
    echo "render_short: NVENC draft encoder $(hs encode.draft.codec) unavailable; refusing silent CPU fallback (pass --allow-cpu-fallback or CHAOSCUT_ALLOW_CPU_TESTS=1)" >&2
    exit 2
  fi
else
  FPS_SRC="$RAW"; [ -f "$FPS_SRC" ] || FPS_SRC="$CLEAN_RAW"; [ -f "$FPS_SRC" ] || FPS_SRC="$PRE"
  OFPS=$(ffprobe -v error -select_streams v:0 -show_entries stream=r_frame_rate -of csv=p=0 "$FPS_SRC" | awk -F/ '{printf "%g", $1/($2?$2:1)}')
  ENC_EXTRA=()
  [[ "$ALLOW_CPU_FALLBACK" -eq 1 ]] && ENC_EXTRA+=(--allow-cpu-fallback)
  [[ -n "$CQ_EXPLICIT" ]] && ENC_EXTRA+=(--cq "$CQ_EXPLICIT")
  [[ -n "$CRF_EXPLICIT" ]] && ENC_EXTRA+=(--crf "$CRF_EXPLICIT")
  if ! FINAL_ENC_LINE=$("$VP_PY" "$HS" final-encode-args "${OFPS:-30}" "${ENC_EXTRA[@]}"); then
    exit 2
  fi
  read -r -a VENC <<<"$FINAL_ENC_LINE"
fi
conform(){
  local in_vid=$1 out_vid=$2 gen
  gen=$("$VP_PY" "$HERE/../../../shared/scripts/lossy_generation.py" next "$in_vid")
  "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_threads 2 -sws_dither none "${HWACCEL_DEC[@]}" -threads 2 -i "$in_vid" -vf "scale=out_color_matrix=bt709:out_range=tv:sws_dither=none,format=yuv420p" -threads 3 "${VENC[@]}" -c:a copy \
    -metadata comment="retro_lossy_generations=${gen}" "$out_vid"
}
conform_fast_qa(){
  local in_vid=$1 out_vid=$2 gen
  gen=$("$VP_PY" "$HERE/../../../shared/scripts/lossy_generation.py" next "$in_vid")
  if [[ "$HAS_NVIDIA" -eq 1 ]] && ffmpeg -nostdin -hide_banner -encoders 2>/dev/null | grep -q "$(hs encode.draft.codec)"; then
    "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_threads 2 -sws_dither none "${HWACCEL_DEC[@]}" -threads 2 -i "$in_vid" -vf "scale=out_color_matrix=bt709:out_range=tv:sws_dither=none,format=yuv420p" \
      -threads 3 -c:v "$(hs encode.draft.codec)" -preset "$(hs encode.draft.preset)" -rc vbr -cq "$CQ" -b:v 0 -pix_fmt yuv420p \
      -color_range tv -colorspace bt709 -color_primaries bt709 -color_trc bt709 -an \
      -metadata comment="retro_lossy_generations=${gen}" "$out_vid" && return 0
  fi
  if [[ "$CPU_OPT_IN" -eq 0 ]]; then
    echo "render_short: NVENC $(hs encode.draft.codec) unavailable for clean QA conform; refusing silent CPU fallback" >&2
    return 2
  fi
  read -r -a DRAFT_FALLBACK <<<"$(hs encode.draft.fallback)"
  "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_threads 2 -sws_dither none -threads 2 -i "$in_vid" -vf "scale=out_color_matrix=bt709:out_range=tv:sws_dither=none,format=yuv420p" \
    -threads 3 "${DRAFT_FALLBACK[@]}" -pix_fmt yuv420p -color_range tv -colorspace bt709 -color_primaries bt709 -color_trc bt709 -an \
    -metadata comment="retro_lossy_generations=${gen}" "$out_vid"
}

if [[ "$AUDIO_REMUX" -eq 1 ]]; then
  PRE_PCM="${FINAL%.mp4}.pre_pcm.mkv"
  gen_cur=$("$VP_PY" "$HERE/../../../shared/scripts/lossy_generation.py" get "$PRE" 2>/dev/null || echo 1)
  "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -threads 2 -i "$PRE" -threads 1 -i "$AUDIO_WAV" -map 0:v:0 -map 1:a:0 -c:v copy -c:a pcm_s24le \
    -metadata comment="retro_lossy_generations=${gen_cur}" "$PRE_PCM"
  MASTER_IN="$PRE_PCM"
elif [[ "$SINGLE_PASS_OVERLAY" -eq 1 && -n "$BASE_PLATE" && -f "$BASE_PLATE" ]]; then
  BASE_ABS=$(abspath "$BASE_PLATE")
  COMP_FLAGS=(--base-plate "$BASE_ABS" --overlay "$OVERLAY_RAW" --cq "$CQ" --crf "$CRF")
  [[ "$ALLOW_CPU_FALLBACK" -eq 1 ]] && COMP_FLAGS+=(--allow-cpu-fallback)
  if [[ -n "$AUDIO_WAV" ]]; then
    PRE_PCM="${FINAL%.mp4}.pre_pcm.mkv"
    "$VP_PY" "$HERE/direct_10bit_compositor.py" "${COMP_FLAGS[@]}" --audio-wav "$AUDIO_WAV" --lossless-pcm --out "$PRE_PCM" >/dev/null
    gen_10b=$("$VP_PY" "$HERE/../../../shared/scripts/lossy_generation.py" get "$PRE_PCM" 2>/dev/null || echo 1)
    "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -threads 2 -i "$PRE_PCM" -c:v copy -an -metadata comment="retro_lossy_generations=${gen_10b}" "$PRE"
    MASTER_IN="$PRE_PCM"
  else
    "$VP_PY" "$HERE/direct_10bit_compositor.py" "${COMP_FLAGS[@]}" --out "$PRE" >/dev/null
    MASTER_IN="$PRE"
  fi
elif [[ "$LAYERED_RENDER" -eq 1 ]]; then
  # Composite Layer 1 (CLEAN_RAW or CLEAN_RENDER) + Layer 2 (OVERLAY_RAW alpha) + optional Layer 3 (AUDIO_WAV) in ONE lossy pass
  BASE_FOR_COMP="$CLEAN_RAW"
  [ -f "$BASE_FOR_COMP" ] || BASE_FOR_COMP="$CLEAN_RENDER"
  if [ ! -f "$BASE_FOR_COMP" ]; then
    echo "render_short: --layered requires existing clean base ($CLEAN_RAW or $CLEAN_RENDER)" >&2
    exit 2
  fi
  gen_layer=$("$VP_PY" "$HERE/../../../shared/scripts/lossy_generation.py" next "$BASE_FOR_COMP")
  if [[ -n "$AUDIO_WAV" ]]; then
    PRE_PCM="${FINAL%.mp4}.pre_pcm.mkv"
    "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_complex_threads 2 -sws_dither none "${HWACCEL_DEC[@]}" -threads 1 -i "$BASE_FOR_COMP" -threads 1 -i "$OVERLAY_RAW" -threads 1 -i "$AUDIO_WAV" \
      -filter_complex "[0:v]format=yuv444p10le[b10];[1:v]format=yuva444p10le[o10];[b10][o10]overlay=0:0:eof_action=pass:format=auto,scale=out_color_matrix=bt709:out_range=tv:sws_dither=none,format=yuv420p[v]" \
      -map "[v]" -map 2:a:0 -threads 2 "${VENC[@]}" -c:a pcm_s24le \
      -metadata comment="retro_lossy_generations=${gen_layer}" "$PRE_PCM"
    "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -threads 2 -i "$PRE_PCM" -c:v copy -an -metadata comment="retro_lossy_generations=${gen_layer}" "$PRE"
    MASTER_IN="$PRE_PCM"
  else
    "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_complex_threads 2 -sws_dither none "${HWACCEL_DEC[@]}" -threads 2 -i "$BASE_FOR_COMP" -threads 1 -i "$OVERLAY_RAW" \
      -filter_complex "[0:v]format=yuv444p10le[b10];[1:v]format=yuva444p10le[o10];[b10][o10]overlay=0:0:eof_action=pass:format=auto,scale=out_color_matrix=bt709:out_range=tv:sws_dither=none,format=yuv420p[v]" \
      -map "[v]" -map 0:a:0? -threads 2 "${VENC[@]}" -c:a copy \
      -metadata comment="retro_lossy_generations=${gen_layer}" "$PRE"
    MASTER_IN="$PRE"
  fi
else
  conform "$RAW" "$PRE"
  if [[ -n "$AUDIO_WAV" ]]; then
    PRE_PCM="${FINAL%.mp4}.pre_pcm.mkv"
    gen_cur=$("$VP_PY" "$HERE/../../../shared/scripts/lossy_generation.py" get "$PRE" 2>/dev/null || echo 1)
    "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -threads 2 -i "$PRE" -threads 1 -i "$AUDIO_WAV" -map 0:v:0 -map 1:a:0 -c:v copy -c:a pcm_s24le \
      -metadata comment="retro_lossy_generations=${gen_cur}" "$PRE_PCM"
    MASTER_IN="$PRE_PCM"
  else
    MASTER_IN="$PRE"
  fi
fi

if [[ "$AUDIO_REMUX" -eq 0 && -f "$CLEAN_RAW" ]]; then
  if [[ "$FORCE_ALL_PASSES" -eq 1 || "$PASS_CLEAN_STATUS" = "rendered" || ! -s "$CLEAN_RENDER" || "$CLEAN_RAW" -nt "$CLEAN_RENDER" ]]; then
    conform_fast_qa "$CLEAN_RAW" "$CLEAN_RENDER"
  else
    echo "render_short: reusing conformed $CLEAN_RENDER"
  fi
fi
# Preserve retro_lossy_generations tag directly into $FINAL without mv -f
GEN_FINAL=$("$VP_PY" "$HERE/../../../shared/scripts/lossy_generation.py" get "$MASTER_IN" 2>/dev/null || true)
MASTER_OUT="$FINAL"
if [ -n "$GEN_FINAL" ]; then
  MASTER_OUT="${FINAL%.mp4}.master_pretag.mp4"
fi
if [ "$MASTER" = linear ]; then
  bash "$LOUD_DIR/master_linear.sh" "$MASTER_IN" "$MASTER_OUT" "$REP" "$TI" "$LIM"
else
  bash "$LOUD_DIR/loudnorm_master.sh" "$MASTER_IN" "$MASTER_OUT" "$REP" "$TI" "$TTP"
fi
if [ -n "$GEN_FINAL" ]; then
  "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -threads 2 -i "$MASTER_OUT" -c copy -metadata comment="retro_lossy_generations=${GEN_FINAL}" -movflags +faststart "$FINAL"
fi
T_CONFORM_SEC=$("$VP_PY" - "$TC0" <<'PY'
import sys, time
print(round(time.monotonic() - float(sys.argv[1]), 3))
PY
)

TELEMETRY_JSON="${TELEMETRY_JSON:-${FINAL%.mp4}.telemetry.json}"
TELEMETRY_JSON=$(abspath "$TELEMETRY_JSON")
"$VP_PY" - "$TELEMETRY_JSON" "$CONFORM_ONLY" "$CHROME" "$T0" "$T_RENDER_SEC" "$T_CONFORM_SEC" "$FINAL" "$PASS_FULL_STATUS" "$PASS_CLEAN_STATUS" "$PASS_ALPHA_STATUS" "$PASS_OVERLAY_STATUS" <<'PY'
import json, sys, time
from pathlib import Path
out_p = Path(sys.argv[1])
out_p.parent.mkdir(parents=True, exist_ok=True)
out_p.write_text(json.dumps({
    "schema": "retro.stage_timing_telemetry.v1",
    "conformOnly": bool(int(sys.argv[2])),
    "browserExecutable": sys.argv[3] or None,
    "remotionRenderSec": float(sys.argv[5]),
    "conformAndLoudnormSec": float(sys.argv[6]),
    "totalElapsedSec": round(time.monotonic() - float(sys.argv[4]), 3),
    "finalOutput": sys.argv[7],
    "passes": {"full": sys.argv[8], "clean": sys.argv[9], "alpha": sys.argv[10], "overlays": sys.argv[11]},
}, indent=2) + "\n", encoding="utf-8")
PY

ALPHA_RAW="${RAW%.*}.alpha.${RAW##*.}"
export REMOTION_PUBLIC="$REMOTION_DIR/public"
# sprite_motion_check fails closed when --public-dir is set without --brand-kit.
if [ -z "${BRAND_KIT:-}" ] && [ -f "$REMOTION_DIR/public/brand/brand-kit.json" ]; then
  export BRAND_KIT="$REMOTION_DIR/public/brand/brand-kit.json"
fi
if [ -z "${BRAND_KIT:-}" ] || [ ! -f "$BRAND_KIT" ]; then
  echo "render_short: brand kit is missing" >&2
  exit 1
fi
export OVERLAYS_JSON="${OVERLAYS_JSON:-${FINAL%.mp4}.overlays.json}" CAPTIONS_JSON="${CAPTIONS_JSON:-${FINAL%.mp4}.captions.json}" PLAN_JSON="${PLAN_JSON:-${FINAL%.mp4}.plan.json}"
if [ -z "${ALPHA_VIDEO:-}" ] && [ -f "$ALPHA_RAW" ]; then export ALPHA_VIDEO="$ALPHA_RAW"; fi
export TEXT_REGIONS_JSON="${TEXT_REGIONS_JSON:-${FINAL%.mp4}.text_regions.json}"   # caption plates for text_alignment.py (written by export_overlays.ts)
# Matte flicker inputs (qa_gate.sh matte_flicker): the first presenter shot's own matte and take from the storyboard, unless the caller set MATTE_ALPHA and MATTE_SOURCE.
# Optional MATTE_FACE_BOXES (per-frame YuNet boxes, JSON) is passed through from the caller.
if [ -n "${ALPHA_VIDEO:-}" ] && [ -z "${MATTE_ALPHA:-}" ] && [ -z "${MATTE_SOURCE:-}" ]; then
  read -r M_AL M_SRC < <("$VP_PY" - "$REMOTION_DIR/public/data/storyboard.json" "$REMOTION_DIR" <<'PY'
import json, os, sys
sb = json.load(open(sys.argv[1], encoding="utf-8"))
pub = os.path.join(sys.argv[2], "public")
s = next((s for s in sb.get("shots", []) if s.get("alpha") and s.get("src")), None)
print(os.path.join(pub, s["alpha"]), os.path.join(pub, s["src"])) if s else print("- -")
PY
  )
  if [ "$M_AL" != - ]; then export MATTE_ALPHA="$M_AL" MATTE_SOURCE="$M_SRC"; fi
fi
# Face box for the matte face gates: tracked YuNet boxes (face_boxes.py) beat the silhouette heuristic, which counts the background corner of a tilted head as a face dip.
if [ -n "${MATTE_SOURCE:-}" ] && [ -z "${MATTE_FACE_BOXES:-}" ]; then
  FB_JSON="${FINAL%.mp4}.matte_face_boxes.json"
  if "$VP_PY" "$HERE/synthesize_qa_passes.py" reuse-face-boxes --matte-source "$MATTE_SOURCE" --out "$FB_JSON" \
    --candidate "$EP_ROOT/work/source_face_boxes.json" \
    --candidate "$(dirname "$FINAL")/../work/source_face_boxes.json" >/dev/null 2>&1; then
    export MATTE_FACE_BOXES="$FB_JSON"
  elif "$VP_PY" "$HERE/../../video-matting-flicker-free/scripts/face_boxes.py" "$MATTE_SOURCE" "$FB_JSON"; then
    export MATTE_FACE_BOXES="$FB_JSON"
  else
    echo "WARN face_boxes: no tracked face boxes; matte_flicker falls back to the silhouette heuristic"
  fi
fi
read -r PLAN_PANEL PLAN_BEATS < <("$VP_PY" -c "import json,sys; p=json.load(open(sys.argv[1])); print(p.get('split_panel') or '-', p.get('split_beats') or '-')" "$PLAN_JSON")
[ "$PLAN_PANEL" != - ] && export SPLIT_PANEL="${SPLIT_PANEL:-$PLAN_PANEL}"; [ "$PLAN_BEATS" != - ] && export SPLIT_BEATS="${SPLIT_BEATS:-$PLAN_BEATS}"
# Auto-derive SECTIONS (two voiced halves across speech) and SOURCE_ALPHA when unset (Issue #39)
if [ -z "${SECTIONS:-}" ] && [ -f "$PLAN_JSON" ]; then
  AUTO_SEC=$("$VP_PY" - "$PLAN_JSON" <<'PY'
import json, sys
p = json.load(open(sys.argv[1], encoding="utf-8"))
co = float(p.get("cold_open_s") or 0.0)
last = float(p.get("last_caption_t1") or p.get("duration_s") or 0.0)
if last - co >= 6.0:
    mid = round((co + last) / 2.0, 2)
    print(f"speech_a:{co:.2f}:{mid:.2f} speech_b:{mid:.2f}:{last:.2f}")
PY
  )
  [ -n "$AUTO_SEC" ] && export SECTIONS="$AUTO_SEC"
fi
if [ -z "${SOURCE_ALPHA:-}" ] && [ -n "${MATTE_ALPHA:-}" ] && [ -f "${MATTE_ALPHA:-}" ] && [ -f "$REMOTION_DIR/public/data/storyboard.json" ]; then
  SA_PAD=$("$VP_PY" - "$REMOTION_DIR/public/data/storyboard.json" <<'PY'
import json, sys
sb = json.load(open(sys.argv[1], encoding="utf-8"))
print(max(0, int(sb.get("cold_frames") or 0) - int(sb.get("overlap_frames") or 0)))
PY
  ) || SA_PAD=0
  if [ "$SA_PAD" -eq 0 ]; then
    export SOURCE_ALPHA="$MATTE_ALPHA"
  else
    ALIGNED_SA="${FINAL%.mp4}.source_alpha.mkv"
    if "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_threads 2 -threads 2 -i "$MATTE_ALPHA" -vf "tpad=start=${SA_PAD}:start_mode=add:color=black" -threads 3 -c:v ffv1 "$ALIGNED_SA" 2>/dev/null; then
      export SOURCE_ALPHA="$ALIGNED_SA"
    fi
  fi
fi
echo "intermediates (delete only through the delete guard): $RAW $PRE $ALPHA_RAW (telemetry: $TELEMETRY_JSON)"
ffprobe -v error -show_entries stream=codec_name,pix_fmt,color_range,width,height,r_frame_rate -of compact "$FINAL"
QA_CLEAN_ARG=""
[ -s "$CLEAN_RENDER" ] && QA_CLEAN_ARG="$CLEAN_RENDER"
export SELFIE_RESTORE_QA_JSON="${SELFIE_RESTORE_QA_JSON:-${FINAL%.mp4}.selfie_restore_qa.json}"
# Auto-discover matched raw/plate/polish-manifest paths for jitter_vs_raw (#150) when unset.
_JITTER_DIRS=("$EP_ROOT/work" "$EP_ROOT/workdir/work")
[[ -n "${WORKDIR:-}" ]] && _JITTER_DIRS+=("$WORKDIR/work" "$WORKDIR")
for _jd in "${_JITTER_DIRS[@]}"; do
  if [ -z "${SELFIE_RESTORE_RAW:-}" ] && [ -f "$_jd/presenter_cfr.mkv" ]; then
    export SELFIE_RESTORE_RAW="$_jd/presenter_cfr.mkv"
  elif [ -z "${SELFIE_RESTORE_RAW:-}" ] && [ -f "$_jd/source_raw.mp4" ]; then
    export SELFIE_RESTORE_RAW="$_jd/source_raw.mp4"
  fi
  if [ -z "${SELFIE_RESTORE_PLATE:-}" ] && [ -f "$_jd/presenter_polished_rgb.mkv" ]; then
    export SELFIE_RESTORE_PLATE="$_jd/presenter_polished_rgb.mkv"
  fi
  if [ -z "${POLISH_MANIFEST_JSON:-}" ] && [ -f "$_jd/presenter_polished_rgb.polish_manifest.json" ]; then
    export POLISH_MANIFEST_JSON="$_jd/presenter_polished_rgb.polish_manifest.json"
  fi
done
# Auto-discover matched raw/cleaned isolated voice pair only (never mix unedited raw with edited voice_edit.wav;
# use VOICE_CLEAN_STEM so bgm_under_voice does not fail when MUSIC_STEM is unset).
if [ -z "${VOICE_RAW:-}" ] && [ -z "${VOICE_STEM:-}" ] && [ -z "${VOICE_CLEAN_STEM:-}" ]; then
  if [ -f "$EP_ROOT/work/voice_extracted.wav" ] && [ -f "$EP_ROOT/work/voice_clean_14lufs.wav" ]; then
    export VOICE_RAW="$EP_ROOT/work/voice_extracted.wav"
    export VOICE_CLEAN_STEM="$EP_ROOT/work/voice_clean_14lufs.wav"
    if [ -z "${VOICE_TELEMETRY_JSON:-}" ] && [ -f "$EP_ROOT/work/voice_telemetry.json" ]; then
      export VOICE_TELEMETRY_JSON="$EP_ROOT/work/voice_telemetry.json"
    fi
  elif [ -f "$EP_ROOT/work/voice_edit_raw.wav" ] && [ -f "$REMOTION_DIR/public/audio/voice_edit.wav" ]; then
    export VOICE_RAW="$EP_ROOT/work/voice_edit_raw.wav"
    export VOICE_CLEAN_STEM="$REMOTION_DIR/public/audio/voice_edit.wav"
  fi
fi
if [[ "${SKIP_QA_SHEETS:-0}" -ne 0 ]]; then echo "WARNING render_short: SKIP_QA_SHEETS=1 active -- QA contact sheets omitted (deliverable incomplete without QA pack)" >&2; fi
if [[ "${SKIP_QA_SHEETS:-0}" -eq 0 && -f "$HERE/../../video-qa-gate/scripts/qa_sheets.sh" ]]; then
  export QA_SHEETS_DIR="${QA_SHEETS_DIR:-$(dirname "$FINAL")/qa_sheets}"
fi
T_QA0=$("$VP_PY" -c 'import time; print(time.monotonic())')
export PACK_DIR="${PACK_DIR:-$EP_ROOT}"
# (10) bgm_under_voice stems: delivered voice and music stems, discovered from the episode when unset.
if [ -z "${VOICE_STEM:-}" ]; then
  for _v in "$REMOTION_DIR/public/audio/voice_edit.wav" "$EP_ROOT/work/voice_clean_14lufs.wav" "$EP_ROOT/work/voice_edit_clean.wav" "$EP_ROOT/pack/audio/voice_edit.wav"; do
    [ -f "$_v" ] && { export VOICE_STEM="$_v"; break; }
  done
  [ -z "${VOICE_STEM:-}" ] && [ -n "${VOICE_CLEAN_STEM:-}" ] && [ -f "${VOICE_CLEAN_STEM}" ] && export VOICE_STEM="$VOICE_CLEAN_STEM"
fi
if [ -z "${MUSIC_STEM:-}" ]; then
  for _m in "$REMOTION_DIR/public/audio/bgm.wav" "$EP_ROOT/pack/audio/bgm.wav" "$EP_ROOT/audio/bgm.wav" "$EP_ROOT/work/bgm_mixed.wav"             "$EP_ROOT"/audio/bgm/*.m4a "$EP_ROOT"/audio/bgm/*.wav "$EP_ROOT/pack"/audio/bgm/*.m4a             "$EP_ROOT/work/bgm_pocket_25lufs.wav" "$EP_ROOT/../work/bgm_pocket_25lufs.wav" "$EP_ROOT/../work/bgm_mixed.wav"; do
    [ -f "$_m" ] && { export MUSIC_STEM="$_m"; break; }
  done
fi
# (11) jitter_vs_raw plates: fall back to the episode's conformed presenter and graded plate.
if [ -z "${SELFIE_RESTORE_RAW:-}" ] && [ -z "${SOURCE_PLATE:-}" ]; then
  for _r in "$EP_ROOT/work/aroll_edit.mp4" "$EP_ROOT/work/presenter_conformed.mkv" "$EP_ROOT/../work/aroll_edit.mp4" "$EP_ROOT/../work/presenter_conformed.mkv" "$REMOTION_DIR/public/aroll/aroll_edit.mp4" "$EP_ROOT/pack/remotion/public/aroll/aroll_edit.mp4"; do
    [ -f "$_r" ] && { export SELFIE_RESTORE_RAW="$_r"; break; }
  done
fi
if [ -z "${SELFIE_RESTORE_PLATE:-}" ] && [ -z "${VQ_TARGET:-}" ]; then
  for _g in "$EP_ROOT/work/aroll_graded.mkv" "$EP_ROOT/work/presenter_graded_10bit.mkv" "$EP_ROOT/../work/aroll_graded.mkv" "$EP_ROOT/../work/presenter_graded_10bit.mkv" "$REMOTION_DIR/public/aroll/aroll_studio.mp4" "$EP_ROOT/pack/remotion/public/aroll/aroll_studio.mp4"; do
    [ -f "$_g" ] && { export SELFIE_RESTORE_PLATE="$_g"; break; }
  done
fi
CLEAN_RENDER="$QA_CLEAN_ARG" bash "$HERE/../../video-qa-gate/scripts/qa_gate.sh" "$FINAL" | tee "${FINAL%.mp4}.qa.txt"
GATE_RC=${PIPESTATUS[0]}
T_QA_SEC=$("$VP_PY" - "$T_QA0" <<'PY'
import sys, time
print(round(time.monotonic() - float(sys.argv[1]), 3))
PY
)
T_TOTAL_SEC=$("$VP_PY" - "$T0" <<'PY'
import sys, time
print(round(time.monotonic() - float(sys.argv[1]), 3))
PY
)
DEBUG_REPORT_JSON="${DEBUG_REPORT_JSON:-${FINAL%.mp4}.debug_report.json}"
DEBUG_REPORT_JSON=$(abspath "$DEBUG_REPORT_JSON")
RENDER_SETTINGS_JSON=$("$VP_PY" -c 'import json,sys; print(json.dumps({"comp": sys.argv[1], "concurrency": int(sys.argv[2]), "gl": sys.argv[3] or "auto", "layered": int(sys.argv[4]), "passes": {"full": sys.argv[5], "clean": sys.argv[6], "alpha": sys.argv[7], "overlays": sys.argv[8]}}))' \
  "$COMP" "$CONCURRENCY" "${GL_FLAG:-auto}" "$LAYERED_RENDER" "$PASS_FULL_STATUS" "$PASS_CLEAN_STATUS" "$PASS_ALPHA_STATUS" "$PASS_OVERLAY_STATUS")
CONFORM_SETTINGS_JSON=$("$VP_PY" -c 'import json,sys; print(json.dumps({"crf": int(sys.argv[1]) if sys.argv[1].lstrip("-").isdigit() else float(sys.argv[1]), "draft": int(sys.argv[2]), "target_lufs": float(sys.argv[3]), "target_tp_dbtp": float(sys.argv[4]), "audio_wav_override": sys.argv[5] or "none"}))' \
  "$CRF" "$DRAFT" "$TI" "$TTP" "${AUDIO_WAV:-none}")
"$VP_PY" "$HERE/../../../shared/scripts/pipeline_telemetry.py" record-stage \
  --report "$DEBUG_REPORT_JSON" --episode "$(basename "$EP_ROOT")" --final-output "$FINAL" \
  --stage "remotion_render_passes" --duration-s "$T_RENDER_SEC" \
  --backend "remotion+alpha_compositor(${PASS_ALPHA_STATUS})" --compute-backend "hybrid" \
  --settings-json "$RENDER_SETTINGS_JSON" >/dev/null || true
CONFORM_ENC_BACKEND="h264_nvenc-${MASTER}-single-gen-aac"
CONFORM_COMPUTE="gpu"
if [[ " ${VENC[*]:-} " == *" libx264 "* ]]; then CONFORM_ENC_BACKEND="libx264-${MASTER}-single-gen-aac"; CONFORM_COMPUTE="cpu"; fi
"$VP_PY" "$HERE/../../../shared/scripts/pipeline_telemetry.py" record-stage \
  --report "$DEBUG_REPORT_JSON" --episode "$(basename "$EP_ROOT")" --final-output "$FINAL" \
  --stage "x264_conform_and_linear_master" --duration-s "$T_CONFORM_SEC" \
  --backend "$CONFORM_ENC_BACKEND" --compute-backend "$CONFORM_COMPUTE" \
  --settings-json "$CONFORM_SETTINGS_JSON" >/dev/null || true
"$VP_PY" "$HERE/../../../shared/scripts/pipeline_telemetry.py" record-stage \
  --report "$DEBUG_REPORT_JSON" --episode "$(basename "$EP_ROOT")" --final-output "$FINAL" \
  --stage "video_qa_gate" --duration-s "$T_QA_SEC" \
  --status "$( [ "$GATE_RC" -eq 0 ] && echo ok || echo fail )" --backend "qa_gate.sh" --compute-backend "cpu" >/dev/null || true
SELFIE_QA_ARG=()
if [ -n "${SELFIE_RESTORE_QA_JSON:-}" ] && [ -f "${SELFIE_RESTORE_QA_JSON}" ]; then SELFIE_QA_ARG=(--selfie-qa-json "$SELFIE_RESTORE_QA_JSON"); fi
"$VP_PY" "$HERE/../../../shared/scripts/pipeline_telemetry.py" attach-qa \
  --report "$DEBUG_REPORT_JSON" --qa-file "${FINAL%.mp4}.qa.txt" --exit-code "$GATE_RC" --total-s "$T_TOTAL_SEC" "${SELFIE_QA_ARG[@]}" >/dev/null || true
if [ "$GATE_RC" -ne 0 ]; then echo "render_short: QA gate FAILED (exit $GATE_RC), see ${FINAL%.mp4}.qa.txt and $DEBUG_REPORT_JSON; not deliverable" >&2; exit "$GATE_RC"; fi
