"""Protection rules: admission (hold a new job), pause (SIGSTOP running leases, resume with hysteresis) and abort (SIGTERM, then
SIGKILL). Owner 2026-12-12 (pt103u). Every threshold is a house key (workstation.watch.protect.*), overridable per device profile
("protect" object) or in ~/.config/gpuwatch/overrides.json (GPUWATCH_OVERRIDES). Pure functions over a probe snapshot; the Enforcer applies
signals and logs every decision with its reason to decisions.jsonl.
Unknown required sensors are never ignored: a new job is HELD ("sensor unknown: ..."); running jobs keep running but an unknown temperature
for longer than pause.unknown_temp_pause_s pauses them (fail safe), and the state is reported in the snapshot."""
from __future__ import annotations

import json
import os
import re
import signal
import time
from pathlib import Path

from . import house

TEMP_KEYS = (("cpu", "cpu_temp_c"), ("gpu", "gpu_temp_c"), ("nvme", "nvme_temp_c"))


def _merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def parse_earlyoom(path: str | None) -> dict:
    """earlyoom -m/-M/-s/-S from /etc/default/earlyoom (or the unit). present False when it cannot be read: then no floor is derived."""
    out = {"present": False, "path": path, "mem_term_pct": None, "mem_kill_pct": None, "mem_term_kib": None, "mem_kill_kib": None}
    try:
        txt = Path(path).read_text(encoding="utf-8", errors="ignore") if path else ""
    except OSError:
        return out
    m = re.search(r"EARLYOOM_ARGS=(?:\"([^\"]*)\"|'([^']*)'|(\S+))", txt)
    args = (m.group(1) or m.group(2) or m.group(3) or "") if m else ""
    if not args:
        return out
    out["present"] = True
    for flag, key in (("-m", "mem_%s_pct"), ("-M", "mem_%s_kib")):
        mm = re.search(r"(?:^|\s)" + flag + r"\s+([0-9.]+)(?:,([0-9.]+))?", args)
        if mm:
            out[key % "term"] = float(mm.group(1))
            out[key % "kill"] = float(mm.group(2)) if mm.group(2) else float(mm.group(1)) / 2
    return out


def resolve_limits(dev: dict | None = None, data: dict | None = None, overrides_path: str | None = None) -> dict:
    """Merged thresholds: house defaults < device profile "protect" < overrides file."""
    base = house.get("workstation.watch.protect", data=data)
    lim = _merge(base, (dev or {}).get("protect") or {})
    ov = overrides_path or os.environ.get("GPUWATCH_OVERRIDES")
    if not ov:
        from . import device
        ov = str(device.config_dir() / "overrides.json")
    try:
        lim = _merge(lim, json.loads(Path(ov).read_text(encoding="utf-8")).get("protect", {}))
    except (OSError, ValueError):
        pass
    lim["earlyoom"] = parse_earlyoom(lim.get("earlyoom_config"))
    return lim


def effective(lim: dict, ram_total_mib: float | None) -> dict:
    """Numbers used at run time. The RAM pause line is max(configured, earlyoom SIGTERM line + margin) so pause fires before earlyoom."""
    P, R, A, E = lim["pause"], lim["resume"], lim["admission"], lim["earlyoom"]
    floor, term = None, None
    if E.get("present") and ram_total_mib:
        if E.get("mem_term_pct") is not None:
            term = ram_total_mib * E["mem_term_pct"] / 100.0
        elif E.get("mem_term_kib") is not None:
            term = E["mem_term_kib"] / 1024.0
    pause_ram = float(P["ram_avail_mib"])
    if term is not None:
        floor = term + float(P["earlyoom_margin_mib"])
        pause_ram = max(pause_ram, floor)
    reserve = max(float(A["ram_reserve_mib"]), pause_ram + float(R["ram_hysteresis_mib"]))
    return {
        "pause_c": {"cpu": P["cpu_temp_c"], "gpu": P["gpu_temp_c"], "nvme": P["nvme_temp_c"]},
        "resume_c": {"cpu": P["cpu_temp_c"] - R["temp_hysteresis_c"], "gpu": P["gpu_temp_c"] - R["temp_hysteresis_c"], "nvme": P["nvme_temp_c"] - R["nvme_hysteresis_c"]},
        "abort_c": {"cpu": lim["abort"]["cpu_temp_c"], "gpu": lim["abort"]["gpu_temp_c"], "nvme": lim["abort"]["nvme_temp_c"]},
        "pause_ram_avail_mib": round(pause_ram), "resume_ram_avail_mib": round(pause_ram + R["ram_hysteresis_mib"]),
        "earlyoom_term_avail_mib": None if term is None else round(term), "earlyoom_present": bool(E.get("present")),
        "admission_ram_reserve_mib": round(reserve), "cpu_avg_pct_max": A["cpu_avg_pct_max"], "cpu_avg_window_s": A["cpu_avg_window_s"],
        "cpu_free_cores": A["cpu_free_cores"], "gpu_foreign_util_pct_max": A["gpu_foreign_util_pct_max"],
        "fan_zero_temp_c": lim["abort"]["fan_zero_temp_c"], "fan_zero_confirm_s": lim["abort"]["fan_zero_confirm_s"], "abort_grace_s": lim["abort"]["grace_s"],
    }


