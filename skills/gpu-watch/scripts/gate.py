#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""gate.py: the one run-or-hold answer for any GPU job (ASR, TTS chain via workstation_gpu_job.sh, presenter render passes, ...).
Implements skills/transcription/references/gpu-gate-contract.md (branch ChaosEngine/transcription 82c3a09):
  gate.py --job NAME --vram-mib N [--json] [--lease --pid PID] [--mem-mib M] [--threads T] [--priority P] [--thermal-cost low|med|high]
  stdout (last line): {"decision": "run"|"hold"|"no_gpu", "reason": str, "retry_after_s": int, "source": "gpu-watch", ...}
  exit 0 = run, 75 = hold (EX_TEMPFAIL), 3 = no_gpu. Any internal error = hold (fail closed), never "use the CPU".
  gate.py release LEASE_ID   frees a lease taken with --lease.
Source of truth: the gpuwatch snapshot (now.json) when the watcher service is running; otherwise one direct probe of this device
through its device profile (same code the watcher uses). The decision is gpusched.decide() for a GPU-only job: VRAM under the
device guard after other leases, thermal pause/abort, GPU slots, priority. --lease also reserves the VRAM until PID exits so a
parallel agent cannot take it between "run" and the model load. Admission also applies the protection rules (RAM, averaged CPU, foreign GPU load,
temperatures, unknown sensors; see references/policy.md) and strict FIFO (a job queued earlier in the gpu queue goes first). An unknown VP_GPU_* environment
variable is a stderr error and a hold. Mixed in with gate.py: the queue (gpusched submit/run) is the preferred way to run a GPU job. Callers (gpu_gate.py) find this file by path or by
VP_GPU_WATCH_CMD."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "lib"))
EXIT_RUN, EXIT_NO_GPU, EXIT_HOLD = 0, 3, 75


def _snapshot(sched, device, probe):
    s = sched.read_snapshot()
    if s is not None:
        return s, "watcher"
    dev = device.load_device()
    smp = probe.Sampler(dev)
    smp.sample(); time.sleep(0.5)   # no watcher: a 0.5 s CPU window instead of the 30 s average (reported as cpu_window_s)
    return smp.sample(), "direct-probe"


def answer(job_name: str, vram_mib: int, lease_pid=None, priority: int = 5, thermal_cost: str = "med", snap=None, mem_mib=None, threads=None) -> dict:
    from gpuwatch import device, house, probe, sched
    retry = int(house.watch("gate_retry_after_s"))
    src = "given"
    if snap is None:
        snap, src = _snapshot(sched, device, probe)
    g = (snap or {}).get("gpu") or {}
    base = {"source": "gpu-watch", "snapshot": src, "job": job_name, "vram_mib": vram_mib, "gpu_state": g.get("state"),
            "hottest_c": (snap.get("thermal") or {}).get("hottest_c"), "vram_used_mib": g.get("vram_used_mib"), "guard_mib": (snap.get("limits") or {}).get("guard_mib"),
            "cpu_window_s": (snap.get("cpu") or {}).get("window_s"), "ram_avail_mib": (snap.get("mem") or {}).get("ram_avail_mib"),
            "sensor_status": {k: v for k, v in (snap.get("sensor_status") or {}).items() if v != "ok"} or "all ok"}
    if g.get("state") == "absent":
        return {**base, "decision": "no_gpu", "reason": "no NVIDIA GPU on this device (gpuwatch device detection)"}
    job = sched.Job(name=job_name, vram_mib=vram_mib, gpu=True, cpu=False, priority=priority, thermal_cost=thermal_cost, max_wait_s=0, mem_mib=mem_mib, cpu_threads=threads)
    store = sched.LeaseStore()
    if lease_pid:
        dec, lease = sched.acquire(job, int(lease_pid), store, snap_reader=lambda: snap, sleep=lambda s: None)
    else:
        d = store.prune(store.read(), time.time())
        dec, lease = sched.decide(snap, job, d["leases"], sched.observed_vram(snap, d["leases"]), waiting=d["waiting"], ahead=sched.queued_ahead(store.dir, job)), None
    if dec["action"] in ("gpu", "split"):
        return {**base, "decision": "run", "reason": dec["reason"], "lease_id": lease["id"] if lease else None, "budget": dec.get("budget")}
    why = dec["reason"]
    if dec["action"] == "wait":
        why = "telemetry unknown: " + why
    return {**base, "decision": "hold", "reason": why, "retry_after_s": retry, "scheduler_action": dec["action"], "budget": dec.get("budget")}


def exit_code(d: dict) -> int:
    return {"run": EXIT_RUN, "hold": EXIT_HOLD}.get(d.get("decision"), EXIT_NO_GPU)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["release"]:
        try:
            from gpuwatch import sched
            sched.release(argv[1])
            print(json.dumps({"released": argv[1]}))
            return 0
        except Exception as e:  # noqa: BLE001
            print(json.dumps({"released": None, "error": str(e)}))
            return 1
    ap = argparse.ArgumentParser(description="run-or-hold gate for one GPU job (gpu-gate contract)")
    ap.add_argument("--job", default="gpu-job"); ap.add_argument("--vram-mib", type=int, default=0); ap.add_argument("--json", action="store_true")
    ap.add_argument("--lease", action="store_true", help="reserve the VRAM for --pid on run"); ap.add_argument("--pid", type=int, default=os.getppid())
    ap.add_argument("--mem-mib", type=int, help="RAM the job needs (default workstation.watch.protect.admission.default_job_mem_mib)"); ap.add_argument("--threads", type=int)
    ap.add_argument("--priority", type=int, default=5); ap.add_argument("--thermal-cost", choices=("low", "med", "high"), default="med")
    a = ap.parse_args(argv)
    try:
        from gpuwatch import house, protect
        bad = protect.unknown_vp_env()
        if bad:   # a mistyped override must never silently fall back to a default
            known = ", ".join(house.get("workstation.watch.protect.known_env"))
            print(f"gate.py: unknown environment variable {', '.join(bad)} (known VP_GPU_* variables: {known}); holding", file=sys.stderr)
            d = {"decision": "hold", "reason": f"config_error: unknown environment variable {', '.join(bad)}", "retry_after_s": int(house.watch("gate_retry_after_s")), "source": "gpu-watch"}
        else:
            d = answer(a.job, a.vram_mib, a.pid if a.lease else None, a.priority, a.thermal_cost, mem_mib=a.mem_mib, threads=a.threads)
    except Exception as e:  # noqa: BLE001 - fail closed
        d = {"decision": "hold", "reason": f"watcher_error: {type(e).__name__}: {e}", "retry_after_s": 60, "source": "gpu-watch"}
    print(json.dumps(d, ensure_ascii=False) if a.json else f"{d['decision']}: {d['reason']}")
    return exit_code(d)


if __name__ == "__main__":
    sys.exit(main())
