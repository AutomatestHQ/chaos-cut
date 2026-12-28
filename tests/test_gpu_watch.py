"""gpu-watch (skills/gpu-watch): probe states (ok, hot, VRAM full, unknown) with mocked NVML/nvidia-smi, device profile detection,
running without fan or power controllers, governor hysteresis, scheduler decisions and leases, watcher snapshot/history,
installer dry run, and the ASR pick through the scheduler."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / "skills/gpu-watch"
sys.path.insert(0, str(SK / "scripts"))
sys.path.insert(0, str(ROOT / "shared/scripts"))
_STATE = tempfile.mkdtemp(prefix="gpuwatch-test-state-")
os.environ["GPUWATCH_STATE"] = _STATE   # never read a real watcher's state during tests
# a fixed earlyoom config (the workstation's real one: -m 8,4 -s 70,40) so the RAM pause floor is the same on every machine
_EO = Path(_STATE) / "earlyoom.default"
_EO.write_text('EARLYOOM_ARGS="-r 60 -m 8,4 -s 70,40 --avoid (^|/)(init|systemd)$"\n')
_OV = Path(_STATE) / "overrides.json"
_OV.write_text(json.dumps({"protect": {"earlyoom_config": str(_EO)}}))
os.environ["GPUWATCH_OVERRIDES"] = str(_OV)
import atexit, shutil  # noqa: E401,E402
atexit.register(shutil.rmtree, _STATE, True)
from gpuwatch import cli, control, device, house, jobqueue, probe, protect, sched, watcher  # noqa: E402
import house_standards  # noqa: E402

W = lambda k: house.watch(k)  # noqa: E731


def write_stat(d: Path, k: int, cores=8, busy_pct=10):
    """/proc/stat after k 100-jiffy steps per core, busy_pct of each step busy: two reads give a real averaged CPU load."""
    lines, tb, ti = [], 0, 0
    for c in range(cores):
        busy, idle = int(100 * k * busy_pct / 100), int(100 * k * (100 - busy_pct) / 100)
        lines.append(f"cpu{c} {busy} 0 0 {idle} 0 0 0 0"); tb += busy; ti += idle
    p = Path(d) / "proc/stat"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"cpu  {tb} 0 0 {ti} 0 0 0 0\n" + "\n".join(lines) + "\n")


def warm(smp, root, clk, n=2, busy_pct=10, cores=8):
    """n samples 2 s apart with a steady CPU load, so the 30 s averaged load exists."""
    s = None
    for k in range(1, n + 1):
        write_stat(root, k, cores=cores, busy_pct=busy_pct); clk.t += 2; s = smp.sample()
    return s


def fake_machine(d: Path, product="Linux Laptop Workstation RTX3060", cpu_hwmon="k10temp", fans=True, gpu=True, ac="1", cpu_milli=55000, profile="quiet", rs="active"):
    def w(rel, txt):
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(str(txt))
    w("sys/class/dmi/id/product_name", product)
    w("sys/class/dmi/id/sys_vendor", "ASUSTeK")
    if cpu_hwmon:
        w("sys/class/hwmon/hwmon4/name", cpu_hwmon); w("sys/class/hwmon/hwmon4/temp1_label", "Tctl"); w("sys/class/hwmon/hwmon4/temp1_input", cpu_milli)
    if fans:
        w("sys/class/hwmon/hwmon5/name", "asus"); w("sys/class/hwmon/hwmon5/fan1_input", 3700); w("sys/class/hwmon/hwmon5/fan1_label", "cpu_fan")
        w("sys/class/hwmon/hwmon5/fan2_input", 0); w("sys/class/hwmon/hwmon5/fan2_label", "gpu_fan")
    if gpu:
        w("sys/bus/pci/devices/0000:01:00.0/vendor", "0x10de"); w("sys/bus/pci/devices/0000:01:00.0/class", "0x030000")
        w("sys/bus/pci/devices/0000:01:00.0/power/runtime_status", rs)
    w("sys/firmware/acpi/platform_profile", profile)
    w("sys/class/power_supply/AC0/type", "Mains"); w("sys/class/power_supply/AC0/online", ac)
    w("sys/class/power_supply/BAT0/type", "Battery"); w("sys/class/power_supply/BAT0/capacity", 99); w("sys/class/power_supply/BAT0/status", "Not charging")
    write_stat(d, 0)
    w("sys/class/hwmon/hwmon6/name", "nvme"); w("sys/class/hwmon/hwmon6/temp1_label", "Composite"); w("sys/class/hwmon/hwmon6/temp1_input", 34000)
    w("proc/loadavg", "0.5 0.4 0.3 1/100 1")
    w("proc/meminfo", "MemTotal: 24000000 kB\nMemAvailable: 18000000 kB\nSwapTotal: 14000000 kB\nSwapFree: 5000000 kB\n")
    return d


def smi_run(name="NVIDIA GeForce RTX 3060 Laptop GPU", total=6144, rc=0, missing=False):
    def run(cmd, **kw):
        if missing and cmd[0] == "nvidia-smi":
            raise FileNotFoundError(cmd[0])
        if cmd[0] == "nvidia-smi":
            return subprocess.CompletedProcess(cmd, rc, stdout=f"{name}, {total}\n" if rc == 0 else "", stderr="err" if rc else "")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no")
    return run


def which_factory(*present):
    return lambda t: f"/usr/bin/{t}" if t in present else None


class FakeBackend:
    name = "fake"

    def __init__(self, **g):
        self.g, self.calls, self.closed = g, 0, 0

    def sample(self):
        self.calls += 1
        if "error" in self.g:
            raise probe.GpuError(self.g["error"])
        base = {"name": "RTX", "util_pct": 0, "mem_util_pct": 0, "vram_used_mib": 300, "vram_total_mib": 6144, "temp_c": 45, "power_w": 10.0,
                "power_limit_w": 80.0, "sm_clock_mhz": 210, "mem_clock_mhz": 405, "procs": []}
        base.update(self.g)
        return base

    def close(self):
        self.closed += 1


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def workstation_device(root, **kw):
    caps = device.detect(str(root), which=which_factory("nvidia-smi", "powerprofilesctl"), run=smi_run(), nvml_ok=False, **kw)
    return device.resolve(device.select(caps, device.load_profiles()), caps)


class ProfileDetection(unittest.TestCase):
    def test_reference_laptop_matches_its_profile_and_reads_house_limits(self):
        with tempfile.TemporaryDirectory() as d:
            dev = workstation_device(fake_machine(Path(d)))
        self.assertEqual(dev["profile"], "linux-laptop-rtx3060-6gb")
        v = house_standards.vram_limits()
        self.assertEqual((dev["vram"]["gate_mib"], dev["vram"]["guard_mib"], dev["vram"]["total_mib"]), (v["gate_mib"], v["guard_mib"], 6144))
        self.assertEqual(dev["thermal"]["pause_c"], house_standards.get("workstation.thermal.pause_c"))
        self.assertEqual(dev["sensors"]["cpu"], [{"hwmon": "k10temp", "label": "Tctl"}])
        self.assertEqual(dev["power_control"]["kind"], "powerprofilesctl")
        self.assertEqual(dev["fan_control"]["kind"], "none")   # omg-fan not installed in the fake root
        self.assertIn("sudo -n", dev["fan_control"]["reason"])

    def test_unknown_machine_gets_generic_with_derived_vram(self):
        with tempfile.TemporaryDirectory() as d:
            root = fake_machine(Path(d), product="ThinkPad X1", cpu_hwmon="coretemp", fans=False)
            (root / "sys/class/hwmon/hwmon4/temp1_label").write_text("Package id 0")
            caps = device.detect(str(root), which=which_factory("nvidia-smi"), run=smi_run(name="RTX 4070", total=8188), nvml_ok=False)
            dev = device.resolve(device.select(caps, device.load_profiles()), caps)
        self.assertEqual(dev["profile"], "generic")
        frac = house.get("workstation.watch.generic_device.vram_reserve_frac")
        self.assertEqual(dev["vram"]["gate_mib"], int(8188 * (1 - frac)))
        self.assertEqual(dev["vram"]["guard_mib"], dev["vram"]["gate_mib"] - house.get("workstation.vram.guard_margin_mib"))
        self.assertEqual(dev["thermal"]["abort_c"], house.get("workstation.watch.generic_device.thermal.abort_c"))
        self.assertEqual(dev["sensors"]["cpu"], [{"hwmon": "coretemp", "label": "Package id 0"}])
        self.assertEqual((dev["fan_control"]["kind"], dev["power_control"]["kind"]), ("none", "none"))

    def test_no_gpu_no_tools(self):
        with tempfile.TemporaryDirectory() as d:
            root = fake_machine(Path(d), product="Desktop", gpu=False, fans=False)
            caps = device.detect(str(root), which=which_factory(), run=smi_run(missing=True), nvml_ok=False)
            dev = device.resolve(device.select(caps, device.load_profiles()), caps)
            self.assertFalse(caps["gpu"]["present"])
            self.assertIsNone(dev["vram"])
            s = warm(probe.Sampler(dev, root=str(root), backend=None, clock=(clk := Clock())), root, clk)
        self.assertEqual(s["gpu"]["state"], "absent")
        self.assertEqual(s["state"], "ok")
        dec = sched.decide(s, sched.Job("x", vram_mib=100, cpu=True), [])
        self.assertEqual(dec["action"], "cpu")
        self.assertEqual(sched.decide(s, sched.Job("y", vram_mib=100), [])["action"], "hold")

    def test_every_profile_is_valid(self):
        ids = set()
        for p in device.load_profiles():
            self.assertIn("id", p); self.assertNotIn(p["id"], ids); ids.add(p["id"])
            for k in ("vram", "thermal", "fan_control", "power_control"):
                self.assertIn(k, p, p["_file"])
        self.assertIn("generic", ids)
        self.assertEqual(device.load_profiles()[-1]["id"], "generic")


class ProbeStates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = fake_machine(Path(self.tmp.name))
        self.dev = workstation_device(self.root)
        self.clk = Clock()

    def tearDown(self):
        self.tmp.cleanup()

    def sample(self, **g):
        return warm(probe.Sampler(self.dev, root=str(self.root), backend=FakeBackend(**g), clock=self.clk), self.root, self.clk)

    def test_ok(self):
        s = self.sample()
        self.assertEqual((s["state"], s["gpu"]["state"], s["gpu"]["vram_free_mib"]), ("ok", "ok", 6144 - 300))
        self.assertEqual(s["cpu"]["temp_c"], 55.0)
        self.assertEqual([f["rpm"] for f in s["fans"]], [3700, 0])
        self.assertEqual((s["power"]["profile"], s["power"]["on_ac"]), ("power-saver", True))
        self.assertEqual(s["thermal"]["band"], "cool")
        self.assertEqual(s["limits"]["guard_mib"], house_standards.vram_limits()["guard_mib"])
        json.dumps(s)

    def test_hot(self):
        s = self.sample(temp_c=house_standards.get("workstation.thermal.pause_c") + 1)
        self.assertEqual(s["thermal"]["band"], "hot")
        self.assertEqual(sched.decide(s, sched.Job("j", vram_mib=100, cpu=True), [])["action"], "queue")
        s = self.sample(temp_c=house_standards.get("workstation.thermal.abort_c"))
        self.assertEqual(sched.decide(s, sched.Job("j", vram_mib=100, cpu=True), [])["action"], "hold")

    def test_vram_full(self):
        s = self.sample(vram_used_mib=house_standards.vram_limits()["guard_mib"] - 100, util_pct=97, procs=[{"pid": 4242, "name": "py", "vram_mib": 4000}])
        job = sched.Job("asr", vram_mib=2800, cpu=True)
        self.assertEqual(sched.decide(s, job, [])["action"], "queue")   # GPU preferred: wait first
        d = sched.decide(s, job, [], gpu_waited_s=W("gpu_wait_s"))
        self.assertEqual(d["action"], "cpu"); self.assertIn("VRAM", d["reason"]); self.assertIn("deliberately", d["reason"])
        self.assertEqual(sched.decide(s, sched.Job("gpuonly", vram_mib=2800), [], gpu_waited_s=999)["action"], "queue")

    def test_unknown_never_crashes(self):
        s = self.sample(error="NVML init: Driver Not Loaded (9)")
        self.assertEqual((s["state"], s["gpu"]["state"]), ("unknown", "unknown"))
        self.assertIn("Driver Not Loaded", s["gpu"]["reason"])
        self.assertEqual(sched.decide(s, sched.Job("a", vram_mib=1, cpu=True), [])["action"], "wait")
        self.assertEqual(sched.decide(s, sched.Job("a", vram_mib=1, cpu=True), [], unknown_waited_s=W("unknown_wait_s"))["action"], "cpu")
        self.assertEqual(sched.decide(s, sched.Job("a", vram_mib=1), [], unknown_waited_s=W("unknown_wait_s"))["action"], "hold")

    def test_suspended_gpu_is_not_woken(self):
        (self.root / "sys/bus/pci/devices/0000:01:00.0/power/runtime_status").write_text("suspended")
        b = FakeBackend()
        s = warm(probe.Sampler(self.dev, root=str(self.root), backend=b, clock=self.clk), self.root, self.clk)
        self.assertEqual((s["gpu"]["state"], b.calls), ("suspended", 0))
        self.assertEqual(sched.decide(s, sched.Job("j", vram_mib=2000), [])["action"], "gpu")

    def test_nvml_released_after_idle(self):
        clk = Clock()
        b = FakeBackend()
        smp = probe.Sampler(self.dev, root=str(self.root), backend=b, clock=clk)
        smp.sample(); clk.t += W("nvml_release_idle_s") + 1; smp.sample()
        self.assertGreaterEqual(b.closed, 1)
        n = b.calls; clk.t += 1; s = smp.sample()
        self.assertEqual(b.calls, n); self.assertIn("age_s", s["gpu"])   # cached between idle polls


class SmiBackendParsing(unittest.TestCase):
    def run_with(self, out=None, rc=0, exc=None):
        def run(cmd, **kw):
            if exc:
                raise exc
            if "--query-compute-apps=pid,used_memory" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="4242, 2700\n", stderr="")
            return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr="boom")
        return probe.SmiBackend(run)

    def test_ok_and_na(self):
        g = self.run_with("RTX, 5, 1, 2800, 6144, 50, [N/A], 80.00, 1500, 7000\n").sample()
        self.assertEqual((g["vram_used_mib"], g["power_w"], g["procs"][0]["vram_mib"]), (2800, None, 2700.0))

    def test_failures_raise_gpu_error(self):
        for b in (self.run_with(rc=9, out=""), self.run_with(exc=FileNotFoundError("nvidia-smi")), self.run_with("N/A, N/A, N/A, N/A, N/A, 1, 1, 1, 1, 1\n")):
            with self.assertRaises(probe.GpuError):
                b.sample()


OK_SENSORS = ("cpu_util", "ram", "cpu_temp", "gpu_util", "gpu_temp", "nvme_temp", "fans")


def snap_ok(used=300, util=0, hot=50, procs=None, load=10):
    lim = house_standards.vram_limits(); th = house_standards.get("workstation.thermal")
    return {"ts": 0, "state": "ok", "gpu": {"state": "ok", "vram_used_mib": used, "vram_total_mib": 6144, "util_pct": util, "procs": procs or []},
            "cpu": {"load_pct": load, "load_avg_window_pct": load, "window_s": 30.0, "cores": 8}, "thermal": {"hottest_c": hot},
            "mem": {"ram_total_mib": 23437, "ram_avail_mib": 18000, "swap_free_mib": 5000},
            "sensors": {"cpu_temp_c": 55.0, "gpu_temp_c": 50.0, "nvme_temp_c": 34.0}, "sensor_status": {k: "ok" for k in OK_SENSORS}, "fans": [],
            "limits": {"guard_mib": lim["guard_mib"], "pause_c": th["pause_c"], "resume_c": th["resume_c"], "abort_c": th["abort_c"], "workers_when_shared": th["workers_when_shared"],
                       "protect": protect.effective(protect.resolve_limits(), 23437)}}


class SchedulerDecisions(unittest.TestCase):
    def test_leases_prevent_overcommit(self):
        s = snap_ok()
        l1 = {"id": "a", "lane": "gpu", "vram_mib": 2800, "pid": 1}
        self.assertEqual(sched.decide(s, sched.Job("b", vram_mib=2800), [])["action"], "gpu")
        d = sched.decide(s, sched.Job("b", vram_mib=2800), [l1])
        self.assertEqual(d["action"], "queue"); self.assertEqual(d["budget"]["reserved_pending_mib"], 2800)
        # once lease a's process holds its VRAM it is counted once (used), not twice
        s2 = snap_ok(used=300 + 2800)
        self.assertEqual(sched.decide(s2, sched.Job("c", vram_mib=1000), [l1], observed={"a": 2800})["budget"]["reserved_pending_mib"], 0)

    def test_split_and_slots_and_priority(self):
        s = snap_ok()
        self.assertEqual(sched.decide(s, sched.Job("s", vram_mib=500, cpu=True, split=True), [])["action"], "split")
        full = [{"id": str(i), "lane": "gpu", "vram_mib": 0, "pid": 1} for i in range(W("max_gpu_jobs"))]
        self.assertEqual(sched.decide(s, sched.Job("t", vram_mib=10), full)["action"], "queue")
        busy = [{"id": "x", "lane": "gpu", "vram_mib": 0, "pid": 1}]
        self.assertEqual(sched.decide(snap_ok(util=W("gpu_busy_util_pct")), sched.Job("u", vram_mib=10), busy)["action"], "queue")
        waiting = [{"id": "w", "name": "vip", "gpu": True, "priority": 9, "since": 0}]
        self.assertIn("yielding", sched.decide(s, sched.Job("low", vram_mib=10, priority=1), [], waiting=waiting)["reason"])
        self.assertIn("yielding", sched.decide(s, sched.Job("same", vram_mib=10, priority=9), [], waiting=waiting)["reason"])   # FIFO at equal priority
        self.assertEqual(sched.decide(s, sched.Job("hi", vram_mib=10, priority=10), [], waiting=waiting)["action"], "gpu")

    def test_high_thermal_cost_waits_when_warm(self):
        s = snap_ok(hot=W("high_cost_start_below_c"))
        self.assertEqual(sched.decide(s, sched.Job("h", vram_mib=10, thermal_cost="high"), [])["action"], "queue")
        self.assertEqual(sched.decide(s, sched.Job("m", vram_mib=10), [])["action"], "gpu")

    def test_cpu_lane_cap(self):
        s = snap_ok(used=house_standards.vram_limits()["guard_mib"])
        cap = house_standards.get("workstation.thermal.workers_when_shared")
        cpu = [{"id": str(i), "lane": "cpu", "vram_mib": 0, "pid": 1} for i in range(cap)]
        self.assertEqual(sched.decide(s, sched.Job("c", vram_mib=10, cpu=True), cpu, gpu_waited_s=999)["action"], "queue")
        self.assertEqual(sched.decide(s, sched.Job("c", gpu=False, cpu=True), [])["action"], "cpu")


class Leases(unittest.TestCase):
    def test_acquire_release_prune_and_unknown_wait(self):
        with tempfile.TemporaryDirectory() as d:
            alive = {os.getpid(): True}
            store = sched.LeaseStore(Path(d), alive=lambda p: alive.get(p, False))
            clk = Clock()
            dec, lease = sched.acquire(sched.Job("a", vram_mib=2800), os.getpid(), store, snap_reader=lambda: snap_ok(), sleep=clk.sleep, clock=clk)
            self.assertEqual((dec["action"], lease["lane"]), ("gpu", "gpu"))
            dec2, l2 = sched.acquire(sched.Job("b", vram_mib=2800, max_wait_s=6), os.getpid(), store, snap_reader=lambda: snap_ok(), sleep=clk.sleep, clock=clk)
            self.assertIsNone(l2); self.assertEqual(dec2["action"], "queue")
            self.assertEqual(store.read()["waiting"], [])   # a timed-out waiter leaves the queue
            sched.release(lease["id"], store)
            self.assertEqual(store.read()["leases"], [])
            store.write({"leases": [{"id": "dead", "pid": 999999, "lane": "gpu", "vram_mib": 4000, "since": clk.t}], "waiting": []})
            self.assertEqual(store.prune(store.read(), clk.t)["leases"], [])
            seen = []
            def reader():
                seen.append(clk.t)
                return {"ts": clk.t, "state": "unknown", "gpu": {"state": "unknown", "reason": "nvidia-smi exit 9"}, "limits": {}, "thermal": {}}
            dec3, l3 = sched.acquire(sched.Job("c", vram_mib=100, cpu=True), os.getpid(), store, snap_reader=reader, sleep=clk.sleep, clock=clk)
            self.assertEqual(dec3["action"], "cpu"); self.assertIn("unknown", dec3["reason"])
            self.assertGreaterEqual(len(seen), 2)   # retried before deciding
            self.assertTrue((Path(d) / "decisions.jsonl").read_text().strip())

    def test_observed_vram_walks_the_process_tree(self):
        s = snap_ok(procs=[{"pid": 30, "vram_mib": 1200}, {"pid": 31, "vram_mib": 300}, {"pid": 99, "vram_mib": 50}])
        ppid = {30: 20, 20: 10, 31: 10, 99: 1}
        self.assertEqual(sched.observed_vram(s, [{"id": "L", "pid": 10}], ppid), {"L": 1500})


class FakeCtl:
    def __init__(self, kind="omg-fan"):
        self.kind, self.calls, self.prof = kind, [], "power-saver"

    def apply(self, mode, ttl_s=None):
        self.calls.append(mode); return True, "ok"

    def get(self):
        return self.prof

    def set(self, p, restore=False):
        if not restore and p in house.watch("power.never_auto"):
            return False, "refused"
        self.calls.append("profile:" + p); self.prof = p; return True, "ok"


class GovernorPolicy(unittest.TestCase):
    def gov(self, d, fan=None, power=None):
        data = house.load(); data["workstation"]["watch"]["governor_enabled"] = True   # the policy is tested enabled; the live workstation setting is off (owner 2026-12-13)
        return control.Governor({"governor": True}, Path(d), fan=fan or FakeCtl(), power=power or FakeCtl("powerprofilesctl"), data=data)

    def test_hysteresis_and_restore(self):
        F = lambda k: house.watch("fan." + k)  # noqa: E731
        with tempfile.TemporaryDirectory() as d:
            fan, pw = FakeCtl(), FakeCtl("powerprofilesctl"); pw.prof = "balanced"
            g = self.gov(d, fan, pw)
            lease = [{"lane": "gpu"}]
            s = lambda hot, ac=True: {"thermal": {"hottest_c": hot}, "power": {"on_ac": ac, "profile": pw.prof}}  # noqa: E731
            r = g.step(s(60), lease, 0); self.assertEqual(r["fan_mode"], "render"); self.assertEqual(r["orig_profile"], "balanced")
            self.assertIn("profile:" + house.watch("power.gpu_job_profile"), pw.calls)
            self.assertEqual(g.step(s(F("full_at_c")), lease, 2)["fan_mode"], "full")
            self.assertEqual(g.step(s(F("full_at_c") - F("hysteresis_c") + 1), lease, 4)["fan_mode"], "full")   # inside the band: hold
            self.assertEqual(g.step(s(F("full_at_c") - F("hysteresis_c") - 1), lease, 6)["fan_mode"], "render")
            self.assertTrue(g.step(s(F("relax_below_c")), [], 8)["active"])   # idle but not yet idle_hold_s
            r = g.step(s(F("relax_below_c")), [], 8 + F("idle_hold_s"))
            self.assertFalse(r["active"]); self.assertEqual(fan.calls[-1], "stock"); self.assertEqual(pw.prof, "balanced")   # owner's profile back

    def test_battery_keeps_stock_and_never_performance(self):
        with tempfile.TemporaryDirectory() as d:
            fan = FakeCtl(); g = self.gov(d, fan)
            g.step({"thermal": {"hottest_c": 70}, "power": {"on_ac": False}}, [{"lane": "gpu"}], 0)
            self.assertNotIn("render", fan.calls)
            self.assertEqual(FakeCtl().set("performance")[0], False)
            real = control.PowerCtl({"kind": "powerprofilesctl"}, run=lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
            self.assertFalse(real.set("performance")[0])
            self.assertTrue(real.set("performance", restore=True)[0])

    def test_runs_without_fan_or_power_controller(self):
        with tempfile.TemporaryDirectory() as d:
            g = control.Governor({"fan_control": {"kind": "none", "reason": "absent"}, "power_control": {"kind": "none"}}, Path(d),
                                 run=lambda *a, **k: self.fail("no command may run"))
            r = g.step({"thermal": {"hottest_c": 90}, "power": {"on_ac": True}}, [{"lane": "gpu"}], 0)
            self.assertEqual((r["fan_controller"], r["power_controller"]), ("none", "none"))
            self.assertTrue(any("skipped" in e or "not applied" in e for e in r["events"]))
            self.assertEqual(g.restore(100), [])  # nothing to undo
            ok, msg = control.FanCtl({"kind": "none", "reason": "absent"}).apply("full")
            self.assertFalse(ok); self.assertIn("skipped", msg)


class WatcherLoop(unittest.TestCase):
    def test_tick_writes_atomic_snapshot_and_rotates_history(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as m:
            root = fake_machine(Path(m)); dev = workstation_device(root)
            dev["fan_control"] = {"kind": "none"}; dev["power_control"] = {"kind": "none"}
            w = watcher.Watcher(dev, Path(d), sampler=probe.Sampler(dev, root=str(root), backend=FakeBackend(), clock=Clock()))
            with mock.patch.object(house, "watch", side_effect=lambda k, data=None: 3 if k == "history_max_lines" else house.get("workstation.watch." + k)):
                for k in range(7):
                    write_stat(root, k + 1); s = w.tick()
            now = json.loads((Path(d) / "now.json").read_text())
            self.assertEqual((now["seq"], now["state"]), (7, "ok"))
            self.assertIn("cpu_pct", now["self"])
            self.assertTrue((Path(d) / "history.1.jsonl").exists())
            self.assertLessEqual(len((Path(d) / "history.jsonl").read_text().splitlines()), 3)
            self.assertFalse(list(Path(d).glob("*.tmp")))
            self.assertTrue(cli.check(now, "vram_free>=1000,hottest<80,state==ok"))
            self.assertFalse(cli.check(now, "gpu_temp>200"))

    def test_sampler_crash_becomes_unknown(self):
        class Boom:
            def sample(self):
                raise RuntimeError("sysfs vanished")
        with tempfile.TemporaryDirectory() as d:
            w = watcher.Watcher({"fan_control": {"kind": "none"}, "power_control": {"kind": "none"}}, Path(d), sampler=Boom())
            s = w.tick()
        self.assertEqual(s["state"], "unknown"); self.assertIn("sysfs vanished", s["reasons"][0])


class InstallerAndRepoWiring(unittest.TestCase):
    def test_install_and_uninstall_dry_run(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run(["bash", str(SK / "scripts/install.sh"), "--prefix", d + "/p", "--dry-run"], capture_output=True, text=True, env=dict(os.environ, HOME=d))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            for want in ("house-standards.json", "gpuwatch.service", "enable --now", "rogwatch"):
                self.assertIn(want, r.stdout)
            r = subprocess.run(["bash", str(SK / "scripts/uninstall.sh"), "--prefix", d + "/p", "--dry-run"], capture_output=True, text=True, env=dict(os.environ, HOME=d))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertIn("disable --now", r.stdout)

    def test_install_no_service_into_a_temp_prefix_works(self):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, HOME=d, GPUWATCH_STATE=d + "/state")
            r = subprocess.run(["bash", str(SK / "scripts/install.sh"), "--prefix", d + "/p", "--no-service"], capture_output=True, text=True, env=env)
            self.assertTrue((Path(d) / "p/lib/gpuwatch/sched.py").exists(), r.stdout + r.stderr)
            self.assertTrue((Path(d) / ".config/gpuwatch/device.json").exists(), r.stdout + r.stderr)
            r = subprocess.run([str(Path(d) / ".local/bin/gpusched"), "decide", "--name", "x", "--vram", "10", "--cpu", "--no-wait"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr); self.assertIn(json.loads(r.stdout)["action"], ("cpu", "hold"))

    def test_shell_gate_maps_the_contract(self):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, GPUWATCH_STATE=d)
            (Path(d) / "now.json").write_text(json.dumps(dict(snap_ok(), ts=__import__("time").time())))
            r = subprocess.run(["bash", str(SK / "scripts/gpu_gate.sh"), "acquire", "job", "100", "--pid", str(os.getpid())], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("LANE=gpu", r.stdout); self.assertIn("MANAGED=1", r.stdout)
            (Path(d) / "now.json").write_text(json.dumps(dict(snap_ok(), gpu={"state": "absent"}, ts=__import__("time").time())))
            r = subprocess.run(["bash", str(SK / "scripts/gpu_gate.sh"), "acquire", "job", "100"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 3); self.assertIn("LANE=none", r.stdout)
            r = subprocess.run(["bash", str(SK / "scripts/gpu_gate.sh"), "acquire", "job", "100", "cpu-ok"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0); self.assertIn("LANE=cpu", r.stdout)
            r = subprocess.run(["bash", str(SK / "scripts/gpu_gate.sh"), "acquire", "job", "100"], capture_output=True, text=True, env=dict(env, VP_GPU_WATCH_CMD="false"))
            self.assertEqual(r.returncode, 75); self.assertIn("watcher_error", r.stdout)   # override honoured, failure = hold

    def test_cross_links_and_house_keys(self):
        for f in ("skills/workstation-gpu-session/SKILL.md", "skills/workstation-fan-control/SKILL.md", "skills/gpu-job-on-shared-workstation/SKILL.md", "cards/aspects/thermal-gpu-session.md"):
            self.assertIn("skills/gpu-watch", (ROOT / f).read_text(), f)
        for f in ("SKILL.md", "INSTALL.md", "references/policy.md", "references/interface.md", "profiles/README.md", "templates/gpuwatch.service"):
            self.assertTrue((SK / f).is_file(), f)
        srv = (SK / "templates/gpuwatch.service").read_text()
        self.assertNotIn("grok", srv.lower())
        for k in ("interval_s", "unknown_wait_s", "gpu_wait_s", "max_gpu_jobs", "fan", "power", "generic_device"):
            self.assertIn(k, house.get("workstation.watch"))
        self.assertNotIn(house.watch("api_port"), (8080, 18080))
        self.assertIn("performance", house.watch("power.never_auto"))


class ContractGate(unittest.TestCase):
    """skills/gpu-watch/scripts/gate.py implements the transcription gpu-gate contract: exit 0 run, 75 hold, 3 no_gpu, error = hold."""
    GATE = SK / "scripts/gate.py"

    def run_gate(self, snap, *extra, env_extra=None):
        with tempfile.TemporaryDirectory() as d:
            if snap is not None:
                snap = dict(snap, ts=__import__("time").time())
                (Path(d) / "now.json").write_text(json.dumps(snap))
            env = dict(os.environ, GPUWATCH_STATE=d, **(env_extra or {}))
            r = subprocess.run([sys.executable, str(self.GATE), "--job", "asr", "--vram-mib", "2743", "--json", *extra], capture_output=True, text=True, env=env, timeout=60)
            return r.returncode, json.loads(r.stdout.strip().splitlines()[-1]), d

    def test_run_hold_nogpu(self):
        rc, out, _ = self.run_gate(snap_ok())
        self.assertEqual((rc, out["decision"]), (0, "run"))
        rc, out, _ = self.run_gate(snap_ok(used=house_standards.vram_limits()["guard_mib"] - 100))
        self.assertEqual((rc, out["decision"]), (75, "hold")); self.assertIn("VRAM", out["reason"]); self.assertGreater(out["retry_after_s"], 0)
        rc, out, _ = self.run_gate(snap_ok(hot=house_standards.get("workstation.thermal.pause_c")))
        self.assertEqual((rc, out["decision"]), (75, "hold"))
        unk = dict(snap_ok(), gpu={"state": "unknown", "reason": "nvidia-smi exit 9"})
        rc, out, _ = self.run_gate(unk)
        self.assertEqual((rc, out["decision"]), (75, "hold")); self.assertIn("unknown", out["reason"])
        absent = dict(snap_ok(), gpu={"state": "absent"})
        rc, out, _ = self.run_gate(absent)
        self.assertEqual((rc, out["decision"]), (3, "no_gpu"))

    def test_error_is_hold(self):
        rc, out, _ = self.run_gate(snap_ok(), env_extra={"GPUWATCH_HOUSE": "/nonexistent/house.json"})
        self.assertEqual((rc, out["decision"]), (75, "hold")); self.assertIn("watcher_error", out["reason"])

    def test_lease_reserves_vram_for_the_next_caller(self):
        with tempfile.TemporaryDirectory() as d:
            snap = dict(snap_ok(), ts=__import__("time").time())
            (Path(d) / "now.json").write_text(json.dumps(snap))
            env = dict(os.environ, GPUWATCH_STATE=d)
            cmd = [sys.executable, str(self.GATE), "--job", "a", "--vram-mib", "2800", "--json", "--lease", "--pid", str(os.getpid())]
            r1 = subprocess.run(cmd, capture_output=True, text=True, env=env)
            r2 = subprocess.run(cmd, capture_output=True, text=True, env=env)
            self.assertEqual((r1.returncode, r2.returncode), (0, 75))
            lid = json.loads(r1.stdout)["lease_id"]
            subprocess.run([sys.executable, str(self.GATE), "release", lid], env=env, check=True, capture_output=True)
            self.assertEqual(subprocess.run(cmd, capture_output=True, text=True, env=env).returncode, 0)

    def test_answer_satisfies_the_transcription_parser(self):
        # same acceptance rule as gpu_gate.ask_watcher on ChaosEngine/transcription 82c3a09
        for snap, want in ((snap_ok(), "run"), (snap_ok(hot=200), "hold")):
            rc, out, _ = self.run_gate(snap)
            ok = (rc == 0 and out["decision"] == "run") or (rc == 75 and out["decision"] == "hold")
            self.assertTrue(ok); self.assertEqual(out["decision"], want)

    def test_cli_status_alias_and_stale_snapshot_fail_fast_issue_128(self):
        with tempfile.TemporaryDirectory() as d:
            sd = Path(d)
            snap = dict(snap_ok(), ts=__import__("time").time())
            (sd / "now.json").write_text(json.dumps(snap))
            env = dict(os.environ, GPUWATCH_STATE=str(sd))

            r_gw = subprocess.run([sys.executable, str(SK / "bin/gpuwatch"), "status", "--field", "state"], capture_output=True, text=True, env=env)
            self.assertEqual(r_gw.returncode, 0, r_gw.stderr)
            self.assertEqual(json.loads(r_gw.stdout.strip()), "ok")

            r_gs = subprocess.run([sys.executable, str(SK / "bin/gpusched"), "status", "--json"], capture_output=True, text=True, env=env)
            self.assertEqual(r_gs.returncode, 0, r_gs.stderr)
            self.assertIn("jobs", json.loads(r_gs.stdout))

            # Missing/stale snapshot in run_attached without --max-wait-s must fail fast with fix-next
            (sd / "now.json").unlink()
            clk = Clock()
            import io
            err_buf = io.StringIO()
            rc_fail = jobqueue.run_attached(
                ["true"], "stale_test", "gpu", 1024, None, None, max_wait_s=None,
                store=sched.LeaseStore(sd), sleep=clk.sleep, clock=clk, err=err_buf,
            )
            self.assertEqual(rc_fail, 75)
            self.assertIn("fix-next", err_buf.getvalue())
            self.assertLessEqual(clk.t - 1000.0, 15.0)

            # Default gpu submit without explicit vram reserves non-zero fallback (never 0)
            q_job = jobqueue.QueueStore(sched.LeaseStore(sd)).submit("novram", "gpu", ["true"], vram_mib=0)
            self.assertGreater(q_job["vram_mib"], 0)

            # Continuous-stale check: brief fresh snapshot resets stale_since clock
            ticks = [0]
            def fake_snap(sd_, data=None):
                ticks[0] += 1
                if ticks[0] == 3:
                    return dict(snap, ts=clk.t)
                return None
            clk2 = Clock()
            err_buf2 = io.StringIO()
            from unittest import mock
            with mock.patch.object(jobqueue.sched, "read_snapshot", side_effect=fake_snap):
                rc_reset = jobqueue.run_attached(
                    ["true"], "reset_test", "gpu", 1024, None, None, max_wait_s=None,
                    store=sched.LeaseStore(sd), sleep=clk2.sleep, clock=clk2, poll_s=4.0, err=err_buf2,
                )
            self.assertEqual(rc_reset, 75)
            self.assertGreaterEqual(clk2.t - 1000.0, 16.0)


if __name__ == "__main__":
    unittest.main()
