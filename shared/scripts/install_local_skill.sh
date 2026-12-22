#!/usr/bin/env bash
# Symlinks all MohabMohie/video-producer skills into local coding agents (OpenCode, Gemini, Claude, Codex)
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
for DEST_ROOT in "$HOME/.agents/skills" "$HOME/.gemini/skills" "$HOME/.claude/skills" "$HOME/.codex/skills"; do
  mkdir -p "$DEST_ROOT"
  for SK in "$REPO_ROOT"/skills/*; do
    [[ -d "$SK" ]] || continue
    ln -sfn "$SK" "$DEST_ROOT/$(basename "$SK")"
  done
done
echo "[ok] Linked $(ls -1d "$REPO_ROOT"/skills/* | wc -l) skills from $REPO_ROOT/skills/"
