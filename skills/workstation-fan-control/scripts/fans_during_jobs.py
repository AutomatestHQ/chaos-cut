#!/usr/bin/env python3
"""Fans 100% while any gpusched job runs OR under sustained CPU/Runner.Worker thermal load, stock otherwise.

Polls the gpusched queue + leases AND local CPU/fan/profile/proc sensors every POLL_S seconds:
  - gpusched job running/starting/granted or lease held -> sudo -n fans-during-jobs full --ttl TTL
  - cpu_c >= CPU_ENGAGE_C (72 C), active Runner.Worker, or sustained loadavg_1m >= LOAD_ENGAGE -> full
  - Fail closed to full if cpu_c >= CPU_ENGAGE_C and both fans read 0 RPM (even if gpusched is unknown)
  - Release back to stock ONLY after cpu_c <= CPU_RELEASE_C (60 C) continuously for >= RELEASE_HOLD_S (45 s)
    AND no gpusched lease/job held AND no active Runner.Worker / sustained high CPU load
  - Alert clearly if platform_profile == quiet while gpu_fan (fan2) == 0 RPM under active dGPU or CPU load
Robustness: level-triggered; falls back to gpusched state files if the API is down; keeps the last decision if
gpusched state is unreadable (while still honoring thermal/CPU fail-closed triggers); re-applies on fan-mode
readback drift or RENEW_S TTL refresh; root dead-man timer inside fans-during-jobs restores stock if this
companion dies; on SIGTERM/SIGINT it restores stock.
Runs as a systemd --user service (user units may use passwordless `sudo -n /usr/local/sbin/fans-during-jobs`)."""
from __future__ import annotations

import json
import math
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

HOME = Path.home()
# State dir (log + status). Override with FANS_DURING_JOBS_DIR; default is the XDG state dir.
D = Path(
    os.environ.get("FANS_DURING_JOBS_DIR")
    or (Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "retro-fans-during-jobs")
)
LOG = D / "fans-during-jobs.log"
STATUS = D / "status.json"
SD = Path(os.environ.get("GPUWATCH_STATE") or HOME / ".local/state/gpuwatch")
API = "http://127.0.0.1:18790"
retro = ["sudo", "-n", "/usr/local/sbin/fans-during-jobs"]
POLL_S, TTL, RENEW_S = 2.0, 120, 45
ACTIVE = {"running", "starting", "granted"}

CPU_HWMON_NAMES = ("k10temp", "zenpower", "coretemp", "cpu_thermal", "acpitz")
CPU_TEMP_PREFERRED_LABELS = ("Tctl", "Tdie", "Package id 0")
RUNNER_BIN_NAMES = ("Runner.Worker",)
DOTNET_BIN_NAMES = ("dotnet", "dotnet.exe")


DEFAULT_CPU_ENGAGE_C = 72.0
DEFAULT_CPU_RELEASE_C = 60.0
DEFAULT_RELEASE_HOLD_S = 45.0
DEFAULT_LOAD_ENGAGE = 4.0
DEFAULT_LOAD_SUSTAIN_S = 10.0
DEFAULT_RUNNER_WORKER_ENGAGE = True


def _env_float(name: str, default: float, env: dict[str, str] | os._Environ[str] | None = None) -> float:
    src = os.environ if env is None else env
    raw = src.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = float(raw.strip())
    except ValueError:
        return default
    return val if math.isfinite(val) else default


