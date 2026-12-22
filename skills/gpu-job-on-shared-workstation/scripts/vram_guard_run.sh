#!/usr/bin/env bash
# Run one GPU job under a VRAM ceiling: poll nvidia-smi every 200 ms, kill the job if TOTAL used memory (desktop included) passes LIMIT_MIB,
# and log the peak. Set LIMIT a little under your gate (e.g. gate 4768 MiB on a 6 GB card -> guard 4740).
# Usage: LOGD=~/myjob/logs vram_guard_run.sh NAME LIMIT_MIB -- cmd args...
NAME=$1; LIM=$2; shift 3; LOGD="${LOGD:-.}"; mkdir -p "$LOGD"; LOG="$LOGD/vram_$NAME.csv"; : > "$LOG"
"$@" & P=$!; PEAK=0
while kill -0 $P 2>/dev/null; do
  U=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1); echo "$(date +%T.%N | cut -c1-12),$U" >> "$LOG"
  [ "$U" -gt "$PEAK" ] && PEAK=$U
  if [ "$U" -gt "$LIM" ]; then echo "VRAM_GUARD: $U MiB > $LIM -> killing $P" >&2; kill -TERM $P; sleep 2; kill -KILL $P 2>/dev/null; fi
  sleep 0.2
done; wait $P; RC=$?
echo "VRAM_PEAK_MIB=$PEAK rc=$RC name=$NAME" | tee -a "$LOGD/vram_peaks.log"; exit $RC
