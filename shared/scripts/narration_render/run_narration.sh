#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Narration or announcement in the owner's approved English voice, from an approved script to a leveled wav:
#   plan chunks -> Chatterbox Nano takes (seed 9999) -> ASR check -> pick -> re-render slipped chunks with the next seeds -> assemble
#   -> pink room-tone mix -> DeepFilterNet3 (house limit) -> house loudness (with the true-peak fallback) -> whole-file ASR.
# Recipe, prerequisites and lessons: shared/scripts/narration_render/README.md and skills/brand-overlay-loader/SKILL.md
#
# usage: run_narration.sh --script script.md --ref REF.wav --workdir DIR [--section "Full script"] [--set full] [--prefix F]
#                         [--name narration] [--seeds "9999 1234 2024 3141 4096 7777"] [--device auto|cpu|cuda]
#                         [--lexicon FILE] [--mp3] [--fresh] [--dry-run]
#   --ref      the owner's real English reference clip (never synthetic audio or another person). Required: no default, no private path in the repo.
#   --fresh    move an existing takes/ and asr/ of this workdir (and the old ASR rows) into DIR/stale-<time>/ before rendering. Nothing is deleted.
#              Without it, a workdir whose takes or ASR rows belong to a different script text is refused (exit 2).
#   --dry-run  validates the script and the paths, prints the plan as JSON, loads no model, touches no GPU.
# Environment:
#   ENDUB_ROOT            english-dub-chain install (default ~/ai/voice/english-dub-chain): venv-nano, venv-dfn3, models/, src/chatterbox
#   ENDUB_NANO_PYTHON / ENDUB_DFN_PYTHON   override the two venv pythons
#   NARR_ASR_PYTHON       python with faster-whisper (REQUIRED for a real run; on the GPU workstation the existing ASR venv of the voice-env folder works,
#                         see README; it is declared in docs/setup/dependencies.json as the "asr" venv)
#   NARR_ASR_MODEL        faster-whisper model folder or name (REQUIRED for a real run)
#   NARR_ASR_COMPUTE      float32 (default; CPU) or int8_float16 (GPU)
#   ENDUB_REPO            video-producer checkout that holds shared/scripts/workstation_gpu_job.sh (default: three folders above this script)
#   ENDUB_SESSION         auto|on|off: run each model stage inside workstation_gpu_job.sh (gpusched queue, house thermal and VRAM guards). Default auto.
# Exit codes: 0 done, 2 bad arguments or setup (including a stale workdir), 3 plan or loudness gate failed (GATE FAILED, not deliverable),
#   4 chunks still failing the ASR check after every seed, 5 the wav passed but the MP3 copy failed the loudness/true-peak gate,
#   75/95 from workstation_gpu_job.sh (not granted in time / thermal preflight). llama-coder is never started or stopped here: stop it first.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="${ENDUB_REPO:-$(cd "$HERE/../../.." 2>/dev/null && pwd)}"; SESSION_HELPER="$REPO/shared/scripts/workstation_gpu_job.sh"
ROOT="${ENDUB_ROOT:-$HOME/ai/voice/english-dub-chain}"
NANO_PY="${ENDUB_NANO_PYTHON:-$ROOT/venv-nano/bin/python}"; DFN_PY="${ENDUB_DFN_PYTHON:-$ROOT/venv-dfn3/bin/python}"
ASR_PY="${NARR_ASR_PYTHON:-}"; ASR_MODEL="${NARR_ASR_MODEL:-}"; ASR_COMPUTE="${NARR_ASR_COMPUTE:-float32}"
SESSION="${ENDUB_SESSION:-auto}"
SCRIPT=""; REF=""; W=""; SECTION=""; SET=full; PREFIX=F; NAME=narration; SEEDS="9999 1234 2024 3141 4096 7777"; DEVICE=auto
LEX="$HERE/pronunciation-lexicon.tsv"; MP3=0; DRY=0; FRESH=0
need() { [ $# -ge 2 ] || { echo "$1 needs a value" >&2; exit 2; }; }
while [ $# -gt 0 ]; do case "$1" in
  --script) need "$@"; SCRIPT="$2"; shift 2;; --ref) need "$@"; REF="$2"; shift 2;; --workdir) need "$@"; W="$2"; shift 2;;
  --section) need "$@"; SECTION="$2"; shift 2;; --set) need "$@"; SET="$2"; shift 2;; --prefix) need "$@"; PREFIX="$2"; shift 2;;
  --name) need "$@"; NAME="$2"; shift 2;; --seeds) need "$@"; SEEDS="$2"; shift 2;; --device) need "$@"; DEVICE="$2"; shift 2;;
  --lexicon) need "$@"; LEX="$2"; shift 2;; --mp3) MP3=1; shift;; --fresh) FRESH=1; shift;; --dry-run) DRY=1; shift;;
  -h|--help) sed -n '2,30p' "$0"; exit 0;; *) echo "unknown arg $1" >&2; exit 2;; esac; done
