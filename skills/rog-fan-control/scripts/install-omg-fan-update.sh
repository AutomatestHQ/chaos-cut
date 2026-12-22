#!/usr/bin/env bash
# install-omg-fan-update.sh: OWNER ONLY, needs sudo (agents never run sudo and never see the password).
# Updates an ALREADY installed /usr/local/sbin/omg-fan to the repo copy, with a dated backup, then verifies.
# Run from the repo root:
#   P=skills/rog-fan-control/scripts; B=/usr/local/sbin/omg-fan.bak-$(date +%F); sudo cp -a /usr/local/sbin/omg-fan "$B" && sudo install -m 0755 -o root -g root $P/omg-fan /usr/local/sbin/omg-fan && diff -q /usr/local/sbin/omg-fan $P/omg-fan && echo INSTALLED
# (the line Mohab ran on 2026-12-13 03:52 Cairo, generalised: source is the repo copy, backup name carries today's date)
# First install on a machine without omg-fan: use install-omg-fan.sh instead (it also writes the sudoers line).
# Does not touch /etc/sudoers.d, systemd units or the running fan mode. Nothing is deleted.
set -eu
D=$(cd "$(dirname "$0")" && pwd); SRC=$D/omg-fan; DST=/usr/local/sbin/omg-fan
bash -n "$SRC"
if [ "${1:-}" = "--dry-run" ]; then
  echo "would back up $DST to $DST.bak-$(date +%F) (if it exists) and install $SRC"; diff -q "$DST" "$SRC" || true; exit 0
fi
[ "$(id -u)" = 0 ] || { echo "run with sudo (owner only)"; exit 1; }
if [ -e "$DST" ]; then
  B=$DST.bak-$(date +%F); [ -e "$B" ] && B=$B-$(date +%H%M)
  cp -a "$DST" "$B"; echo "backup: $B"
fi
install -m 0755 -o root -g root "$SRC" "$DST"
diff -q "$DST" "$SRC" && echo INSTALLED
