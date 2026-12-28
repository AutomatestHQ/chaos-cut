#!/usr/bin/env bash
# fanlog.sh OUT.csv [INTERVAL_S=2] [STOP_C=92] : read-only sampler (no sudo). Exits 3 when any temperature >= STOP_C.
set -euo pipefail
usage() { echo "Usage: fanlog.sh OUT.csv [INTERVAL_S=2] [STOP_C=92]" >&2; }
case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  --) shift ;;
  -*) echo "fanlog: unknown option $1" >&2; usage; exit 2 ;;
esac
[[ $# -ge 1 ]] || { usage; exit 2; }
HERE_FL=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$HERE_FL/../../../shared/scripts/cli_path_guard.sh"
OUT=$1; IV=${2:-2}; STOP=${3:-92}
vp_guard_path "fanlog" "output" "$OUT" || { usage; exit 2; }
hw(){ for h in /sys/class/hwmon/hwmon*; do [ "$(cat $h/name)" = "$1" ] && { echo $h; return; }; done; }
K=$(hw k10temp); A=$(hw asus); Z=$(hw acpitz); N=$(hw nvme); C=$(hw asus_custom_fan_curve)
echo "t,tctl,acpitz,nvme,gpu_c,gpu_sm_mhz,gpu_w,gpu_util,fan_cpu,fan_gpu,cpu_mhz_avg,profile,curve_en,load1" > "$OUT"
while true; do
  g=$(nvidia-smi --query-gpu=temperature.gpu,clocks.sm,power.draw,utilization.gpu --format=csv,noheader,nounits | tr -d ' ')
  tc=$(( $(cat $K/temp1_input)/1000 )); az=$(( $(cat $Z/temp1_input)/1000 )); nv=$(( $(cat $N/temp1_input)/1000 ))
  mhz=$(awk '{s+=$1;n++}END{printf "%d",s/n/1000}' /sys/devices/system/cpu/cpu*/cpufreq/scaling_cur_freq)
  echo "$(date +%s),$tc,$az,$nv,$g,$(cat $A/fan1_input),$(cat $A/fan2_input),$mhz,$(cat /sys/firmware/acpi/platform_profile),$(cat $C/pwm1_enable),$(cut -d' ' -f1 /proc/loadavg)" >> "$OUT"
  gc=${g%%,*}; mx=$tc; [ $az -gt $mx ] && mx=$az; [ "${gc:-0}" -gt $mx ] && mx=$gc
  [ $mx -ge $STOP ] && { echo "STOP: $mx C" >&2; exit 3; }
  sleep $IV
done
