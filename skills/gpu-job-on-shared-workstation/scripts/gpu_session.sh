#!/usr/bin/env bash
# One GPU session on a shared workstation: stop a resident GPU service ONCE (user level, never disabled), hold until an end signal
# or a timeout, then ALWAYS restore it (reset-failed + start) and wait for its health check. A transient dead-man unit restores the
# service even if this script is killed. VRAM is sampled for the whole session.
# Usage (background): WORK=~/myjob SERVICE=my-llm.service HEALTH=http://127.0.0.1:PORT/health MAXS=3000 nohup gpu_session.sh &
#   run GPU jobs ...; then: touch "$WORK/.session.end"
set -u
WORK="${WORK:?set WORK}"; SERVICE="${SERVICE:?set SERVICE}"; HEALTH="${HEALTH:?set HEALTH}"; MAXS="${MAXS:-3000}"
LOGD="$WORK/logs"; HB="$WORK/.gpu-session.heartbeat"; END="$WORK/.session.end"; GUARD="${GUARD:-gpu-session-guard}"; mkdir -p "$LOGD"
log(){ echo "$(date '+%F %T') [session] $*" | tee -a "$LOGD/gpu_session.log"; }
rm -f "$END"; touch "$HB"
systemd-run --user --unit="$GUARD" --collect /bin/bash -c "while [ -f $HB ] && [ \$(( \$(date +%s) - \$(stat -c %Y $HB) )) -lt 300 ]; do sleep 15; done; systemctl --user reset-failed $SERVICE; systemctl --user start $SERVICE" >/dev/null 2>&1 || { log "could not create the dead-man guard unit; not stopping $SERVICE"; exit 1; }
SAMP=""; STOP_TS=""; KEEP=""
# REVAMP fix: STOP_TS was unset when the trap fired before the stop (set -u aborted restore). Only restore after a stop.
restore(){ [ -n "$KEEP" ] && kill "$KEEP" 2>/dev/null; [ -z "$STOP_TS" ] && { rm -f "$HB"; systemctl --user stop "$GUARD" 2>/dev/null; return; }; rm -f "$HB"; [ -n "$SAMP" ] && kill "$SAMP" 2>/dev/null; systemctl --user reset-failed "$SERVICE" 2>/dev/null; systemctl --user start "$SERVICE" && log "RESTORE issued"
  for i in $(seq 1 90); do curl -fsS -m2 "$HEALTH" 2>/dev/null | grep -qi ok && { UP=$(date +%s); log "health OK; downtime $((UP-STOP_TS)) s"; echo "${TAG:-session} down=$((UP-STOP_TS))s stop=$(date -d @$STOP_TS +%T) up=$(date -d @$UP +%T)" >> "$LOGD/service_downtime.log"; break; }; sleep 4; done
  systemctl --user stop "$GUARD" 2>/dev/null; }
trap 'restore; exit' EXIT INT TERM
( while [ -f "$HB" ]; do touch "$HB"; sleep 30; done ) & KEEP=$!
log "STOP $SERVICE"; STOP_TS=$(date +%s); systemctl --user stop "$SERVICE"; sleep 6
nvidia-smi --query-gpu=timestamp,memory.used,temperature.gpu --format=csv,noheader,nounits -lms 250 > "$LOGD/vram_session.csv" & SAMP=$!
log "VRAM after stop: $(nvidia-smi --query-gpu=memory.used --format=csv,noheader); other GPU apps: $(nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader | tr '\n' ' ')"
for i in $(seq 1 "$MAXS"); do [ -f "$END" ] && break; sleep 1; done
log "end signal or timeout"