def sensor_values(snap: dict) -> dict:
    s = snap.get("sensors") or {}
    return {k: s.get(k) for k in ("cpu_temp_c", "gpu_temp_c", "nvme_temp_c")}


def unknown_sensors(snap: dict) -> list:
    return sorted(k for k, v in (snap.get("sensor_status") or {}).items() if v == "unknown")


def evaluate(snap: dict, eff: dict, pause_active: bool = False) -> dict:
    """What the readings say right now. pause_active=True applies the resume hysteresis. Returns pause/abort reason lists."""
    vals = sensor_values(snap)
    ram = (snap.get("mem") or {}).get("ram_avail_mib")
    pause, abort, cleared = [], [], True
    for k, key in TEMP_KEYS:
        v = vals.get(key)
        if v is None:
            continue
        if v >= eff["abort_c"][k]:
            abort.append(f"{k} temperature {v:.1f} C >= abort {eff['abort_c'][k]} C")
        if v >= eff["pause_c"][k]:
            pause.append(f"{k} temperature {v:.1f} C >= pause {eff['pause_c'][k]} C")
        if v > eff["resume_c"][k]:
            cleared = False
    if ram is not None:
        if ram < eff["pause_ram_avail_mib"]:
            pause.append(f"free RAM {ram:.0f} MiB < pause {eff['pause_ram_avail_mib']} MiB (earlyoom SIGTERM line {eff['earlyoom_term_avail_mib']} MiB)")
        if ram < eff["resume_ram_avail_mib"]:
            cleared = False
    active = bool(pause) or (pause_active and not cleared)
    if active and not pause:
        pause = ["still above the resume level (hysteresis)"]
    return {"pause": pause if active else [], "pause_active": active, "abort": abort, "temps": vals, "ram_avail_mib": ram}


def fan_failure(snap: dict, eff: dict, fan_map: dict | None, since: dict, now: float) -> list:
    """A fan reading 0 RPM while a temperature it cools is above fan_zero_temp_c, for fan_zero_confirm_s. since: fan name -> first zero time (mutated).
    fan_map (device profile) maps a fan name to the sensors it cools; without a map every temperature counts (the owner's literal rule)."""
    out, limit = [], eff["fan_zero_temp_c"]
    vals = sensor_values(snap)
    for f in snap.get("fans") or []:
        name, rpm = f.get("name"), f.get("rpm")
        if rpm is None:
            continue
        cools = (fan_map or {}).get(name)
        temps = [vals.get(k + "_temp_c") for k in cools] if cools else list(vals.values())
        hot = [t for t in temps if t is not None and t > limit]
        if rpm == 0 and hot:
            first = since.setdefault(name, now)
            if now - first >= eff["fan_zero_confirm_s"]:
                out.append(f"fan {name} reads 0 RPM while a temperature is {max(hot):.1f} C > {limit} C (fan failure)")
        else:
            since.pop(name, None)
    return out


def unknown_vp_env(known=None) -> list:
    """VP_GPU_* variables in the environment that nothing reads (a typo would otherwise silently fall back to a default)."""
    known = house.get("workstation.watch.protect.known_env") if known is None else known
    return sorted(k for k in os.environ if k.startswith("VP_GPU_") and k not in known)


