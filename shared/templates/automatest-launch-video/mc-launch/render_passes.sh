#!/usr/bin/env bash
# Render the passes of a shot: render_passes.sh <project> <suffix> [passes...]
#   default passes: back front            (delivery passes)
#   QA passes:      back front gfx        (gfx = graphics-only, presenter not composited, stage drift frozen)
#   determinism:    a second run with another suffix, plus chunk renders when CHUNK_SPLIT=<seconds> is set
set -euo pipefail
cd "$(dirname "$0")"
PROJ=$1; SUF=$2; shift 2; PASSES=${*:-back front}
RUN=${RUN_WRAPPER:-}   # optional compute wrapper, e.g. a job scheduler on a shared workstation
for p in $PASSES; do $RUN node render.mjs "$PROJ" $p "$PROJ-$p-$SUF" 2>&1 | { grep -v "CJS build\|editor?import" || true; } | tail -2; done
if [ -n "${CHUNK_SPLIT:-}" ]; then
  for p in back front; do
    $RUN node render.mjs "$PROJ" $p "$PROJ-$p-$SUF-chunk0" 0 "$CHUNK_SPLIT" 2>&1 | { grep -v "CJS build\|editor?import" || true; } | tail -1
    $RUN node render.mjs "$PROJ" $p "$PROJ-$p-$SUF-chunk1" "$CHUNK_SPLIT" 1e9 2>&1 | { grep -v "CJS build\|editor?import" || true; } | tail -1
  done
fi
echo PASSES_DONE
