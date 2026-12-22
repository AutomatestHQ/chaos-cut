#!/usr/bin/env bash
# ONE-TIME, run by the owner (needs his sudo password; agents never see it):
#   sudo bash ~/ai/omg-revamp/fan/install-omg-fan.sh            install
#   sudo bash ~/ai/omg-revamp/fan/install-omg-fan.sh --uninstall  full rollback (restores stock fans first)
# Installs exactly two root-owned files, nothing touches boot, initramfs, drivers or units:
#   /usr/local/sbin/omg-fan  and  /etc/sudoers.d/omg-fan (validated with visudo -cf; allows ONLY that script, no args wildcard abuse: it takes presets only)
set -eu
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
U=${SUDO_USER:?run through sudo}; D=$(cd "$(dirname "$0")" && pwd)
if [ "${1:-}" = "--uninstall" ]; then
  [ -x /usr/local/sbin/omg-fan ] && /usr/local/sbin/omg-fan stock || true
  rm -f /etc/sudoers.d/omg-fan /usr/local/sbin/omg-fan; echo "omg-fan removed"; exit 0
fi
bash -n "$D/omg-fan"
T=$(mktemp); echo "$U ALL=(root) NOPASSWD: /usr/local/sbin/omg-fan" > "$T"
visudo -cf "$T" >/dev/null || { echo "sudoers check failed; nothing installed"; rm -f "$T"; exit 1; }
install -o root -g root -m 0755 "$D/omg-fan" /usr/local/sbin/omg-fan
install -o root -g root -m 0440 "$T" /etc/sudoers.d/omg-fan; rm -f "$T"
visudo -c >/dev/null && echo "installed. test: sudo -n omg-fan status" || { rm -f /etc/sudoers.d/omg-fan; echo "sudoers invalid, removed"; exit 1; }
