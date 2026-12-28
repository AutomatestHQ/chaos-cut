#!/usr/bin/env bash
# workstation_focus_desktop.sh: lower CPU/IO priority of heavy desktop apps so local LLM or media jobs keep memory/CPU headroom.
# Ported from the GPU workstation host tuning helper (2026-12-05). Never closes apps and never touches grok, llama-server, opencode, earlyoom, or gpuwatch.
# Usage: workstation_focus_desktop.sh [status|apply|--dry-run] [--help]
# Rollback: an unprivileged user cannot lower nice values again (ulimit -e = 0); restart the app or use sudo renice -n 0 -p <pid>.
set -euo pipefail

DEFAULT_PAT='/opt/zoom/|/opt/google/chrome/|idea-IU|/jetbrains|JetBrains|VSCode-linux|/opt/teamviewer|/usr/bin/zoom'
PAT="${WORKSTATION_FOCUS_PAT:-$DEFAULT_PAT}"
SLOTS_URL="${LLAMA_SLOTS_URL:-http://127.0.0.1:18080/slots}"
MODE="${1:-status}"

case "$MODE" in
  status|apply|--dry-run) ;;
  -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
  *) echo "workstation_focus_desktop: usage: $0 [status|apply|--dry-run]" >&2; exit 2 ;;
esac

list_pids() {
  if [ -n "${WORKSTATION_FOCUS_PIDS+x}" ]; then
    for p in $WORKSTATION_FOCUS_PIDS; do
      [ -n "$p" ] && echo "$p"
    done
    return 0
  fi
  pgrep -u "${USER:-$(id -un)}" -f "$PAT" 2>/dev/null || true
}

is_protected_cmd() {
  case "$1" in
    *grok*|*llama-server*|*opencode*|*earlyoom*|*gpuwatch*) return 0 ;;
    *) return 1 ;;
  esac
}

if [ "$MODE" = "apply" ] || [ "$MODE" = "--dry-run" ]; then
  n=0
  skipped=0
  while IFS= read -r p; do
    [ -n "$p" ] || continue
    cmd=""
    if [ -r "/proc/$p/cmdline" ]; then
      cmd="$(tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null || true)"
    elif [ -n "${WORKSTATION_FOCUS_FAKE_CMD:-}" ]; then
      cmd="$WORKSTATION_FOCUS_FAKE_CMD"
    fi
    if [ -n "$cmd" ] && is_protected_cmd "$cmd"; then
      skipped=$((skipped + 1))
      continue
    fi
    if [ "$MODE" = "--dry-run" ]; then
      echo "[dry-run] would renice pid=$p (${cmd:-unknown})"
      n=$((n + 1))
      continue
    fi
    for t in /proc/"$p"/task/*; do
      [ -e "$t" ] || continue
      renice -n 19 -p "${t##*/}" >/dev/null 2>&1 || true
    done
    ionice -c3 -p "$p" >/dev/null 2>&1 || true
    n=$((n + 1))
  done < <(list_pids)
  if [ "$MODE" = "--dry-run" ]; then
    echo "dry-run targeted=$n skipped=$skipped"
    exit 0
  fi
  echo "reniced $n processes to 19 (skipped $skipped protected)"
fi

if [ -r /proc/loadavg ]; then
  echo "--- load: $(cut -d' ' -f1-3 /proc/loadavg)"
fi
if [ -r /proc/pressure/cpu ]; then
  echo "--- PSI cpu some avg10=$(awk '/some/{print $2}' /proc/pressure/cpu)"
fi
if command -v free >/dev/null 2>&1; then
  free -m | awk 'NR==2{print "--- mem avail MB:",$7} NR==3{print "--- swap used MB:",$3}'
fi
python3 - "$SLOTS_URL" <<'PY' 2>/dev/null || echo "--- qwen: not reachable"
import json, sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=2) as r:
    slots = json.load(r)
print("--- qwen busy:", [s.get("is_processing") for s in slots])
PY
