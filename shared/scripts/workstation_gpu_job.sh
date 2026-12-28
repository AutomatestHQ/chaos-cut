#!/usr/bin/env bash
# workstation_gpu_job.sh: one shared workstation GPU-job session helper for the english dub chain and other GPU jobs.
# It joins the three workstation skills into one call:
#   skills/workstation-gpu-session + skills/gpu-job-on-shared-workstation: VRAM gate/guard (house workstation.vram), resident-service state and health log
#   skills/gpu-job-on-shared-workstation/scripts/thermal_watch.sh: house workstation.thermal pause/resume/abort, whole process tree
#   skills/workstation-fan-control/scripts/fan_session.sh: render fan preset, restored on exit (stock fans if fans-during-jobs is not installed)
#
# Usage:
#   workstation_gpu_job.sh thresholds
#       print the house values as JSON: thermal pause/resume/abort (workstation.thermal), VRAM gate and guard (workstation.vram)
#   workstation_gpu_job.sh session-open  --name NAME --logd DIR
#       log llama-coder state and health before the GPU work; never starts or stops it (owner rule: llama-coder stays off)
#   workstation_gpu_job.sh session-close --name NAME --logd DIR
#       log llama-coder state and health after the GPU work; never restarts it; writes the session line to service_downtime.log
#   workstation_gpu_job.sh run --name NAME --logd DIR [--device cpu|cuda] [--vram MiB] [--mem MiB] [--cpu-ok] [--inter-tile-yield-ms MS] -- CMD ARGS...
#       joins the gpu-watch queue first (skills/gpu-watch/scripts/gpu_gate.sh run -> gpusched run): strict FIFO per device (cuda = gpu
#       queue, cpu = cpu queue), RAM/CPU/GPU/temperature protection before the start, the job runs in its own isolated worker, and a
#       failing sibling never affects it. Exit 75 = not granted in time (hold), 3 = no GPU (or the CPU queue when --cpu-ok).
#       The granted job re-enters this script (GPUSCHED_JOB set): with the gpuwatch service running its governor owns the fans, so CMD
#       runs under thermal_watch.sh directly; without GPUSCHED_JOB (WORKSTATION_GPU_JOB_NO_QUEUE=1) the fan session runs as before.
#       Prefers CUDA over Vulkan (CHAOSCUT_GPU_BACKEND_PREF="cuda,vulkan"), enforces nice -n 10, CPU threads <= 7 (workstation.job_rules),
#       CPU pause/abort from house workstation.watch.protect.{pause,abort}.cpu_temp_c, and optional --inter-tile-yield-ms >= 0 pacing
#       (exported as CHAOSCUT_INTER_TILE_YIELD_MS). On cuda CMD runs under the whole-card VRAM guard at the house guard_mib limit.
#       Exit code = CMD exit code.
# Overrides for tests: WORKSTATION_GPU_JOB_FAN_SESSION, WORKSTATION_GPU_JOB_THERMAL_WATCH, WORKSTATION_GPU_JOB_VRAM_GUARD (script paths),
#   LLAMA_HEALTH (default http://127.0.0.1:18080/health), LLAMA_SERVICE (default llama-coder.service).
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
HS="$REPO/shared/scripts/house_standards.py"
FAN="${WORKSTATION_GPU_JOB_FAN_SESSION:-$REPO/skills/workstation-fan-control/scripts/fan_session.sh}"
TW="${WORKSTATION_GPU_JOB_THERMAL_WATCH:-$REPO/skills/gpu-job-on-shared-workstation/scripts/thermal_watch.sh}"
VG="${WORKSTATION_GPU_JOB_VRAM_GUARD:-$REPO/skills/gpu-job-on-shared-workstation/scripts/vram_guard_run.sh}"
GATE="${WORKSTATION_GPU_JOB_GATE:-$REPO/skills/gpu-watch/scripts/gpu_gate.sh}"
HEALTH="${LLAMA_HEALTH:-http://127.0.0.1:18080/health}"; SERVICE="${LLAMA_SERVICE:-llama-coder.service}"
hk(){ python3 "$HS" get "$1"; }

