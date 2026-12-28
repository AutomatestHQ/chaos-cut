#!/usr/bin/env bash
# workstation-guard system install. Run once from the repo root (owner, sudo):  sudo bash skills/gpu-watch/workstation-guard/system/install-system.sh
# Does NOT reboot, does NOT touch llama-coder, Grok/agy config, opencode.json or the Data drive.
set -uo pipefail
[ "$EUID" -eq 0 ] || { echo "Please run with sudo"; exit 1; }
S=$(cd "$(dirname "$0")" && pwd); OWNER_HOME=$(getent passwd "${SUDO_USER:-root}" | cut -d: -f6); B=$OWNER_HOME/ai/workstation-guard/backup-system; L=$OWNER_HOME/ai/workstation-guard/logs/install-system.log
mkdir -p "$OWNER_HOME/ai/workstation-guard/logs"
mkdir -p "$B" /etc/workstation-guard; exec > >(tee -a "$L") 2>&1
echo "=== workstation-guard install $(date '+%F %T %Z') ==="
# Backups of anything pre-existing (no-clobber)
for f in /etc/default/earlyoom /etc/sysctl.d/90-workstation-guard.conf; do [ -e "$f" ] && cp -n "$f" "$B/$(echo "$f" | tr / _).orig"; done
sysctl kernel.sysrq kernel.panic kernel.panic_on_oops kernel.softlockup_panic kernel.hardlockup_panic kernel.nmi_watchdog > "$B/sysctl-before.txt"
# 1) earlyoom (29 KB package)
if ! dpkg -s earlyoom >/dev/null 2>&1; then apt-get install -y earlyoom && echo installed-by-workstation-guard > /etc/workstation-guard/earlyoom.installed; fi
install -m 644 "$S/earlyoom.default" /etc/default/earlyoom
systemctl enable earlyoom && systemctl restart earlyoom
# 2) kernel auto-recovery sysctls (live now + persistent)
install -m 644 "$S/90-workstation-guard.conf" /etc/sysctl.d/90-workstation-guard.conf
sysctl -p /etc/sysctl.d/90-workstation-guard.conf
# 3) NVIDIA GPU hang guard
for legacy_unit in /etc/systemd/system/*-gpu-hang-guard.service; do
  [ -e "$legacy_unit" ] || continue
  [ "$(basename "$legacy_unit")" = "workstation-gpu-hang-guard.service" ] && continue
  echo "WARN: legacy unit detected ($legacy_unit); uninstall legacy *-gpu-hang-guard units before enabling workstation-gpu-hang-guard to avoid duplicate guards."
done
install -m 755 "$S/gpu-hang-guard.sh" /usr/local/sbin/workstation-gpu-hang-guard
install -m 644 "$S/workstation-gpu-hang-guard.service" /etc/systemd/system/workstation-gpu-hang-guard.service
systemctl daemon-reload && systemctl enable --now workstation-gpu-hang-guard.service
# 4) Hardware watchdog (AMD FCH sp5100_tco; Ubuntu blacklists it by default). Applied at NEXT boot only.
if modprobe sp5100_tco 2>/dev/null && ls /dev/watchdog0 >/dev/null 2>&1; then
  echo sp5100_tco > /etc/modules-load.d/workstation-guard-watchdog.conf
  mkdir -p /etc/systemd/system.conf.d
  printf '[Manager]\nRuntimeWatchdogSec=60s\nRebootWatchdogSec=5min\n' > /etc/systemd/system.conf.d/90-workstation-guard-watchdog.conf
  echo "HW watchdog: sp5100_tco OK -> RuntimeWatchdogSec=60s from next boot"; wdctl 2>/dev/null | head -5
else
  echo "HW watchdog: sp5100_tco not usable on this board -> skipped"; modprobe -r sp5100_tco 2>/dev/null
  dmesg | grep -i sp5100 | tail -3
fi
echo "--- verify ---"
sysctl kernel.sysrq kernel.panic kernel.panic_on_oops kernel.softlockup_panic kernel.hardlockup_panic kernel.nmi_watchdog
systemctl is-active earlyoom workstation-gpu-hang-guard; journalctl -u earlyoom -n 6 --no-pager
echo "=== done ==="
