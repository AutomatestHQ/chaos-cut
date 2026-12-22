#!/usr/bin/env bash
# Remove gpuwatch: stop and disable the user unit, restore fans/profile (the daemon does it on SIGTERM), remove the unit,
# the ~/.local/bin links and (unless --keep-files) PREFIX, the config and the state dirs. --dry-run prints the steps.
#   bash uninstall.sh [--prefix DIR] [--keep-files] [--dry-run]
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
PREFIX="$HERE"; [ -d "$PREFIX/lib/gpuwatch" ] || PREFIX="$HOME/.local/share/gpuwatch"; KEEP=0; DRY=0
while [ $# -gt 0 ]; do case $1 in --prefix) PREFIX=$2; shift 2;; --keep-files) KEEP=1; shift;; --dry-run) DRY=1; shift;; *) echo "bad arg $1"; exit 2;; esac; done
run(){ if [ $DRY = 1 ]; then echo "DRY: $*"; else "$@"; fi; }
UNIT="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/gpuwatch.service"
run systemctl --user disable --now gpuwatch.service
run rm -f "$UNIT"
run systemctl --user daemon-reload
for n in gpuwatch gpusched rogwatch rogsched; do [ -L "$HOME/.local/bin/$n" ] && run rm -f "$HOME/.local/bin/$n"; done
if [ $KEEP = 0 ]; then
  [ -d "$PREFIX/lib/gpuwatch" ] && run rm -rf "$PREFIX"
  run rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/gpuwatch" "$HOME/.local/state/gpuwatch"
fi
echo "gpuwatch removed (prefix $PREFIX, keep-files=$KEEP)"