def gpu_foreign_hold(snap: dict, eff: dict) -> str | None:
    """Hold reason when a process that holds no lease keeps the GPU busier than gpu_foreign_util_pct_max (a leased-only load is not foreign)."""
    g = snap.get("gpu") or {}
    util = g.get("util_pct")
    if util is not None and util > eff["gpu_foreign_util_pct_max"]:
        procs = g.get("procs")
        if not (procs and all(x.get("leased") for x in procs)):   # procs None/empty/unflagged = nobody proves the load is ours
            return f"GPU {util:.0f} % busy from a process that holds no lease > {eff['gpu_foreign_util_pct_max']} %"
    return None


def admission(snap: dict, job, leases: list, eff: dict, rss: dict | None = None, pause_active: bool = False, lim: dict | None = None, gpu_rule: bool = True) -> list:
    """Reasons to HOLD a new job (empty list = admitted by the protection rules). job: gpu, mem_mib, cpu_threads attributes."""
    why = []
    unk = unknown_sensors(snap)
    if unk:
        det = snap.get("sensor_reasons") or {}
        why.append("sensor unknown: " + ", ".join(f"{u} ({det.get(u, 'unreadable')})" for u in unk))
    ev = evaluate(snap, eff, pause_active)
    for k, key in TEMP_KEYS:
        v = ev["temps"].get(key)
        if v is not None and v >= eff["pause_c"][k]:
            why.append(f"{k} temperature {v:.1f} C at or above its pause level {eff['pause_c'][k]} C")
    if pause_active:
        why.append("a protection pause is active (waiting for the resume level)")
    mem = snap.get("mem") or {}
    A = (lim or {}).get("admission") or house.get("workstation.watch.protect.admission")
    need = int(getattr(job, "mem_mib", None) or A["default_job_mem_mib"])
    rss = rss or {}
    pending = sum(max(0, int(l.get("mem_mib", 0)) - int(rss.get(l["id"], 0))) for l in leases)
    avail, total = mem.get("ram_avail_mib"), mem.get("ram_total_mib")
    reserve = eff["admission_ram_reserve_mib"]
    if avail is None or total is None:
        if "ram" not in unk:
            why.append("sensor unknown: ram (no /proc/meminfo reading)")
    else:
        if avail - pending < reserve + need:
            why.append(f"RAM: {avail:.0f} MiB available - {pending} MiB still promised to running leases < reserve {reserve} MiB + job need {need} MiB")
        budget = total - reserve
        committed = sum(int(l.get("mem_mib", 0)) for l in leases) + need
        if committed > budget:
            why.append(f"RAM budget: leases {committed - need} MiB + job {need} MiB > guard {budget:.0f} MiB (total {total:.0f} - reserve {reserve})")
    cpu = snap.get("cpu") or {}
    avg, n = cpu.get("load_avg_window_pct"), cpu.get("cores")
    if avg is None or not n:
        if "cpu_util" not in unk:
            why.append("sensor unknown: cpu_util (no averaged reading yet)")
    else:
        threads = int(getattr(job, "cpu_threads", None) or A["default_job_threads"])
        if avg > eff["cpu_avg_pct_max"]:
            why.append(f"CPU {avg:.0f} % averaged over {cpu.get('window_s', 0):.0f} s > {eff['cpu_avg_pct_max']} %")
        elif avg / 100.0 * n + threads > n - eff["cpu_free_cores"]:
            why.append(f"CPU: {avg / 100.0 * n:.1f} cores busy + {threads} for the job leaves < {eff['cpu_free_cores']} core free of {n}")
    if gpu_rule and getattr(job, "gpu", False):
        fh = gpu_foreign_hold(snap, eff)
        if fh:
            why.append(fh)
    return why


# ---- running jobs ---------------------------------------------------------------------------------------------------

