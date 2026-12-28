#!/usr/bin/env bash
# heavy-run.sh [-m MEMMAX] [-s SWAPMAX] [-n NAME] [--] CMD...
# Runs CMD in its own systemd user scope (outside the Grok Bot app scope) with hard
# memory caps and a high OOM score, so a runaway job is killed alone and early.
# Defaults: MemoryMax=10G, MemorySwapMax=2G (override with -m/-s or HEAVY_MEM/HEAVY_SWAP).
set -u
MEM=${HEAVY_MEM:-10G}; SWAP=${HEAVY_SWAP:-2G}; NAME=job
while getopts "m:s:n:h" o; do case $o in
  m) MEM=$OPTARG;; s) SWAP=$OPTARG;; n) NAME=$OPTARG;;
  *) sed -n '2,6p' "$0"; exit 2;; esac; done
shift $((OPTIND-1)); [ "${1:-}" = "--" ] && shift
[ $# -gt 0 ] || { sed -n '2,6p' "$0"; exit 2; }
NAME=$(printf %s "$NAME" | tr -c 'A-Za-z0-9_.' '_')
exec systemd-run --user --scope --quiet --collect --slice=heavy.slice \
  --unit="heavy-${NAME}-$$-$(date +%s).scope" \
  -p MemoryMax="$MEM" -p MemorySwapMax="$SWAP" -p OOMPolicy=stop \
  /usr/bin/choom -n 900 -- "$@"
