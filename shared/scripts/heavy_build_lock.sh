#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Advisory heavy-build mutex wrapper for ChaosCut CPU/FFmpeg/Whisper/render scripts (#156).
# Serializes heavy media jobs through /run/user/<uid>/ce-heavy-build.lock alongside ChaosEngine
# heavy builds with `nice -n 12 ionice -c 3`, preventing nested deadlocks via CE_HEAVY_BUILD_LOCK_HELD=1
# and degrading cleanly on Windows or environments without flock(1).
#
# Direct CLI usage:
#   bash shared/scripts/heavy_build_lock.sh [--lock PATH] -- CMD [ARGS...]
#
# Sourced self-reexec usage (after --help / argument validation):
#   source "$REPO/shared/scripts/heavy_build_lock.sh"
#   ce_heavy_build_reexec "$0" "$@"

_CE_HEAVY_LOCK_HELPER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

ce_heavy_build_is_posix() {
  local sys_name
  sys_name=$(uname -s 2>/dev/null || echo "")
  case "$sys_name" in
    MINGW*|MSYS*|CYGWIN*|Windows_NT|"") return 1 ;;
    *) return 0 ;;
  esac
}

_ce_heavy_build_has_symlink_component() {
  local p="$1"
  [ -L "$p" ] && return 0
  local cur="$p"
  while [ -n "$cur" ] && [ "$cur" != "/" ] && [ "$cur" != "." ]; do
    if [ -L "$cur" ]; then
      return 0
    fi
    local next
    next=$(dirname "$cur")
    [ "$next" = "$cur" ] && break
    cur="$next"
  done
  return 1
}

# Returns:
#   0 -> printed valid lock path
#   1 -> no writable lock directory available (clean fallback)
#   2 -> symlink lock path / component detected (FAIL CLOSED)
ce_heavy_build_lock_path() {
  local explicit="${1:-${CE_HEAVY_BUILD_LOCK_PATH:-}}"
  if [ -n "$explicit" ]; then
    if _ce_heavy_build_has_symlink_component "$explicit"; then
      echo "heavy_build_lock: refusing symlink lock path: $explicit" >&2
      return 2
    fi
    local parent
    parent=$(dirname "$explicit")
    if [ -d "$parent" ] && [ -w "$parent" ]; then
      printf '%s\n' "$explicit"
      return 0
    fi
    echo "heavy_build_lock: warning: explicit lock directory unavailable, running unlocked: $parent" >&2
    return 1
  fi
  local uid
  uid=$(id -u 2>/dev/null || echo "1000")
  if [ -d "/run/user/${uid}" ] && [ ! -L "/run/user/${uid}" ] && [ -w "/run/user/${uid}" ]; then
    local cand="/run/user/${uid}/ce-heavy-build.lock"
    if [ -L "$cand" ]; then
      echo "heavy_build_lock: refusing symlink lock path: $cand" >&2
      return 2
    fi
    printf '%s\n' "$cand"
    return 0
  fi
  if [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -d "$XDG_RUNTIME_DIR" ] && [ ! -L "$XDG_RUNTIME_DIR" ] && [ -w "$XDG_RUNTIME_DIR" ]; then
    local cand="${XDG_RUNTIME_DIR%/}/ce-heavy-build.lock"
    if _ce_heavy_build_has_symlink_component "$cand"; then
      echo "heavy_build_lock: refusing symlink lock path: $cand" >&2
      return 2
    fi
    printf '%s\n' "$cand"
    return 0
  fi
  return 1
}

_ce_heavy_build_build_prio() {
  _CE_HEAVY_PRIO=()
  if command -v nice >/dev/null 2>&1 && nice -n 12 true >/dev/null 2>&1; then
    _CE_HEAVY_PRIO+=(nice -n 12)
  fi
  if command -v ionice >/dev/null 2>&1 && ionice -c 3 true >/dev/null 2>&1; then
    _CE_HEAVY_PRIO+=(ionice -c 3)
  fi
}

