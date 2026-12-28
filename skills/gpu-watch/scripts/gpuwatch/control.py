"""Fan and power controllers plus the governor that drives them from the watcher loop.
Controllers come from the device profile (kind fans-during-jobs / powerprofilesctl / asusctl / none); kind none means "report and skip",
never an error, so the watcher runs on machines without any fan or power control.
Governor policy (numbers in workstation.watch.fan and workstation.watch.power):
- A lease that loads the machine (GPU, split, or a CPU lease that is not thermal_cost low) starts governing: the original
  power profile is recorded once, the profile goes to power.gpu_job_profile, fans go to render (on AC only; never on battery).
- hottest >= fan.full_at_c -> full speed; back to render only below full_at_c - fan.hysteresis_c.
- No loading lease for fan.idle_hold_s AND hottest <= fan.relax_below_c -> stock fans and the original profile restored.
- Profiles listed in power.never_auto are never set automatically. balanced replaces gpu_job_profile only when the measured
  render-preset peak (workstation.fan_measured.render_peak_c) exists and is <= power.balanced_peak_c_max.
- The daemon restores on SIGTERM. fans-during-jobs's own root dead-man restores stock if everything dies."""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from . import house

ASUS = {"power-saver": "Quiet", "balanced": "Balanced", "performance": "Performance"}


def _run(cmd, run=subprocess.run):
    try:
        r = run(cmd, capture_output=True, text=True, timeout=20)
        return r.returncode == 0, (r.stdout or r.stderr or "").strip()[:200]
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)


class FanCtl:
    def __init__(self, spec: dict, run=subprocess.run):
        self.spec, self.run, self.kind = spec or {"kind": "none"}, run, (spec or {}).get("kind", "none")

    def apply(self, mode: str, ttl_s: int | None = None):
        if self.kind == "none":
            return False, "skipped: no fan controller (" + str(self.spec.get("reason", "none")) + ")"
        if self.kind == "fans-during-jobs":
            preset = self.spec.get("modes", {}).get(mode, mode)
            cmd = list(self.spec.get("cmd", ["sudo", "-n", "/usr/local/sbin/fans-during-jobs"])) + [preset]
            if mode != "stock" and ttl_s:
                cmd += ["--ttl", str(int(ttl_s))]
            return _run(cmd, self.run)
        return False, f"skipped: unsupported fan controller {self.kind}"


class PowerCtl:
    def __init__(self, spec: dict, run=subprocess.run, data: dict | None = None):
        self.spec, self.run, self.kind, self.data = spec or {"kind": "none"}, run, (spec or {}).get("kind", "none"), data

    def get(self):
        if self.kind == "powerprofilesctl":
            ok, out = _run(["powerprofilesctl", "get"], self.run)
            return out.strip() if ok else None
        if self.kind == "asusctl":
            ok, out = _run(["asusctl", "profile", "-p"], self.run)
            for k, v in ASUS.items():
                if ok and v.lower() in out.lower():
                    return k
        return None

    def set(self, profile: str, restore: bool = False):
        """restore=True puts back the owner's own original profile, which may be one the governor never picks itself."""
        if not restore and profile in house.watch("power.never_auto", self.data):
            return False, f"refused: {profile} is never set automatically (workstation.watch.power.never_auto)"
        if self.kind == "powerprofilesctl":
            return _run(["powerprofilesctl", "set", profile], self.run)
        if self.kind == "asusctl":
            return _run(["asusctl", "profile", "-P", ASUS.get(profile, profile)], self.run)
        return False, "skipped: no power controller (" + str(self.spec.get("reason", "none")) + ")"


