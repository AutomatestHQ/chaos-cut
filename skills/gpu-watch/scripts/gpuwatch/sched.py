"""Scheduler and advisor. A job declares its VRAM need, which lanes it can use (GPU, CPU, both = split), priority, estimated
duration and thermal cost. decide() is pure: live snapshot + device limits + leases -> one action:
  gpu    run now on the GPU (VRAM fits under the guard after counting other leases' reservations, slot free, not hot)
  split  GPU part now plus a CPU part in parallel (job declared split and both lanes are free)
  cpu    run on the CPU lane, deliberately: the job allows CPU and the GPU stayed unavailable for job.gpu_wait_s
  queue  wait and retry (GPU busy/full and CPU not allowed yet, or hot, or a higher-priority job is waiting)
  wait   telemetry unknown or stale: retry for workstation.watch.unknown_wait_s before deciding
  hold   abort temperature, or no lane can ever take the job
GPU is preferred; CPU is a parallel lane, never a silent fallback. Leases live in STATE/leases.json under an flock so parallel
agents never overcommit VRAM. Numbers come from workstation.watch (house) and the device profile only."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import house, protect

COST = {"low": 0, "med": 1, "high": 2}


def state_dir() -> Path:
    return Path(os.environ.get("GPUWATCH_STATE") or Path.home() / ".local" / "state" / "gpuwatch")


@dataclass
class Job:
    name: str
    vram_mib: int = 0
    gpu: bool = True
    cpu: bool = False
    split: bool = False
    priority: int = 5
    est_s: float | None = None
    thermal_cost: str = "med"
    cpu_threads: int | None = None
    mem_mib: int | None = None
    gpu_wait_s: float | None = None
    max_wait_s: float | None = None
    advisory: bool = False   # a device pick that does not start a job (ASR): VRAM and temperature only, no FIFO and no protection admission
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])


def read_snapshot(sd: Path | None = None, now: float | None = None, data: dict | None = None):
    """Fresh now.json or None (missing, unreadable or older than workstation.watch.stale_after_s)."""
    p = (sd or state_dir()) / "now.json"
    try:
        snap = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    now = time.time() if now is None else now
    if now - float(snap.get("ts", 0)) > float(house.watch("stale_after_s", data)):
        return None
    return snap


def _lane_count(leases, lanes):
    return sum(1 for l in leases if l.get("lane") in lanes)


def protect_limits(snap: dict, data: dict | None = None) -> tuple:
    """(effective thresholds, limits dict) from the snapshot, or from the house defaults when the snapshot predates them."""
    eff = (snap.get("limits") or {}).get("protect")
    lim = {"admission": house.get("workstation.watch.protect.admission", data=data)}
    if not eff:
        eff = protect.effective(protect.resolve_limits(None, data), (snap.get("mem") or {}).get("ram_total_mib"))
    return eff, lim


def decide(snap, job: Job, leases: list, observed: dict | None = None, gpu_waited_s: float = 0.0, unknown_waited_s: float = 0.0,
           waiting: list | None = None, data: dict | None = None, rss: dict | None = None, ahead: int = 0) -> dict:
    W = lambda k: house.watch(k, data)  # noqa: E731
    observed = observed or {}
    gpu_wait = W("gpu_wait_s") if job.gpu_wait_s is None else job.gpu_wait_s
    out = {"job": job.name, "lane": None}

    def ret(action, reason, **kw):
        lane = {"gpu": "gpu", "split": "split", "cpu": "cpu"}.get(action)
        out.update(action=action, reason=reason, lane=lane, **kw)
        return out

    g = (snap or {}).get("gpu", {})
    unknown = snap is None or (job.gpu and g.get("state") == "unknown")
    if unknown:
        why = "no fresh watcher snapshot" if snap is None else "GPU telemetry unknown: " + str(g.get("reason"))
        if unknown_waited_s < W("unknown_wait_s"):
            return ret("wait", why + f"; retrying (waited {unknown_waited_s:.0f}/{W('unknown_wait_s')} s)")
        if job.cpu and snap is not None:
            return ret("cpu", why + f" after {W('unknown_wait_s')} s; CPU lane chosen deliberately (GPU unverifiable)")
        if job.cpu:
            return ret("cpu", why + f" after {W('unknown_wait_s')} s; CPU lane chosen deliberately (no telemetry at all)")
        return ret("hold", why + "; job cannot run on the CPU")
    lim = snap.get("limits", {})
    th = snap.get("thermal", {})
    hottest = th.get("hottest_c")
    if hottest is not None and lim.get("abort_c") is not None and hottest >= lim["abort_c"]:
        return ret("hold", f"{hottest} C at or above the abort point; nothing new starts")
    if hottest is not None and lim.get("pause_c") is not None and hottest >= lim["pause_c"]:
        return ret("queue", f"{hottest} C at or above the pause point; wait for resume")
    if COST.get(job.thermal_cost, 1) >= COST["high"] and hottest is not None and hottest >= W("high_cost_start_below_c"):
        return ret("queue", f"{hottest} C: a high thermal-cost job starts only below the house high_cost_start_below_c")
    if ahead > 0 and not job.advisory:
        return ret("queue", f"FIFO: {ahead} job(s) submitted earlier are still queued for this device class")
    eff, plim = protect_limits(snap, data)
    holds = [] if job.advisory else protect.admission(snap, job, leases, eff, rss if rss is not None else (snap.get("leases") or {}).get("rss"),
                              bool((snap.get("protect") or {}).get("pause_active")), plim, gpu_rule=False)
    if holds:
        return ret("queue", "; ".join(holds), holds=holds)
    cpu_lanes = _lane_count(leases, ("cpu", "split"))
    cpu_cap = int(lim.get("workers_when_shared") or W("cpu_lane_default_workers"))
    load = (snap.get("cpu") or {}).get("load_pct")
    cpu_free = cpu_lanes < cpu_cap and (load is None or load < W("cpu_busy_pct"))
    budget = {}
    gpu_ok, why = False, "job does not use the GPU"
    if job.gpu:
        if g.get("state") == "absent":
            why = "no GPU on this device"
        else:
            guard = lim.get("guard_mib")
            used = g.get("vram_used_mib")
            pending = sum(max(0, int(l.get("vram_mib", 0)) - int(observed.get(l["id"], 0))) for l in leases if l.get("lane") in ("gpu", "split"))
            committed = (used or 0) + pending
            budget = {"guard_mib": guard, "used_mib": used, "reserved_pending_mib": pending, "free_under_guard_mib": None if guard is None else guard - committed}
            gl = _lane_count(leases, ("gpu", "split"))
            util = g.get("util_pct") or 0
            blockers = [w for w in (waiting or []) if w.get("id") != job.id and w.get("gpu") and
                        (w.get("priority", 0) > job.priority or (w.get("priority", 0) == job.priority and w.get("since", 0) < getattr(job, "_since", float("inf"))))]
            if guard is None:
                why = "VRAM guard unknown for this device (profile has no vram limit and the total is unknown)"
            elif job.vram_mib > guard - committed:
                why = f"VRAM: need {job.vram_mib} MiB, {guard - committed} MiB left under the {guard} MiB guard (used {used}, reserved {pending})"
            elif not job.advisory and protect.gpu_foreign_hold(snap, eff):
                why = protect.gpu_foreign_hold(snap, eff)
            elif gl >= W("max_gpu_jobs"):
                why = f"{gl} GPU jobs already leased (max_gpu_jobs)"
            elif gl > 0 and util >= W("gpu_busy_util_pct"):
                why = f"GPU {util} % busy with a leased job (gpu_busy_util_pct)"
            elif blockers:
                why = f"yielding to waiting job {blockers[0].get('name')} (priority {blockers[0].get('priority')})"
            else:
                gpu_ok = True
    if gpu_ok:
        if job.split and job.cpu and cpu_free:
            return ret("split", "GPU fits and the CPU lane is free: GPU part now, CPU part in parallel", budget=budget)
        return ret("gpu", "GPU fits under the guard", budget=budget)
    if job.cpu and cpu_free and (not job.gpu or g.get("state") == "absent" or gpu_waited_s >= gpu_wait):
        return ret("cpu", f"GPU unavailable ({why}); CPU lane free; parallel lane chosen deliberately after {gpu_waited_s:.0f} s", budget=budget)
    if not job.gpu and not job.cpu:
        return ret("hold", "job allows neither lane")
    if job.gpu and g.get("state") == "absent" and not job.cpu:
        return ret("hold", why)
    if job.cpu and not cpu_free and not job.gpu:
        return ret("queue", f"CPU lane full ({cpu_lanes}/{cpu_cap}) or CPU busy", budget=budget)
    return ret("queue", why if job.gpu else "CPU lane full", budget=budget)


class LeaseStore:
    def __init__(self, sd: Path | None = None, alive=None):
        self.dir = Path(sd or state_dir())
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path, self.lock = self.dir / "leases.json", self.dir / "leases.lock"
        self.alive = alive or pid_alive

    @contextlib.contextmanager
    def locked(self):
        with open(self.lock, "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        return {"leases": d.get("leases", []), "waiting": d.get("waiting", [])}

    def write(self, d: dict):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def prune(self, d: dict, now: float, data: dict | None = None) -> dict:
        ttl, wttl = house.watch("lease_ttl_s", data), house.watch("waiter_ttl_s", data)
        d["leases"] = [l for l in d["leases"] if self.alive(l.get("pid")) and now - l.get("since", now) < l.get("ttl_s", ttl)]
        d["waiting"] = [w for w in d["waiting"] if self.alive(w.get("pid")) and now - w.get("seen", now) < wttl]
        return d


def pid_alive(pid) -> bool:
    """True for a running process; a zombie (exited, not yet reaped by its parent) is not alive."""
    try:
        os.kill(int(pid), 0)
        try:
            if Path("/proc", str(int(pid)), "stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return False
        except (OSError, IndexError, ValueError):
            pass
        return True
    except (ProcessLookupError, ValueError, TypeError):
        return False
    except PermissionError:
        return True


def _ppid_map(root: str = "/") -> dict:
    out = {}
    for p in Path(root, "proc").iterdir() if Path(root, "proc").is_dir() else []:
        if p.name.isdigit():
            try:
                out[int(p.name)] = int((p / "stat").read_text().rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                pass
    return out


def observed_vram(snap, leases: list, ppid: dict | None = None) -> dict:
    """lease id -> MiB the lease's process tree already holds (so its reservation is not counted twice)."""
    procs = ((snap or {}).get("gpu") or {}).get("procs") or []
    if not procs or not leases:
        return {}
    ppid = _ppid_map() if ppid is None else ppid
    owners = {int(l["pid"]): l["id"] for l in leases if l.get("pid")}
    out: dict = {}
    for pr in procs:
        p, seen = pr.get("pid"), set()
        while p and p not in owners and p not in seen and p != 1:
            seen.add(p)
            p = ppid.get(p)
        if p in owners:
            out[owners[p]] = out.get(owners[p], 0) + int(pr.get("vram_mib") or 0)
    return out


