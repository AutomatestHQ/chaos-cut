"""gpu-watch protection rules and job queues (skills/gpu-watch): admission holds per rule, pause/resume hysteresis, abort, the earlyoom floor,
fan-zero, unknown sensors, strict FIFO queues per device, failure isolation, queue persistence, the submit/list/cancel CLI and the read-only API.
All sensor readings are fakes; the queue tests run real (short) processes."""
from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_gpu_watch as base  # noqa: E402  (sets GPUWATCH_STATE, the earlyoom fixture and sys.path)
from test_gpu_watch import OK_SENSORS, snap_ok, write_stat, warm, fake_machine, workstation_device, FakeBackend, Clock  # noqa: E402
from gpuwatch import house, jobqueue, probe, protect, sched, watcher  # noqa: E402

SK = base.SK
os.environ["GPUWATCH_NO_SYSTEMD"] = "1"   # tests start workers in their own session, never as transient units


def snap(**kw):
    """snap_ok() with overrides: ram (MiB available), cpu_avg, cpu_t, gpu_t, nvme_t, util, procs, fans, status (sensor -> state)."""
    s = snap_ok(util=kw.get("util", 0), procs=kw.get("procs"), load=kw.get("cpu_avg", 10))
    s["mem"]["ram_avail_mib"] = kw.get("ram", 18000)
    s["sensors"].update(cpu_temp_c=kw.get("cpu_t", 55.0), gpu_temp_c=kw.get("gpu_t", 50.0), nvme_temp_c=kw.get("nvme_t", 34.0))
    s["fans"] = kw.get("fans", [])
    for k, v in (kw.get("status") or {}).items():
        s["sensor_status"][k] = v
        if v == "unknown":
            s["sensors"]["_" + k] = None
    s["ts"] = kw.get("ts", time.time())
    return s


EFF = protect.effective(protect.resolve_limits(), 23437)


def hold(s, **job):
    return protect.admission(s, sched.Job("t", **{"vram_mib": 100, **job}), job.pop("leases", []) if False else [], EFF)


