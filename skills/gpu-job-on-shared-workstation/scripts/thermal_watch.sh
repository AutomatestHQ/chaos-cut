#!/usr/bin/env bash
# Watch CPU and GPU temperature while a job runs; pause (SIGSTOP) the WHOLE job above HOT_C and resume (SIGCONT) below COOL_C.
# REVAMP: signals the job's process group (ffmpeg, torch workers and other children included), not only the parent PID,
# and always resumes the job on exit so it is never left stopped.
# Thresholds come from house keys workstation.thermal.* (pause, resume, abort); env HOT_C / COOL_C / ABORT_C override (tests, owner tuning).
# Above ABORT_C the whole job tree is killed (a hot laptop reboots at 95-96 C). `thermal_watch.sh --preflight` blocks until the box is below the pause point (exit 95 if already at the abort point).
# Usage: thermal_watch.sh PID      (start the job with `setsid` so it has its own process group)
set -u
HS="$(dirname "$0")/../../../shared/scripts/house_standards.py"
hk(){ python3 "$HS" get "workstation.thermal.$1" 2>/dev/null; }
ARG=${1:?pid or --preflight}; P=$ARG; HOT=${HOT_C:-$(hk pause_c)}; COOL=${COOL_C:-$(hk resume_c)}; ABORT=${ABORT_C:-$(hk abort_c)}; STOPPED=0
PG=$(ps -o pgid= -p "$P" 2>/dev/null | tr -d ' '); MYPG=$(ps -o pgid= -p $$ | tr -d ' ')
tree(){ local p=$1; echo "$p"; for c in $(pgrep -P "$p" 2>/dev/null); do tree "$c"; done; }
sig(){ # $1 = STOP|CONT
  if [ -n "$PG" ] && [ "$PG" != "$MYPG" ]; then kill -"$1" -- "-$PG" 2>/dev/null
  else for q in $(tree "$P"); do kill -"$1" "$q" 2>/dev/null; done; fi; }
trap '[ $STOPPED = 1 ] && sig CONT' EXIT INT TERM
CPU_CMD=${SENSORS_CMD:-sensors}; GPU_CMD=${SMI_CMD:-nvidia-smi}
cpu(){ $CPU_CMD 2>/dev/null | awk '/Package id 0|Tctl|Tdie/{gsub(/[+°C]/,"",$0); for(i=1;i<=NF;i++) if($i+0>0){print int($i); exit}}'; }
gpu(){ $GPU_CMD --query-gpu=temperature.gpu --format=csv,noheader,nounits 2>/dev/null | head -1; }
if [ "$ARG" = "--preflight" ]; then
  while :; do C=$(cpu); G=$(gpu); T=$(( ${C:-0} > ${G:-0} ? ${C:-0} : ${G:-0} ))
    [ "$T" -ge "$ABORT" ] && { echo "preflight: ${T}C at or above abort point"; exit 95; }
    [ "$T" -lt "$HOT" ] && { echo "preflight ok at ${T}C"; exit 0; }
    echo "cooling before launch (${T}C)"; sleep "${POLL_S:-5}"; done
fi
while kill -0 "$P" 2>/dev/null; do
  C=$(cpu); G=$(gpu); T=$(( ${C:-0} > ${G:-0} ? ${C:-0} : ${G:-0} )); echo "$(date +%T) cpu=${C:-?} gpu=${G:-?}"
  if [ "$T" -ge "$ABORT" ]; then echo "ABORT at ${T}C: killing job tree"; STOPPED=0; sig CONT; sig KILL; exit 95; fi
  if [ $STOPPED = 0 ] && [ "$T" -ge "$HOT" ]; then sig STOP; STOPPED=1; echo "paused group at ${T}C"; fi
  if [ $STOPPED = 1 ] && [ "$T" -le "$COOL" ]; then sig CONT; STOPPED=0; echo "resumed group at ${T}C"; fi
  sleep "${POLL_S:-5}"
done