class Governor:
    def __init__(self, dev: dict, sd: Path, fan: FanCtl | None = None, power: PowerCtl | None = None, data: dict | None = None, run=subprocess.run):
        self.data = data
        self.enabled = bool(dev.get("governor", True)) and bool(house.watch("governor_enabled", data))
        self.fan = fan or FanCtl(dev.get("fan_control"), run)
        self.power = power or PowerCtl(dev.get("power_control"), run, data)
        self.path = Path(sd) / "governor.json"
        self.st = self._load()

    def _load(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"active": False}

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.st), encoding="utf-8")
        os.replace(tmp, self.path)

    def _target_profile(self):
        P = lambda k: house.watch("power." + k, self.data)  # noqa: E731
        peak = house.get("workstation.fan_measured.render_peak_c", default=-1, data=self.data)
        if 0 <= peak <= P("balanced_peak_c_max"):
            return "balanced"
        return P("gpu_job_profile")

    def _fan(self, mode, now, events):
        F = lambda k: house.watch("fan." + k, self.data)  # noqa: E731
        renew = mode != "stock" and now - self.st.get("fan_applied", 0) > F("dead_man_ttl_s") / 2
        if mode != self.st.get("fan_want") or renew:
            ok, msg = self.fan.apply(mode, F("dead_man_ttl_s"))
            events.append(f"fan {mode}: {msg or 'ok'}" if ok else f"fan {mode} not applied: {msg}")
            self.st["fan_want"] = mode   # one attempt per wanted mode (no retry spam without a controller)
            if ok:
                self.st["fan_mode"] = mode
            self.st["fan_applied"] = now

    def step(self, snap: dict, leases: list, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        if not self.enabled:
            return {"enabled": False}
        F = lambda k: house.watch("fan." + k, self.data)  # noqa: E731
        events = []
        loading = [l for l in leases if l.get("lane") in ("gpu", "split") or (l.get("lane") == "cpu" and l.get("thermal_cost", "med") != "low")]
        hottest = (snap.get("thermal") or {}).get("hottest_c")
        on_ac = (snap.get("power") or {}).get("on_ac")
        if loading:
            self.st["last_load"] = now
            if not self.st.get("active"):
                self.st.update(active=True, orig_profile=self.power.get(), since=now)
                events.append(f"governing: {len(loading)} loading lease(s); original profile {self.st['orig_profile']}")
            tgt = self._target_profile()
            if self.power.kind != "none" and self.st.get("profile_set") != tgt and (snap.get("power") or {}).get("profile") != tgt:
                ok, msg = self.power.set(tgt)
                events.append(f"profile -> {tgt}: {msg or 'ok'}")
                if ok:
                    self.st["profile_set"] = tgt
            cur = self.st.get("fan_want", "stock")
            if on_ac is False:
                mode = "stock"
            elif hottest is not None and (hottest >= F("full_at_c") or (cur == "full" and hottest > F("full_at_c") - F("hysteresis_c"))):
                mode = "full"
            else:
                mode = "render"
            self._fan(mode, now, events)
        elif self.st.get("active"):
            idle = now - self.st.get("last_load", now)
            if idle >= F("idle_hold_s") and (hottest is None or hottest <= F("relax_below_c")):
                events += self.restore(now)
            elif self.st.get("fan_want") == "full" and hottest is not None and hottest <= F("full_at_c") - F("hysteresis_c"):
                self._fan("render", now, events)
        self._save()
        return {"enabled": True, "active": bool(self.st.get("active")), "fan_mode": self.st.get("fan_mode", "stock"), "fan_controller": self.fan.kind,
                "power_controller": self.power.kind, "orig_profile": self.st.get("orig_profile"), "events": events}

    def restore(self, now: float | None = None) -> list:
        events = []
        if not self.st.get("active"):
            return events
        if self.st.get("fan_mode", "stock") != "stock":
            ok, msg = self.fan.apply("stock")
            events.append(f"fan stock: {msg or 'ok'}")
        orig = self.st.get("orig_profile")
        if orig and self.st.get("profile_set") and self.st.get("profile_set") != orig:
            ok, msg = self.power.set(orig, restore=True)
            events.append(f"profile restored -> {orig}: {msg or 'ok'}")
        self.st = {"active": False, "fan_mode": "stock", "restored_at": now or time.time()}
        self._save()
        return events
