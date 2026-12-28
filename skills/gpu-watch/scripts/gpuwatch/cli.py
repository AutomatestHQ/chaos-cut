"""Command lines. gpuwatch: serve | now | status | history | wait-until | detect | doctor. gpusched: decide | run | acquire | release | leases | list | status.
Exit codes: 0 ok, 2 usage, 3 doctor problems, 75 not scheduled within max_wait (queue/wait), 76 hold, 95 thermal abort."""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, device, house, jobqueue, protect, sched

ALIASES = {"vram_free": "gpu.vram_free_mib", "vram_used": "gpu.vram_used_mib", "gpu_util": "gpu.util_pct", "gpu_temp": "gpu.temp_c",
           "cpu_temp": "cpu.temp_c", "cpu_load": "cpu.load_pct", "hottest": "thermal.hottest_c", "leases": "leases.count", "gpu_state": "gpu.state", "state": "state",
           "ram_avail": "mem.ram_avail_mib", "cpu_avg": "cpu.load_avg_window_pct", "nvme_temp": "sensors.nvme_temp_c", "paused": "protect.pause_active",
           "queued_gpu": "queues.gpu.queued", "queued_cpu": "queues.cpu.queued"}
COND = re.compile(r"^\s*([\w.]+)\s*(<=|>=|==|!=|<|>)\s*([\w.-]+)\s*$")


def path_get(d, key):
    for part in ALIASES.get(key, key).split("."):
        if not isinstance(d, dict) or part not in d:
            return None
        d = d[part]
    return d


def check(snap: dict, conds: str) -> bool:
    """'vram_free>=3000,hottest<80' (all must hold). Unknown values never satisfy a numeric condition."""
    for c in conds.split(","):
        m = COND.match(c)
        if not m:
            raise ValueError(f"bad condition {c!r}")
        k, op, v = m.groups()
        cur = path_get(snap, k)
        try:
            a, b = float(cur), float(v)
        except (TypeError, ValueError):
            a, b = str(cur), v
            if op not in ("==", "!="):
                return False
        ok = {"<": lambda: a < b, ">": lambda: a > b, "<=": lambda: a <= b, ">=": lambda: a >= b, "==": lambda: a == b, "!=": lambda: a != b}[op]()
        if not ok:
            return False
    return True


def _snap_or_die(sd):
    s = sched.read_snapshot(sd)
    if s is None:
        print(json.dumps({"state": "unknown", "reason": "no fresh snapshot: is gpuwatch.service running? (systemctl --user status gpuwatch)"}))
        sys.exit(1)
    return s


def watch_main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="gpuwatch", description="GPU/thermal watcher")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the sampling loop (systemd unit)")
    n = sub.add_parser("now"); n.add_argument("--field", help="dot path or alias, e.g. vram_free")
    st = sub.add_parser("status", help="alias for 'now'"); st.add_argument("--field", help="dot path or alias, e.g. vram_free")
    h = sub.add_parser("history"); h.add_argument("-n", type=int, default=30)
    w = sub.add_parser("wait-until"); w.add_argument("cond"); w.add_argument("--timeout", type=float, default=600)
    d = sub.add_parser("detect"); d.add_argument("--write", action="store_true", help="save the resolved device profile to the config dir")
    sub.add_parser("doctor")
    sub.add_parser("protect", help="sensor readings, effective protection levels, hold and pause reasons (from the snapshot)")
    a = ap.parse_args(argv)
    sd = sched.state_dir()
    if a.cmd == "protect":
        s = _snap_or_die(sd)
        print(json.dumps({"sensors": s.get("sensors"), "sensor_status": s.get("sensor_status"), "sensor_reasons": s.get("sensor_reasons"), "mem": s.get("mem"),
                          "cpu": {k: (s.get("cpu") or {}).get(k) for k in ("load_pct", "load_avg_window_pct", "window_s", "cores")}, "fans": s.get("fans"),
                          "protect": s.get("protect"), "queues": s.get("queues")}, indent=1))
        return 0
    if a.cmd == "serve":
        from . import watcher
        return watcher.Watcher(device.load_device(), sd).run()
    if a.cmd in ("now", "status"):
        s = _snap_or_die(sd)
        print(json.dumps(path_get(s, a.field) if a.field else s, indent=None if a.field else 1))
        return 0
    if a.cmd == "history":
        p = sd / "history.jsonl"
        lines = p.read_text().splitlines()[-a.n:] if p.exists() else []
        print("\n".join(lines))
        return 0
    if a.cmd == "wait-until":
        end = time.time() + a.timeout
        while time.time() < end:
            s = sched.read_snapshot(sd)
            if s and check(s, a.cond):
                print(json.dumps({"met": a.cond, "ts": s["ts"]}))
                return 0
            time.sleep(float(house.watch("interval_s")))
        print(json.dumps({"met": False, "cond": a.cond, "timeout_s": a.timeout}))
        return 1
    if a.cmd == "detect":
        dev = device.detect_and_resolve()
        if a.write:
            print("saved", device.save(dev), file=sys.stderr)
        print(json.dumps(dev, indent=1))
        return 0
    return doctor(sd)


