"""One sample of the machine. GPU via NVML (ctypes, no pip package needed) or nvidia-smi; CPU, RAM, fans, power profile
and AC/battery from /proc and /sys only (no subprocess per sample). Never raises: a failed GPU read gives gpu.state
"unknown" with the reason. A runtime-suspended NVIDIA GPU (PCI runtime_status "suspended") is reported as "suspended"
without waking it, and NVML is released after workstation.watch.nvml_release_idle_s of idle so the card can suspend."""
from __future__ import annotations

import ctypes
import os
import subprocess
import time
from collections import deque
from pathlib import Path

from . import device as devmod
from . import house
from . import protect

PROFILE_MAP = {"quiet": "power-saver", "low-power": "power-saver", "cool": "power-saver", "balanced": "balanced", "performance": "performance"}
NA = 0xFFFFFFFFFFFFFFFF


class GpuError(Exception):
    pass


def _num(s):
    s = (s or "").strip().strip("[]")
    if not s or s.upper() in ("N/A", "NOT SUPPORTED", "UNKNOWN ERROR"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _comm(pid: int, root: str = "/") -> str:
    try:
        return (Path(root) / f"proc/{pid}/comm").read_text().strip()
    except OSError:
        return "?"


class SmiBackend:
    """nvidia-smi subprocess backend (about 25 ms per call)."""
    name = "nvidia-smi"
    Q = "name,utilization.gpu,utilization.memory,memory.used,memory.total,temperature.gpu,power.draw,power.limit,clocks.sm,clocks.mem"

    def __init__(self, run=subprocess.run):
        self.run = run

    def _q(self, args):
        try:
            r = self.run(["nvidia-smi", *args, "--format=csv,noheader,nounits", "-i", "0"], capture_output=True, text=True, timeout=5)
        except FileNotFoundError:
            raise GpuError("nvidia-smi not found")
        except (OSError, subprocess.SubprocessError) as e:
            raise GpuError(f"nvidia-smi failed: {e}")
        if r.returncode != 0:
            raise GpuError(f"nvidia-smi exit {r.returncode}: {(r.stderr or r.stdout or '').strip()[:120]}")
        return r.stdout

    def sample(self) -> dict:
        out = self._q(["--query-gpu=" + self.Q]).strip()
        if not out:
            raise GpuError("nvidia-smi returned nothing")
        f = [x.strip() for x in out.splitlines()[0].split(",")]
        if len(f) < 10:
            raise GpuError("nvidia-smi output unparsable")
        used, total = _num(f[3]), _num(f[4])
        if used is None or total is None:
            raise GpuError("nvidia-smi VRAM fields unavailable")
        procs = []
        try:
            for line in self._q(["--query-compute-apps=pid,used_memory"]).strip().splitlines():
                p = [x.strip() for x in line.split(",")]
                if len(p) >= 2 and p[0].isdigit():
                    procs.append({"pid": int(p[0]), "name": _comm(int(p[0])), "vram_mib": _num(p[1])})
        except GpuError:
            procs = None
        return {"name": f[0], "util_pct": _num(f[1]), "mem_util_pct": _num(f[2]), "vram_used_mib": int(used), "vram_total_mib": int(total),
                "temp_c": _num(f[5]), "power_w": _num(f[6]), "power_limit_w": _num(f[7]), "sm_clock_mhz": _num(f[8]), "mem_clock_mhz": _num(f[9]), "procs": procs}


class _Util(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _Mem(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _Proc(ctypes.Structure):
    _fields_ = [("pid", ctypes.c_uint), ("used", ctypes.c_ulonglong), ("gi", ctypes.c_uint), ("ci", ctypes.c_uint)]


class NvmlBackend:
    """libnvidia-ml through ctypes (about 1 ms per sample once initialised)."""
    name = "nvml"

    def __init__(self, lib=None):
        self.lib = lib or ctypes.CDLL("libnvidia-ml.so.1")
        self.lib.nvmlErrorString.restype = ctypes.c_char_p
        self.h = None

    def _ck(self, rc, what):
        if rc != 0:
            raise GpuError(f"NVML {what}: {self.lib.nvmlErrorString(rc).decode(errors='ignore')} ({rc})")

    def open(self):
        if self.h is None:
            self._ck(self.lib.nvmlInit_v2(), "init")
            h = ctypes.c_void_p()
            rc = self.lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h))
            if rc != 0:
                self.lib.nvmlShutdown()
                self._ck(rc, "handle")
            self.h = h

    def close(self):
        if self.h is not None:
            self.h = None
            self.lib.nvmlShutdown()

    def _opt(self, fn, *args):
        try:
            return getattr(self.lib, fn)(self.h, *args) == 0
        except AttributeError:
            return False

    def sample(self) -> dict:
        self.open()
        try:
            mem = _Mem()
            self._ck(self.lib.nvmlDeviceGetMemoryInfo(self.h, ctypes.byref(mem)), "memory")
            u, t, p, pl, sm, mc = _Util(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
            name = ctypes.create_string_buffer(96)
            util_ok = self._opt("nvmlDeviceGetUtilizationRates", ctypes.byref(u))
            procs = []
            n = ctypes.c_uint(64)
            arr = (_Proc * 64)()
            fn = "nvmlDeviceGetComputeRunningProcesses_v3" if hasattr(self.lib, "nvmlDeviceGetComputeRunningProcesses_v3") else "nvmlDeviceGetComputeRunningProcesses_v2"
            if self._opt(fn, ctypes.byref(n), arr):
                for i in range(n.value):
                    procs.append({"pid": int(arr[i].pid), "name": _comm(int(arr[i].pid)), "vram_mib": None if arr[i].used == NA else int(arr[i].used >> 20)})
            else:
                procs = None
            return {"name": name.value.decode(errors="ignore") if self._opt("nvmlDeviceGetName", name, 96) else None,
                    "util_pct": u.gpu if util_ok else None, "mem_util_pct": u.memory if util_ok else None,
                    "vram_used_mib": int(mem.used >> 20), "vram_total_mib": int(mem.total >> 20),
                    "temp_c": t.value if self._opt("nvmlDeviceGetTemperature", 0, ctypes.byref(t)) else None,
                    "power_w": round(p.value / 1000, 1) if self._opt("nvmlDeviceGetPowerUsage", ctypes.byref(p)) else None,
                    "power_limit_w": round(pl.value / 1000, 1) if self._opt("nvmlDeviceGetEnforcedPowerLimit", ctypes.byref(pl)) else None,
                    "sm_clock_mhz": sm.value if self._opt("nvmlDeviceGetClockInfo", 1, ctypes.byref(sm)) else None,
                    "mem_clock_mhz": mc.value if self._opt("nvmlDeviceGetClockInfo", 2, ctypes.byref(mc)) else None, "procs": procs}
        except GpuError:
            self.close()
            raise


def default_backend(dev: dict):
    """NVML when libnvidia-ml loads, else nvidia-smi, else None (GPU state reported as absent/unknown)."""
    gpu = dev.get("caps", {}).get("gpu", {})
    if gpu.get("nvml"):
        try:
            return NvmlBackend()
        except OSError:
            pass
    if gpu.get("nvidia_smi"):
        return SmiBackend()
    return None


class Sampler:
    def __init__(self, dev: dict, root: str = "/", backend="auto", clock=time.time, data: dict | None = None):
        self.dev, self.root, self.clock, self.data = dev, root, clock, data
        self.backend = default_backend(dev) if backend == "auto" else backend
        self.prev_stat = None
        self.idle_since = None
        self.last_gpu = None
        self.last_gpu_ts = 0.0
        self.hw = devmod.hwmon_map(root)
        self.cpu_hist = deque()   # (ts, busy_total, all_total) for the averaged CPU load
        self.limits = protect.resolve_limits(dev, data)

    def _p(self, rel):
        return Path(self.root) / rel

    def _read(self, rel):
        try:
            return self._p(rel).read_text().strip()
        except OSError:
            return None

    def cpu_temp(self):
        for s in self.dev.get("sensors", {}).get("cpu", []):
            path = devmod.find_temp(self.hw, s.get("hwmon"), s.get("label"))
            if path:
                try:
                    return round(int(Path(path).read_text().strip()) / 1000, 1), f"{s.get('hwmon')}:{s.get('label')}"
                except (OSError, ValueError):
                    continue
        return None, None

    def cpu_load(self):
        txt = self._read("proc/stat") or ""
        cur = {}
        for line in txt.splitlines():
            if line.startswith("cpu"):
                f = line.split()
                vals = [int(x) for x in f[1:]]
                idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
                cur[f[0]] = (sum(vals), idle)
        out = {"load_pct": None, "per_core_pct": None, "load_avg_window_pct": None, "window_s": None, "cores": None}
        if cur.get("cpu"):
            now = self.clock()
            tot, idle = cur["cpu"]
            self.cpu_hist.append((now, tot - idle, tot))
            win = float(self.limits["admission"]["cpu_avg_window_s"])
            while len(self.cpu_hist) > 2 and now - self.cpu_hist[1][0] >= win:
                self.cpu_hist.popleft()
            t0, b0, a0 = self.cpu_hist[0]
            if len(self.cpu_hist) > 1 and cur["cpu"][0] != a0:
                out["load_avg_window_pct"] = round(100.0 * ((tot - idle) - b0) / (tot - a0), 1)
                out["window_s"] = round(now - t0, 1)
            out["cores"] = sum(1 for k in cur if k != "cpu")
        if self.prev_stat:
            def pct(k):
                a, b = cur.get(k), self.prev_stat.get(k)
                if not a or not b or a[0] == b[0]:
                    return 0.0
                return round(100.0 * (1 - (a[1] - b[1]) / (a[0] - b[0])), 1)
            out["load_pct"] = pct("cpu")
            out["per_core_pct"] = [pct(k) for k in sorted((k for k in cur if k != "cpu"), key=lambda s: int(s[3:]))]
        self.prev_stat = cur
        la = (self._read("proc/loadavg") or "").split()[:3]
        out["loadavg"] = [float(x) for x in la] if len(la) == 3 else None
        return out

    def mem(self):
        m = {}
        for line in (self._read("proc/meminfo") or "").splitlines():
            k, _, v = line.partition(":")
            m[k] = int(v.split()[0]) // 1024 if v.split() else 0
        if not m:
            return None
        return {"ram_total_mib": m.get("MemTotal"), "ram_avail_mib": m.get("MemAvailable"), "ram_used_mib": (m.get("MemTotal", 0) - m.get("MemAvailable", 0)),
                "swap_total_mib": m.get("SwapTotal"), "swap_used_mib": m.get("SwapTotal", 0) - m.get("SwapFree", 0)}

    def fans(self):
        out = []
        for n in self.dev.get("sensors", {}).get("fans", []):
            for d in self.hw.get(n, []):
                for f in sorted(Path(d).glob("fan*_input")):
                    lab = Path(str(f).replace("_input", "_label"))
                    try:
                        out.append({"hwmon": n, "name": lab.read_text().strip() if lab.exists() else f.name, "rpm": int(f.read_text().strip())})
                    except (OSError, ValueError):
                        pass
        return out

    def power(self):
        plat = self._read("sys/firmware/acpi/platform_profile")
        on_ac, bat = None, {}
        base = self._p("sys/class/power_supply")
        if base.is_dir():
            for ps in sorted(base.iterdir()):
                typ = (ps / "type").read_text().strip() if (ps / "type").exists() else ""
                if typ == "Mains" or ps.name.startswith(("AC", "ADP")):
                    v = self._read(f"sys/class/power_supply/{ps.name}/online")
                    on_ac = (v == "1") if v is not None else on_ac
                elif typ == "Battery" or ps.name.startswith("BAT"):
                    bat = {"battery_pct": _num(self._read(f"sys/class/power_supply/{ps.name}/capacity")), "battery_status": self._read(f"sys/class/power_supply/{ps.name}/status")}
        tp = self._read("sys/devices/platform/asus-nb-wmi/throttle_thermal_policy")
        return {"platform_profile": plat, "profile": PROFILE_MAP.get(plat or "", plat), "on_ac": on_ac, "throttle_thermal_policy": tp, **bat}

    def runtime_status(self):
        pci = self.dev.get("caps", {}).get("gpu", {}).get("pci")
        if not pci:
            return None
        try:
            return (Path(pci) / "power/runtime_status").read_text().strip()   # detect() already prefixed the root
        except OSError:
            return None

    def gpu(self, now: float) -> dict:
        caps = self.dev.get("caps", {}).get("gpu", {})
        total = (self.dev.get("vram") or {}).get("total_mib") or caps.get("total_mib")
        if self.backend is None:
            if not caps.get("present"):
                return {"state": "absent", "reason": "no NVIDIA GPU detected"}
            return {"state": "unknown", "reason": "no GPU telemetry backend (install the NVIDIA driver utilities: nvidia-smi / libnvidia-ml)"}
        rs = self.runtime_status()
        if rs == "suspended":
            if hasattr(self.backend, "close"):
                self.backend.close()
            return {"state": "suspended", "reason": "GPU runtime-suspended (D3); not woken", "util_pct": 0, "vram_used_mib": 0, "vram_total_mib": total,
                    "vram_free_mib": total, "temp_c": None, "procs": []}
        released = self.idle_since is not None and now - self.idle_since >= house.watch("nvml_release_idle_s", self.data) and hasattr(self.backend, "close")
        if released and self.last_gpu and now - self.last_gpu_ts < house.watch("idle_poll_s", self.data):
            g = dict(self.last_gpu, state="ok", age_s=round(now - self.last_gpu_ts, 1), note="idle: NVML released so the GPU may suspend")
            return g
        try:
            g = self.backend.sample()
        except GpuError as e:
            return {"state": "unknown", "reason": str(e)}
        except Exception as e:  # noqa: BLE001 - never crash the watcher
            return {"state": "unknown", "reason": f"{type(e).__name__}: {e}"}
        g["state"] = "ok"
        g["vram_free_mib"] = g["vram_total_mib"] - g["vram_used_mib"]
        busy = bool(g.get("procs")) or (g.get("util_pct") or 0) > 0
        self.idle_since = None if busy else (self.idle_since or now)
        if released and not busy and hasattr(self.backend, "close"):
            self.backend.close()
        self.last_gpu, self.last_gpu_ts = {k: v for k, v in g.items() if k != "state"}, now
        return g

    def nvme_temp(self):
        for s in self.dev.get("sensors", {}).get("nvme", []):
            path = devmod.find_temp(self.hw, s.get("hwmon"), s.get("label"))
            if path:
                try:
                    return round(int(Path(path).read_text().strip()) / 1000, 1)
                except (OSError, ValueError):
                    continue
        return None

    def required(self) -> list:
        """Sensors that must be readable: the profile's sensors.require list, else what detection found on this machine."""
        req = self.dev.get("sensors", {}).get("require")
        if req is not None:
            return list(req)
        caps = self.dev.get("caps", {})
        out = ["cpu_util", "ram"]
        if caps.get("cpu_sensor"):
            out.append("cpu_temp")
        if caps.get("gpu", {}).get("present"):
            out += ["gpu_util", "gpu_temp"]
        if caps.get("nvme"):
            out.append("nvme_temp")
        if caps.get("fan_hwmon"):
            out.append("fans")
        return out

    def sample(self) -> dict:
        now = self.clock()
        g = self.gpu(now)
        ct, sensor = self.cpu_temp()
        cpu = {"temp_c": ct, "sensor": sensor, **self.cpu_load()}
        nt = self.nvme_temp()
        mem = self.mem()
        fans = self.fans()
        asleep = g.get("state") == "suspended"
        gpu_t = g.get("temp_c") if g.get("state") == "ok" else None
        vals = {"cpu_util": cpu.get("load_avg_window_pct") if cpu.get("load_avg_window_pct") is not None else cpu.get("load_pct"),
                "ram": None if not mem or mem.get("ram_avail_mib") is None else mem["ram_avail_mib"],
                "cpu_temp": ct, "gpu_temp": gpu_t, "gpu_util": g.get("util_pct"), "nvme_temp": nt, "fans": [f["rpm"] for f in fans] or None}
        required = self.required()
        status, why = {}, {}
        for k, v in vals.items():
            if v is not None:
                status[k] = "ok"
            elif k in required and not (asleep and k.startswith("gpu")):
                status[k] = "unknown"
                why[k] = g.get("reason", "unreadable") if k.startswith("gpu") else "no reading"
            elif k in required:
                status[k] = "ok"   # runtime-suspended GPU: reported asleep, never woken to read it
            else:
                status[k] = "absent"
        eff = protect.effective(self.limits, (mem or {}).get("ram_total_mib"))
        th = self.dev.get("thermal", {})
        temps = [x for x in (ct, g.get("temp_c")) if isinstance(x, (int, float))]
        hottest = max(temps) if temps else None
        if hottest is None:
            band = "unknown"
        elif hottest >= th.get("abort_c", 1e9):
            band = "abort"
        elif hottest >= th.get("pause_c", 1e9):
            band = "hot"
        elif hottest >= house.watch("fan.render_at_c", self.data):
            band = "warm"
        else:
            band = "cool"
        reasons = []
        if g["state"] == "unknown":
            reasons.append("gpu: " + g.get("reason", "unknown"))
        for k in sorted(k for k, v in status.items() if v == "unknown"):
            if not (k.startswith("gpu") and g["state"] == "unknown"):
                reasons.append(f"sensor unknown: {k} ({why.get(k, 'unreadable')})")
        state = "unknown" if g["state"] == "unknown" else ("degraded" if reasons else "ok")
        v = self.dev.get("vram") or {}
        return {"schema": "gpuwatch/v1", "ts": round(now, 3), "iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)), "state": state, "reasons": reasons,
                "device": self.dev.get("profile"), "gpu": g, "cpu": cpu, "mem": mem, "fans": fans, "power": self.power(),
                "sensors": {"cpu_temp_c": ct, "gpu_temp_c": gpu_t, "nvme_temp_c": nt, "fan_rpm": [f["rpm"] for f in fans], "cpu_util_pct": cpu.get("load_pct"),
                            "cpu_util_avg_pct": cpu.get("load_avg_window_pct"), "ram_avail_mib": (mem or {}).get("ram_avail_mib"), "gpu_util_pct": g.get("util_pct"),
                            "required": required},
                "sensor_status": status, "sensor_reasons": why,
                "thermal": {"hottest_c": hottest, "band": band},
                "limits": {"gate_mib": v.get("gate_mib"), "guard_mib": v.get("guard_mib"), "pause_c": th.get("pause_c"), "resume_c": th.get("resume_c"),
                           "abort_c": th.get("abort_c"), "workers_when_shared": th.get("workers_when_shared"), "protect": eff}}