def _env_bool(name: str, default: bool, env: dict[str, str] | os._Environ[str] | None = None) -> bool:
    src = os.environ if env is None else env
    raw = src.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def load_thresholds(
    env: dict[str, str] | os._Environ[str] | None = None,
) -> tuple[float, float, float, float, float, bool]:
    cpu_engage_c = _env_float("FANS_CPU_ENGAGE_C", DEFAULT_CPU_ENGAGE_C, env=env)
    cpu_release_c = _env_float("FANS_CPU_RELEASE_C", DEFAULT_CPU_RELEASE_C, env=env)
    if cpu_release_c >= cpu_engage_c:
        cpu_engage_c, cpu_release_c = DEFAULT_CPU_ENGAGE_C, DEFAULT_CPU_RELEASE_C
    release_hold_s = _env_float("FANS_RELEASE_HOLD_S", DEFAULT_RELEASE_HOLD_S, env=env)
    if release_hold_s < 0.0:
        release_hold_s = DEFAULT_RELEASE_HOLD_S
    load_engage = _env_float("FANS_LOAD_ENGAGE", DEFAULT_LOAD_ENGAGE, env=env)
    if load_engage <= 0.0:
        load_engage = DEFAULT_LOAD_ENGAGE
    load_sustain_s = _env_float("FANS_LOAD_SUSTAIN_S", DEFAULT_LOAD_SUSTAIN_S, env=env)
    if load_sustain_s < 0.0:
        load_sustain_s = DEFAULT_LOAD_SUSTAIN_S
    runner_worker_engage = _env_bool("FANS_RUNNER_WORKER_ENGAGE", DEFAULT_RUNNER_WORKER_ENGAGE, env=env)
    return (cpu_engage_c, cpu_release_c, release_hold_s, load_engage, load_sustain_s, runner_worker_engage)


(
    CPU_ENGAGE_C,
    CPU_RELEASE_C,
    RELEASE_HOLD_S,
    LOAD_ENGAGE,
    LOAD_SUSTAIN_S,
    RUNNER_WORKER_ENGAGE,
) = load_thresholds()


def hw(name: str, sysfs_root: Path = Path("/sys")) -> Path | None:
    hwmon_dir = Path(sysfs_root) / "class/hwmon"
    if not hwmon_dir.is_dir():
        return None
    for h in sorted(hwmon_dir.glob("hwmon*")):
        try:
            if (h / "name").read_text(encoding="utf-8", errors="ignore").strip() == name:
                return h
        except OSError:
            pass
    return None


def rd(p: Path | None) -> str:
    if p is None:
        return "?"
    try:
        return p.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return "?"


def rd_int(p: Path | None) -> int | None:
    raw = rd(p)
    try:
        return int(raw)
    except ValueError:
        return None


def read_cpu_temp_c(sysfs_root: Path = Path("/sys")) -> float | None:
    for driver in CPU_HWMON_NAMES:
        h = hw(driver, sysfs_root=sysfs_root)
        if h is None:
            continue
        for lbl_path in sorted(h.glob("temp*_label")):
            label = rd(lbl_path)
            if label in CPU_TEMP_PREFERRED_LABELS:
                inp = h / lbl_path.name.replace("_label", "_input")
                milli = rd_int(inp)
                if milli is not None:
                    return milli / 1000.0
        milli = rd_int(h / "temp1_input")
        if milli is not None:
            return milli / 1000.0
    return None


def read_platform_profile(sysfs_root: Path = Path("/sys")) -> str | None:
    val = rd(Path(sysfs_root) / "firmware/acpi/platform_profile")
    return None if val in {"?", ""} else val.lower()


def read_dgpu_runtime_status(sysfs_root: Path = Path("/sys")) -> str | None:
    pci_dir = Path(sysfs_root) / "bus/pci/devices"
    if not pci_dir.is_dir():
        return None
    for dev in sorted(pci_dir.iterdir()):
        vendor = rd(dev / "vendor").lower()
        dev_class = rd(dev / "class").lower()
        if vendor == "0x10de" and dev_class.startswith("0x03"):
            status = rd(dev / "power/runtime_status").lower()
            if status not in {"?", ""}:
                return status
    return None


