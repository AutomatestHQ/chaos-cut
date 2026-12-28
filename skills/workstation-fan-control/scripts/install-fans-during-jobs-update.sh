#!/usr/bin/env bash
# install-fans-during-jobs-update.sh: OWNER ONLY, needs sudo (agents never run sudo and never see the password).
# Updates an ALREADY installed /usr/local/sbin/fans-during-jobs to the repo copy, with a dated backup, then verifies.
# Run from the repo root:
#   P=skills/workstation-fan-control/scripts; B=/usr/local/sbin/fans-during-jobs.bak-$(date +%F); sudo cp -a /usr/local/sbin/fans-during-jobs "$B" && sudo install -m 0755 -o root -g root $P/fans-during-jobs /usr/local/sbin/fans-during-jobs && diff -q /usr/local/sbin/fans-during-jobs $P/fans-during-jobs && echo INSTALLED
# (the line the owner ran on 2026-12-13 03:52 Cairo, generalised: source is the repo copy, backup name carries today's date)
# First install on a machine without fans-during-jobs: use install-fans-during-jobs.sh instead (it also writes the sudoers line).
# Does not touch /etc/sudoers.d, systemd units or the running fan mode. Nothing is deleted.
set -eu
D=$(cd "$(dirname "$0")" && pwd); SRC=$D/fans-during-jobs; DST=/usr/local/sbin/fans-during-jobs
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
