#!/usr/bin/env bash
# ONE-TIME, run by the owner (needs his sudo password; agents never see it):
#   sudo bash ~/ai/retro-revamp/fan/install-fans-during-jobs.sh            install
#   sudo bash ~/ai/retro-revamp/fan/install-fans-during-jobs.sh --uninstall  full rollback (restores stock fans first)
# Installs exactly two root-owned files, nothing touches boot, initramfs, drivers or units:
#   /usr/local/sbin/fans-during-jobs  and  /etc/sudoers.d/fans-during-jobs (validated with visudo -cf; allows ONLY that script, no args wildcard abuse: it takes presets only)
set -eu
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
U=${SUDO_USER:?run through sudo}; D=$(cd "$(dirname "$0")" && pwd)
if [ "${1:-}" = "--uninstall" ]; then
  [ -x /usr/local/sbin/fans-during-jobs ] && /usr/local/sbin/fans-during-jobs stock || true
  rm -f /etc/sudoers.d/fans-during-jobs /usr/local/sbin/fans-during-jobs; echo "fans-during-jobs removed"; exit 0
fi
bash -n "$D/fans-during-jobs"
T=$(mktemp); echo "$U ALL=(root) NOPASSWD: /usr/local/sbin/fans-during-jobs" > "$T"
visudo -cf "$T" >/dev/null || { echo "sudoers check failed; nothing installed"; rm -f "$T"; exit 1; }
install -o root -g root -m 0755 "$D/fans-during-jobs" /usr/local/sbin/fans-during-jobs
install -o root -g root -m 0440 "$T" /etc/sudoers.d/fans-during-jobs; rm -f "$T"
visudo -c >/dev/null && echo "installed. test: sudo -n fans-during-jobs status" || { rm -f /etc/sudoers.d/fans-during-jobs; echo "sudoers invalid, removed"; exit 1; }