_ce_heavy_build_ancestor_holds_lock() {
  local lock_path="$1"
  [ -r /proc/locks ] && [ -e "$lock_path" ] && [ ! -L "$lock_path" ] || return 1
  local dev_ino dev ino maj min target
  dev_ino=$(stat -c '%d %i' "$lock_path" 2>/dev/null || true)
  [ -n "$dev_ino" ] || return 1
  read -r dev ino <<<"$dev_ino"
  maj=$(( ((dev >> 8) & 0xfff) | ((dev >> 32) & ~0xfff) ))
  min=$(( (dev & 0xff) | ((dev >> 12) & 0xfff00) ))
  printf -v target '%02x:%02x:%s' "$maj" "$min" "$ino"

  local ancestors=" " pid="$$" depth=0 stat_line rest _state ppid
  while [ "$pid" -gt 1 ] 2>/dev/null && [ "$depth" -lt 64 ]; do
    ancestors+="${pid} "
    [ -r "/proc/${pid}/stat" ] || break
    stat_line=$(<"/proc/${pid}/stat") || break
    rest="${stat_line##*) }"
    read -r _state ppid _ <<<"$rest"
    [ -n "${ppid:-}" ] && [ "$ppid" -ne "$pid" ] 2>/dev/null || break
    pid="$ppid"
    depth=$((depth + 1))
  done

  local _id ltype _adv lmode holder devino _rest
  while read -r _id ltype _adv lmode holder devino _rest; do
    if [ "$ltype" = "FLOCK" ] && [ "$lmode" = "WRITE" ] && [ "$devino" = "$target" ]; then
      case "$ancestors" in
        *" ${holder} "*) return 0 ;;
      esac
    fi
  done < /proc/locks
  return 1
}

_ce_heavy_build_exec_locked() {
  local lock_path="$1"
  shift
  # Prefer O_NOFOLLOW + owner-checked Python fcntl.flock acquisition to eliminate flock(1) path TOCTOU.
  if [ -f "$_CE_HEAVY_LOCK_HELPER_DIR/heavy_build_lock.py" ] && command -v python3 >/dev/null 2>&1; then
    exec python3 "$_CE_HEAVY_LOCK_HELPER_DIR/heavy_build_lock.py" --lock "$lock_path" -- "$@"
  fi
  _ce_heavy_build_build_prio
  exec flock -x "$lock_path" env CE_HEAVY_BUILD_LOCK_HELD=1 "${_CE_HEAVY_PRIO[@]}" "$@"
}

ce_heavy_build_reexec() {
  local script_path="$1"
  shift
  if [ "${CE_HEAVY_BUILD_LOCK_HELD:-0}" = "1" ]; then
    return 0
  fi
  if ! ce_heavy_build_is_posix || ! command -v flock >/dev/null 2>&1; then
    export CE_HEAVY_BUILD_LOCK_HELD=1
    return 0
  fi
  local lock_path="" rc=0
  lock_path=$(ce_heavy_build_lock_path "") || rc=$?
  if [ "$rc" -eq 2 ]; then
    return 1
  fi
  if [ "$rc" -ne 0 ] || [ -z "$lock_path" ]; then
    export CE_HEAVY_BUILD_LOCK_HELD=1
    return 0
  fi
  if _ce_heavy_build_ancestor_holds_lock "$lock_path"; then
    export CE_HEAVY_BUILD_LOCK_HELD=1
    return 0
  fi
  _ce_heavy_build_exec_locked "$lock_path" bash "$script_path" "$@"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  set -euo pipefail
  _LOCK_OVERRIDE=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --lock)
        [ $# -ge 2 ] || { echo "Usage: heavy_build_lock.sh [--lock PATH] -- CMD [ARGS...]" >&2; exit 2; }
        _LOCK_OVERRIDE="$2"
        shift 2
        ;;
      -h|--help)
        echo "Usage: heavy_build_lock.sh [--lock PATH] -- CMD [ARGS...]" >&2
        exit 0
        ;;
      --)
        shift
        break
        ;;
      *)
        break
        ;;
    esac
  done
  if [ $# -eq 0 ]; then
    echo "Usage: heavy_build_lock.sh [--lock PATH] -- CMD [ARGS...]" >&2
    exit 2
  fi
  if [ "${CE_HEAVY_BUILD_LOCK_HELD:-0}" = "1" ]; then
    exec "$@"
  fi
  if ! ce_heavy_build_is_posix || ! command -v flock >/dev/null 2>&1; then
    exec env CE_HEAVY_BUILD_LOCK_HELD=1 "$@"
  fi
  _LOCK_PATH=""
  _LOCK_RC=0
  _LOCK_PATH=$(ce_heavy_build_lock_path "$_LOCK_OVERRIDE") || _LOCK_RC=$?
  if [ "$_LOCK_RC" -eq 2 ]; then
    exit 1
  fi
  if [ "$_LOCK_RC" -ne 0 ] || [ -z "$_LOCK_PATH" ]; then
    exec env CE_HEAVY_BUILD_LOCK_HELD=1 "$@"
  fi
  if _ce_heavy_build_ancestor_holds_lock "$_LOCK_PATH"; then
    exec env CE_HEAVY_BUILD_LOCK_HELD=1 "$@"
  fi
  _ce_heavy_build_exec_locked "$_LOCK_PATH" "$@"
fi
