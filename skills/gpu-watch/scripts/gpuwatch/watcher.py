"""The watcher daemon: every workstation.watch.interval_s write STATE/now.json atomically, append a compact line to
STATE/history.jsonl (rotated at workstation.watch.history_max_lines, workstation.watch.history_keep_files files), run the governor, and
optionally serve now/history/leases read-only on 127.0.0.1:workstation.watch.api_port (0 = off). Never crashes on a bad sample."""
from __future__ import annotations

import json
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from . import control, house, jobqueue, probe, protect, sched


def atomic_write(p: Path, obj):
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, p)


def compact(s: dict) -> dict:
    g, c = s.get("gpu", {}), s.get("cpu", {})
    return {"ts": s["ts"], "state": s["state"], "gs": g.get("state"), "gu": g.get("util_pct"), "vu": g.get("vram_used_mib"), "vt": g.get("vram_total_mib"),
            "gt": g.get("temp_c"), "gw": g.get("power_w"), "ct": c.get("temp_c"), "cl": c.get("load_pct"), "hot": s["thermal"]["hottest_c"],
            "fan": [f["rpm"] for f in s.get("fans", [])], "pp": (s.get("power") or {}).get("profile"), "ac": (s.get("power") or {}).get("on_ac"),
            "ls": (s.get("leases") or {}).get("count"), "self": (s.get("self") or {}).get("cpu_pct")}


def api_queue(sd: Path) -> dict:
    """Queue state for the read-only API: public fields only (no argv, no env)."""
    return jobqueue.QueueStore(sched.LeaseStore(sd)).summary()


def api_protect(sd: Path) -> dict:
    s = json.loads((sd / "now.json").read_text())
    return {"ts": s.get("ts"), "protect": s.get("protect"), "sensors": s.get("sensors"), "sensor_status": s.get("sensor_status"),
            "sensor_reasons": s.get("sensor_reasons"), "paused_leases": [l.get("name") for l in sched.LeaseStore(sd).read()["leases"] if l.get("paused_since")]}


