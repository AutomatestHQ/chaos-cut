#!/usr/bin/env bash
# fan_bench.sh [-d SECONDS=240] [-p power-saver|balanced] [-m "stock render full stock"] [-c COOL_START_C=62]
# Same fixed combined load per config: CPU x264 (nice 10, 7 threads) + GPU fp16 matmul. Reports per config: peak/avg Tctl, GPU temp,
# average CPU/GPU clocks, CPU encode frames, GPU iterations. Cools to the same start temperature first. Aborts a run at 92 C.
# Refuses to start while another process is using the GPU or the CPU is hot. Fans restored to stock after every config.
set -u
D=240; PROF=power-saver; MODES="stock render full stock"; CS=62; PY=${PY:-$HOME/voice-env/venvs/tts/bin/python}
while getopts d:p:m:c: o; do case $o in d) D=$OPTARG;; p) PROF=$OPTARG;; m) MODES=$OPTARG;; c) CS=$OPTARG;; esac; done
HERE=$(cd "$(dirname "$0")" && pwd); OUTD=${OUTD:-$HOME/ai/retro-revamp/logs/fan}; mkdir -p "$OUTD"; S="$OUTD/summary_${PROF}_$(date +%H%M%S).txt"
OF=$(command -v fans-during-jobs || echo /usr/local/sbin/fans-during-jobs); sudo -n "$OF" status >/dev/null 2>&1 || { echo "fans-during-jobs helper not installed (owner runs install-fans-during-jobs.sh once)"; exit 1; }
[ -n "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ] && { echo "another process uses the GPU; not benchmarking"; exit 1; }
ORIG=$(powerprofilesctl get); trap 'sudo -n "$OF" stock >/dev/null 2>&1; powerprofilesctl set "$ORIG"; sudo -n "$OF" stock >/dev/null 2>&1' EXIT
powerprofilesctl set "$PROF"; sleep 2; sudo -n "$OF" stock >/dev/null
tctl(){ sensors | awk '/Tctl/{gsub(/[+°C]/,"",$2); print int($2); exit}'; }
i=0
for M in $MODES; do i=$((i+1)); R="$OUTD/bench_${PROF}_${i}_${M}"
  for w in $(seq 1 90); do [ "$(tctl)" -le "$CS" ] && break; sleep 5; done; echo "[$M] start Tctl=$(tctl)" | tee -a "$S"
  [ "$M" != stock ] && sudo -n "$OF" "$M" --ttl $((D+600)) >/dev/null
  bash "$HERE/fanlog.sh" "$R.csv" 2 92 & LP=$!
  nice -n 10 ffmpeg -nostdin -v error -stats_period 5 -progress "$R.ff" -f lavfi -i "testsrc2=size=1920x1080:rate=60" -t "$D" -c:v libx264 -preset slow -threads 7 -f null - 2>>"$R.err" & FP=$!
  $PY "$HERE/load_gpu.py" "$D" > "$R.gpu" 2>&1 & GP=$!
  wait $FP; wait $GP; kill $LP 2>/dev/null; sudo -n "$OF" stock >/dev/null
  python3 - "$R.csv" "$R.ff" "$R.gpu" "$M" >> "$S" <<'PY'
import sys,csv,re
rows=list(csv.DictReader(open(sys.argv[1]))); f=lambda k:[float(r[k]) for r in rows if r[k]]
av=lambda x:sum(x)/len(x) if x else 0
fr=re.findall(r'frame=(\d+)',open(sys.argv[2]).read()); gp=open(sys.argv[3]).read().strip()
print(f"{sys.argv[4]:7s} n={len(rows)} Tctl peak={max(f('tctl')):.0f} avg={av(f('tctl')):.1f} | GPU peak={max(f('gpu_c')):.0f} avg={av(f('gpu_c')):.1f} | cpuMHz={av(f('cpu_mhz_avg')):.0f} gpuMHz={av(f('gpu_sm_mhz')):.0f} gpuW={av(f('gpu_w')):.1f} | rpm cpu={av(f('fan_cpu')):.0f} gpu={av(f('fan_gpu')):.0f} | x264 frames={fr[-1] if fr else '?'} | {gp.splitlines()[-1] if gp else 'no gpu out'}")
PY
  tail -1 "$S"
done
echo "summary: $S"