[ -n "$SCRIPT" ] && [ -n "$REF" ] && [ -n "$W" ] || { echo "need --script, --ref and --workdir" >&2; exit 2; }
[ -f "$SCRIPT" ] || { echo "script missing: $SCRIPT" >&2; exit 2; }
[ -f "$REF" ] || { echo "reference clip missing: $REF" >&2; exit 2; }
[ -f "$LEX" ] || { echo "lexicon missing: $LEX" >&2; exit 2; }
case "$DEVICE" in auto|cpu|cuda) ;; *) echo "--device must be auto|cpu|cuda" >&2; exit 2;; esac
case "$SESSION" in auto|on|off) ;; *) echo "ENDUB_SESSION must be auto|on|off" >&2; exit 2;; esac
W="$(realpath -m "$W")"; REF="$(realpath "$REF")"; LOGD="$W/logs"
if [ "$DEVICE" = auto ]; then if command -v nvidia-smi >/dev/null; then DEV=cuda; else DEV=cpu; fi; else DEV="$DEVICE"; fi
session_on() { case "$SESSION" in on) return 0;; off) return 1;; esac; [ -f "$SESSION_HELPER" ] && { command -v nvidia-smi >/dev/null || command -v sensors >/dev/null; }; }
if session_on; then SESSION_STATE=on; else SESSION_STATE=off; fi
if [ "$SESSION" = on ] && [ ! -f "$SESSION_HELPER" ]; then echo "ENDUB_SESSION=on but session helper missing: $SESSION_HELPER (set ENDUB_REPO)" >&2; exit 2; fi

mkdir -p "$W" "$LOGD"
# Stale-workdir guard: jobs.json records the hash of the script text (_meta.<set>.script_sha256). Takes are reused by name, so a workdir
# whose takes/asr belong to another text must not be reused silently.
OLD_HASH=""; [ -f "$W/jobs.json" ] && OLD_HASH="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('_meta',{}).get(sys.argv[2],{}).get('script_sha256',''))" "$W/jobs.json" "$SET" 2>/dev/null)"
HAS_OLD=0; [ -n "$(ls -A "$W/takes" 2>/dev/null)" ] || [ -n "$(ls -A "$W/asr" 2>/dev/null)" ] && HAS_OLD=1
PLAN_ARGS=(--script "$SCRIPT" --set "$SET" --out "$W/jobs.json" --prefix "$PREFIX"); [ -n "$SECTION" ] && PLAN_ARGS+=(--section "$SECTION")
if [ "$HAS_OLD" = 1 ] && [ "$FRESH" = 1 ]; then
  STALE="$W/stale-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$STALE"
  [ -d "$W/takes" ] && mv "$W/takes" "$STALE/"; [ -d "$W/asr" ] && mv "$W/asr" "$STALE/"
  echo "moved the previous takes and ASR rows to $STALE"
  HAS_OLD=0; OLD_HASH=""
