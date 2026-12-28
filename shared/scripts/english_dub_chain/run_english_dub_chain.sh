#!/usr/bin/env bash
# English dub chain (the owner-approved 2026-12-11): Chatterbox Nano clone -> mix -> DeepFilterNet3 (house denoise limit) -> house loudness / true peak.
# usage: run_english_dub_chain.sh (--text "line" | --text-file F) --out out.wav [--seed 9999] [--ref REF] [--device auto|cpu|cuda] [--atten DB] [--keep] [--dry-run]
# Paths (configurable; defaults = the GPU workstation install folder layout, where this folder holds the venvs, models and ref/):
#   ENDUB_ROOT          install root (default: this script's folder; the GPU workstation uses ~/ai/voice/english-dub-chain)
#   ENDUB_NANO_PYTHON   default $ENDUB_ROOT/venv-nano/bin/python
#   ENDUB_DFN_PYTHON    default $ENDUB_ROOT/venv-dfn3/bin/python
#   ENDUB_DFN_MODEL     default $ENDUB_ROOT/models/DeepFilterNet3
#   ENDUB_WORK_DIR      parent of the intermediate work dir (default: the folder of --out; never a repo "out/" folder)
#   ENDUB_HOUSE_STANDARDS  house-standards.json when this folder is copied outside the repo checkout
#   --ref default $ENDUB_ROOT/ref/c09.wav
# House values: attenuation limit denoise.deepfilternet_atten_lim_db, loudness loudness.integrated_lufs, true peak
#   loudness.true_peak_max_dbtp, GPU gate = house_standards vram gate (workstation.vram).
# Device: auto prefers the GPU (cuda when nvidia-smi exists); --device cpu is a deliberate parallel lane, not a fallback;
#         never stops or starts other processes (llama-coder stays off per the owner rule); nice 10; 4 threads.
# workstation GPU session (skills/workstation-gpu-session, skills/workstation-fan-control, skills/gpu-job-on-shared-workstation): the whole chain runs inside
#   shared/scripts/workstation_gpu_job.sh (session-open -> run under fan_session.sh + thermal_watch.sh with the house workstation.thermal
#   thresholds and the VRAM guard on cuda -> session-close). This driver has no thermal thresholds of its own.
#   ENDUB_SESSION=auto|on|off  (default auto: on when the repo helper is reachable and nvidia-smi or sensors exist)
#   ENDUB_REPO = video-producer checkout holding shared/scripts/workstation_gpu_job.sh (default: two folders above this script)
#   Session, fan and thermal logs go to <OUT without .wav>.session/.
# --dry-run parses and validates the arguments, prints the plan as JSON and exits 0 without loading any model.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="${ENDUB_REPO:-$(cd "$HERE/../../.." 2>/dev/null && pwd)}"; SESSION_HELPER="$REPO/shared/scripts/workstation_gpu_job.sh"
SESSION="${ENDUB_SESSION:-auto}"
hs() { python3 "$HERE/endub_house.py" "$@"; }
ROOT="$(hs root)"
TEXT=""; OUT=""; SEED=9999; REF="$ROOT/ref/c09.wav"; DEVICE=auto; KEEP=0; DRY=0; INNER=0
ATTEN="$(hs get denoise.deepfilternet_atten_lim_db)"
need_val() { [ $# -ge 2 ] || { echo "$1 needs a value" >&2; exit 2; }; }
while [ $# -gt 0 ]; do case "$1" in
  --text) need_val "$@"; TEXT="$2"; shift 2;;
  --text-file) need_val "$@"; [ -f "$2" ] || { echo "text file missing: $2" >&2; exit 2; }; TEXT="$(cat "$2")"; shift 2;;
  --out) need_val "$@"; OUT="$2"; shift 2;;
  --seed) need_val "$@"; SEED="$2"; shift 2;; --ref) need_val "$@"; REF="$2"; shift 2;;
  --device) need_val "$@"; DEVICE="$2"; shift 2;; --atten) need_val "$@"; ATTEN="$2"; shift 2;;
  --keep) KEEP=1; shift;; --dry-run) DRY=1; shift;;
  --inner) INNER=1; shift;;   # internal: the chain body, re-entered inside the GPU session
  -h|--help) sed -n '2,22p' "$0"; exit 0;;
  *) echo "unknown arg $1" >&2; exit 2;; esac; done