def descendants(pid: int, proc: str = "/proc") -> list:
    """pid and all its descendants via /proc/<pid>/task/*/children (cheap); falls back to a /proc scan when children files are absent."""
    out, todo, seen = [], [int(pid)], set()
    probe_ok = True
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p); out.append(p)
        try:
            for t in Path(proc, str(p), "task").iterdir():
                try:
                    todo += [int(x) for x in (t / "children").read_text().split()]
                except OSError:
                    probe_ok = False
        except OSError:
            continue
    if not probe_ok:
        ppid = {}
        for d in Path(proc).iterdir():
            if d.name.isdigit():
                try:
                    ppid[int(d.name)] = int((d / "stat").read_text().rsplit(")", 1)[1].split()[1])
                except (OSError, ValueError, IndexError):
                    pass
        grow = True
        while grow:
            grow = False
            for c, pp in ppid.items():
                if pp in seen and c not in seen:
                    seen.add(c); out.append(c); grow = True
    return out


def rss_mib(pids, proc: str = "/proc") -> float:
    tot = 0
    page = os.sysconf("SC_PAGE_SIZE")
    for p in pids:
        try:
            tot += int(Path(proc, str(p), "statm").read_text().split()[1]) * page
        except (OSError, ValueError, IndexError):
            pass
    return tot / 1048576.0


class Signals:
    """Delivers a signal to a lease: its own process group when the lease's worker leads one, else the lease process tree.
    Never signals pid 1, this process, or a process whose command matches protected_comm."""

    def __init__(self, protected: str, kill=os.kill, killpg=os.killpg, tree=descendants, comm=None):
        self.protected, self.kill, self.killpg, self.tree = re.compile(protected), kill, killpg, tree
        self.comm = comm or (lambda p: Path("/proc", str(p), "comm").read_text().strip())

    def _ok(self, p: int) -> bool:
        if p in (0, 1, os.getpid()):
            return False
        try:
            return not self.protected.search(self.comm(p))
        except OSError:
            return True

    def send(self, lease: dict, sig: int) -> int:
        n = 0
        pgid = lease.get("pgid")
        if lease.get("own_group") and pgid and pgid > 1 and pgid != os.getpgrp():
            try:
                self.killpg(int(pgid), sig)
                return 1
            except ProcessLookupError:
                return 0
            except PermissionError:
                pass
        for p in self.tree(int(lease["pid"])):
            if self._ok(p):
                try:
                    self.kill(p, sig); n += 1
                except (ProcessLookupError, PermissionError):
                    pass
        return n