def doctor(sd) -> int:
    probs, rows = [], []
    def row(ok, what):
        rows.append(("ok  " if ok else "FAIL") + " " + what)
        if not ok:
            probs.append(what)
    row(sys.version_info >= (3, 8), f"python {sys.version.split()[0]} (>= 3.8)")
    try:
        row(True, f"house file {house.house_path()}")
    except FileNotFoundError as e:
        row(False, str(e))
    dev = device.load_device()
    row(True, f"device profile {dev.get('profile')} ({dev.get('profile_file')}); vram {dev.get('vram')}; thermal {dev.get('thermal')}")
    caps = dev.get("caps", {})
    g = caps.get("gpu", {})
    rows.append(f"info gpu present={g.get('present')} name={g.get('name')} nvml={g.get('nvml')} nvidia-smi={g.get('nvidia_smi')} pynvml={g.get('pynvml')}")
    row(bool(dev.get("sensors", {}).get("cpu")), f"cpu temperature sensor {dev.get('sensors', {}).get('cpu')}")
    rows.append(f"info fan controller: {dev.get('fan_control')}")
    rows.append(f"info power controller: {dev.get('power_control')}")
    s = sched.read_snapshot(sd)
    row(s is not None, f"fresh snapshot in {sd}/now.json" + ("" if s else " (service not running?)"))
    if s:
        row(s.get("state") != "unknown", f"snapshot state {s.get('state')} {s.get('reasons')}")
        st = s.get("sensor_status") or {}
        for k in sorted(st):
            row(st[k] == "ok", f"sensor {k}: {st[k]}" + ("" if st[k] == "ok" else f" ({(s.get('sensor_reasons') or {}).get(k)}): new jobs are held until it reads"))
        pr = s.get("protect") or {}
        rows.append(f"info protection: pause_active={pr.get('pause_active')} earlyoom={pr.get('earlyoom_present')} hold_reasons={pr.get('hold_reasons')}")
        rows.append(f"info queues: gpu={((s.get('queues') or {}).get('gpu') or {}).get('queued')} queued, cpu={((s.get('queues') or {}).get('cpu') or {}).get('queued')} queued")
        cpu = (s.get("self") or {}).get("cpu_pct")
        row(cpu is not None and cpu < float(house.watch("cpu_overhead_max_pct")), f"watcher CPU {cpu} % of one core (< workstation.watch.cpu_overhead_max_pct)")
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", "gpuwatch.service"], capture_output=True, text=True, timeout=10)
        rows.append(f"info gpuwatch.service: {r.stdout.strip() or r.stderr.strip()}")
    except (OSError, subprocess.SubprocessError):
        rows.append("info systemctl not available")
    print("\n".join(rows))
    return 3 if probs else 0


def _job(a) -> sched.Job:
    return sched.Job(name=a.name, vram_mib=a.vram, gpu=not a.no_gpu, cpu=a.cpu or a.split, split=a.split, priority=a.priority, est_s=a.est_s,
                     thermal_cost=a.thermal_cost, gpu_wait_s=a.gpu_wait_s, max_wait_s=a.max_wait_s, mem_mib=a.mem, cpu_threads=a.threads)


def _job_args(p):
    p.add_argument("--name", required=True); p.add_argument("--vram", type=int, default=0, help="peak VRAM MiB the job needs")
    p.add_argument("--no-gpu", action="store_true", help="CPU-only job"); p.add_argument("--cpu", action="store_true", help="job may run on the CPU lane")
    p.add_argument("--split", action="store_true", help="job has GPU and CPU parts that can run in parallel")
    p.add_argument("--mem", type=int, help="RAM the job needs, MiB (default workstation.watch.protect.admission.default_job_mem_mib)"); p.add_argument("--threads", type=int, help="CPU threads the job uses")
    p.add_argument("--priority", type=int, default=5); p.add_argument("--est-s", type=float)
    p.add_argument("--thermal-cost", choices=("low", "med", "high"), default="med")
    p.add_argument("--gpu-wait-s", type=float, help="how long to wait for the GPU before taking the CPU lane (default workstation.watch.gpu_wait_s)")
    p.add_argument("--max-wait-s", type=float, help="give up after this long (default workstation.watch.max_wait_s)")


