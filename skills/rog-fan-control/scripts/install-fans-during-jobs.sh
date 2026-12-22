#!/usr/bin/env bash
# install-fans-during-jobs.sh [--uninstall]: user-level install of the "fans 100% while a gpusched job runs" companion.
# No sudo needed for this script. It needs the root helper /usr/local/sbin/omg-fan and its sudoers line
# (owner one-time install: install-omg-fan.sh; update: install-omg-fan-update.sh).
# Installs (copies, nothing is moved or deleted):
#   ~/.local/share/omg-fans-during-jobs/fans_during_jobs.py
#   ~/.config/systemd/user/omg-fans-during-jobs.service   (rendered from systemd/omg-fans-during-jobs.service)
# then: systemctl --user daemon-reload && systemctl --user enable --now omg-fans-during-jobs.service
# An existing installed copy is backed up next to itself with a dated suffix first.
set -eu
D=$(cd "$(dirname "$0")" && pwd); SK=$(dirname "$D")
LIB=${XDG_DATA_HOME:-$HOME/.local/share}/omg-fans-during-jobs
UNITDIR=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
UNIT=$UNITDIR/omg-fans-during-jobs.service
STAMP=$(date +%F-%H%M)
if [ "${1:-}" = "--uninstall" ]; then
  systemctl --user disable --now omg-fans-during-jobs.service || true
  echo "companion stopped (it restores omg-fan stock when it stops)."
  echo "files kept in place: $LIB and $UNIT (remove them yourself if you want; this script deletes nothing)."
  echo "fans now: sudo -n /usr/local/sbin/omg-fan status"; exit 0
fi
python3 -m py_compile "$D/fans_during_jobs.py"
mkdir -p "$LIB" "$UNITDIR"
[ -e "$LIB/fans_during_jobs.py" ] && cp -a "$LIB/fans_during_jobs.py" "$LIB/fans_during_jobs.py.bak-$STAMP"
[ -e "$UNIT" ] && cp -a "$UNIT" "$UNIT.bak-$STAMP"
install -m 0755 "$D/fans_during_jobs.py" "$LIB/fans_during_jobs.py"
sed "s|@LIB@|$LIB|" "$SK/systemd/omg-fans-during-jobs.service" > "$UNIT"
systemctl --user daemon-reload
systemctl --user enable --now omg-fans-during-jobs.service
sleep 3
echo "--- verify ---"
systemctl --user is-enabled omg-fans-during-jobs.service; systemctl --user is-active omg-fans-during-jobs.service
sudo -n /usr/local/sbin/omg-fan status || echo "omg-fan not installed or sudo -n not allowed: run the owner install first"
cat "${XDG_STATE_HOME:-$HOME/.local/state}/omg-fans-during-jobs/status.json" 2>/dev/null || true; echo