CMD_NAME="${1:-}"; shift || true
NAME=job; LOGD=""; DEVICE=cpu; VRAM=0; MEM=""; CPUOK=""; INTER_TILE_YIELD_MS=""
MAX_CPU_THREADS=7
export CHAOSCUT_GPU_BACKEND_PREF="${CHAOSCUT_GPU_BACKEND_PREF:-cuda,vulkan}"
_cap_threads(){
  local v="${1:-}"
  if [[ "$v" =~ ^[0-9]+$ ]] && [ "$v" -ge 1 ] && [ "$v" -le "$MAX_CPU_THREADS" ]; then
    echo "$v"
  elif [[ "$v" =~ ^[0-9]+$ ]] && [ "$v" -lt 1 ]; then
    echo 1
  else
    echo "$MAX_CPU_THREADS"
  fi
}
while [ $# -gt 0 ]; do case "$1" in
  --name) NAME="$2"; shift 2;; --logd) LOGD="$2"; shift 2;; --device) DEVICE="$2"; shift 2;;
  --vram) VRAM="$2"; shift 2;; --mem) MEM="$2"; shift 2;; --cpu-ok) CPUOK=--cpu-ok; shift;;
  --inter-tile-yield-ms)
    [ $# -ge 2 ] || { echo "workstation_gpu_job: --inter-tile-yield-ms requires a non-negative integer" >&2; exit 2; }
    [[ "$2" =~ ^[0-9]+$ ]] || { echo "workstation_gpu_job: --inter-tile-yield-ms must be a non-negative integer (got '$2')" >&2; exit 2; }
    INTER_TILE_YIELD_MS="$2"; shift 2;;
  --) shift; break;; *) echo "workstation_gpu_job: bad arg $1" >&2; exit 2;; esac; done
if [ -n "$INTER_TILE_YIELD_MS" ]; then
  export CHAOSCUT_INTER_TILE_YIELD_MS="$INTER_TILE_YIELD_MS"
elif [ -n "${CHAOSCUT_INTER_TILE_YIELD_MS:-}" ]; then
  [[ "$CHAOSCUT_INTER_TILE_YIELD_MS" =~ ^[0-9]+$ ]] || { echo "workstation_gpu_job: CHAOSCUT_INTER_TILE_YIELD_MS must be a non-negative integer (got '$CHAOSCUT_INTER_TILE_YIELD_MS')" >&2; exit 2; }
fi

