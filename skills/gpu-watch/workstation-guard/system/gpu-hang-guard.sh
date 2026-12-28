#!/usr/bin/env bash
# workstation-gpu-hang-guard: reboot automatically when the NVIDIA GPU is wedged and the desktop is frozen.
# Signature from 2026-12-04: "nvidia-modeset: ERROR: GPU:0: Error while waiting for GPU progress"
# every ~5 s for 2.5 h (after Xid 119 GSP timeout + Xid 154 "GPU Reset Required").
# Trigger: >= 12 progress errors within 120 s, or Xid 79 (GPU fallen off the bus) -> 60 s grace, recheck, reboot.
# Disable without uninstalling: touch /etc/workstation-guard/gpu-guard.disabled (then it only logs).
DRY=${GPU_GUARD_DRYRUN:-}; LOG=${GPU_GUARD_LOG:-/var/log/workstation-guard.log}; N=${GPU_GUARD_COUNT:-12}; WIN=${GPU_GUARD_WINDOW:-120}
log(){ echo "$(date '+%F %T %Z') $*" >> "$LOG"; [ -z "$DRY" ] && logger -t workstation-gpu-hang-guard "$*"; }
src(){ if [ -n "$DRY" ]; then cat; else journalctl -k -f -n 0 -o cat; fi; }
log "started (threshold $N errors / ${WIN}s)"
declare -a ts=()
src | while IFS= read -r line; do
  now=$(date +%s); hit=0; hard=0
  case "$line" in
    *"Error while waiting for GPU progress"*) hit=1 ;;
    *"NVRM: Xid"*": 79,"*|*"fallen off the bus"*) hard=1 ;;
    *"NVRM: Xid"*) log "seen: $line" ;;
  esac
  [ $hit = 0 ] && [ $hard = 0 ] && continue
  ts+=("$now"); keep=(); for t in "${ts[@]}"; do [ $((now-t)) -le $WIN ] && keep+=("$t"); done; ts=("${keep[@]}")
  if [ $hard = 1 ] || [ ${#ts[@]} -ge $N ]; then
    log "GPU hang detected (${#ts[@]} errors in ${WIN}s, hard=$hard): $line"
    if [ -e /etc/workstation-guard/gpu-guard.disabled ]; then log "disabled flag present -> not rebooting"; ts=(); continue; fi
    [ -n "$DRY" ] && { log "DRYRUN: would reboot"; ts=(); continue; }
    wall "workstation-guard: NVIDIA GPU hang detected. Rebooting in 60 s. (touch /etc/workstation-guard/gpu-guard.disabled to cancel)" 2>/dev/null
    sleep 60
    recent=$(journalctl -k --since "-60s" -o cat | grep -c -E "Error while waiting for GPU progress|fallen off the bus")
    if [ -e /etc/workstation-guard/gpu-guard.disabled ] || { [ $hard = 0 ] && [ "$recent" -lt 3 ]; }; then
      log "hang cleared or cancelled (recent=$recent) -> not rebooting"; ts=(); continue; fi
    log "still hung (recent=$recent) -> rebooting"; sync
    ( sleep 120; log "clean reboot stuck -> sysrq emergency reboot"; echo s > /proc/sysrq-trigger; sleep 3; echo u > /proc/sysrq-trigger; sleep 3; echo b > /proc/sysrq-trigger ) &
    systemctl reboot
    sleep 300
  fi
done
