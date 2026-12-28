"""Persistent FIFO job queues with failure isolation. Owner 2026-12-12 10:04.
- Two queues, chosen by the job's declared device: "gpu" (holds a GPU slot and VRAM budget) and "cpu". Strict FIFO inside each queue; a
  head job held by the protection gates blocks only its own queue.
- State is queue.json (under the same flock as leases.json), so it survives a watcher or machine restart. Finished jobs keep their exit
  code and reason (workstation.watch.queue.result_keep most recent).
- Every job runs in its own worker: a systemd --user transient unit (cgroup, optional MemoryMax) when systemd-run works, else a detached
  session. A worker owns one job and one process group; one job failing, crashing or being OOM-killed is recorded (exit code, reason)
  and nothing else is touched: no other job is paused, cancelled or re-queued because of it.
- Attached mode (gpusched run): the caller queues the job and runs it itself when the dispatcher grants it, so wrappers keep their stdout and exit code.
The Dispatcher runs inside the watcher loop; it is the only component that grants leases to queued jobs."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import house, protect, sched

ENV_KEEP = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "VIRTUAL_ENV", "HF_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "TMPDIR", "UV_CACHE_DIR", "PYTHONPATH")
DEVICES = ("gpu", "cpu")
FINAL = ("done", "failed", "cancelled")
MAX_GRANTS_PER_STEP = 8
DEFAULT_GPU_VRAM_MIB = 512


def explain_exit(rc: int, oom_kills: int = 0, abort_reason: str | None = None) -> str:
    if abort_reason:
        return f"stopped by protection or cancel: {abort_reason} (exit {rc})"
    if rc == 0:
        return "ok"
    sig = -rc if rc < 0 else (rc - 128 if rc > 128 else 0)
    if oom_kills:
        return f"OOM-killed inside its own cgroup (MemoryMax), exit {rc}"
    if sig == signal.SIGTERM:
        return f"terminated by SIGTERM (earlyoom, a protection abort, or a manual stop), exit {rc}"
    if sig == signal.SIGKILL:
        return f"killed by SIGKILL (out-of-memory killer or a protection abort), exit {rc}"
    if sig:
        try:
            return f"killed by {signal.Signals(sig).name}, exit {rc}"
        except ValueError:
            pass
    return f"exit code {rc}"


def own_cgroup_oom_kills() -> int:
    try:
        rel = [l for l in Path("/proc/self/cgroup").read_text().splitlines() if l.startswith("0::")][0][3:]
        for line in Path("/sys/fs/cgroup" + rel, "memory.events").read_text().splitlines():
            if line.startswith("oom_kill "):
                return int(line.split()[1])
    except (OSError, IndexError, ValueError):
        pass
    return 0


class QueueStore:
    """queue.json {seq, jobs}. Public methods take the shared lock; *_raw methods are for callers already holding it."""

    def __init__(self, ls: "sched.LeaseStore"):
        self.ls = ls
        self.path = ls.dir / "queue.json"
        self.jobs_dir = ls.dir / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    def read_raw(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        return {"seq": int(d.get("seq", 0)), "jobs": d.get("jobs", [])}

    def write_raw(self, d: dict):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, self.path)

    def read(self) -> dict:
        with self.ls.locked():
            return self.read_raw()

    def get(self, job_id: str) -> dict | None:
        return next((j for j in self.read()["jobs"] if j["id"] == job_id), None)

    def submit(self, name: str, device: str, argv: list, cwd: str | None = None, vram_mib: int = 0, mem_mib: int | None = None, threads: int | None = None,
               env: dict | None = None, attached: bool = False, attach_pid: int | None = None, data: dict | None = None) -> dict:
        if device not in DEVICES:
            raise ValueError(f"device must be gpu or cpu, not {device!r}")
        if not argv:
            raise ValueError("no command")
        keep = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
        keep.update(env or {})
        with self.ls.locked():
            d = self.read_raw()
            d["seq"] += 1
            vram_est = (int(vram_mib) if vram_mib and int(vram_mib) > 0 else DEFAULT_GPU_VRAM_MIB) if device == "gpu" else 0
            job = {"id": uuid.uuid4().hex[:12], "seq": d["seq"], "name": name, "device": device, "argv": list(argv), "cwd": cwd or os.getcwd(), "env": keep,
                   "vram_mib": vram_est, "mem_mib": int(mem_mib or house.get("workstation.watch.protect.admission.default_job_mem_mib", data=data)),
                   "mem_declared": mem_mib is not None, "threads": int(threads or house.get("workstation.watch.protect.admission.default_job_threads", data=data)),
                   "attached": attached, "attach_pid": attach_pid, "submitted": time.time(), "state": "queued"}
            d["jobs"].append(job)
            self.write_raw(d)
        return job

    def cancel(self, job_id: str) -> dict | None:
        with self.ls.locked():
            d = self.read_raw()
            for j in d["jobs"]:
                if j["id"] == job_id and j["state"] == "queued":
                    j.update(state="cancelled", finished=time.time(), reason="cancelled while queued")
                elif j["id"] == job_id and j["state"] == "running":
                    j["cancel_requested"] = True
                else:
                    continue
                self.write_raw(d)
                return j
        return None

    def update(self, job_id: str, lease_fields: dict | None = None, **fields):
        with self.ls.locked():
            d = self.read_raw()
            for j in d["jobs"]:
                if j["id"] == job_id:
                    j.update(fields)
            self.write_raw(d)
            if lease_fields:
                ld = self.ls.read()
                for l in ld["leases"]:
                    if l.get("job_id") == job_id:
                        l.update(lease_fields)
                self.ls.write(ld)

    def finish(self, job_id: str, exit_code: int, reason: str, state: str | None = None, data: dict | None = None) -> dict | None:
        with self.ls.locked():
            d = self.read_raw()
            ld = self.ls.read()
            job = next((j for j in d["jobs"] if j["id"] == job_id), None)
            if job is None or job["state"] in FINAL:
                return job
            lease = next((l for l in ld["leases"] if l.get("job_id") == job_id), None)
            if lease and lease.get("abort_reason") and exit_code != 0:
                reason = explain_exit(exit_code, 0, lease["abort_reason"])
            job.update(state=state or ("done" if exit_code == 0 else "failed"), exit_code=exit_code, reason=reason, finished=time.time())
            if job.get("cancel_requested") and exit_code != 0:
                job["state"] = "cancelled"
            ld["leases"] = [l for l in ld["leases"] if l.get("job_id") != job_id]
            self.ls.write(ld)
            self.trim(d, data)
            self.write_raw(d)
            return job

    def trim(self, d: dict, data: dict | None = None):
        keep = int(house.get("workstation.watch.queue.result_keep", data=data))
        fin = [j for j in d["jobs"] if j["state"] in FINAL]
        drop = {j["id"] for j in sorted(fin, key=lambda x: x.get("finished", 0))[:-keep]} if len(fin) > keep else set()
        if drop:
            d["jobs"] = [j for j in d["jobs"] if j["id"] not in drop]
            for i in drop:
                for suffix in (".result.json", ".log"):
                    try:
                        (self.jobs_dir / (i + suffix)).unlink()
                    except OSError:
                        pass

    @staticmethod
    def public(j: dict, now: float | None = None) -> dict:
        now = now or time.time()
        out = {k: j.get(k) for k in ("id", "seq", "name", "device", "state", "vram_mib", "mem_mib", "threads", "submitted", "started", "finished", "exit_code",
                                      "reason", "hold_reason", "held_since", "lease_id", "attached", "unit")}
        out["cmd"] = os.path.basename(j["argv"][0]) if j.get("argv") else None
        if j.get("state") == "queued":
            out["waiting_s"] = round(now - j["submitted"], 1)
        return out

    def summary(self, now: float | None = None) -> dict:
        d = self.read()
        now = now or time.time()
        out = {"jobs": [self.public(j, now) for j in sorted(d["jobs"], key=lambda x: x["seq"])]}
        out["totals"] = {s: sum(1 for j in d["jobs"] if j["state"] == s) for s in ("queued", "running", "done", "failed", "cancelled")}
        for dev in DEVICES:
            qd = [j for j in d["jobs"] if j["device"] == dev and j["state"] == "queued"]
            head = min(qd, key=lambda x: x["seq"]) if qd else None
            out[dev] = {"queued": len(qd), "running": sum(1 for j in d["jobs"] if j["device"] == dev and j["state"] == "running"),
                        "head": None if not head else {"id": head["id"], "name": head["name"], "hold_reason": head.get("hold_reason"), "held_s": round(now - head.get("held_since", head["submitted"]), 1)}}
        return out


def _gpusched_bin() -> str:
    return str(Path(__file__).resolve().parents[2] / "bin" / "gpusched")


def launch_worker(job: dict, sd: Path, data: dict | None = None, popen=subprocess.Popen, run=subprocess.run) -> dict:
    """Start the worker for a granted detached job in its own cgroup unit (systemd-run --user) or, failing that, its own session."""
    env = dict(os.environ)
    exports = {k: os.environ[k] for k in ("GPUWATCH_HOUSE", "GPUWATCH_PROFILES", "GPUWATCH_CONFIG", "GPUWATCH_OVERRIDES") if k in os.environ}
    exports["GPUWATCH_STATE"] = str(sd)
    cmd = [sys.executable, _gpusched_bin(), "worker", job["id"]]
    if shutil.which("systemd-run") and not os.environ.get("GPUWATCH_NO_SYSTEMD"):
        unit = "gpujob-" + job["id"]
        sr = ["systemd-run", "--user", "--quiet", "--collect", "--unit", unit, "--description", "gpusched job " + job["name"], "-p", "WorkingDirectory=" + job["cwd"]]
        sr += [f"--setenv={k}={v}" for k, v in exports.items()]
        if job.get("mem_declared"):
            sr += ["-p", f"MemoryMax={int(job['mem_mib'] * float(house.get('workstation.watch.queue.mem_max_factor', data=data)))}M"]
        try:
            r = run(sr + ["--"] + cmd, capture_output=True, text=True, timeout=20)
            if r.returncode == 0:
                return {"unit": unit}
            err = (r.stderr or r.stdout or "").strip()[:160]
        except (OSError, subprocess.SubprocessError) as e:
            err = str(e)
        print(f"gpuwatch: systemd-run failed ({err}); starting the worker in its own session", file=sys.stderr, flush=True)
    log = open(sd / "jobs" / (job["id"] + ".worker.log"), "ab")
    p = popen(cmd, cwd=job["cwd"], env={**env, **exports}, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    return {"worker_pid": p.pid}


def run_worker(job_id: str, sd: Path | None = None, data: dict | None = None) -> int:
    """Body of one isolated worker: run the job's command in its own process group and record the result."""
    ls = sched.LeaseStore(sd)
    qs = QueueStore(ls)
    job = qs.get(job_id)
    if not job or job["state"] != "running":
        print(f"worker: job {job_id} is not running (state {job and job['state']})", file=sys.stderr)
        return 2
    log = open(qs.jobs_dir / (job_id + ".log"), "ab")
    state = {"proc": None, "early": None}

    def fwd(signum, _f):   # installed before the job starts, so a stop request that arrives early is never lost
        state["early"] = signum
        p = state["proc"]
        if p is not None:
            try:
                os.killpg(p.pid, signal.SIGCONT)
                os.killpg(p.pid, signum)
            except ProcessLookupError:
                pass
    signal.signal(signal.SIGTERM, fwd)
    signal.signal(signal.SIGINT, fwd)
    env = dict(job["env"])
    env.update(GPUSCHED_LANE=job["device"], GPUSCHED_JOB=job_id)
    if job["device"] == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = ""
    try:
        if state["early"]:
            raise OSError(f"stopped before it started (signal {state['early']})")
        proc = subprocess.Popen(job["argv"], cwd=job["cwd"], env=env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        state["proc"] = proc
        if state["early"]:
            fwd(state["early"], None)
    except OSError as e:
        res = {"exit_code": 127, "reason": f"could not start: {e}"}
        (qs.jobs_dir / (job_id + ".result.json")).write_text(json.dumps(res))
        qs.finish(job_id, 127, res["reason"], data=data)
        return 127
    qs.update(job_id, pid=os.getpid(), child_pid=proc.pid, lease_fields={"pid": os.getpid(), "pgid": proc.pid, "own_group": True})
    rc = proc.wait()
    rc = rc if rc >= 0 else 128 - rc   # shell convention: killed by signal N = 128 + N
    reason = explain_exit(rc, own_cgroup_oom_kills())
    (qs.jobs_dir / (job_id + ".result.json")).write_text(json.dumps({"exit_code": rc, "reason": reason}))
    qs.finish(job_id, rc, reason, data=data)
    return 0 if rc == 0 else (rc if rc > 0 else 128 - rc)


def run_attached(argv: list, name: str, device: str, vram_mib: int, mem_mib: int | None, threads: int | None, max_wait_s: float | None, store=None,
                 data: dict | None = None, sleep=time.sleep, clock=time.time, poll_s: float = 0.5, err=sys.stderr) -> int:
    """Queue the job, wait for the dispatcher to grant it (strict FIFO), run it as this process's child in its own session, record the result.
    Exit: the job's exit code; 75 when not granted within max_wait_s (job cancelled); 130/143 pass through."""
    ls = store or sched.LeaseStore()
    qs = QueueStore(ls)
    job = qs.submit(name, device, argv, vram_mib=vram_mib, mem_mib=mem_mib, threads=threads, attached=True, attach_pid=os.getpid(), data=data)
    max_wait = float(house.watch("max_wait_s", data) if max_wait_s is None else max_wait_s)
    stale_wait = float(house.watch("unknown_wait_s", data))
    t0, warned, stale_since = clock(), False, None
    print(json.dumps({"queued": job["id"], "device": device, "name": name}), file=err, flush=True)
    while True:
        j = qs.get(job["id"])
        if j and j["state"] == "running":
            break
        if j and j["state"] in FINAL:
            print(f"gpusched: job {job['id']} {j['state']}: {j.get('reason')}", file=err)
            return 75
        now = clock()
        snap_now = sched.read_snapshot(ls.dir, data=data)
        if snap_now is None:
            if stale_since is None:
                stale_since = now
            if not warned:
                warned = True
                print("gpusched: no fresh watcher snapshot; waiting briefly for gpuwatch.service (fail closed)", file=err, flush=True)
        else:
            stale_since = None
        if max_wait_s is None and stale_since is not None and (now - stale_since) >= stale_wait:
            qs.cancel(job["id"])
            print(
                f"gpusched: gpuwatch.service snapshot missing or stale continuously for {stale_wait:.0f}s; failing fast. "
                "fix-next: start gpuwatch.service ('systemctl --user start gpuwatch.service' or 'gpuwatch serve') or pass --max-wait-s <sec>.",
                file=err,
            )
            return 75
        if (now - t0) >= max_wait:
            qs.cancel(job["id"])
            j = qs.get(job["id"])
            print(f"gpusched: not granted within {max_wait:.0f} s ({(j or {}).get('hold_reason')}); job cancelled", file=err)
            return 75
        sleep(poll_s)
    env = dict(os.environ, GPUSCHED_LANE=device, GPUSCHED_JOB=job["id"])
    if device == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = ""
    try:
        proc = subprocess.Popen(argv, env=env, start_new_session=True)
    except OSError as e:
        qs.finish(job["id"], 127, f"could not start: {e}", data=data)
        print(f"gpusched: could not start the job: {e}", file=err)
        return 127
    qs.update(job["id"], child_pid=proc.pid, lease_fields={"pgid": proc.pid, "own_group": True})

    def fwd(signum, _f):
        try:
            os.killpg(proc.pid, signal.SIGCONT)
            os.killpg(proc.pid, signum)
        except ProcessLookupError:
            pass
    signal.signal(signal.SIGTERM, fwd)
    signal.signal(signal.SIGINT, fwd)
    rc = proc.wait()
    rc = rc if rc >= 0 else 128 - rc
    qs.finish(job["id"], rc, explain_exit(rc), data=data)
    return rc


class Dispatcher:
    def __init__(self, ls: "sched.LeaseStore", signals: "protect.Signals", log, data: dict | None = None, launch=launch_worker, clock=time.time, unit_active=None):
        self.ls, self.qs, self.sig, self.log, self.data, self.launch, self.clock = ls, QueueStore(ls), signals, log, data, launch, clock
        self.unit_active = unit_active or self._unit_active
        self.stats = {"started": 0, "finished": 0, "failed": 0}

    @staticmethod
    def _unit_active(unit: str) -> bool:
        try:
            return subprocess.run(["systemctl", "--user", "is-active", unit], capture_output=True, text=True, timeout=10).stdout.strip() in ("active", "activating")
        except (OSError, subprocess.SubprocessError):
            return True   # cannot tell: do not declare a live job lost

    def _alive(self, j: dict, now: float) -> bool:
        if j.get("attached"):
            return sched.pid_alive(j.get("attach_pid"))
        wp = j.get("worker_pid")
        if wp:
            try:
                os.waitpid(int(wp), os.WNOHANG)   # reap our own exited worker (no zombie left behind); ChildProcessError = not our child
            except (ChildProcessError, OSError):
                pass
        if j.get("pid") or wp:
            return sched.pid_alive(j.get("pid") or wp)
        if j.get("unit"):
            return now - j.get("started", now) < 30 or self.unit_active(j["unit"])
        return now - j.get("started", now) < 30

    def _lease_for(self, j: dict, pid: int, lane: str, now: float) -> dict:
        return {"id": j["id"], "job_id": j["id"], "name": j["name"], "pid": pid, "lane": lane, "vram_mib": j["vram_mib"], "mem_mib": j["mem_mib"],
                "priority": 5, "thermal_cost": "med", "since": now, "ttl_s": house.watch("lease_ttl_s", self.data), "est_s": None, "pgid": None, "own_group": False}

    def step(self, snap: dict, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        out = {"granted": [], "finished": [], "held": []}
        with self.ls.locked():
            d = self.qs.read_raw()
            ld = self.ls.prune(self.ls.read(), now, self.data)
            changed = False
            for j in d["jobs"]:
                if j["state"] != "running":
                    continue
                try:
                    res = self.qs.jobs_dir / (j["id"] + ".result.json")
                    if res.exists():
                        r = json.loads(res.read_text())
                        self._finish(j, ld, int(r["exit_code"]), r.get("reason", ""), now, out); changed = True
                    elif not self._alive(j, now):
                        self._finish(j, ld, 1, "worker or submitter vanished without a result (lost)", now, out); changed = True
                    else:
                        if not any(l.get("job_id") == j["id"] for l in ld["leases"]):   # lease pruned during a restart: rebuild it from the job
                            pid = j.get("attach_pid") if j.get("attached") else j.get("pid")
                            if pid:
                                ld["leases"].append(self._lease_for(j, pid, j["device"], j.get("started", now))); changed = True
                        if j.get("cancel_requested") and not j.get("cancel_sent"):
                            lease = next((l for l in ld["leases"] if l.get("job_id") == j["id"]), None)
                            if lease:
                                self.sig.send(lease, signal.SIGCONT); self.sig.send(lease, signal.SIGTERM)
                                lease.update(abort_at=now, abort_reason="cancelled by user")
                            j["cancel_sent"] = True; changed = True
                            self.log({"ts": round(now, 1), "type": "job-cancel", "job": j["name"], "id": j["id"], "reason": "cancel requested; SIGTERM sent to the job"})
                except Exception as e:  # noqa: BLE001 - one broken job record never stops the queue
                    self._finish(j, ld, 1, f"dispatcher error while checking the job: {type(e).__name__}: {e}", now, out); changed = True
            for dev in DEVICES:   # strict FIFO: only the head of each queue is considered, queues are independent
                for _ in range(MAX_GRANTS_PER_STEP):   # a granted head lets the next one be considered right away (its budgets now count the new lease)
                    queued = sorted((j for j in d["jobs"] if j["device"] == dev and j["state"] == "queued"), key=lambda x: x["seq"])
                    if not queued:
                        break
                    j = queued[0]
                    try:
                        job = sched.Job(name=j["name"], vram_mib=j["vram_mib"], gpu=dev == "gpu", cpu=dev == "cpu", mem_mib=j["mem_mib"], cpu_threads=j["threads"], id=j["id"])
                        dec = sched.decide(snap, job, ld["leases"], sched.observed_vram(snap, ld["leases"]) if dev == "gpu" else {}, data=self.data)
                        if dec["action"] in ("gpu", "cpu", "split"):
                            lane = "gpu" if dev == "gpu" else "cpu"
                            j.update(state="running", started=now, lease_id=j["id"], hold_reason=None)
                            if j["attached"]:
                                lease = self._lease_for(j, j["attach_pid"], lane, now)
                            else:
                                info = self.launch(j, self.ls.dir, self.data)
                                j.update(info)
                                lease = self._lease_for(j, info.get("worker_pid") or os.getpid(), lane, now)
                            ld["leases"].append(lease); changed = True
                            out["granted"].append(j["id"]); self.stats["started"] += 1
                            self.log({"ts": round(now, 1), "type": "job-start", "job": j["name"], "id": j["id"], "device": dev, "reason": dec["reason"], "queue_wait_s": round(now - j["submitted"], 1)})
                        else:
                            reason = dec["reason"]
                            if j.get("hold_reason") != reason:
                                j["hold_reason"] = reason; j.setdefault("held_since", now); changed = True
                                self.log({"ts": round(now, 1), "type": "queue-hold", "job": j["name"], "id": j["id"], "device": dev, "reason": reason})
                            out["held"].append({"id": j["id"], "device": dev, "reason": reason})
                            break   # a held head blocks the rest of its own queue only
                    except Exception as e:  # noqa: BLE001
                        j.update(state="failed", exit_code=1, reason=f"could not start: {type(e).__name__}: {e}", finished=now); changed = True
                        self.log({"ts": round(now, 1), "type": "job-failed", "job": j["name"], "id": j["id"], "reason": j["reason"]})
            if changed:
                self.qs.trim(d, self.data)
                self.qs.write_raw(d)
                self.ls.write(ld)
        return out

    def _finish(self, j: dict, ld: dict, rc: int, reason: str, now: float, out: dict):
        lease = next((l for l in ld["leases"] if l.get("job_id") == j["id"]), None)
        if lease and lease.get("abort_reason") and rc != 0:
            reason = explain_exit(rc, 0, lease["abort_reason"])
        j.update(state="done" if rc == 0 else ("cancelled" if j.get("cancel_requested") else "failed"), exit_code=rc, reason=reason, finished=now)
        ld["leases"] = [l for l in ld["leases"] if l.get("job_id") != j["id"]]
        out["finished"].append({"id": j["id"], "exit_code": rc})
        self.stats["finished" if rc == 0 else "failed"] += 1
        self.log({"ts": round(now, 1), "type": "job-done" if rc == 0 else "job-failed", "job": j["name"], "id": j["id"], "exit_code": rc, "reason": reason})