def _cmdline_is_runner_worker(raw_cmdline: bytes) -> bool:
    if not raw_cmdline:
        return False
    args = [part.decode("utf-8", errors="ignore") for part in raw_cmdline.split(b"\x00") if part]
    if not args:
        return False
    exe_name = Path(args[0]).name
    if exe_name in RUNNER_BIN_NAMES:
        return True
    if exe_name in DOTNET_BIN_NAMES:
        return any(Path(a).name == "Runner.Worker.dll" for a in args[1:])
    return False


def _is_zombie_or_dead(pid_dir: Path) -> bool:
    stat_path = pid_dir / "stat"
    if not stat_path.is_file():
        return False
    try:
        txt = stat_path.read_text(encoding="utf-8", errors="ignore")
        idx = txt.rfind(")")
        if idx == -1:
            return False
        fields = txt[idx + 1 :].strip().split()
        return bool(fields) and fields[0] in {"Z", "X", "x"}
    except OSError:
        return True


def find_runner_workers(proc_root: Path = Path("/proc")) -> list[int]:
    root = Path(proc_root)
    if not root.is_dir():
        return []
    skip_self = root == Path("/proc")
    my_pid = os.getpid()
    pids: list[int] = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if skip_self and pid == my_pid:
            continue
        if _is_zombie_or_dead(entry):
            continue
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip()
            if comm in RUNNER_BIN_NAMES:
                pids.append(pid)
                continue
        except OSError:
            pass
        try:
            raw_cmd = (entry / "cmdline").read_bytes()
            if _cmdline_is_runner_worker(raw_cmd):
                pids.append(pid)
        except OSError:
            pass
    return sorted(pids)


def read_loadavg_1m(proc_root: Path = Path("/proc")) -> float | None:
    raw = rd(Path(proc_root) / "loadavg")
    if raw in {"?", ""}:
        return None
    try:
        return float(raw.split()[0])
    except (IndexError, ValueError):
        return None


def read_sensors(sysfs_root: Path = Path("/sys"), proc_root: Path = Path("/proc")) -> dict[str, Any]:
    asus = hw("asus", sysfs_root=sysfs_root)
    curve = hw("asus_custom_fan_curve", sysfs_root=sysfs_root)
    return {
        "cpu_c": read_cpu_temp_c(sysfs_root=sysfs_root),
        "cpu_rpm": rd_int(asus / "fan1_input") if asus is not None else None,
        "gpu_rpm": rd_int(asus / "fan2_input") if asus is not None else None,
        "asus_pwm_enable": (
            rd(asus / "pwm1_enable") if asus is not None else "?",
            rd(asus / "pwm2_enable") if asus is not None else "?",
        ),
        "curve_pwm_enable": (
            rd(curve / "pwm1_enable") if curve is not None else "?",
            rd(curve / "pwm2_enable") if curve is not None else "?",
        ),
        "platform_profile": read_platform_profile(sysfs_root=sysfs_root),
        "dgpu_power": read_dgpu_runtime_status(sysfs_root=sysfs_root),
        "runner_worker_pids": find_runner_workers(proc_root=proc_root),
        "loadavg_1m": read_loadavg_1m(proc_root=proc_root),
    }


def fans(sensors: dict[str, Any] | None = None, sysfs_root: Path = Path("/sys"), proc_root: Path = Path("/proc")) -> str:
    s = sensors if sensors is not None else read_sensors(sysfs_root=sysfs_root, proc_root=proc_root)
    cpu_t = "?" if s["cpu_c"] is None else f"{s['cpu_c']:.1f}"
    cpu_rpm = "?" if s["cpu_rpm"] is None else str(s["cpu_rpm"])
    gpu_rpm = "?" if s["gpu_rpm"] is None else str(s["gpu_rpm"])
    a_en = ",".join(s["asus_pwm_enable"])
    c_en = ",".join(s["curve_pwm_enable"])
    prof = s["platform_profile"] or "?"
    load1 = "?" if s["loadavg_1m"] is None else f"{s['loadavg_1m']:.2f}"
    return (
        f"cpu_rpm={cpu_rpm} gpu_rpm={gpu_rpm} asus_en={a_en} curve_en={c_en} "
        f"cpuT={cpu_t} profile={prof} dgpu={s['dgpu_power'] or '?'} "
        f"load1={load1} runners={len(s['runner_worker_pids'])}"
    )