[ -n "$TEXT" ] && [ -n "$OUT" ] || { echo "need --text/--text-file and --out" >&2; exit 2; }
case "$DEVICE" in auto|cpu|cuda) ;; *) echo "--device must be auto|cpu|cuda" >&2; exit 2;; esac
case "$SESSION" in auto|on|off) ;; *) echo "ENDUB_SESSION must be auto|on|off" >&2; exit 2;; esac
[[ "$SEED" =~ ^-?[0-9]+$ ]] || { echo "--seed must be an integer" >&2; exit 2; }
[[ "$ATTEN" =~ ^[0-9]+([.][0-9]+)?$ ]] || { echo "--atten must be a number" >&2; exit 2; }
[ -f "$REF" ] || { echo "reference clip missing: $REF" >&2; exit 2; }
NANO_PY="${ENDUB_NANO_PYTHON:-$ROOT/venv-nano/bin/python}"; DFN_PY="${ENDUB_DFN_PYTHON:-$ROOT/venv-dfn3/bin/python}"
export ENDUB_ROOT="$ROOT"
OUT="$(realpath -m "$OUT")"; OUTDIR="$(dirname "$OUT")"
LUFS_T="$(hs get loudness.integrated_lufs)"; TP_T="$(hs get loudness.true_peak_max_dbtp)"
CEIL_MIB="$(hs vram gate_mib)"
pick_device() {
  # the owner prefers the GPU. --device cpu is a deliberate parallel lane, not a fallback.
  # auto = cuda when an NVIDIA GPU is visible, else cpu. VRAM admission and thermals belong to the GPU workstation GPU session
  # (shared/scripts/workstation_gpu_job.sh and, later, skills/gpu-watch), not to this driver.
  if [ "$DEVICE" != auto ]; then echo "$DEVICE"; return; fi
  if command -v nvidia-smi >/dev/null; then echo cuda; else echo cpu; fi
}
session_on() {
  case "$SESSION" in on) return 0;; off) return 1;; esac
  [ -f "$SESSION_HELPER" ] || return 1
  command -v nvidia-smi >/dev/null || command -v sensors >/dev/null
}
if session_on; then SESSION_STATE=on; else SESSION_STATE=off; fi
if [ "$SESSION" = on ] && [ ! -f "$SESSION_HELPER" ]; then echo "ENDUB_SESSION=on but session helper missing: $SESSION_HELPER (set ENDUB_REPO)" >&2; exit 2; fi
if [ "$DRY" = 1 ]; then
  DEV="$(pick_device)"
  TH="{}"; [ -f "$SESSION_HELPER" ] && TH="$(bash "$SESSION_HELPER" thresholds)"
  printf '{"dry_run":true,"device_requested":"%s","device":"%s","seed":%s,"atten_lim_db":%s,"target_lufs":%s,"true_peak_max_dbtp":%s,"vram_gate_mib":%s,"root":"%s","ref":"%s","out":"%s","nano_python":"%s","dfn_python":"%s","session":"%s","session_helper":"%s","thermal":%s}\n' \
    "$DEVICE" "$DEV" "$SEED" "$ATTEN" "$LUFS_T" "$TP_T" "$CEIL_MIB" "$ROOT" "$REF" "$OUT" "$NANO_PY" "$DFN_PY" "$SESSION_STATE" "$SESSION_HELPER" "$TH"
  exit 0
fi

BASE="${OUT%.wav}"; LOGD="$BASE.session"
if [ "$INNER" = 0 ] && [ "$SESSION_STATE" = on ]; then
  DEV="$(pick_device)"
  INNER_ARGS=(--inner --text "$TEXT" --ref "$REF" --out "$OUT" --seed "$SEED" --device "$DEV" --atten "$ATTEN")
  [ "$KEEP" = 1 ] && INNER_ARGS+=(--keep)
  mkdir -p "$LOGD"
  bash "$SESSION_HELPER" session-open --name english-dub --logd "$LOGD"
  set +e
  bash "$SESSION_HELPER" run --name english-dub --logd "$LOGD" --device "$DEV" -- bash "$HERE/run_english_dub_chain.sh" "${INNER_ARGS[@]}"
  RC=$?
  set -e
  bash "$SESSION_HELPER" session-close --name english-dub --logd "$LOGD"
  exit $RC
fi

mkdir -p "$OUTDIR" "${ENDUB_WORK_DIR:-$OUTDIR}"; WORK="$(mktemp -d "${ENDUB_WORK_DIR:-$OUTDIR}/.endub-work.XXXXXX")"
DEV="$(pick_device)"; echo "device=$DEV"
T0=$(date +%s)
nice -n 10 "$NANO_PY" "$HERE/nano_render.py" --text "$TEXT" --ref "$REF" --out "$WORK/01_nano24k.wav" --seed "$SEED" --device "$DEV"
nice -n 10 "$NANO_PY" "$HERE/chain_audio.py" mix "$WORK/01_nano24k.wav" "$WORK/02_mix48k.wav"
nice -n 10 "$DFN_PY" "$HERE/dfn.py" "$WORK/02_mix48k.wav" "$WORK/03_dfn3.wav" "$ATTEN"
nice -n 10 "$NANO_PY" "$HERE/chain_audio.py" level "$WORK/03_dfn3.wav" "$OUT"
M=$(ffmpeg -nostdin -hide_banner -i "$OUT" -af ebur128=peak=true -f null - 2>&1 | sed -n '/Summary/,$p')
LUFS=$(echo "$M" | awk '/ I:/{print $2}'); TP=$(echo "$M" | awk '/Peak:/{print $2}')
DUR=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$OUT")
PV=n/a; PT=n/a
if [ -d "$LOGD" ]; then
  PV=$(awk -F, 'NF>1 && $2+0>m {m=$2+0} END{if (m) print m}' "$LOGD"/vram_english-dub.csv 2>/dev/null || true); [ -n "$PV" ] || PV=n/a
  PT=$(grep -ho 'cpu=[0-9]*' "$LOGD"/thermal_english-dub.log "$LOGD"/english-dub_*.log 2>/dev/null | cut -d= -f2 | sort -n | tail -1 || true); [ -n "$PT" ] || PT=n/a
fi
printf '{"out":"%s","device":"%s","seed":%s,"atten_lim_db":%s,"duration_s":%s,"lufs":%s,"true_peak_dbfs":%s,"peak_gpu_mem_used_mib_nvidia_smi":"%s","peak_tctl_c":"%s","wall_s":%s,"session":"%s"}\n' \
  "$OUT" "$DEV" "$SEED" "$ATTEN" "$DUR" "$LUFS" "$TP" "$PV" "$PT" "$(( $(date +%s) - T0 ))" "$SESSION_STATE" | tee "$BASE.report.json"
[ "$KEEP" = 1 ] && cp -r "$WORK" "$BASE.work" || true
rm -rf "$WORK"
awk -v l="$LUFS" -v t="$TP" -v lt="$LUFS_T" -v tt="$TP_T" 'BEGIN{ if (l < lt - 0.5 || l > lt + 0.5 || t > tt) { print "GATE FAIL: LUFS/TP out of range" > "/dev/stderr"; exit 3 } }'