def _qargs(p):
    p.add_argument("--name", required=True); p.add_argument("--device", choices=("gpu", "cpu"), default="gpu", help="queue to join: gpu holds a GPU slot and VRAM budget, cpu is CPU-only")
    p.add_argument("--vram", type=int, default=None, help="peak VRAM MiB (gpu jobs; omit only for cpu jobs)"); p.add_argument("--mem", type=int, help="RAM the job needs, MiB")
    p.add_argument("--threads", type=int, help="CPU threads the job uses")


_SHELL_BINS = frozenset({"bash", "sh", "dash", "zsh"})
_PY_BIN_RE = re.compile(r"^python(?:3(?:\.\d+)?)?$")


def validate_cmd_scripts(cmd: list[str], cwd: str | None = None) -> str | None:
    """Reject missing, empty, or unset executable/script paths before queueing (returns error text or None)."""
    if not cmd or not str(cmd[0]).strip():
        return "empty command or unset script path"
    base_dir = Path(cwd) if cwd else Path.cwd()

    def _check_file(raw_path: str, label: str, *, require_exec: bool = False) -> str | None:
        if not raw_path or not raw_path.strip():
            return f"empty or unset {label}"
        p = Path(raw_path)
        if not p.is_absolute():
            p = base_dir / p
        if not p.is_file():
            return f"{label} not found: {raw_path!r}"
        try:
            if p.stat().st_size == 0:
                return f"{label} is empty (0 bytes): {raw_path!r}"
        except OSError as exc:
            return f"{label} unreadable ({exc}): {raw_path!r}"
        if require_exec and not os.access(p, os.X_OK):
            return f"{label} is not executable: {raw_path!r}"
        return None

    idx0 = 0
    while idx0 < len(cmd) and os.path.basename(str(cmd[idx0])) == "env":
        idx0 += 1
        while idx0 < len(cmd):
            t0 = str(cmd[idx0])
            if t0 == "--":
                idx0 += 1
                break
            if t0 in ("-u", "-C", "--unset", "--chdir"):
                idx0 += 2
                continue
            if t0 == "-S" or t0 == "--split-string" or t0.startswith(("-S", "--split-string=")):
                val = t0[2:] if t0.startswith("-S") and len(t0) > 2 else (t0.split("=", 1)[1] if "=" in t0 else (str(cmd[idx0 + 1]) if idx0 + 1 < len(cmd) else ""))
                if not val.strip():
                    return "env -S requires a non-empty command string"
                import shlex
                cmd = [*shlex.split(val), *cmd[idx0 + (1 if (t0.startswith("-S") and len(t0) > 2) or "=" in t0 else 2):]]
                idx0 = 0
                break
            if t0.startswith("-") or ("=" in t0 and not t0.startswith("/")):
                idx0 += 1
                continue
            break
    if idx0 >= len(cmd):
        return "empty command or unset script path"
    cmd = list(cmd[idx0:])

    exe = str(cmd[0])
    if "/" in exe:
        return _check_file(exe, "executable path", require_exec=True)

    base = os.path.basename(exe)
    if base in _SHELL_BINS:
        i = 1
        while i < len(cmd):
            tok = str(cmd[i])
            if tok == "--":
                return _check_file(str(cmd[i + 1]), "script path") if i + 1 < len(cmd) else None
            if tok in ("-o", "+o", "--init-file", "--rcfile"):
                i += 2
                continue
            if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
                if "c" in tok[1:]:
                    if i + 1 >= len(cmd) or not str(cmd[i + 1]).strip():
                        return f"{base} -c requires a non-empty command string"
                    return None
                if tok.endswith("o"):
                    i += 2
                    continue
                i += 1
                continue
            if tok.startswith("--") or tok.startswith("+"):
                i += 1
                continue
            return _check_file(tok, "script path")
        return None

    if _PY_BIN_RE.fullmatch(base):
        i = 1
        while i < len(cmd):
            tok = str(cmd[i])
            if tok == "--":
                return _check_file(str(cmd[i + 1]), "script path") if i + 1 < len(cmd) else None
            if tok == "-":
                return None
            if tok in ("-c", "-m"):
                if i + 1 >= len(cmd) or not str(cmd[i + 1]).strip():
                    return f"{base} {tok} requires a non-empty argument"
                return None
            if tok.startswith("-c") and len(tok) > 2:
                return None
            if tok in ("-W", "-X", "--check-hash-based-pycs"):
                i += 2
                continue
            if tok.startswith("-") and len(tok) > 1:
                i += 1
                continue
            return _check_file(tok, "script path")
    return None


