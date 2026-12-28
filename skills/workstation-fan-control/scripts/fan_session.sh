#!/usr/bin/env bash
# fan_session.sh [--fan render|full|stock] [--profile power-saver|balanced] [--hot 90] [--cool 80] [--ttl 7200] [--name NAME] -- CMD ARGS...
# Render wrapper: (optional) power profile -> fan preset -> run CMD in its own process group under the thermal guard -> ALWAYS restore
# (EXIT/INT/TERM trap + root dead-man in fans-during-jobs). If `sudo -n fans-during-jobs` is not installed it warns and runs CMD on stock fans (never blocks a render).
# Quiet curve stays the idle default: nothing here is persistent. Logs: $LOGD (default ~/ai/retro-revamp/logs/fan).
set -u
FAN=render; PROF=""; HOT=${HOT_C:-}; COOL=${COOL_C:-}; TTL=7200; NAME=job; LOGD=${LOGD:-$HOME/ai/retro-revamp/logs/fan}  # HOT/COOL empty = thermal_watch.sh reads the house workstation.thermal values
while [ $# -gt 0 ]; do case $1 in --fan) FAN=$2; shift 2;; --profile) PROF=$2; shift 2;; --hot) HOT=$2; shift 2;; --cool) COOL=$2; shift 2;; --ttl) TTL=$2; shift 2;; --name) NAME=$2; shift 2;; --) shift; break;; *) echo "bad arg $1"; exit 2;; esac; done
[ $# -gt 0 ] || { echo "no command"; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd); TW=${THERMAL_WATCH:-$HERE/thermal_watch.sh}; [ -f "$TW" ] || TW="$HERE/../../gpu-job-on-shared-workstation/scripts/thermal_watch.sh"; mkdir -p "$LOGD"; L="$LOGD/${NAME}_$(date +%H%M%S)"
log(){ echo "$(date +%T) [fan_session] $*" | tee -a "$L.log"; }
OF=$(command -v fans-during-jobs || echo /usr/local/sbin/fans-during-jobs); HELP=0; sudo -n "$OF" status >/dev/null 2>&1 && HELP=1
ORIG=$(powerprofilesctl get 2>/dev/null); LOGP=""; WATCH=""; JOB=""
restore(){ trap - EXIT INT TERM; [ -n "$WATCH" ] && kill "$WATCH" 2>/dev/null
  if [ -n "$JOB" ] && kill -0 "$JOB" 2>/dev/null; then kill -CONT -- "-$JOB" 2>/dev/null; kill -TERM -- "-$JOB" 2>/dev/null; log "job group $JOB terminated by wrapper exit"; fi; [ -n "$LOGP" ] && kill "$LOGP" 2>/dev/null
  [ -n "$PROF" ] && powerprofilesctl set "$ORIG" 2>/dev/null
  [ $HELP = 1 ] && { sudo -n "$OF" stock >/dev/null 2>&1; log "fans -> stock"; }
  log "profile restored to $(powerprofilesctl get 2>/dev/null)"; }
trap 'restore' EXIT; trap 'exit 130' INT; trap 'exit 143' TERM
[ -n "$PROF" ] && { powerprofilesctl set "$PROF" && sleep 2; log "profile $ORIG -> $PROF"; }   # curves are per profile: switch BEFORE the preset
if [ "$FAN" != stock ]; then
  if [ $HELP = 1 ]; then sudo -n "$OF" "$FAN" --ttl "$TTL" >>"$L.log" 2>&1 && log "fans -> $FAN" || { log "fan preset FAILED; running on stock fans"; sudo -n "$OF" stock >/dev/null 2>&1; }
  else log "WARNING fans-during-jobs helper not installed (needs the owner's one-time sudo install): running on stock fans"; fi
fi
bash "$HERE/fanlog.sh" "$L.csv" 2 92 & LOGP=$!
setsid "$@" & JOB=$!
env ${HOT:+HOT_C=$HOT} ${COOL:+COOL_C=$COOL} bash "$TW" "$JOB" >>"$L.log" 2>&1 & WATCH=$!
wait "$JOB"; RC=$?; log "job exit $RC"; exit $RC
