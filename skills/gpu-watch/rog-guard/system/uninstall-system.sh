#!/usr/bin/env bash
# Undo everything install-system.sh did (owner, sudo):  sudo bash skills/gpu-watch/rog-guard/system/uninstall-system.sh
set -uo pipefail; [ "$EUID" -eq 0 ] || { echo "Please run with sudo"; exit 1; }
OWNER_HOME=$(getent passwd "${SUDO_USER:-root}" | cut -d: -f6); B=$OWNER_HOME/ai/rog-guard/backup-system
systemctl disable --now rog-gpu-hang-guard.service; rm -f /etc/systemd/system/rog-gpu-hang-guard.service /usr/local/sbin/rog-gpu-hang-guard
rm -f /etc/sysctl.d/90-rog-guard.conf
# restore live sysctl values recorded before install
[ -f "$B/sysctl-before.txt" ] && sed 's/ //g' "$B/sysctl-before.txt" | while read -r kv; do sysctl -w "$kv"; done
rm -f /etc/modules-load.d/rog-guard-watchdog.conf /etc/systemd/system.conf.d/90-rog-guard-watchdog.conf
if [ -f "$B/_etc_default_earlyoom.orig" ]; then cp "$B/_etc_default_earlyoom.orig" /etc/default/earlyoom; fi
if [ -f /etc/rog-guard/earlyoom.installed ]; then systemctl disable --now earlyoom; apt-get remove -y earlyoom; fi
rm -rf /etc/rog-guard; systemctl daemon-reload; echo "rog-guard system parts removed (log: /var/log/rog-guard.log kept)"