def validate_vram_request(vram_req: float, store: sched.LeaseStore) -> str | None:
    """Reject GPU VRAM requests exceeding guard limit or unleased available VRAM before queueing."""
    import math
    if isinstance(vram_req, bool) or not isinstance(vram_req, (int, float)) or not math.isfinite(float(vram_req)) or float(vram_req) < 0.0:
        return f"invalid VRAM request: {vram_req!r} (must be finite and >= 0 MiB)"
    req_mib = float(vram_req)
    snap = sched.read_snapshot(store.dir)
    lim_guard = (snap.get("limits") or {}).get("guard_mib") if snap else None
    if isinstance(lim_guard, (int, float)) and not isinstance(lim_guard, bool) and float(lim_guard) > 0.0:
        guard_mib = float(lim_guard)
    else:
        guard_mib = float(house.vram_limits()["guard_mib"])

    used: float | None = None
    avail = guard_mib
    if snap:
        raw_used = (snap.get("gpu") or {}).get("vram_used_mib")
        if isinstance(raw_used, (int, float)) and not isinstance(raw_used, bool):
            f_used = float(raw_used)
            if math.isfinite(f_used) and f_used >= 0.0:
                used = f_used
                avail = max(0.0, guard_mib - used)

    if req_mib > guard_mib:
        return (
            f"requested VRAM {req_mib:g} MiB exceeds guard limit {guard_mib:g} MiB "
            f"(available {avail:.2f} MiB); reduce batch/model size or split stages"
        )

    leases = store.prune(store.read(), time.time())["leases"]
    has_active_gpu_lease = any(l.get("lane") in ("gpu", "split") for l in leases)
    if used is not None and not has_active_gpu_lease and req_mib > avail:
        return (
            f"requested VRAM {req_mib:g} MiB exceeds available VRAM {avail:.2f} MiB "
            f"under guard {guard_mib:g} MiB (used {used:.2f} MiB); free GPU memory or lower --vram"
        )
    return None


def _cmd_after_dashes(rest):
    return rest[1:] if rest[:1] == ["--"] else rest


def _fmt_list(s: dict) -> str:
    rows = [f"{'ID':<12} {'DEV':<4} {'STATE':<9} {'NAME':<22} {'EXIT':<5} DETAIL"]
    for j in s["jobs"]:
        detail = j.get("hold_reason") if j["state"] == "queued" else j.get("reason")
        rows.append(f"{j['id']:<12} {j['device']:<4} {j['state']:<9} {str(j['name'])[:22]:<22} {'' if j.get('exit_code') is None else j['exit_code']!s:<5} {detail or ''}")
    for dev in jobqueue.DEVICES:
        q = s[dev]
        rows.append(f"queue {dev}: {q['queued']} queued, {q['running']} running" + (f"; head {q['head']['name']} held: {q['head']['hold_reason']}" if q["head"] and q["head"].get("hold_reason") else ""))
    return "\n".join(rows)


