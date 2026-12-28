"""Hardware detection and device profiles. Every device-specific value (VRAM limit, thermal thresholds, sensors, fan and
power controllers) comes from a profile in ../profiles/*.json, matched against what detect() finds; generic.json is the
fallback for unknown hardware. Profiles may point at house keys ("from_house") instead of copying numbers.
detect() takes a filesystem root and injectable which/run so tests can fake any machine."""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from . import house

HERE = Path(__file__).resolve().parent
CPU_SENSORS = [("k10temp", "Tctl"), ("k10temp", "Tdie"), ("zenpower", "Tdie"), ("coretemp", "Package id 0"), ("cpu_thermal", None), ("acpitz", None)]
TOOLS = ("nvidia-smi", "powerprofilesctl", "asusctl", "supergfxctl", "sensors", "systemctl")


def profiles_dir() -> Path:
    env = os.environ.get("GPUWATCH_PROFILES")
    return Path(env) if env else HERE.parent.parent / "profiles"


def config_dir() -> Path:
    return Path(os.environ.get("GPUWATCH_CONFIG") or Path.home() / ".config" / "gpuwatch")


def _read(p: Path):
    try:
        return p.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return None


def hwmon_map(root: str = "/") -> dict:
    """hwmon name -> list of directories (several devices can share a name)."""
    out: dict = {}
    base = Path(root) / "sys/class/hwmon"
    if base.is_dir():
        for h in sorted(base.iterdir()):
            n = _read(h / "name")
            if n:
                out.setdefault(n, []).append(str(h))
    return out


def find_temp(hw: dict, name: str, label):
    """Path of the temp*_input for hwmon <name> with temp*_label == label (label None: temp1_input)."""
    for d in hw.get(name, []):
        p = Path(d)
        if label is None:
            if (p / "temp1_input").exists():
                return str(p / "temp1_input")
            continue
        for lab in sorted(p.glob("temp*_label")):
            if _read(lab) == label:
                inp = p / lab.name.replace("_label", "_input")
                if inp.exists():
                    return str(inp)
    return None


def nvidia_pci(root: str = "/"):
    base = Path(root) / "sys/bus/pci/devices"
    if base.is_dir():
        for d in sorted(base.iterdir()):
            if _read(d / "vendor") == "0x10de" and (_read(d / "class") or "").startswith("0x03"):
                return str(d)
    return None


def nvml_loadable() -> bool:
    try:
        ctypes.CDLL("libnvidia-ml.so.1")
        return True
    except OSError:
        return False


def _gpu_identity(run, which, nvml_ok: bool):
    """(name, total_mib) from nvidia-smi; None values when unreadable. Never raises."""
    if not which("nvidia-smi"):
        return None, None
    try:
        r = run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits", "-i", "0"], capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            name, total = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")[:2]]
            return name, int(float(total))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None, None


def detect(root: str = "/", which=shutil.which, run=subprocess.run, nvml_ok=None) -> dict:
    """What this machine has. Read-only: sysfs reads, which(), one nvidia-smi query, one sudo -n status probe."""
    hw = hwmon_map(root)
    dmi = Path(root) / "sys/class/dmi/id"
    cpu = None
    for name, label in CPU_SENSORS:
        p = find_temp(hw, name, label)
        if p:
            cpu = {"hwmon": name, "label": label}
            break
    nvme = find_temp(hw, "nvme", "Composite") is not None
    fans = [n for n, ds in hw.items() if any(list(Path(d).glob("fan*_input")) for d in ds)]
    pci = nvidia_pci(root)
    nvml_ok = nvml_loadable() if nvml_ok is None else nvml_ok
    tools = {t: which(t) for t in TOOLS}
    name, total = _gpu_identity(run, which, nvml_ok) if pci or tools["nvidia-smi"] else (None, None)
    gpu = {"present": bool(pci or name), "pci": pci, "name": name, "total_mib": total, "nvml": nvml_ok, "nvidia_smi": bool(tools["nvidia-smi"])}
    try:
        import pynvml  # noqa: F401
        gpu["pynvml"] = True
    except Exception:
        gpu["pynvml"] = False
    helpers = {}
    retro = "/usr/local/sbin/fans-during-jobs"
    if (Path(root) / retro.lstrip("/")).exists() and which("sudo"):
        try:
            helpers["fans-during-jobs"] = run(["sudo", "-n", retro, "status"], capture_output=True, text=True, timeout=10).returncode == 0
        except (OSError, subprocess.SubprocessError):
            helpers["fans-during-jobs"] = False
    ps = Path(root) / "sys/class/power_supply"
    return {
        "dmi": {"vendor": _read(dmi / "sys_vendor"), "product": _read(dmi / "product_name")},
        "hwmon": sorted(hw), "cpu_sensor": cpu, "nvme": nvme, "fan_hwmon": fans, "gpu": gpu, "tools": {k: bool(v) for k, v in tools.items()},
        "fan_helpers": helpers, "platform_profile": (Path(root) / "sys/firmware/acpi/platform_profile").exists(),
        "power_supply": sorted(p.name for p in ps.iterdir()) if ps.is_dir() else [],
    }