class Watcher:
    def __init__(self, dev: dict, sd: Path | None = None, sampler=None, governor=None, clock=time.time, data: dict | None = None):
        self.dev, self.data, self.clock = dev, data, clock
        self.sd = Path(sd or sched.state_dir())
        self.sd.mkdir(parents=True, exist_ok=True)
        self.sampler = sampler or probe.Sampler(dev, data=data)
        self.gov = governor or control.Governor(dev, self.sd, data=data)
        self.store = sched.LeaseStore(self.sd)
        pl = protect.resolve_limits(dev, data)
        log = lambda rec: sched.log_decision(self.sd, rec, data)  # noqa: E731
        self.sig = protect.Signals(pl["protected_comm"])
        self.enforcer = protect.Enforcer(self.store, lambda s: s["limits"]["protect"], self.sig, log, data, (dev.get("sensors") or {}).get("fan_map"), clock)
        self.dispatcher = jobqueue.Dispatcher(self.store, self.sig, log, data)
        self.qs = self.dispatcher.qs
        self.rss, self.rss_at = {}, 0.0
        self.seq, self.hist_lines = 0, self._count(self.sd / "history.jsonl")
        self.t_cpu, self.t_wall = sum(os.times()[:2]), time.monotonic()
        self.stop = threading.Event()

    @staticmethod
    def _count(p: Path) -> int:
        try:
            with open(p, "rb") as fh:
                return sum(1 for _ in fh)
        except OSError:
            return 0

    def _self_cpu(self):
        c, w = sum(os.times()[:2]), time.monotonic()
        pct = 100.0 * (c - self.t_cpu) / (w - self.t_wall) if w > self.t_wall else 0.0
        self.t_cpu, self.t_wall = c, w
        return round(pct, 2)

    def tick(self) -> dict:
        t0 = time.perf_counter()
        try:
            snap = self.sampler.sample()
        except Exception as e:  # noqa: BLE001
            now = self.clock()
            snap = {"schema": "gpuwatch/v1", "ts": now, "state": "unknown", "reasons": [f"sampler crashed: {type(e).__name__}: {e}"], "gpu": {"state": "unknown", "reason": str(e)},
                    "thermal": {"hottest_c": None, "band": "unknown"}, "limits": {}}
        self.seq += 1
        with self.store.locked():
            d = self.store.prune(self.store.read(), snap["ts"], self.data)
        snap["leases"] = {"count": len(d["leases"]), "gpu": sum(1 for l in d["leases"] if l["lane"] in ("gpu", "split")), "cpu": sum(1 for l in d["leases"] if l["lane"] in ("cpu", "split")),
                          "vram_reserved_mib": sum(int(l.get("vram_mib", 0)) for l in d["leases"]), "waiting": len(d["waiting"]),
                          "items": [{k: l.get(k) for k in ("id", "name", "lane", "vram_mib", "pid")} for l in d["leases"]]}
        self._leased_view(snap, d["leases"])
        snap["protect"] = {"pause_active": bool(self.enforcer.pstate.get("pause_active")), "effective": (snap.get("limits") or {}).get("protect")}
        for name, fn in (("protect_step", self._protect), ("dispatch", self._dispatch)):
            try:
                fn(snap)
            except Exception as e:  # noqa: BLE001 - a bug in one stage never stops sampling
                snap.setdefault("stage_errors", {})[name] = f"{type(e).__name__}: {e}"
                self.sched_log({"ts": round(snap["ts"], 1), "type": "stage-error", "stage": name, "reason": f"{type(e).__name__}: {e}"})
        d = self.store.read()
        snap["leases"]["count"] = len(d["leases"])
        try:
            snap["governor"] = self.gov.step(snap, d["leases"], snap["ts"])
        except Exception as e:  # noqa: BLE001
            snap["governor"] = {"error": f"{type(e).__name__}: {e}"}
        snap["seq"], snap["interval_s"] = self.seq, house.watch("interval_s", self.data)
        snap["self"] = {"pid": os.getpid(), "cpu_pct": self._self_cpu(), "sample_ms": round((time.perf_counter() - t0) * 1000, 2)}
        atomic_write(self.sd / "now.json", snap)
        self._history(compact(snap))
        return snap

    def sched_log(self, rec):
        sched.log_decision(self.sd, rec, self.data)

    def _leased_view(self, snap: dict, leases: list):
        """Mark GPU processes that belong to a lease and measure each lease's RSS (cheap /proc walk, at most every workstation.watch.protect.rss_poll_s)."""
        now = snap["ts"]
        trees = {}
        if leases and (now - self.rss_at >= float(house.get("workstation.watch.protect.rss_poll_s", data=self.data)) or set(self.rss) != {l["id"] for l in leases}):
            for l in leases:
                pids = protect.descendants(l["pid"]) if l.get("pid") else []
                trees[l["id"]] = pids
                self.rss[l["id"]] = round(protect.rss_mib(pids))
            self.rss = {k: v for k, v in self.rss.items() if k in trees}
            self.rss_at = now
            self._trees = trees
        elif not leases:
            self.rss, self._trees = {}, {}
        snap["leases"]["rss"] = dict(self.rss)
        procs = (snap.get("gpu") or {}).get("procs")
        if procs:
            mine = {p for pids in getattr(self, "_trees", {}).values() for p in pids}
            for p in procs:
                p["leased"] = p.get("pid") in mine

    def _protect(self, snap: dict):
        r = self.enforcer.step(snap, snap["ts"])
        eff = snap["limits"]["protect"]
        probe_job = sched.Job("probe", vram_mib=0, gpu=True)
        d = self.store.read()
        holds = protect.admission(snap, probe_job, d["leases"], eff, snap["leases"].get("rss"), r["pause_active"], {"admission": house.get("workstation.watch.protect.admission", data=self.data)})
        snap["protect"].update(pause_active=r["pause_active"], pause_reasons=r["pause"], abort_reasons=r["abort"], unknown_sensors=r["unknown"], hold_reasons=holds,
                               actions=[a["type"] + ": " + a["reason"] for a in r["actions"]], earlyoom_present=eff.get("earlyoom_present"))

    def _dispatch(self, snap: dict):
        out = self.dispatcher.step(snap, snap["ts"])
        snap["queues"] = {k: v for k, v in self.qs.summary(snap["ts"]).items() if k != "jobs"}
        snap["queues"]["last_dispatch"] = out

    def _history(self, line: dict):
        p = self.sd / "history.jsonl"
        if self.hist_lines >= house.watch("history_max_lines", self.data):
            keep = int(house.watch("history_keep_files", self.data))
            for i in range(keep - 1, 0, -1):
                src = p if i == 1 else self.sd / f"history.{i - 1}.jsonl"
                if src.exists():
                    os.replace(src, self.sd / f"history.{i}.jsonl")
            self.hist_lines = 0
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, separators=(",", ":")) + "\n")
        self.hist_lines += 1

    def serve_api(self):
        port = int(house.watch("api_port", self.data) or 0)
        if not port:
            return None
        sd = self.sd

        class H(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                name = {"/now": "now.json", "/leases": "leases.json", "/history": "history.jsonl", "/queue": "queue", "/protect": "protect"}.get(self.path.split("?")[0])
                if not name:
                    self.send_response(404); self.end_headers(); return
                try:
                    if name == "queue":
                        body = json.dumps(api_queue(sd)).encode()
                    elif name == "protect":
                        body = json.dumps(api_protect(sd)).encode()
                    else:
                        body = (sd / name).read_bytes()
                except (OSError, ValueError):
                    body = b"{}"
                if name.endswith(".jsonl"):
                    body = b"\n".join(body.splitlines()[-int(house.watch("api_history_lines")):])
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)

            def log_message(self, *a):
                pass
        try:
            srv = HTTPServer(("127.0.0.1", port), H)
        except OSError as e:
            print(f"gpuwatch: API port {port} not available ({e}); continuing without it", flush=True)
            return None
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    def run(self):
        def _stop(*_):
            self.stop.set()
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
        srv = self.serve_api()
        iv = float(house.watch("interval_s", self.data))
        while not self.stop.is_set():
            t = time.monotonic()
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001 - keep sampling
                print(f"gpuwatch: tick failed: {type(e).__name__}: {e}", flush=True)
            self.stop.wait(max(0.05, iv - (time.monotonic() - t)))
        ev = self.enforcer.resume_all("watcher stopping: never leave a job frozen") + self.gov.restore()
        if ev:
            print("gpuwatch: restored on exit: " + "; ".join(e if isinstance(e, str) else e["reason"] for e in ev), flush=True)
        if srv:
            srv.shutdown()
        return 0