def sched_main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="gpusched", description="GPU/CPU job scheduler: strict FIFO queues, VRAM and RAM leases, isolated workers")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("decide", help="dry run: print the decision, no lease"); _job_args(d)
    d.add_argument("--no-wait", action="store_true", help="decide from the current snapshot only")
    sm = sub.add_parser("submit", help="queue a job to run detached in its own isolated worker; prints the job"); _qargs(sm); sm.add_argument("--cwd"); sm.add_argument("--env", action="append", default=[], metavar="K=V")
    sm.add_argument("cmd_", nargs=argparse.REMAINDER)
    r = sub.add_parser("run", help="queue a job, wait for its turn (strict FIFO), run it here, exit with its exit code (75 = not granted in time)"); _qargs(r)
    r.add_argument("--max-wait-s", type=float); r.add_argument("cmd_", nargs=argparse.REMAINDER)
    ls = sub.add_parser("list", help="queues and recent jobs"); ls.add_argument("--json", action="store_true")
    st_s = sub.add_parser("status", help="alias for 'list'"); st_s.add_argument("--json", action="store_true")
    cn = sub.add_parser("cancel", help="cancel a queued job, or ask a running one to stop (SIGTERM, then SIGKILL after the grace)"); cn.add_argument("job_id")
    wk = sub.add_parser("worker"); wk.add_argument("job_id")   # internal: the isolated worker of one granted job
    q = sub.add_parser("acquire", help="lease for a shell script that runs its own job; prints JSON with lease id and lane"); _job_args(q)
    q.add_argument("--pid", type=int, default=os.getppid(), help="process whose life holds the lease (default: the caller)")
    rl = sub.add_parser("release"); rl.add_argument("lease_id")
    sub.add_parser("leases")
    a = ap.parse_args(argv)
    if a.cmd in ("submit", "run", "acquire"):
        bad = protect.unknown_vp_env()
        if bad:   # same rule as gate.py: a mistyped override is a stderr error and a hold, never a silent default
            print(f"gpusched: unknown environment variable {', '.join(bad)} (known: {', '.join(house.get('workstation.watch.protect.known_env'))}); holding", file=sys.stderr)
            return 75
    store = sched.LeaseStore()
    qs = jobqueue.QueueStore(store)
    if a.cmd == "worker":
        return jobqueue.run_worker(a.job_id, store.dir)
    if a.cmd == "leases":
        print(json.dumps(store.prune(store.read(), time.time()), indent=1)); return 0
    if a.cmd == "release":
        sched.release(a.lease_id, store); print(json.dumps({"released": a.lease_id})); return 0
    if a.cmd in ("list", "status"):
        s = qs.summary()
        print(json.dumps(s, indent=1) if a.json else _fmt_list(s)); return 0
    if a.cmd == "cancel":
        j = qs.cancel(a.job_id)
        print(json.dumps(qs.public(j) if j else {"error": f"no queued or running job {a.job_id}"}))
        return 0 if j else 1
    if a.cmd in ("submit", "run"):
        cmd = _cmd_after_dashes(a.cmd_)
        if not cmd:
            print(f"gpusched {a.cmd}: no command after --", file=sys.stderr); return 2
        cwd_opt = getattr(a, "cwd", None)
        script_err = validate_cmd_scripts(cmd, cwd=cwd_opt)
        if script_err:
            print(f"gpusched {a.cmd}: {script_err}", file=sys.stderr); return 2
        vram_req = a.vram
        if a.device == "gpu" and (vram_req is None or vram_req <= 0):
            vram_req = jobqueue.DEFAULT_GPU_VRAM_MIB
            print(
                f"WARN gpusched {a.cmd}: --vram omitted/0 for gpu job {a.name!r}; reserving {vram_req} MiB (pass explicit --vram)",
                file=sys.stderr,
            )
        elif vram_req is None:
            vram_req = 0
        if a.device == "gpu":
            vram_err = validate_vram_request(int(vram_req), store)
            if vram_err:
                print(f"gpusched {a.cmd}: {vram_err}", file=sys.stderr); return 2
        if a.cmd == "run":
            return jobqueue.run_attached(cmd, a.name, a.device, vram_req, a.mem, a.threads, a.max_wait_s, store)
        env = dict(kv.split("=", 1) for kv in a.env if "=" in kv)
        j = qs.submit(a.name, a.device, cmd, cwd=a.cwd, vram_mib=vram_req, mem_mib=a.mem, threads=a.threads, env=env)
        print(json.dumps(qs.public(j))); return 0
    job = _job(a)
    if a.cmd == "decide":
        if a.no_wait:
            snap = sched.read_snapshot(store.dir)
            d_ = store.prune(store.read(), time.time())
            dec = sched.decide(snap, job, d_["leases"], sched.observed_vram(snap, d_["leases"]), waiting=d_["waiting"],
                               unknown_waited_s=float("inf") if snap is None else 0.0, ahead=sched.queued_ahead(store.dir, job))
        else:
            dec = sched.advise(job, store=store)
        print(json.dumps(dec, indent=1)); return 0
    dec, lease = sched.acquire(job, a.pid, store)
    print(json.dumps({**dec, "lease_id": lease["id"] if lease else None}))
    return 0 if lease else (76 if dec["action"] == "hold" else 75)


if __name__ == "__main__":
    sys.exit(watch_main())