class Enforcer:
    """Applies pause / resume / abort to running leases from each snapshot. State lives in the lease records (paused_since, abort_at) and
    STATE/protect.json (pause_active), so a watcher restart keeps frozen jobs known and resumes them. log(rec) appends to decisions.jsonl."""

    def __init__(self, store, eff_fn, signals: Signals, log, data: dict | None = None, fan_map: dict | None = None, clock=time.time):
        self.store, self.eff_fn, self.sig, self.log, self.data, self.fan_map, self.clock = store, eff_fn, signals, log, data, fan_map, clock
        self.fan_zero: dict = {}
        self.unknown_since: float | None = None
        self.last_reasons: tuple = ()
        self.pstate = self._load()

    def _path(self) -> Path:
        return self.store.dir / "protect.json"

    def _load(self) -> dict:
        try:
            return json.loads(self._path().read_text())
        except (OSError, ValueError):
            return {"pause_active": False}

    def _save(self):
        tmp = self._path().with_suffix(".tmp")
        tmp.write_text(json.dumps(self.pstate), encoding="utf-8")
        os.replace(tmp, self._path())

    def step(self, snap: dict, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        eff = self.eff_fn(snap)
        ev = evaluate(snap, eff, self.pstate.get("pause_active", False))
        abort = list(ev["abort"]) + fan_failure(snap, eff, self.fan_map, self.fan_zero, now)
        unk = unknown_sensors(snap)
        unk_temp = [u for u in unk if u.endswith("_temp")]
        if unk_temp:
            self.unknown_since = self.unknown_since or now
            if now - self.unknown_since >= float(self.data_get("pause.unknown_temp_pause_s")) and not ev["pause"]:
                ev["pause"] = [f"temperature sensor unknown for {now - self.unknown_since:.0f} s: {', '.join(unk_temp)} (fail safe)"]
                ev["pause_active"] = True
        else:
            self.unknown_since = None
        out = {"pause": ev["pause"], "abort": abort, "unknown": unk, "actions": []}
        with self.store.locked():
            d = self.store.read()
            leases = d["leases"]
            changed = False
            running = [l for l in leases if l.get("pid") and self.store.alive(l["pid"])]
            if abort:
                for l in running:
                    if not l.get("abort_at"):
                        self.sig.send(l, signal.SIGCONT); n = self.sig.send(l, signal.SIGTERM)
                        l.update(abort_at=now, abort_reason=abort[0], paused_since=None); changed = True
                        out["actions"].append(self._act("abort-term", l, abort, now, n))
                    elif now - l["abort_at"] >= eff["abort_grace_s"] and not l.get("killed"):
                        n = self.sig.send(l, signal.SIGKILL); l["killed"] = True; changed = True
                        out["actions"].append(self._act("abort-kill", l, abort, now, n))
            for l in running:   # SIGKILL stragglers of an earlier abort even after the reading recovered
                if l.get("abort_at") and not l.get("killed") and now - l["abort_at"] >= eff["abort_grace_s"]:
                    n = self.sig.send(l, signal.SIGKILL); l["killed"] = True; changed = True
                    out["actions"].append(self._act("abort-kill", l, [l.get("abort_reason", "abort")], now, n))
            if not abort and ev["pause_active"]:
                for l in running:
                    if not l.get("paused_since") and not l.get("abort_at"):
                        n = self.sig.send(l, signal.SIGSTOP); l["paused_since"] = now; l["pause_reason"] = ev["pause"][0]; changed = True
                        out["actions"].append(self._act("pause", l, ev["pause"], now, n))
                esc = float(self.data_get("pause.ram_escalate_s"))
                ram_paused = [l for l in running if l.get("paused_since") and "RAM" in str(l.get("pause_reason")) and not l.get("abort_at")]
                if ram_paused and ev["ram_avail_mib"] is not None and ev["ram_avail_mib"] < eff["pause_ram_avail_mib"] and \
                        now - min(l["paused_since"] for l in ram_paused) >= esc:
                    v = max(ram_paused, key=lambda x: x.get("since", 0))   # newest lease is the victim; older work keeps its place
                    self.sig.send(v, signal.SIGCONT); n = self.sig.send(v, signal.SIGTERM)
                    v.update(abort_at=now, abort_reason="RAM did not recover while paused", paused_since=None); changed = True
                    out["actions"].append(self._act("abort-term", v, [f"RAM still below the pause line after {esc:.0f} s paused; newest lease terminated before earlyoom picks a victim"], now, n))
            elif not abort and not ev["pause_active"]:
                for l in running:
                    if l.get("paused_since"):
                        n = self.sig.send(l, signal.SIGCONT); l["paused_since"] = None; changed = True
                        out["actions"].append(self._act("resume", l, ["readings recovered below the resume levels"], now, n))
            if changed:
                self.store.write(d)
        self.pstate = {"pause_active": ev["pause_active"], "since": now}
        self._save()
        key = (tuple(ev["pause"]), tuple(abort), tuple(unk))
        if key != self.last_reasons:   # state changes are logged even with no lease to act on
            self.last_reasons = key
            self.log({"ts": round(now, 1), "type": "protect-state", "pause": ev["pause"], "abort": abort, "unknown_sensors": unk})
        out["pause_active"] = ev["pause_active"]
        return out

    def data_get(self, key: str):
        return house.get("workstation.watch.protect." + key, data=self.data)

    def _act(self, what: str, lease: dict, reasons: list, now: float, n: int) -> dict:
        rec = {"ts": round(now, 1), "type": "protect-" + what, "lease": lease.get("id"), "job": lease.get("name"), "pid": lease.get("pid"), "signalled": n, "reason": "; ".join(reasons)}
        self.log(rec)
        return rec

    def resume_all(self, why: str = "watcher stopping") -> list:
        """Never leave a job frozen: called on watcher shutdown."""
        out, now = [], self.clock()
        with self.store.locked():
            d = self.store.read()
            for l in d["leases"]:
                if l.get("paused_since"):
                    n = self.sig.send(l, signal.SIGCONT); l["paused_since"] = None
                    out.append(self._act("resume", l, [why], now, n))
            self.store.write(d)
        self.pstate = {"pause_active": False}
        self._save()
        return out