def mode_readback(sensors: dict[str, Any] | None = None, sysfs_root: Path = Path("/sys")) -> str:
    # full  = curve off (2,2) and asus pwm*_enable 0,0 (full-speed mode)
    # stock = custom stock curve on (1,1, old fans-during-jobs stock) OR asus pwm*_enable 2,2 (firmware auto, patched fans-during-jobs stock)
    if sensors is not None:
        c = tuple(sensors["curve_pwm_enable"])
        a = tuple(sensors["asus_pwm_enable"])
    else:
        asus = hw("asus", sysfs_root=sysfs_root)
        curve = hw("asus_custom_fan_curve", sysfs_root=sysfs_root)
        c = (rd(curve / "pwm1_enable") if curve is not None else "?", rd(curve / "pwm2_enable") if curve is not None else "?")
        a = (rd(asus / "pwm1_enable") if asus is not None else "?", rd(asus / "pwm2_enable") if asus is not None else "?")
    if a == ("2", "2"):
        return "stock"
    if c == ("1", "1"):
        return "stock"
    if c == ("2", "2") and a == ("0", "0"):
        return "full"
    return "other:curve=" + ",".join(c) + ";asus=" + ",".join(a)


def evaluate_alerts(
    sensors: dict[str, Any],
    target: str | None,
    reasons: list[str],
    *,
    cpu_engage_c: float = CPU_ENGAGE_C,
    load_engage: float = LOAD_ENGAGE,
) -> list[str]:
    alerts: list[str] = []
    cpu_c = sensors.get("cpu_c")
    cpu_rpm = sensors.get("cpu_rpm")
    gpu_rpm = sensors.get("gpu_rpm")
    prof = sensors.get("platform_profile")
    dgpu = sensors.get("dgpu_power")
    runners = sensors.get("runner_worker_pids") or []
    load1 = sensors.get("loadavg_1m")

    if cpu_c is not None and cpu_c >= cpu_engage_c and cpu_rpm == 0 and gpu_rpm == 0:
        alerts.append(
            f"THERMAL_FAIL_CLOSED: cpu_c={cpu_c:.1f}C >= {cpu_engage_c:.0f}C with both fans at 0 RPM "
            f"(cpu_rpm=0, gpu_rpm=0); forcing full speed"
        )

    active_load = (
        dgpu == "active"
        or target == "full"
        or bool(runners)
        or "sustained_load" in reasons
        or (cpu_c is not None and cpu_c >= cpu_engage_c)
    )
    if prof == "quiet" and gpu_rpm == 0 and active_load:
        cpu_str = "?" if cpu_c is None else f"{cpu_c:.1f}C"
        reason_str = ",".join(reasons) if reasons else "active_load"
        alerts.append(
            f"EC_GATE_QUIET_GPU_FAN_ZERO: platform_profile=quiet is EC-gating gpu_fan (fan2=0 RPM) "
            f"under active dGPU/CPU load (cpu_c={cpu_str}, dgpu={dgpu or '?'}, reasons={reason_str}); "
            f"set PLATFORM_PROFILE=performance (or preserve) with DISABLE_BOOST=1 in /etc/default/rog-thermal-cap"
        )
    return alerts


def log(msg: str, sensors: dict[str, Any] | None = None, log_path: Path = LOG) -> None:
    line = f"{time.strftime('%F %T')} {msg} | {fans(sensors=sensors)}"
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def get_json(url: str) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=3) as r:
        return json.load(r)


