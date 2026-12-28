#!/usr/bin/env bash
# Shell face of the one GPU gate and the job queue, for wrappers such as workstation_gpu_job.sh and workstation-gpu-session.
#   bash gpu_gate.sh run --name NAME --vram MiB [--mem MiB] [--device cuda|cpu] [--cpu-ok] -- CMD ARGS...
#       queue the job (strict FIFO, gpu queue for cuda, cpu queue for cpu), wait for its turn, run CMD, exit with its exit code.
#       75 = not granted in time or held (retry later), 3 = no GPU and no --cpu-ok. With $VP_GPU_WATCH_CMD set (a custom gate command)
#       the gate contract is used instead of the queue: lease, run CMD, release.
#   G=$(bash gpu_gate.sh acquire NAME VRAM_MIB [cpu-ok] [--mem MiB] [--pid PID]); RC=$?; eval "$G"
#     -> LANE=gpu|cpu|none LEASE=id MANAGED=0|1 REASON=...   (script keeps its own process; the lease lives as long as PID)
#   bash gpu_gate.sh release LEASE
# The gate command is $VP_GPU_WATCH_CMD when set, else "python3 <this dir>/gate.py". On "run" it holds a VRAM lease for PID.
# Exit: 0 run (LANE=gpu) or, with cpu-ok on a device without a GPU, LANE=cpu (the caller's explicit choice); 75 hold; 3 no_gpu.
# MANAGED=1 when the answer came from a running gpuwatch service (its governor owns the fans); 0 = direct probe only.
# Any gate failure is a hold (fail closed). An unknown VP_GPU_* environment variable is a stderr error and a hold (75).
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
read -r -a GATE <<< "${VP_GPU_WATCH_CMD:-python3 $HERE/gate.py}"
SCHED=("python3" "$HERE/../bin/gpusched")
acquire() {  # NAME VRAM CPUOK MEM PID
  local MEMARG=(); [ -n "$4" ] && MEMARG=(--mem-mib "$4")
  OUT=$("${GATE[@]}" --job "$1" --vram-mib "$2" --json --lease --pid "$5" "${MEMARG[@]}" 2>/dev/null); RC=$?
  python3 - "$OUT" "$RC" "$3" <<'PY'
import json, shlex, sys
out, rc, cpuok = sys.argv[1], int(sys.argv[2]), sys.argv[3] == "1"
try:
    d = json.loads(out.strip().splitlines()[-1])
except (ValueError, IndexError):
    d = {}
dec = d.get("decision")
if rc == 0 and dec == "run":
    lane, code = "gpu", 0
elif rc == 3 and dec == "no_gpu":
    lane, code = ("cpu", 0) if cpuok else ("none", 3)
elif rc == 75 and dec == "hold":
    lane, code = "none", 75
else:
    lane, code, d = "none", 75, {"reason": f"watcher_error: exit {rc}, unusable answer"}
print(f"LANE={lane} LEASE={d.get('lease_id') or ''} MANAGED={1 if d.get('snapshot') == 'watcher' else 0} REASON={shlex.quote(str(d.get('reason', '')))}")
sys.exit(code)
PY
}
case ${1:-} in
  acquire)
    NAME=${2:?name}; VRAM=${3:?vram MiB}; shift 3; CPUOK=0; PID=$PPID; MEM=""
    while [ $# -gt 0 ]; do case $1 in cpu-ok) CPUOK=1; shift;; --mem) MEM=$2; shift 2;; --pid) PID=$2; shift 2;; *) echo "echo bad arg >&2; false"; exit 2;; esac; done
    acquire "$NAME" "$VRAM" "$CPUOK" "$MEM" "$PID"; exit $?;;
  run)
    shift; NAME=job; VRAM=0; MEM=""; DEV=cuda; CPUOK=0
    while [ $# -gt 0 ]; do case $1 in --name) NAME=$2; shift 2;; --vram) VRAM=$2; shift 2;; --mem) MEM=$2; shift 2;; --device) DEV=$2; shift 2;; --cpu-ok) CPUOK=1; shift;; --) shift; break;; *) echo "gpu_gate.sh run: bad arg $1" >&2; exit 2;; esac; done
    [ $# -gt 0 ] || { echo "gpu_gate.sh run: no command" >&2; exit 2; }
    PYTHONPATH="$HERE:$HERE/../lib${PYTHONPATH:+:$PYTHONPATH}" python3 - "$@" <<'PY' || exit 2
import sys
from gpuwatch import cli
err = cli.validate_cmd_scripts(sys.argv[1:])
if err:
    print(f"gpu_gate.sh run: {err}", file=sys.stderr)
    sys.exit(2)
PY
    if [ -n "${VP_GPU_WATCH_CMD:-}" ]; then   # custom gate: contract only, no queue
      if [ "$DEV" = cpu ]; then exec "$@"; fi
      G=$(acquire "$NAME" "$VRAM" "$CPUOK" "$MEM" $$); GRC=$?; eval "$G"
      [ $GRC = 0 ] || { echo "gpu_gate: not granted (rc $GRC): $REASON" >&2; exit $GRC; }
      trap '[ -n "$LEASE" ] && bash "$0" release "$LEASE"' EXIT
      [ "$LANE" = cpu ] && export CUDA_VISIBLE_DEVICES=
      "$@"; exit $?
    fi
    QDEV=gpu; [ "$DEV" = cpu ] && QDEV=cpu
    if [ "$QDEV" = gpu ] && { [ -z "$VRAM" ] || [ "$VRAM" -le 0 ] 2>/dev/null; }; then
      VRAM=1024
      echo "WARN gpu_gate: --vram omitted/0 for gpu job '$NAME'; defaulting to ${VRAM} MiB" >&2
    fi
    if [ "$QDEV" = gpu ]; then
      PYTHONPATH="$HERE:$HERE/../lib${PYTHONPATH:+:$PYTHONPATH}" python3 - "$VRAM" <<'PY' || exit 2
import sys
from gpuwatch import cli, sched
err = cli.validate_vram_request(int(sys.argv[1]), sched.LeaseStore())
if err:
    print(f"gpu_gate.sh run: {err}", file=sys.stderr)
    sys.exit(2)
PY
    fi
    if [ "$QDEV" = gpu ]; then   # peek only to tell "no GPU" (3) from a hold
      "${GATE[@]}" --job "$NAME" --vram-mib "$VRAM" --json >/dev/null 2>&1; PRC=$?
      if [ $PRC = 3 ]; then [ "$CPUOK" = 1 ] && QDEV=cpu || { echo "gpu_gate: no GPU on this device" >&2; exit 3; }; fi
    fi
    MEMARG=(); [ -n "$MEM" ] && MEMARG=(--mem "$MEM")
    exec "${SCHED[@]}" run --name "$NAME" --device "$QDEV" --vram "$VRAM" "${MEMARG[@]}" -- "$@";;
  release) [ -n "${2:-}" ] && "${GATE[@]}" release "$2" >/dev/null 2>&1; exit 0;;
  *) echo "usage: gpu_gate.sh run --name N --vram MiB [--mem MiB] [--device cuda|cpu] [--cpu-ok] -- CMD | acquire NAME VRAM_MIB [cpu-ok] [--mem MiB] [--pid PID] | release LEASE" >&2; exit 2;;
esac