fi
mkdir -p "$W/takes" "$W/asr" "$W/final"
NEW_HASH_TMP="$(mktemp -d)"; PLAN_TMP=(--script "$SCRIPT" --set "$SET" --out "$NEW_HASH_TMP/jobs.json" --prefix "$PREFIX"); [ -n "$SECTION" ] && PLAN_TMP+=(--section "$SECTION")
python3 "$HERE/plan_chunks.py" "${PLAN_TMP[@]}" || exit 3
NEW_HASH="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['_meta'][sys.argv[2]]['script_sha256'])" "$NEW_HASH_TMP/jobs.json" "$SET")"
if [ "$HAS_OLD" = 1 ] && [ "$OLD_HASH" != "$NEW_HASH" ]; then
  echo "REFUSED: $W already holds takes or ASR rows from a different script text (or from a run without a recorded hash). Use a new --workdir, or --fresh to set the old ones aside." >&2
  exit 2
fi
python3 "$HERE/plan_chunks.py" "${PLAN_ARGS[@]}" || exit 3
if [ "$DRY" = 1 ]; then
  python3 - "$SCRIPT" "$SECTION" "$SET" "$REF" "$W" "$DEV" "$SEEDS" "$SESSION_STATE" "$NANO_PY" "$DFN_PY" "$ASR_PY" "$ASR_MODEL" "$LEX" "$W/jobs.json" <<'PY'
import json, sys
a = sys.argv[1:]
keys = ["script", "section", "set", "ref", "workdir", "device", "seeds", "session", "nano_python", "dfn_python", "asr_python", "asr_model", "lexicon"]
d = {"dry_run": True, **dict(zip(keys, a[:len(keys)]))}
d["chunks"] = len(json.load(open(a[len(keys)]))[a[2]])
print(json.dumps(d))
PY
  for p in "$NANO_PY" "$DFN_PY"; do [ -x "$p" ] || echo "note: python not found yet: $p" >&2; done
  [ -n "$ASR_PY" ] && [ -x "$ASR_PY" ] || echo "note: NARR_ASR_PYTHON is not set or not found (required for a real run)" >&2
  [ -n "$ASR_MODEL" ] || echo "note: NARR_ASR_MODEL is not set (required for a real run)" >&2
  exit 0
fi
[ -n "$ASR_PY" ] || { echo "set NARR_ASR_PYTHON (python with faster-whisper; see shared/scripts/narration_render/README.md)" >&2; exit 2; }
[ -n "$ASR_MODEL" ] || { echo "set NARR_ASR_MODEL (faster-whisper model folder or name; repo lock ids faster-whisper-small / faster-whisper-large-v3-turbo, or faster-whisper-large-v3 / faster-whisper-medium)" >&2; exit 2; }
for p in "$NANO_PY" "$DFN_PY" "$ASR_PY"; do [ -x "$p" ] || { echo "python missing: $p (see shared/scripts/english_dub_chain/README.md and narration_render/README.md)" >&2; exit 2; }; done
export ENDUB_ROOT="$ROOT" PYTHONNOUSERSITE=1