def load_profiles(d: Path | None = None) -> list:
    d = d or profiles_dir()
    out = []
    for p in sorted(Path(d).glob("*.json")):
        prof = json.loads(p.read_text(encoding="utf-8"))
        prof["_file"] = p.name
        out.append(prof)
    return sorted(out, key=lambda x: -int(x.get("priority", 0)))


def matches(profile: dict, caps: dict) -> bool:
    m = profile.get("match", {})
    if "dmi_product" in m and m["dmi_product"].lower() not in (caps["dmi"].get("product") or "").lower():
        return False
    if "gpu_name" in m and m["gpu_name"].lower() not in (caps["gpu"].get("name") or "").lower():
        return False
    if any(h not in caps["hwmon"] for h in m.get("hwmon", [])):
        return False
    return True


def select(caps: dict, profiles: list) -> dict:
    for p in profiles:
        if matches(p, caps):
            return p
    raise LookupError("no device profile matched and generic.json is missing")


def _controller(spec: dict, caps: dict, kind_ok) -> dict:
    """First usable controller kind from spec.kind (or spec.prefer when kind is auto); kind none with the reason otherwise."""
    kind = spec.get("kind", "auto")
    kinds = spec.get("prefer", []) if kind == "auto" else [kind]
    why = "no controller configured or detected"
    for k in kinds:
        if k == "none":
            break
        ok, why = kind_ok(k)
        if ok:
            return dict(spec, kind=k)
    return {"kind": "none", "reason": why}


def resolve(profile: dict, caps: dict, data: dict | None = None) -> dict:
    """Concrete device values: VRAM gate/guard, thermal thresholds, sensors, fan and power controllers."""
    total = caps["gpu"].get("total_mib")
    v = profile.get("vram", {})
    vram = None
    if "from_house" in v:
        vram = dict(house.vram_limits(data))
    elif "reserve_frac_from_house" in v and total:
        frac = float(house.get(v["reserve_frac_from_house"], data=data))
        gate = int(total * (1 - frac))
        vram = {"gate_mib": gate, "guard_mib": gate - int(house.get("workstation.vram.guard_margin_mib", data=data))}
    elif "gate_mib" in v:
        vram = {"gate_mib": int(v["gate_mib"]), "guard_mib": int(v["guard_mib"])}
    if vram is not None:
        vram["total_mib"] = total
    t = profile.get("thermal", {})
    src = house.get(t["from_house"], data=data) if "from_house" in t else t
    thermal = {k: src[k] for k in ("pause_c", "resume_c", "abort_c")}
    thermal["workers_when_shared"] = int(src.get("workers_when_shared", house.watch("cpu_lane_default_workers", data)))
    sensors = profile.get("sensors") or {}
    cpu = sensors.get("cpu") or ([caps["cpu_sensor"]] if caps.get("cpu_sensor") else [])
    fans = sensors.get("fans") or caps.get("fan_hwmon", [])
    nvme = sensors.get("nvme") or ([{"hwmon": "nvme", "label": "Composite"}] if caps.get("nvme") else [])

    def fan_ok(k):
        if k == "fans-during-jobs":
            return (bool(caps["fan_helpers"].get("fans-during-jobs")), "fans-during-jobs helper not usable through sudo -n (one-time owner install)")
        return (False, f"unknown fan controller {k}")

    def power_ok(k):
        if k == "powerprofilesctl":
            return (caps["tools"].get("powerprofilesctl", False), "powerprofilesctl not installed")
        if k == "asusctl":
            return (caps["tools"].get("asusctl", False), "asusctl not installed")
        return (False, f"unknown power controller {k}")

    return {
        "schema": "gpuwatch-device/v1", "profile": profile.get("id"), "profile_file": profile.get("_file"), "resolved_at": int(time.time()),
        "vram": vram, "thermal": thermal, "sensors": {"cpu": cpu, "fans": fans, "nvme": nvme, "fan_map": sensors.get("fan_map"), "require": sensors.get("require")},
        "protect": profile.get("protect", {}),
        "fan_control": _controller(profile.get("fan_control", {}), caps, fan_ok),
        "power_control": _controller(profile.get("power_control", {}), caps, power_ok),
        "governor": bool(profile.get("governor", True)), "caps": caps,
    }


def detect_and_resolve(root: str = "/", **kw) -> dict:
    caps = detect(root, **kw)
    return resolve(select(caps, load_profiles()), caps)


def save(dev: dict, path: Path | None = None) -> Path:
    p = Path(path) if path else config_dir() / "device.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(dev, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    return p


def load_device(path: Path | None = None) -> dict:
    """The saved device.json, or a fresh detection when none exists (first run)."""
    p = Path(path) if path else config_dir() / "device.json"
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return detect_and_resolve()