case "$CMD_NAME" in
  thresholds)
    printf '{"pause_c":%s,"resume_c":%s,"abort_c":%s,"cpu_pause_c":%s,"cpu_abort_c":%s,"vram_gate_mib":%s,"vram_guard_mib":%s,"max_threads":%s,"gpu_backend_pref":"%s"}\n' \
      "$(hk workstation.thermal.pause_c)" "$(hk workstation.thermal.resume_c)" "$(hk workstation.thermal.abort_c)" \
      "$(hk workstation.watch.protect.pause.cpu_temp_c)" "$(hk workstation.watch.protect.abort.cpu_temp_c)" \
      "$(python3 "$HS" vram gate_mib)" "$(python3 "$HS" vram guard_mib)" \
      "$MAX_CPU_THREADS" "$CHAOSCUT_GPU_BACKEND_PREF";;
  session-open|session-close)
    [ -n "$LOGD" ] || { echo "workstation_gpu_job: --logd required" >&2; exit 2; }
    mkdir -p "$LOGD"
    ST="$(systemctl --user is-active "$SERVICE" 2>/dev/null || true)"; [ -n "$ST" ] || ST=unknown
    if curl -fsS -m2 "$HEALTH" 2>/dev/null | grep -qi ok; then H=ok; else H=down; fi
    PHASE="${CMD_NAME#session-}"
    echo "$(date '+%F %T') [$NAME] session-$PHASE $SERVICE=$ST health=$H (left as found: llama-coder stays off per owner rule, never started or stopped here)" | tee -a "$LOGD/gpu_session.log"
    if [ "$PHASE" = close ]; then echo "$NAME session-$PHASE $SERVICE=$ST health=$H $(date +%T)" >> "$LOGD/service_downtime.log"; fi;;
  run)
    [ -n "$LOGD" ] || { echo "workstation_gpu_job: --logd required" >&2; exit 2; }
    [ $# -gt 0 ] || { echo "workstation_gpu_job: no command" >&2; exit 2; }
    case "$DEVICE" in cpu|cuda) ;; *) echo "workstation_gpu_job: --device cpu|cuda" >&2; exit 2;; esac
    [[ "$VRAM" =~ ^[0-9]+$ ]] || { echo "workstation_gpu_job: --vram must be a non-negative integer" >&2; exit 2; }
    GUARD_MIB="$(python3 "$HS" vram guard_mib)"
    if [ "$DEVICE" = cuda ] && [ "$VRAM" -gt "$GUARD_MIB" ]; then
      echo "workstation_gpu_job: --vram $VRAM exceeds whole-card guard $GUARD_MIB MiB" >&2
      exit 2
    fi
    export OMP_NUM_THREADS="$(_cap_threads "${OMP_NUM_THREADS:-}")"
    export MKL_NUM_THREADS="$(_cap_threads "${MKL_NUM_THREADS:-}")"
    export OPENBLAS_NUM_THREADS="$(_cap_threads "${OPENBLAS_NUM_THREADS:-}")"
    export NUMEXPR_NUM_THREADS="$(_cap_threads "${NUMEXPR_NUM_THREADS:-}")"
    mkdir -p "$LOGD"
    if [ -f "$GATE" ] && [ -z "${GPUSCHED_JOB:-}" ] && [ "${WORKSTATION_GPU_JOB_NO_QUEUE:-}" != 1 ]; then   # queue first; the granted job re-enters below with GPUSCHED_JOB set
      QD=cuda; [ "$DEVICE" = cpu ] && QD=cpu
      if [ "$QD" = cuda ] && [ "$VRAM" -le 0 ]; then
        VRAM=1024
      fi
      YIELD_ARGS=(); [ -n "$INTER_TILE_YIELD_MS" ] && YIELD_ARGS=(--inter-tile-yield-ms "$INTER_TILE_YIELD_MS")
      exec bash "$GATE" run --name "$NAME" --vram "$VRAM" ${MEM:+--mem "$MEM"} --device "$QD" $CPUOK -- bash "$0" run --name "$NAME" --logd "$LOGD" --device "$DEVICE" --vram "$VRAM" "${YIELD_ARGS[@]}" -- "$@"
    fi
    MANAGED=0; [ -n "${GPUSCHED_JOB:-}" ] && MANAGED=1
    if [ "${GPUSCHED_LANE:-}" = cpu ]; then DEVICE=cpu; export CUDA_VISIBLE_DEVICES=; fi   # the queue gave this job the CPU lane
    bash "$TW" --preflight >> "$LOGD/thermal_$NAME.log" 2>&1 || { echo "workstation_gpu_job: thermal preflight failed (see $LOGD/thermal_$NAME.log)" >&2; exit 95; }
    WRAP=(); [ "$DEVICE" = cuda ] && command -v nvidia-smi >/dev/null && WRAP=("$VG" "$NAME" "$GUARD_MIB" --)
    if [ "$MANAGED" != 1 ]; then   # no running gpuwatch governor: the fan session owns the fans as before
      LOGD="$LOGD" bash "$FAN" --fan render --name "$NAME" -- "${WRAP[@]}" nice -n 10 "$@"; RC=$?
    else
      setsid "${WRAP[@]}" nice -n 10 "$@" & JOB=$!; bash "$TW" "$JOB" >> "$LOGD/thermal_$NAME.log" 2>&1 & TWP=$!
      wait "$JOB"; RC=$?; kill "$TWP" 2>/dev/null
    fi
    exit $RC;;
  *) sed -n '2,20p' "$0"; exit 2;;
esac