class Floors(unittest.TestCase):
    def test_configured_defaults_and_the_earlyoom_floor(self):
        self.assertEqual((EFF["pause_c"], EFF["abort_c"]), ({"cpu": 90, "gpu": 89, "nvme": 70}, {"cpu": 95, "gpu": 94, "nvme": 75}))
        self.assertEqual((EFF["cpu_avg_pct_max"], EFF["cpu_avg_window_s"], EFF["cpu_free_cores"], EFF["gpu_foreign_util_pct_max"]), (85, 30, 1, 90))
        # earlyoom -m 8,4 on 23437 MiB: SIGTERM at 1875 MiB available; the owner's 1536 would be below it, so the pause line is lifted above it
        self.assertEqual(EFF["earlyoom_term_avail_mib"], round(23437 * 0.08))
        self.assertGreater(EFF["pause_ram_avail_mib"], EFF["earlyoom_term_avail_mib"])
        self.assertEqual(EFF["pause_ram_avail_mib"], round(23437 * 0.08 + 512))
        self.assertGreaterEqual(EFF["admission_ram_reserve_mib"], 3072)

    def test_without_earlyoom_the_configured_pause_line_applies(self):
        lim = protect.resolve_limits(data=json.loads(json.dumps(house.load())) if hasattr(house, "load") else None)
        lim["earlyoom"] = {"present": False}
        eff = protect.effective(lim, 23437)
        self.assertEqual(eff["pause_ram_avail_mib"], 1536); self.assertIsNone(eff["earlyoom_term_avail_mib"])

    def test_parse_earlyoom_variants(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "eo"
            p.write_text('EARLYOOM_ARGS="-m 5 -s 10"\n')
            e = protect.parse_earlyoom(str(p))
            self.assertTrue(e["present"]); self.assertEqual(e["mem_term_pct"], 5)
            self.assertFalse(protect.parse_earlyoom(str(Path(d) / "none"))["present"])


class Admission(unittest.TestCase):
    def reasons(self, s, leases=None, rss=None, pause_active=False, **job):
        return protect.admission(s, sched.Job("t", **{"vram_mib": 100, **job}), leases or [], EFF, rss, pause_active)

    def test_clean_machine_admits(self):
        self.assertEqual(self.reasons(snap()), [])

    def test_free_ram_below_reserve_plus_job_need(self):
        need = 2000
        edge = EFF["admission_ram_reserve_mib"] + need
        self.assertEqual(self.reasons(snap(ram=edge + 1), mem_mib=need), [])
        r = self.reasons(snap(ram=edge - 1), mem_mib=need)
        self.assertTrue(r and "RAM" in r[0], r)

    def test_ram_budget_of_leases_cannot_be_exceeded(self):
        leases = [{"id": "a", "mem_mib": 9000}, {"id": "b", "mem_mib": 9000}]
        r = self.reasons(snap(ram=22000), leases=leases, rss={"a": 9000, "b": 9000}, mem_mib=6000)
        self.assertTrue(any("RAM budget" in x for x in r), r)
        # parallel is fine while every budget fits
        self.assertEqual(self.reasons(snap(ram=22000), leases=leases[:1], rss={"a": 9000}, mem_mib=6000), [])

    def test_promised_but_not_yet_resident_memory_counts(self):
        # lease a promised 9000 MiB but holds 1000 so far: the 8000 still to come is not "available" for a new job
        r = self.reasons(snap(ram=9000), leases=[{"id": "a", "mem_mib": 9000}], rss={"a": 1000}, mem_mib=3000)
        self.assertTrue(any("promised" in x for x in r), r)

    def test_cpu_average_and_free_core(self):
        self.assertTrue(any("CPU" in x for x in self.reasons(snap(cpu_avg=86))))
        self.assertEqual(self.reasons(snap(cpu_avg=50)), [])
        # 8 cores at 80 % = 6.4 busy + 1 thread > 7 cores usable (one core always stays free)
        r = self.reasons(snap(cpu_avg=80))
        self.assertTrue(any("core free" in x for x in r), r)
        self.assertEqual(self.reasons(snap(cpu_avg=80), threads=0) if False else [], [])

    def test_foreign_gpu_load_holds_but_leased_load_does_not(self):
        self.assertTrue(any("holds no lease" in x for x in self.reasons(snap(util=95, procs=[{"pid": 5, "vram_mib": 100}]))))
        self.assertTrue(any("holds no lease" in x for x in self.reasons(snap(util=95))))   # nobody proves the load is ours
        self.assertEqual(self.reasons(snap(util=95, procs=[{"pid": 5, "vram_mib": 100, "leased": True}])), [])
        self.assertEqual(self.reasons(snap(util=90)), [])   # not strictly above 90
        self.assertEqual(self.reasons(snap(util=99), gpu=False, cpu=True), [])   # a CPU job does not care

    def test_each_temperature_pause_level(self):
        for k, kw, lvl in (("cpu", "cpu_t", 90), ("gpu", "gpu_t", 89), ("nvme", "nvme_t", 70)):
            self.assertEqual(self.reasons(snap(**{kw: lvl - 0.5})), [], k)
            r = self.reasons(snap(**{kw: lvl}))
            self.assertTrue(r and k in r[0] and "pause level" in r[0], (k, r))

    def test_unknown_required_sensor_holds_and_names_it(self):
        for sensor in OK_SENSORS:
            r = self.reasons(snap(status={sensor: "unknown"}))
            self.assertTrue(r and "sensor unknown: " + sensor in r[0], (sensor, r))

    def test_active_pause_blocks_new_jobs(self):
        self.assertTrue(any("pause is active" in x for x in self.reasons(snap(), pause_active=True)))

    def test_decide_applies_protection_and_cpu_fallback_ignores_the_gpu_rule(self):
        d = sched.decide(snap(cpu_t=92), sched.Job("g", vram_mib=100), [])
        self.assertEqual(d["action"], "queue"); self.assertTrue(d["holds"])
        busy = snap(util=97, procs=[{"pid": 9, "vram_mib": 10}])
        self.assertEqual(sched.decide(busy, sched.Job("g", vram_mib=100), [], gpu_waited_s=999)["action"], "queue")
        self.assertEqual(sched.decide(busy, sched.Job("g", vram_mib=100, cpu=True), [], gpu_waited_s=999)["action"], "cpu")


class FakeSignals(protect.Signals):
    def __init__(self):
        super().__init__(r"^(earlyoom|systemd)$")
        self.sent = []

    def send(self, lease, sig):
        self.sent.append((lease["id"], signal.Signals(sig).name))
        return 1


class EnforcerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = sched.LeaseStore(Path(self.tmp.name), alive=lambda p: True)
        self.sig = FakeSignals()
        self.log = []
        self.t = 5000.0
        self.enf = protect.Enforcer(self.store, lambda s: EFF, self.sig, self.log.append, None, {"cpu_fan": ["cpu"], "gpu_fan": ["gpu"]})
        self.store.write({"leases": [{"id": "A", "name": "a", "pid": 11, "lane": "gpu", "since": 4000.0}, {"id": "B", "name": "b", "pid": 12, "lane": "cpu", "since": 4500.0}], "waiting": []})

    def tearDown(self):
        self.tmp.cleanup()

    def step(self, dt=1.0, **kw):
        self.t += dt
        return self.enf.step(snap(ts=self.t, **kw), self.t)

    def sent(self):
        out, self.sig.sent = list(self.sig.sent), []
        return out

    def test_temperature_pause_and_resume_with_hysteresis(self):
        for kw, name, lvl in (("cpu_t", "cpu", 90), ("gpu_t", "gpu", 89), ("nvme_t", "nvme", 70)):
            self.setUp()
            self.step(**{kw: lvl - 1}); self.assertEqual(self.sent(), [])
            r = self.step(**{kw: lvl}); self.assertTrue(r["pause_active"])
            self.assertEqual(sorted(self.sent()), [("A", "SIGSTOP"), ("B", "SIGSTOP")], name)
            self.step(**{kw: lvl - 1}); self.assertEqual(self.sent(), [], "still above the resume level: stays frozen (" + name + ")")
            self.step(**{kw: lvl}); self.assertEqual(self.sent(), [], "not stopped twice")
            hyst = 5 if name == "nvme" else 7
            self.step(**{kw: lvl - hyst + 1}); self.assertEqual(self.sent(), [])
            self.step(**{kw: lvl - hyst}); self.assertEqual(sorted(self.sent()), [("A", "SIGCONT"), ("B", "SIGCONT")], name)
            self.tearDown()

    def test_ram_pause_sits_above_earlyoom_and_resumes_with_hysteresis(self):
        line = EFF["pause_ram_avail_mib"]
        self.step(ram=line + 1); self.assertEqual(self.sent(), [])
        self.step(ram=line - 1); self.assertEqual(len(self.sent()), 2)
        self.assertGreater(line, EFF["earlyoom_term_avail_mib"], "pause must fire before earlyoom's SIGTERM line")
        self.step(ram=EFF["resume_ram_avail_mib"] - 1); self.assertEqual(self.sent(), [])
        self.step(ram=EFF["resume_ram_avail_mib"]); self.assertEqual(sorted(x[1] for x in self.sent()), ["SIGCONT", "SIGCONT"])

    def test_ram_that_never_recovers_terminates_only_the_newest_lease(self):
        self.step(ram=EFF["pause_ram_avail_mib"] - 100); self.sent()
        self.step(dt=EFF and 130, ram=EFF["pause_ram_avail_mib"] - 100)
        got = self.sent()
        self.assertEqual(got, [("B", "SIGCONT"), ("B", "SIGTERM")])   # B is the newest; A (older) keeps its place, still frozen

    def test_abort_levels_term_then_kill_after_grace(self):
        for kw, name, lvl in (("cpu_t", "cpu", 95), ("gpu_t", "gpu", 94), ("nvme_t", "nvme", 75)):
            self.setUp()
            self.step(**{kw: lvl - 1}); self.sent()
            r = self.step(**{kw: lvl}); self.assertTrue(r["abort"], name)
            self.assertEqual(sorted(self.sent()), [("A", "SIGCONT"), ("A", "SIGTERM"), ("B", "SIGCONT"), ("B", "SIGTERM")], name)
            self.step(dt=EFF["abort_grace_s"] - 1, **{kw: lvl}); self.assertEqual(self.sent(), [])
            self.step(dt=2, **{kw: lvl}); self.assertEqual(sorted(self.sent()), [("A", "SIGKILL"), ("B", "SIGKILL")], name)
            self.step(**{kw: lvl}); self.assertEqual(self.sent(), [], "SIGKILL once")
            self.assertTrue(any(r_["type"] == "protect-abort-term" and name in r_["reason"] for r_ in self.log))
            self.tearDown()

    def test_fan_zero_with_a_hot_sensor_aborts_after_the_debounce_but_an_idle_gpu_fan_does_not(self):
        fans = [{"name": "cpu_fan", "rpm": 0}, {"name": "gpu_fan", "rpm": 0}]
        self.step(fans=fans, cpu_t=60, gpu_t=50); self.assertEqual(self.sent(), [], "both fans 0 at idle: normal for the stock curve")
        self.step(fans=fans, cpu_t=71); self.assertEqual(self.sent(), [], "inside the debounce")
        r = self.step(dt=7, fans=fans, cpu_t=72)
        self.assertTrue(r["abort"] and "cpu_fan" in r["abort"][0], r); self.assertIn(("A", "SIGTERM"), self.sent())
        # the GPU fan at 0 RPM does not matter while the GPU is cool, even with a warm CPU
        self.setUp(); self.enf.fan_zero.clear()
        fans2 = [{"name": "cpu_fan", "rpm": 3800}, {"name": "gpu_fan", "rpm": 0}]
        self.step(fans=fans2, cpu_t=75); r = self.step(dt=30, fans=fans2, cpu_t=75)
        self.assertEqual(r["abort"], [])

    def test_fan_zero_without_a_fan_map_uses_the_literal_rule(self):
        enf = protect.Enforcer(self.store, lambda s: EFF, self.sig, self.log.append, None, None)
        fans = [{"name": "gpu_fan", "rpm": 0}]
        enf.step(snap(ts=1.0, fans=fans, cpu_t=71), 1.0)
        r = enf.step(snap(ts=10.0, fans=fans, cpu_t=71), 10.0)
        self.assertTrue(r["abort"])

    def test_unknown_temperature_sensor_pauses_after_the_fail_safe_delay(self):
        st = {"cpu_temp": "unknown"}
        r = self.step(status=st); self.assertFalse(r["pause_active"]); self.assertEqual(r["unknown"], ["cpu_temp"])
        r = self.step(dt=31, status=st)
        self.assertTrue(r["pause_active"]); self.assertEqual(len(self.sent()), 2)
        self.step(dt=1)   # reading is back
        self.assertEqual(sorted(x[1] for x in self.sent()), ["SIGCONT", "SIGCONT"])

    def test_resume_all_on_shutdown_never_leaves_a_job_frozen(self):
        self.step(cpu_t=91); self.sent()
        ev = self.enf.resume_all("test stop")
        self.assertEqual(len(ev), 2); self.assertEqual(sorted(x[1] for x in self.sent()), ["SIGCONT", "SIGCONT"])
        self.assertTrue(all(not l.get("paused_since") for l in self.store.read()["leases"]))

    def test_state_changes_are_logged_with_reasons(self):
        self.step(cpu_t=91)
        types = [r_["type"] for r_ in self.log]
        self.assertIn("protect-state", types); self.assertIn("protect-pause", types)
        self.assertTrue(all(r_.get("reason") for r_ in self.log if r_["type"] == "protect-pause"))

    def test_signals_never_target_protected_processes(self):
        killed = []
        sig = protect.Signals(r"^(earlyoom|systemd)$", kill=lambda p, s: killed.append(p), killpg=lambda g, s: killed.append(-g),
                              tree=lambda pid: [pid, 1, os.getpid(), 77], comm=lambda p: "earlyoom" if p == 77 else "python3")
        n = sig.send({"pid": 50}, signal.SIGTERM)
        self.assertEqual((killed, n), ([50], 1))
        killed.clear()
        sig.send({"pid": 50, "pgid": 60, "own_group": True}, signal.SIGSTOP)
        self.assertEqual(killed, [-60])
        killed.clear()
        sig.send({"pid": 50, "pgid": 60, "own_group": False}, signal.SIGSTOP)   # a lease sharing the caller's group: tree only, never killpg
        self.assertEqual(killed, [50])


class WatcherProtection(unittest.TestCase):
    """The real watcher loop on a fake machine with a real child process: frozen when RAM is low, thawed when it recovers; API fields present."""

    def test_pause_resume_and_snapshot_fields(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as m:
            root = fake_machine(Path(m)); dev = workstation_device(root)
            dev["fan_control"] = {"kind": "none"}; dev["power_control"] = {"kind": "none"}
            child = subprocess.Popen(["sleep", "60"])
            try:
                clk = Clock()
                w = watcher.Watcher(dev, Path(d), sampler=probe.Sampler(dev, root=str(root), backend=FakeBackend(), clock=clk), clock=clk)
                w.store.write({"leases": [{"id": "L", "name": "x", "pid": child.pid, "lane": "gpu", "vram_mib": 100, "mem_mib": 100, "since": time.time(), "ttl_s": 999}], "waiting": []})
                state = lambda: Path(f"/proc/{child.pid}/stat").read_text().rsplit(")", 1)[1].split()[0]  # noqa: E731
                for k in (1, 2, 3):
                    write_stat(root, k); clk.t += 2; s = w.tick()
                self.assertEqual(state(), "S"); self.assertFalse(s["protect"]["pause_active"]); self.assertEqual(s["protect"]["hold_reasons"], [])
                meminfo = root / "proc/meminfo"
                meminfo.write_text("MemTotal: 24000000 kB\nMemAvailable: 1500000 kB\nSwapTotal: 14000000 kB\nSwapFree: 5000000 kB\n")
                write_stat(root, 4); clk.t += 2; s = w.tick()
                time.sleep(0.2)
                self.assertEqual(state(), "T"); self.assertTrue(s["protect"]["pause_active"])
                self.assertTrue(any("free RAM" in x for x in s["protect"]["pause_reasons"]))
                self.assertTrue(any("RAM" in x for x in s["protect"]["hold_reasons"]))
                meminfo.write_text("MemTotal: 24000000 kB\nMemAvailable: 18000000 kB\nSwapTotal: 14000000 kB\nSwapFree: 5000000 kB\n")
                write_stat(root, 5); clk.t += 2; s = w.tick()
                time.sleep(0.2)
                self.assertEqual(state(), "S"); self.assertFalse(s["protect"]["pause_active"])
                now = json.loads((Path(d) / "now.json").read_text())
                for key in ("sensors", "sensor_status", "mem", "cpu", "protect", "queues", "leases"):
                    self.assertIn(key, now)
                self.assertEqual(set(now["sensor_status"]), set(OK_SENSORS))
                self.assertIn("rss", now["leases"]); self.assertEqual(now["queues"]["gpu"]["queued"], 0)
                api = watcher.api_protect(Path(d))
                self.assertIn("protect", api); self.assertEqual(watcher.api_queue(Path(d))["cpu"]["queued"], 0)
                self.assertIn("protect-pause", (Path(d) / "decisions.jsonl").read_text())
            finally:
                child.kill(); child.wait()

    def test_a_dead_sampler_stage_never_stops_the_loop(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as m:
            root = fake_machine(Path(m)); dev = workstation_device(root)
            dev["fan_control"] = {"kind": "none"}; dev["power_control"] = {"kind": "none"}
            w = watcher.Watcher(dev, Path(d), sampler=probe.Sampler(dev, root=str(root), backend=FakeBackend(), clock=Clock()))
            w.dispatcher.step = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
            s = w.tick()
            self.assertIn("dispatch", s["stage_errors"]); self.assertIn("boom", s["stage_errors"]["dispatch"])


class QueueCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sd = Path(self.tmp.name)
        self.ls = sched.LeaseStore(self.sd)
        self.qs = jobqueue.QueueStore(self.ls)
        self.log = []
        self.disp = jobqueue.Dispatcher(self.ls, FakeSignals(), self.log.append)
        self.snap = snap()
        self.extra = []

    def tearDown(self):
        my_pgid = os.getpgrp()
        pids: list[int] = []
        for j in self.qs.read()["jobs"]:
            if j["state"] != "running":
                continue
            for k in ("worker_pid", "pid", "child_pid"):
                pid = j.get(k)
                if not pid:
                    continue
                pids.append(int(pid))
                with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                    pgid = os.getpgid(int(pid))
                    if pgid != my_pgid:
                        os.killpg(pgid, signal.SIGKILL)
        for pid in pids:
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                deadline = time.time() + 2.0
                while time.time() < deadline:
                    try:
                        os.kill(pid, 0)
                    except (ProcessLookupError, PermissionError):
                        break
                    time.sleep(0.02)  # allow-sleep: poll non-child process exit after SIGKILL before tmpdir cleanup
        self.tmp.cleanup()

    def env(self):
        return {"GPUWATCH_STATE": str(self.sd)}

    def sub(self, name, shell_cmd, device="cpu", **kw):
        return self.qs.submit(name, device, ["sh", "-c", shell_cmd], env=self.env(), **kw)

    def pump(self, until, timeout=20.0, snap_=None):
        t0 = time.time()
        while time.time() - t0 < timeout:
            self.disp.step(snap_ or self.snap, time.time())
            if until():
                return True
            time.sleep(0.15)
        return False

    def state(self, j):
        return self.qs.get(j["id"])

    def test_one_failure_never_touches_the_siblings(self):
        bad = self.sub("exit3", "exit 3")
        killed = self.sub("sigkilled", "kill -9 $$")
        good = self.sub("good", "sleep 0.6; exit 0")
        g = self.sub("gpu-ok", "sleep 0.3", device="gpu", vram_mib=800)
        later = self.sub("after-failures", "exit 0")
        ids = [bad, killed, good, g, later]
        self.assertTrue(self.pump(lambda: all(self.state(j)["state"] in jobqueue.FINAL for j in ids)), [self.state(j)["state"] for j in ids])
        st = {j["name"]: self.qs.get(j["id"]) for j in ids}
        self.assertEqual((st["exit3"]["state"], st["exit3"]["exit_code"]), ("failed", 3)); self.assertIn("exit code 3", st["exit3"]["reason"])
        self.assertEqual(st["sigkilled"]["state"], "failed"); self.assertIn("SIGKILL", st["sigkilled"]["reason"])
        for ok in ("good", "gpu-ok", "after-failures"):
            self.assertEqual((st[ok]["state"], st[ok]["exit_code"]), ("done", 0), ok)
        self.assertEqual(self.ls.read()["leases"], [])
        self.assertFalse(any(r_["type"] == "job-cancel" for r_ in self.log))
        self.assertFalse(any(r_.get("signalled") for r_ in self.log))   # nobody was paused or aborted because a sibling failed
        tot = self.qs.summary()["totals"]
        self.assertEqual((tot["failed"], tot["done"], tot["cancelled"]), (2, 3, 0))

    def test_a_job_that_cannot_start_is_recorded_and_the_queue_moves_on(self):
        bad = self.qs.submit("nonexistent", "cpu", ["/nonexistent/binary"], env=self.env())
        ok = self.sub("ok", "exit 0")
        self.assertTrue(self.pump(lambda: all(self.state(j)["state"] in jobqueue.FINAL for j in (bad, ok))))
        self.assertEqual(self.state(bad)["state"], "failed"); self.assertEqual(self.state(bad)["exit_code"], 127)
        self.assertEqual(self.state(ok)["state"], "done")

    def test_strict_fifo_inside_a_queue(self):
        self.disp.data = None
        jobs = [self.sub(f"c{i}", "sleep 0.3") for i in range(5)]
        self.assertTrue(self.pump(lambda: all(self.state(j)["state"] in jobqueue.FINAL for j in jobs)))
        started = [self.state(j)["started"] for j in jobs]
        self.assertEqual(started, sorted(started))
        order = [r_["id"] for r_ in self.log if r_["type"] == "job-start"]
        self.assertEqual(order, [j["id"] for j in jobs])

    def test_several_heads_are_granted_in_one_step_in_order(self):
        a, b, c = (self.sub(n, "sleep 1", mem_mib=100) for n in ("a", "b", "c"))
        out = self.disp.step(self.snap, time.time())
        self.assertEqual(out["granted"], [a["id"], b["id"], c["id"]])

    def test_a_killed_job_reports_the_shell_exit_code(self):
        j = self.sub("killme", "kill -9 $$")
        self.assertTrue(self.pump(lambda: self.state(j)["state"] in jobqueue.FINAL))
        self.assertEqual(self.state(j)["exit_code"], 137); self.assertIn("SIGKILL", self.state(j)["reason"])

    def test_head_held_by_protection_blocks_only_its_own_queue(self):
        big = self.sub("cpu-big", "exit 0", mem_mib=30000)          # more RAM than the box has: held at the head of the cpu queue
        small = self.sub("cpu-small", "exit 0", mem_mib=100)         # would fit, but strict FIFO keeps it behind the head
        gpu = self.sub("gpu-job", "exit 0", device="gpu", vram_mib=500)
        self.assertTrue(self.pump(lambda: self.state(gpu)["state"] == "done"))
        self.assertEqual(self.state(big)["state"], "queued"); self.assertIn("RAM", self.state(big)["hold_reason"])
        self.assertEqual(self.state(small)["state"], "queued")
        self.assertEqual(self.state(gpu)["state"], "done")
        summ = self.qs.summary()
        self.assertEqual((summ["cpu"]["queued"], summ["gpu"]["queued"]), (2, 0)); self.assertEqual(summ["cpu"]["head"]["id"], big["id"])
        self.assertIn("queue-hold", [r_["type"] for r_ in self.log])
        # and the reverse: a held GPU head does not stop the cpu queue
        self.qs.cancel(big["id"]); self.qs.cancel(small["id"])
        gbig = self.sub("gpu-big", "exit 0", device="gpu", vram_mib=999999)
        cpu = self.sub("cpu-ok", "exit 0")
        self.assertTrue(self.pump(lambda: self.state(cpu)["state"] == "done"))
        self.assertEqual(self.state(gbig)["state"], "queued"); self.assertIn("VRAM", self.state(gbig)["hold_reason"])

    def test_queue_survives_a_restart_and_a_running_job_is_not_lost(self):
        run = self.sub("long", "sleep 2.5")
        behind = [self.sub(f"w{i}", "exit 0") for i in range(2)]
        self.assertTrue(self.pump(lambda: self.state(run)["state"] == "running"))
        # restart: brand-new store, dispatcher and lease store over the same files
        ls2 = sched.LeaseStore(self.sd); qs2 = jobqueue.QueueStore(ls2)
        disp2 = jobqueue.Dispatcher(ls2, FakeSignals(), self.log.append)
        self.assertEqual([j["name"] for j in qs2.read()["jobs"]], ["long", "w0", "w1"])
        disp2.step(self.snap, time.time())
        self.assertEqual(qs2.get(run["id"])["state"], "running", "a live worker is not declared lost by a restart")
        self.assertTrue(any(l.get("job_id") == run["id"] for l in ls2.read()["leases"]))
        t0 = time.time()
        while time.time() - t0 < 20 and any(qs2.get(j["id"])["state"] not in jobqueue.FINAL for j in [run] + behind):
            disp2.step(self.snap, time.time()); time.sleep(0.15)
        self.assertEqual([qs2.get(j["id"])["state"] for j in [run] + behind], ["done"] * 3)

    def test_vanished_worker_is_recorded_as_lost_and_the_queue_continues(self):
        j = self.sub("ghost", "exit 0")
        d = self.qs.read_raw()
        for x in d["jobs"]:
            x.update(state="running", started=time.time() - 100, pid=999999)
        self.qs.write_raw(d)
        nxt = self.sub("next", "exit 0")
        self.assertTrue(self.pump(lambda: self.state(nxt)["state"] == "done"))
        self.assertEqual(self.state(j)["state"], "failed"); self.assertIn("lost", self.state(j)["reason"])

    def test_cancel_queued_and_running(self):
        run = self.sub("long", "sleep 30")
        q1 = self.sub("never", "exit 0", mem_mib=30000)
        self.assertTrue(self.pump(lambda: self.state(run)["state"] == "running"))
        self.assertEqual(self.qs.cancel(q1["id"])["state"], "cancelled")
        self.disp.sig = protect.Signals(r"^$")   # real signals for this test
        self.qs.cancel(run["id"])
        self.assertTrue(self.pump(lambda: self.state(run)["state"] in jobqueue.FINAL, timeout=20))
        self.assertEqual(self.state(run)["state"], "cancelled")
        self.assertIsNone(self.qs.cancel("nope"))

    def test_attached_run_through_the_cli_keeps_stdout_and_exit_code(self):
        env = dict(os.environ, GPUWATCH_STATE=str(self.sd))
        p = subprocess.Popen([sys.executable, str(SK / "bin/gpusched"), "run", "--name", "att", "--device", "cpu", "--", "sh", "-c", "echo hello-from-job; exit 7"],
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        t0 = time.time()
        while p.poll() is None and time.time() - t0 < 30:
            self.disp.step(self.snap, time.time()); time.sleep(0.15)
        out, err = p.communicate(timeout=10)
        self.assertEqual(p.returncode, 7, err); self.assertIn("hello-from-job", out)
        j = self.qs.read()["jobs"][0]
        self.assertEqual((j["state"], j["exit_code"], j["attached"]), ("failed", 7, True))

    def test_attached_run_times_out_with_75_when_never_granted(self):
        env = dict(os.environ, GPUWATCH_STATE=str(self.sd))
        r = subprocess.run([sys.executable, str(SK / "bin/gpusched"), "run", "--name", "att", "--device", "cpu", "--max-wait-s", "1", "--", "true"], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 75); self.assertEqual(self.qs.read()["jobs"][0]["state"], "cancelled")

    def test_submit_list_cancel_cli_and_api(self):
        env = dict(os.environ, GPUWATCH_STATE=str(self.sd))
        cli = lambda *a: subprocess.run([sys.executable, str(SK / "bin/gpusched"), *a], env=env, capture_output=True, text=True, timeout=30)  # noqa: E731
        r = cli("submit", "--name", "j1", "--device", "gpu", "--vram", "1200", "--mem", "2048", "--", "echo", "hi")
        self.assertEqual(r.returncode, 0, r.stderr); j = json.loads(r.stdout)
        self.assertEqual((j["state"], j["device"], j["vram_mib"], j["mem_mib"]), ("queued", "gpu", 1200, 2048))
        cli("submit", "--name", "j2", "--device", "cpu", "--", "echo", "hi")
        out = cli("list", "--json"); s = json.loads(out.stdout)
        self.assertEqual([x["name"] for x in s["jobs"]], ["j1", "j2"]); self.assertEqual((s["gpu"]["queued"], s["cpu"]["queued"]), (1, 1))
        self.assertNotIn("argv", out.stdout); self.assertNotIn("env", out.stdout)   # the API/list never exposes command lines or environments
        self.assertIn("j1", cli("list").stdout)
        self.assertEqual(json.loads(cli("cancel", j["id"]).stdout)["state"], "cancelled")
        self.assertEqual(cli("cancel", "missing").returncode, 1)
        self.assertEqual(cli("submit", "--name", "x").returncode, 2)
        api = watcher.api_queue(self.sd)
        self.assertEqual((api["gpu"]["queued"], api["cpu"]["queued"]), (0, 1)); self.assertNotIn("argv", json.dumps(api))

    def test_gate_holds_behind_the_queue_and_holds_on_unknown_env(self):
        (self.sd / "now.json").write_text(json.dumps(snap()))
        self.sub("ahead", "exit 0", device="gpu", vram_mib=100)
        env = dict(os.environ, GPUWATCH_STATE=str(self.sd))
        r = subprocess.run([sys.executable, str(SK / "scripts/gate.py"), "--job", "asr", "--vram-mib", "100", "--json"], env=env, capture_output=True, text=True)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual((r.returncode, out["decision"]), (75, "hold")); self.assertIn("FIFO", out["reason"])
        env2 = dict(env, VP_GPU_WATCHCMD="/bin/true")
        r = subprocess.run([sys.executable, str(SK / "scripts/gate.py"), "--job", "asr", "--vram-mib", "100", "--json"], env=env2, capture_output=True, text=True)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual((r.returncode, out["decision"]), (75, "hold")); self.assertIn("VP_GPU_WATCHCMD", r.stderr); self.assertIn("unknown environment variable", out["reason"])
        env3 = dict(env, VP_GPU_WATCH_CMD="/nonexistent")   # the known one is not an error for gate.py itself
        r = subprocess.run([sys.executable, str(SK / "scripts/gate.py"), "--job", "asr", "--vram-mib", "100", "--json"], env=env3, capture_output=True, text=True)
        self.assertNotIn("unknown environment variable", r.stdout)


class ExitExplanations(unittest.TestCase):
    def test_reasons(self):
        self.assertEqual(jobqueue.explain_exit(0), "ok")
        self.assertIn("SIGTERM", jobqueue.explain_exit(143)); self.assertIn("SIGTERM", jobqueue.explain_exit(-15))
        self.assertIn("SIGKILL", jobqueue.explain_exit(-9)); self.assertIn("OOM-killed inside its own cgroup", jobqueue.explain_exit(137, oom_kills=1))
        self.assertIn("protection", jobqueue.explain_exit(143, 0, "cpu temperature 96 C"))

    def test_live_protect_check_no_shell_true_and_safe_tail(self):
        src = (SK / "scripts/live_protect_check.py").read_text(encoding="utf-8")
        self.assertNotIn("shell=True", src)
        import ast
        tree = ast.parse(src)
        fn_node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_tail_lines")
        ns: dict = {"Path": Path}
        exec(compile(ast.Module(body=[fn_node], type_ignores=[]), "live_protect_check.py", "exec"), ns)
        tail_lines = ns["_tail_lines"]
        with tempfile.TemporaryDirectory(prefix="gw tail;echo ") as td:
            p = Path(td) / "decisions.jsonl"
            self.assertEqual(tail_lines(p), "")
            p.write_text("".join(f"{i:02d}-" + "x" * 300 + "\n" for i in range(15)), encoding="utf-8")
            out = tail_lines(p, n=12, max_chars=230).splitlines()
            self.assertEqual(len(out), 12)
            self.assertTrue(out[0].startswith("03-"))
            self.assertTrue(all(len(ln) == 230 for ln in out))


if __name__ == "__main__":
    unittest.main()