stage() {   # stage NAME DEVICE cmd...   (inside the GPU workstation GPU session when it is on)
  local n="$1" d="$2"; shift 2
  if [ "$SESSION_STATE" = on ]; then bash "$SESSION_HELPER" run --name "$n" --logd "$LOGD" --device "$d" -- nice -n 10 "$@"; else nice -n 10 "$@"; fi
}
# The GPU session is closed on EVERY exit path (success, gate failure, stage failure, signal) by this trap.
SESSION_OPENED=0
close_session() { if [ "$SESSION_OPENED" = 1 ]; then SESSION_OPENED=0; bash "$SESSION_HELPER" session-close --name "$NAME" --logd "$LOGD" || true; fi; }
trap close_session EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
if [ "$SESSION_STATE" = on ]; then bash "$SESSION_HELPER" session-open --name "$NAME" --logd "$LOGD"; SESSION_OPENED=1; fi
T0=$(date +%s); SLIP=""; ONLY=""; ROUND=0; PICK_RC=1
PREV_FLAGGED=""
for SEED in $SEEDS; do
  ROUND=$((ROUND + 1))
  R_ARGS=(--jobs "$W/jobs.json" --set "$SET" --outdir "$W/takes" --ref "$REF" --seeds "$SEED" --device "$DEV" --lexicon "$LEX")
  [ -n "$ONLY" ] && R_ARGS+=(--only "$ONLY"); [ -n "$SLIP" ] && R_ARGS+=(--respell-on-slip "$SLIP")
  stage "$NAME-render$ROUND" "$DEV" "$NANO_PY" "$HERE/render_chunks.py" "${R_ARGS[@]}" || exit $?
  A_ARGS=(--jobs "$W/jobs.json" --set "$SET" --takes "$W/takes" --out "$W/asr/round$ROUND.json" --model "$ASR_MODEL" --compute-type "$ASR_COMPUTE" --lexicon "$LEX")
  if [ -n "$ONLY" ]; then FILES=""; for c in $(echo "$ONLY" | tr ',' ' '); do FILES="$FILES,$c"_s"$SEED".wav; done; A_ARGS+=(--files "${FILES#,}"); fi
  stage "$NAME-asr$ROUND" cpu "$ASR_PY" "$HERE/asr_check.py" "${A_ARGS[@]}" || exit $?
  "$NANO_PY" "$HERE/pick_takes.py" --jobs "$W/jobs.json" --set "$SET" --takes "$W/takes" --asr-dir "$W/asr" --out "$W/picks.json"; PICK_RC=$?
  [ "$PICK_RC" = 0 ] && break
  [ "$PICK_RC" = 4 ] || exit "$PICK_RC"
  ONLY="$(cat "$W/picks.flagged.txt")"
  # Respell policy (docs): re-seed FIRST; a chunk gets the on-slip respelling only when it was flagged in two consecutive rounds,
  # i.e. the slip is confirmed on at least two seeds.
  SLIP="$(python3 -c "import sys; a=[x for x in sys.argv[1].split(',') if x]; b=set(x for x in sys.argv[2].split(',') if x); print(','.join(x for x in a if x in b))" "$ONLY" "$PREV_FLAGGED")"
  PREV_FLAGGED="$ONLY"
done
if [ "$PICK_RC" != 0 ]; then echo "STOP: chunks still failing after seeds [$SEEDS]: $ONLY. Rewrite those lines shorter (never speed them up) or ask the owner." >&2; exit 4; fi
"$NANO_PY" "$HERE/assemble.py" --jobs "$W/jobs.json" --set "$SET" --picks "$W/picks.json" --out "$W/final/$SET.24k.wav" || exit $?
F_ARGS=(--in "$W/final/$SET.24k.wav" --out "$W/final/$NAME.wav" --work "$W/final/work" --dfn-python "$DFN_PY"); [ "$MP3" = 1 ] && F_ARGS+=(--mp3 "$W/final/$NAME.mp3")
stage "$NAME-finish" cpu "$NANO_PY" "$HERE/finish_chain.py" "${F_ARGS[@]}"; FRC=$?
if [ "$FRC" = 3 ]; then echo "GATE FAILED, not deliverable: the level gate failed after the fallback steps. No final ASR was run. See $W/final/$NAME.report.json" >&2; exit 3; fi
[ "$FRC" = 0 ] || [ "$FRC" = 5 ] || exit "$FRC"
stage "$NAME-final-asr" cpu "$ASR_PY" "$HERE/final_asr.py" --wav "$W/final/$NAME.wav" --jobs "$W/jobs.json" --set "$SET" --model "$ASR_MODEL" --compute-type "$ASR_COMPUTE" --lexicon "$LEX"
close_session
if [ "$FRC" = 5 ]; then echo "MP3 GATE FAILED: the wav is fine but the MP3 copy is outside the loudness/true-peak gate; deliver the wav only. See $W/final/$NAME.report.json" >&2; exit 5; fi
echo "NARRATION_DONE wav=$W/final/$NAME.wav wall_s=$(( $(date +%s) - T0 )) loudness_report=$W/final/$NAME.report.json asr_report=$W/final/$NAME.asr.json (session logs: $LOGD)"
exit 0
