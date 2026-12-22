#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Shared CLI positional path validation guard (Issue #108 W1 / #105).
# Rejects empty, dash-prefixed (^-) and numeric file/output/report arguments
# before any shell redirection (`> "$REP"`) can create stray CWD files from dash-prefixed tokens.

vp_is_bad_path() {
  local val="${1:-}"
  if [[ -z "$val" ]]; then
    return 0
  fi
  if [[ "$val" =~ ^-?[0-9]+(\.[0-9]+)?$ ]] || [[ "$val" == -* ]]; then
    return 0
  fi
  return 1
}

vp_guard_path() {
  local tool="$1" role="$2" val="${3:-}"
  if vp_is_bad_path "$val"; then
    echo "${tool}: invalid ${role} path '${val}' (empty, numeric, or dash-prefixed)" >&2
    return 2
  fi
  return 0
}

vp_guard_io() {
  local tool="$1" in_path="${2:-}" out_path="${3:-}" rep_path="${4:-}"
  vp_guard_path "$tool" "input" "$in_path" || return 2
  vp_guard_path "$tool" "output" "$out_path" || return 2
  if [[ -n "$rep_path" ]]; then
    vp_guard_path "$tool" "report" "$rep_path" || return 2
  fi
  if [[ ! -f "$in_path" ]]; then
    echo "${tool}: input file not found: $in_path" >&2
    return 2
  fi
  if [[ "$in_path" == "$out_path" ]]; then
    echo "${tool}: IN and OUT must differ ($in_path)" >&2
    return 2
  fi
  local abs_in abs_out
  abs_in=$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$in_path" 2>/dev/null || echo "$in_path")
  abs_out=$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$out_path" 2>/dev/null || echo "$out_path")
  if [[ "$abs_in" == "$abs_out" ]]; then
    echo "${tool}: IN and OUT must differ ($in_path)" >&2
    return 2
  fi
  return 0
}
