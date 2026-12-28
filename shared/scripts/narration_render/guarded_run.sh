#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# FALLBACK thermal guard for one command. gpusched (through shared/scripts/workstation_gpu_job.sh) stays the DEFAULT way to run a job.
# Use this only when the owner has said to proceed and gpusched cannot run the job, for example its fan rule (a fan reading 0 RPM while a
# temperature is above 55 C) false-triggers on a flaky fan sensor, as on 2026-12-13. It does NOT replace the queue: check nobody else is
# using the GPU first, and keep llama-coder stopped. Because it bypasses the scheduler it needs the owner's go-ahead, given explicitly:
#   GUARD_OWNER_OK=1   (without it the script refuses to start anything)
#
# usage: GUARD_OWNER_OK=1 guarded_run.sh LOGPREFIX -- command args...
#   Runs the command in its own process group and samples the CPU (Tctl) and the GPU (nvidia-smi) temperature every GUARD_INTERVAL s.
#   Abort rule (the owner's emergency rule of 2026-12-13): CPU above GUARD_CPU_C (default 90) OR GPU above GUARD_GPU_C (default 85),
#   sustained for GUARD_SUSTAIN_S seconds (default 30). A reading back at or below the limit resets that sensor's timer.
#   The command's process group gets SIGTERM, then SIGKILL 2 s later if still alive; exit code 97 = stopped hot.
#   If a temperature cannot be read, the script stops the job (fail closed) instead of running unguarded.
#   GUARD_INTERVAL seconds between samples (default 5)
#   GUARD_LOGDIR   where LOGPREFIX.guard.log goes (default ./logs)
# The log ends with "END rc=<exit code> max_tctl=<C> max_gpu=<C> max_vram_mib=<MiB>"; copy those peaks into the delivery notes.
[ "${GUARD_OWNER_OK:-0}" = 1 ] || { echo "guarded_run: refusing: this fallback bypasses gpusched. Run only after the owner said to proceed, and set GUARD_OWNER_OK=1 to record that." >&2; exit 2; }
P="${1:?usage: guarded_run.sh LOGPREFIX -- command args...}"; shift 2
CPU_LIM="${GUARD_CPU_C:-90}"; GPU_LIM="${GUARD_GPU_C:-85}"; SUSTAIN="${GUARD_SUSTAIN_S:-30}"
STEP="${GUARD_INTERVAL:-5}"; LOGD="${GUARD_LOGDIR:-./logs}"; mkdir -p "$LOGD"; LOG="$LOGD/$P.guard.log"
command -v sensors >/dev/null || { echo "guarded_run: sensors not found (lm-sensors); refusing to run unguarded" >&2; exit 2; }
HAVE_GPU=0; command -v nvidia-smi >/dev/null && HAVE_GPU=1
setsid "$@" &
PID=$!; MAXT=0; MAXG=0; MAXV=0; HOT=0; CPU_SINCE=0; GPU_SINCE=0
stop_job() {
  kill -TERM -- "-$PID" 2>/dev/null; sleep 2; kill -0 "$PID" 2>/dev/null && kill -KILL -- "-$PID" 2>/dev/null
  echo STOPPED_HOT >> "$LOG"; HOT=1
}
while kill -0 "$PID" 2>/dev/null; do
  NOW=$(date +%s)
  T=$(sensors | awk '/Tctl/{gsub(/[+°C]/,"",$2); print int($2); exit}')
  G=""; V=0
  if [ "$HAVE_GPU" = 1 ]; then
    G=$(nvidia-smi --query-gpu=temperature.gpu --format=csv,noheader,nounits | head -1 | tr -d ' ')
    V=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1 | tr -d ' '); V=${V:-0}
  fi
  if ! [[ "$T" =~ ^[0-9]+$ ]] || { [ "$HAVE_GPU" = 1 ] && ! [[ "$G" =~ ^[0-9]+$ ]]; }; then
    echo "$(date +%T) SAFETY STOP cannot read a temperature (tctl='$T' gpu='$G')" | tee -a "$LOG"; stop_job; break
  fi
  G=${G:-0}
  echo "$(date +%T) tctl=$T gpu=$G vram=$V" >> "$LOG"
  [ "$T" -gt "$MAXT" ] && MAXT=$T; [ "$G" -gt "$MAXG" ] && MAXG=$G; [ "$V" -gt "$MAXV" ] && MAXV=$V
  if [ "$T" -gt "$CPU_LIM" ]; then [ "$CPU_SINCE" = 0 ] && CPU_SINCE=$NOW; else CPU_SINCE=0; fi
  if [ "$HAVE_GPU" = 1 ] && [ "$G" -gt "$GPU_LIM" ]; then [ "$GPU_SINCE" = 0 ] && GPU_SINCE=$NOW; else GPU_SINCE=0; fi
  if { [ "$CPU_SINCE" != 0 ] && [ $((NOW - CPU_SINCE)) -ge "$SUSTAIN" ]; } || { [ "$GPU_SINCE" != 0 ] && [ $((NOW - GPU_SINCE)) -ge "$SUSTAIN" ]; }; then
    echo "$(date +%T) SAFETY STOP tctl=$T gpu=$G (CPU > $CPU_LIM or GPU > $GPU_LIM sustained $SUSTAIN s)" | tee -a "$LOG"; stop_job; break
  fi
  sleep "$STEP"
done
wait "$PID"; RC=$?
[ "$HOT" = 1 ] && RC=97
echo "$(date +%T) END rc=$RC max_tctl=$MAXT max_gpu=$MAXG max_vram_mib=$MAXV" | tee -a "$LOG"
exit $RC
