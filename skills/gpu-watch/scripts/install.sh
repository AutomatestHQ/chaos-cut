#!/usr/bin/env bash
# Install gpuwatch from this repo onto ANY Linux machine (user level, no sudo):
#   bash skills/gpu-watch/scripts/install.sh [--prefix DIR] [--no-service] [--with-pynvml] [--dry-run]
# Copies the package, device profiles and a snapshot of shared/house-standards.json to PREFIX, writes PREFIX/bin launchers,
# links gpuwatch/gpusched (and rogwatch/rogsched aliases) into ~/.local/bin, detects the hardware into ~/.config/gpuwatch/device.json,
# renders ~/.config/systemd/user/gpuwatch.service, enables it, then runs gpuwatch doctor. Re-run to upgrade (same steps).
# Undo: bash PREFIX/uninstall.sh (or skills/gpu-watch/scripts/uninstall.sh --prefix DIR).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); SKILL=$(cd "$HERE/.." && pwd); REPO=$(cd "$SKILL/../.." && pwd)
PREFIX="$HOME/.local/share/gpuwatch"; SERVICE=1; PYNVML=0; DRY=0
while [ $# -gt 0 ]; do case $1 in --prefix) PREFIX=$2; shift 2;; --no-service) SERVICE=0; shift;; --with-pynvml) PYNVML=1; shift;; --dry-run) DRY=1; shift;; *) echo "bad arg $1"; exit 2;; esac; done
run(){ if [ $DRY = 1 ]; then echo "DRY: $*"; else "$@"; fi; }
PY=$(command -v python3) || { echo "python3 >= 3.8 required (see INSTALL.md)"; exit 2; }
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' || { echo "python3 >= 3.8 required"; exit 2; }
BIN="$HOME/.local/bin"; UNITD="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
echo "gpuwatch install: prefix=$PREFIX service=$SERVICE pynvml=$PYNVML dry=$DRY"
run mkdir -p "$PREFIX/lib" "$PREFIX/bin" "$PREFIX/profiles" "$BIN"
run cp -r "$SKILL/scripts/gpuwatch" "$PREFIX/lib/"
run cp "$REPO/shared/house-standards.json" "$PREFIX/lib/house-standards.json"
run cp "$SKILL"/profiles/*.json "$PREFIX/profiles/"
run cp "$SKILL/bin/gpuwatch" "$SKILL/bin/gpusched" "$PREFIX/bin/"
run cp "$SKILL/scripts/gate.py" "$PREFIX/bin/gate.py"   # contract gate; export VP_GPU_WATCH_CMD="python3 $PREFIX/bin/gate.py" to point callers at it
run cp "$SKILL/scripts/uninstall.sh" "$PREFIX/uninstall.sh"
run cp "$SKILL/templates/README.install.md" "$PREFIX/README.md"
run cp "$SKILL/templates/ROLLBACK.install.md" "$PREFIX/ROLLBACK.md"
[ $DRY = 1 ] || { find "$PREFIX/lib/gpuwatch" -name __pycache__ -prune -exec rm -r {} + 2>/dev/null || true; chmod +x "$PREFIX/bin/"*; echo "$(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo unknown) $(date -Iseconds)" > "$PREFIX/INSTALLED_FROM"; }
if [ $PYNVML = 1 ]; then
  run "$PY" -m venv "$PREFIX/venv"; run "$PREFIX/venv/bin/pip" install -q -r "$SKILL/requirements-optional.txt"; PY="$PREFIX/venv/bin/python"
fi
for n in gpuwatch gpusched; do run ln -sfn "$PREFIX/bin/$n" "$BIN/$n"; done
run ln -sfn "$PREFIX/bin/gpuwatch" "$BIN/rogwatch"; run ln -sfn "$PREFIX/bin/gpusched" "$BIN/rogsched"
export GPUWATCH_HOUSE="$PREFIX/lib/house-standards.json" GPUWATCH_PROFILES="$PREFIX/profiles"
run "$PY" "$PREFIX/bin/gpuwatch" detect --write >/dev/null
if [ $SERVICE = 1 ]; then
  command -v systemctl >/dev/null || { echo "no systemctl: run '$PREFIX/bin/gpuwatch serve' under your init system (INSTALL.md)"; exit 0; }
  run mkdir -p "$UNITD"
  if [ $DRY = 1 ]; then echo "DRY: render $UNITD/gpuwatch.service"; else sed "s#@PREFIX@#$PREFIX#g; s#@PY@#$PY#g" "$SKILL/templates/gpuwatch.service" > "$UNITD/gpuwatch.service"; fi
  run systemctl --user daemon-reload
  run systemctl --user enable --now gpuwatch.service
  run systemctl --user restart gpuwatch.service
  [ $DRY = 1 ] || sleep 6
fi
[ $DRY = 1 ] || "$PY" "$PREFIX/bin/gpuwatch" doctor || echo "doctor reported problems (see above); the install itself completed"