def busy() -> tuple[bool | None, str]:
    """Return (busy: bool|None, detail). None = unknown."""
    try:
        q = get_json(API + "/queue")
        l = get_json(API + "/leases")
        run = int(q["totals"]["running"])
        nl = len(l.get("leases", []))
        names = [j.get("name") for j in q.get("jobs", []) if j.get("state") in ACTIVE]
        return (run > 0 or nl > 0), f"api running={run} leases={nl} jobs={names}"
    except Exception as e:
        api_err = type(e).__name__
    try:
        q = json.loads((SD / "queue.json").read_text(encoding="utf-8"))
        jobs = q.get("jobs", [])
        if isinstance(jobs, dict):
            jobs = list(jobs.values())
        act = [j.get("name") for j in jobs if j.get("state") in ACTIVE]
        try:
            nl = len(json.loads((SD / "leases.json").read_text(encoding="utf-8")).get("leases", []))
        except Exception:
            nl = 0
        units = subprocess.run(
            ["systemctl", "--user", "list-units", "gpujob-*", "--state=running", "--no-legend", "--plain"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        nu = len([u for u in units.splitlines() if u.strip()])
        return (len(act) > 0 or nl > 0 or nu > 0), f"files(api {api_err}) active={act} leases={nl} gpujob_units={nu}"
    except Exception as e:
        return None, f"unknown (api {api_err}, files {type(e).__name__})"


def apply(mode: str, ttl: int = TTL) -> tuple[bool, str]:
    cmd = retro + (["full", "--ttl", str(ttl)] if mode == "full" else ["stock"])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return r.returncode == 0, (r.stdout + r.stderr).strip().replace("\n", "; ")
    except Exception as e:
        return False, str(e)


class FanController:
    """Stateful level-triggered + hysteresis fan controller for gpusched and sustained CPU/Runner.Worker loads."""

    def __init__(
        self,
        *,
        sysfs_root: Path = Path("/sys"),
        proc_root: Path = Path("/proc"),
        busy_fn: Callable[[], tuple[bool | None, str]] = busy,
        apply_fn: Callable[[str], tuple[bool, str]] = apply,
        log_fn: Callable[[str, dict[str, Any] | None], None] | None = None,
        status_path: Path | None = STATUS,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        cpu_engage_c: float = CPU_ENGAGE_C,
        cpu_release_c: float = CPU_RELEASE_C,
        release_hold_s: float = RELEASE_HOLD_S,
        load_engage: float = LOAD_ENGAGE,
        load_sustain_s: float = LOAD_SUSTAIN_S,
        runner_worker_engage: bool = RUNNER_WORKER_ENGAGE,
        renew_s: float = RENEW_S,
    ) -> None:
        self.sysfs_root = Path(sysfs_root)
        self.proc_root = Path(proc_root)
        self.busy_fn = busy_fn
        self.apply_fn = apply_fn
        self.log_fn = log_fn if log_fn is not None else (lambda msg, s=None: log(msg, sensors=s))
        self.status_path = status_path
        self.clock = clock
        self.wall_clock = wall_clock
        self.cpu_engage_c = float(cpu_engage_c)
        self.cpu_release_c = float(cpu_release_c)
        self.release_hold_s = float(release_hold_s)
        self.load_engage = float(load_engage)
        self.load_sustain_s = float(load_sustain_s)
        self.runner_worker_engage = bool(runner_worker_engage)
        self.renew_s = float(renew_s)

        for name, val in (
            ("cpu_engage_c", self.cpu_engage_c),
            ("cpu_release_c", self.cpu_release_c),
            ("release_hold_s", self.release_hold_s),
            ("load_engage", self.load_engage),
            ("load_sustain_s", self.load_sustain_s),
            ("renew_s", self.renew_s),
        ):
            if not math.isfinite(val):
                raise ValueError(f"{name} must be finite, got {val!r}")
        if self.cpu_release_c >= self.cpu_engage_c:
            raise ValueError(
                f"cpu_release_c ({self.cpu_release_c}) must be < cpu_engage_c ({self.cpu_engage_c})"
            )
        if self.release_hold_s < 0.0:
            raise ValueError(f"release_hold_s ({self.release_hold_s}) must be >= 0")
        if self.load_engage <= 0.0:
            raise ValueError(f"load_engage ({self.load_engage}) must be > 0")
        if self.load_sustain_s < 0.0:
            raise ValueError(f"load_sustain_s ({self.load_sustain_s}) must be >= 0")
        if self.renew_s <= 0.0:
            raise ValueError(f"renew_s ({self.renew_s}) must be > 0")

        self.want: str | None = None
        self.applied_at: float = 0.0
        self.last_detail: str | None = None
        self.fails: int = 0
        self.cool_since: float | None = None
        self.high_load_since: float | None = None
        self.thermal_engaged: bool = False
        self.last_alert_keys: tuple[str, ...] = ()
        self.last_alert_at: float = 0.0
        self.last_stock_drift_attempt_at: float | None = None

    def decide(
        self,
        now: float,
        gpusched_busy: bool | None,
        sensors: dict[str, Any],
        readback: str | None = None,
    ) -> tuple[str | None, list[str], list[str]]:
        cpu_c = sensors.get("cpu_c")
        cpu_rpm = sensors.get("cpu_rpm")
        gpu_rpm = sensors.get("gpu_rpm")
        load1 = sensors.get("loadavg_1m")
        runners = sensors.get("runner_worker_pids") or []
        hw_readback = readback if readback is not None else mode_readback(sensors=sensors)

        sustained_load = False
        if load1 is not None and load1 >= self.load_engage:
            if self.high_load_since is None:
                self.high_load_since = now
            sustained_load = (now - self.high_load_since) >= self.load_sustain_s
        else:
            self.high_load_since = None

        reasons: list[str] = []
        if gpusched_busy is True:
            reasons.append("gpusched")
        if cpu_c is not None and cpu_c >= self.cpu_engage_c:
            if cpu_rpm == 0 and gpu_rpm == 0:
                reasons.append("thermal_fail_closed_zero_rpm")
            else:
                reasons.append("cpu_temp")
        if self.runner_worker_engage and runners:
            reasons.append("runner_worker")
        if sustained_load:
            reasons.append("sustained_load")

        if reasons:
            self.cool_since = None
            target: str | None = "full"
            if any(r in {"cpu_temp", "thermal_fail_closed_zero_rpm", "runner_worker", "sustained_load"} for r in reasons):
                self.thermal_engaged = True
        elif gpusched_busy is None:
            self.cool_since = None
            target = "full" if self.thermal_engaged else self.want
        else:
            in_full_state = (
                self.want == "full"
                or self.thermal_engaged
                or (self.want is None and hw_readback == "full")
            )
            if in_full_state:
                if cpu_c is not None:
                    if cpu_c <= self.cpu_release_c:
                        if self.cool_since is None:
                            self.cool_since = now
                        if (now - self.cool_since) >= self.release_hold_s:
                            target = "stock"
                            reasons.append("cooled_release")
                        else:
                            target = "full"
                            reasons.append("hysteresis_cooldown_wait")
                    else:
                        self.cool_since = None
                        target = "full"
                        reasons.append("hysteresis_temp_hold")
                else:
                    if self.thermal_engaged:
                        self.cool_since = None
                        target = "full"
                        reasons.append("sensor_unknown_hold")
                    else:
                        self.cool_since = None
                        target = "stock"
                        reasons.append("gpusched_idle_release")
            else:
                self.cool_since = None
                target = "stock"

        alerts = evaluate_alerts(
            sensors,
            target,
            reasons,
            cpu_engage_c=self.cpu_engage_c,
            load_engage=self.load_engage,
        )
        return target, reasons, alerts

    def step(self) -> dict[str, Any]:
        now = self.clock()
        wall_now = self.wall_clock()
        b, detail = self.busy_fn()
        sensors = read_sensors(sysfs_root=self.sysfs_root, proc_root=self.proc_root)
        readback = mode_readback(sensors=sensors)
        target, reasons, alerts = self.decide(now, b, sensors, readback=readback)

        applied = False
        apply_ok = True
        if target is not None:
            drift = readback != target
            renew = target == "full" and (now - self.applied_at) >= self.renew_s
            stock_drift_only = target == "stock" and self.want == "stock" and drift
            if not stock_drift_only:
                self.last_stock_drift_attempt_at = None
            stock_drift_throttled = (
                stock_drift_only
                and self.last_stock_drift_attempt_at is not None
                and (now - self.last_stock_drift_attempt_at) < self.renew_s
            )
            if (target != self.want or drift or renew) and not stock_drift_throttled:
                ok, msg = self.apply_fn(target)
                applied = True
                apply_ok = ok
                why = "change" if target != self.want else ("drift" if drift else "renew")
                if not renew or not ok or target != self.want or drift:
                    self.log_fn(
                        f"{why}: -> {target} ({'ok' if ok else 'FAILED'}) [reasons={','.join(reasons) or 'idle'}; {detail}] {msg}",
                        sensors,
                    )
                if ok:
                    self.applied_at = now
                    self.want = target
                    self.fails = 0
                    if target == "stock":
                        self.thermal_engaged = False
                else:
                    self.fails += 1
                    if target == "stock":
                        self.cool_since = now
                sensors = read_sensors(sysfs_root=self.sysfs_root, proc_root=self.proc_root)
                readback = mode_readback(sensors=sensors)
                if stock_drift_only:
                    if ok and readback == "stock":
                        self.last_stock_drift_attempt_at = None
                    else:
                        self.last_stock_drift_attempt_at = now
            elif target == "stock":
                self.thermal_engaged = False

        alert_keys = tuple(a.split(":", 1)[0] for a in alerts)
        if alert_keys and (alert_keys != self.last_alert_keys or (now - self.last_alert_at) >= self.renew_s):
            for a_msg in alerts:
                self.log_fn(f"ALERT: {a_msg}", sensors)
            self.last_alert_at = now
        self.last_alert_keys = alert_keys

        if detail != self.last_detail:
            if detail.split(" jobs=")[0] != (self.last_detail or "").split(" jobs=")[0]:
                self.log_fn(f"state: {detail}", sensors)
            self.last_detail = detail

        cool_hold_s = round(max(0.0, now - self.cool_since), 1) if self.cool_since is not None else 0.0
        state_obj: dict[str, Any] = {
            "ts": wall_now,
            "busy": b,
            "want": self.want,
            "target": target,
            "readback": readback,
            "detail": detail,
            "reasons": reasons,
            "alerts": alerts,
            "cool_hold_s": cool_hold_s,
            "applied": applied,
            "apply_ok": apply_ok,
            "sensors": {
                "cpu_c": sensors["cpu_c"],
                "cpu_rpm": sensors["cpu_rpm"],
                "gpu_rpm": sensors["gpu_rpm"],
                "platform_profile": sensors["platform_profile"],
                "dgpu_power": sensors["dgpu_power"],
                "runner_worker_pids": sensors["runner_worker_pids"],
                "loadavg_1m": sensors["loadavg_1m"],
            },
        }
        if self.status_path is not None:
            try:
                self.status_path.parent.mkdir(parents=True, exist_ok=True)
                self.status_path.write_text(json.dumps(state_obj), encoding="utf-8")
            except OSError:
                pass
        return state_obj


stop = False


def on_term(*_: Any) -> None:
    global stop
    stop = True


def main() -> int:
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    D.mkdir(parents=True, exist_ok=True)
    log("start: fans-during-jobs companion")
    ctl = FanController()
    while not stop:
        ctl.step()
        for _ in range(int(POLL_S * 5)):
            if stop:
                break
            time.sleep(0.2)
    ok, msg = apply("stock")
    log(f"stop: restored stock ({'ok' if ok else 'FAILED'}) {msg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