def log_decision(sd: Path, rec: dict, data: dict | None = None):
    p = Path(sd) / "decisions.jsonl"
    try:
        if p.exists() and p.stat().st_size > house.watch("decisions_max_bytes", data):
            os.replace(p, p.with_suffix(".1.jsonl"))
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
    except OSError:
        pass


def queued_ahead(sd, job: Job) -> int:
    """Jobs already waiting in this job's FIFO queue (gpu or cpu): an ad-hoc caller never jumps the queue."""
    try:
        q = json.loads((Path(sd) / "queue.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    cls = "gpu" if job.gpu else "cpu"
    return sum(1 for j in q.get("jobs", []) if j.get("state") == "queued" and j.get("device") == cls and j.get("id") != job.id)


def acquire(job: Job, pid: int, store: LeaseStore | None = None, snap_reader=None, sleep=time.sleep, clock=time.time,
            dry_run: bool = False, data: dict | None = None, fifo_exempt: bool = False):
    """Loop decide() until a lane is granted, max_wait_s passes (final decision returned, lease None) or hold.
    dry_run: decide with the same waits, but never write a lease."""
    store = store or LeaseStore()
    snap_reader = snap_reader or (lambda: read_snapshot(store.dir, data=data))
    start = clock()
    job._since = start  # type: ignore[attr-defined]
    max_wait = house.watch("max_wait_s", data) if job.max_wait_s is None else job.max_wait_s
    unknown_since = None
    retry = house.watch("retry_s", data)
    while True:
        now = clock()
        snap = snap_reader()
        bad = snap is None or (job.gpu and (snap.get("gpu") or {}).get("state") == "unknown")
        unknown_since = (unknown_since or now) if bad else None
        with store.locked():
            d = store.prune(store.read(), now, data)
            dec = decide(snap, job, d["leases"], observed_vram(snap, d["leases"]), gpu_waited_s=now - start,
                         unknown_waited_s=(now - unknown_since) if unknown_since else 0.0, waiting=d["waiting"], data=data,
                         ahead=0 if fifo_exempt else queued_ahead(store.dir, job))
            lease = None
            if dec["action"] in ("gpu", "cpu", "split") and not dry_run:
                lease = {"id": job.id, "name": job.name, "pid": pid, "lane": dec["lane"], "vram_mib": job.vram_mib if dec["lane"] != "cpu" else 0,
                         "priority": job.priority, "thermal_cost": job.thermal_cost, "since": now,
                         "mem_mib": int(job.mem_mib or house.get("workstation.watch.protect.admission.default_job_mem_mib", data=data)), "pgid": _pgid(pid), "ttl_s": house.watch("lease_ttl_s", data),
                         "est_s": job.est_s}
                d["leases"].append(lease)
                d["waiting"] = [w for w in d["waiting"] if w.get("id") != job.id]
                store.write(d)
            elif dec["action"] in ("queue", "wait") and not dry_run:
                d["waiting"] = [w for w in d["waiting"] if w.get("id") != job.id] + [{"id": job.id, "name": job.name, "pid": pid, "priority": job.priority,
                                                                                    "gpu": job.gpu, "since": start, "seen": now}]
                store.write(d)
        dec["waited_s"] = round(now - start, 1)
        log_decision(store.dir, {"ts": round(now, 1), **{k: v for k, v in dec.items() if k != "budget"}, "dry_run": dry_run}, data)
        if dec["action"] in ("gpu", "cpu", "split", "hold") or now - start >= max_wait:
            if dec["action"] in ("queue", "wait") and not dry_run:
                with store.locked():
                    d = store.read()
                    d["waiting"] = [w for w in d["waiting"] if w.get("id") != job.id]
                    store.write(d)
            return dec, lease
        sleep(retry)


def _pgid(pid):
    try:
        return os.getpgid(int(pid))
    except (OSError, ValueError):
        return None


def release(lease_id: str, store: LeaseStore | None = None):
    store = store or LeaseStore()
    with store.locked():
        d = store.read()
        d["leases"] = [l for l in d["leases"] if l.get("id") != lease_id]
        d["waiting"] = [w for w in d["waiting"] if w.get("id") != lease_id]
        store.write(d)


def advise(job: Job, snap_reader=None, sleep=time.sleep, clock=time.time, data: dict | None = None, store: LeaseStore | None = None):
    """Decision only (no lease), with the unknown-telemetry wait and the GPU-preferred wait applied."""
    return acquire(job, os.getpid(), store=store, snap_reader=snap_reader, sleep=sleep, clock=clock, dry_run=True, data=data)[0]


def job_dict(job: Job) -> dict:
    return asdict(job)
