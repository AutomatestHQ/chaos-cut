#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit and simulated-sensor E2E tests for workstation-fan-control (#197).

Zero-sudo, zero live-systemd mutation: mocks sysfs/proc trees and apply/busy callbacks cleanly.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
FANS_PY = REPO_ROOT / "skills/workstation-fan-control/scripts/fans_during_jobs.py"
ROG_CAP_SH = REPO_ROOT / "skills/workstation-fan-control/scripts/rog-thermal-cap.sh"
ROG_CAP_TPL = REPO_ROOT / "skills/workstation-fan-control/templates/rog-thermal-cap.default"
DETAILED_SPEC = REPO_ROOT / "skills/workstation-fan-control/references/detailed-spec.md"
BRAND_JSON = REPO_ROOT / "shared/brand/brand.json"
BRAND_MANIFEST = REPO_ROOT / "docs/brand/brand-manifest.json"


def _load_fans_mod():
    spec = importlib.util.spec_from_file_location("fans_during_jobs_under_test", FANS_PY)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fans_mod = _load_fans_mod()


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += seconds
        return self.t


class FakeSensorsEnv:
    """In-memory fake /sys and /proc tree for deterministic zero-sudo testing."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.sys = root / "sys"
        self.proc = root / "proc"
        self.sys.mkdir(parents=True, exist_ok=True)
        self.proc.mkdir(parents=True, exist_ok=True)
        self._init_defaults()

    def _w(self, path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def _init_defaults(self) -> None:
        # k10temp on hwmon4 (Tctl)
        self._w(self.sys / "class/hwmon/hwmon4/name", "k10temp\n")
        self._w(self.sys / "class/hwmon/hwmon4/temp1_label", "Tctl\n")
        self._w(self.sys / "class/hwmon/hwmon4/temp1_input", "48000\n")
        # asus on hwmon5
        self._w(self.sys / "class/hwmon/hwmon5/name", "asus\n")
        self._w(self.sys / "class/hwmon/hwmon5/fan1_input", "2200\n")
        self._w(self.sys / "class/hwmon/hwmon5/fan2_input", "2100\n")
        self._w(self.sys / "class/hwmon/hwmon5/pwm1_enable", "2\n")
        self._w(self.sys / "class/hwmon/hwmon5/pwm2_enable", "2\n")
        # asus_custom_fan_curve on hwmon6
        self._w(self.sys / "class/hwmon/hwmon6/name", "asus_custom_fan_curve\n")
        self._w(self.sys / "class/hwmon/hwmon6/pwm1_enable", "2\n")
        self._w(self.sys / "class/hwmon/hwmon6/pwm2_enable", "2\n")
        # ACPI platform profile + choices
        self._w(self.sys / "firmware/acpi/platform_profile", "performance\n")
        self._w(self.sys / "firmware/acpi/platform_profile_choices", "quiet balanced performance\n")
        # NVIDIA dGPU PCI entry
        self._w(self.sys / "bus/pci/devices/0000:01:00.0/vendor", "0x10de\n")
        self._w(self.sys / "bus/pci/devices/0000:01:00.0/class", "0x030000\n")
        self._w(self.sys / "bus/pci/devices/0000:01:00.0/power/runtime_status", "suspended\n")
        # cpufreq boost + asus-armoury PPT attributes (for rog-thermal-cap.sh tests)
        self._w(self.sys / "devices/system/cpu/cpufreq/boost", "1\n")
        self._w(self.sys / "class/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value", "45\n")
        self._w(self.sys / "class/firmware-attributes/asus-armoury/attributes/ppt_pl2_sppt/current_value", "65\n")
        # /proc/loadavg
        self._w(self.proc / "loadavg", "0.45 0.30 0.25 1/300 1234\n")

    def set_cpu_c(self, temp_c: float) -> None:
        self._w(self.sys / "class/hwmon/hwmon4/temp1_input", f"{int(round(temp_c * 1000))}\n")

    def set_fans_rpm(self, cpu_rpm: int, gpu_rpm: int) -> None:
        self._w(self.sys / "class/hwmon/hwmon5/fan1_input", f"{cpu_rpm}\n")
        self._w(self.sys / "class/hwmon/hwmon5/fan2_input", f"{gpu_rpm}\n")

    def set_mode_hwmon(self, mode: str) -> None:
        if mode == "full":
            self._w(self.sys / "class/hwmon/hwmon5/pwm1_enable", "0\n")
            self._w(self.sys / "class/hwmon/hwmon5/pwm2_enable", "0\n")
            self._w(self.sys / "class/hwmon/hwmon6/pwm1_enable", "2\n")
            self._w(self.sys / "class/hwmon/hwmon6/pwm2_enable", "2\n")
        elif mode == "stock":
            self._w(self.sys / "class/hwmon/hwmon5/pwm1_enable", "2\n")
            self._w(self.sys / "class/hwmon/hwmon5/pwm2_enable", "2\n")
            self._w(self.sys / "class/hwmon/hwmon6/pwm1_enable", "2\n")
            self._w(self.sys / "class/hwmon/hwmon6/pwm2_enable", "2\n")

    def set_profile(self, profile: str) -> None:
        self._w(self.sys / "firmware/acpi/platform_profile", f"{profile}\n")

    def set_dgpu_power(self, status: str) -> None:
        self._w(self.sys / "bus/pci/devices/0000:01:00.0/power/runtime_status", f"{status}\n")

    def set_load1(self, load1: float) -> None:
        self._w(self.proc / "loadavg", f"{load1:.2f} 0.50 0.40 2/300 1234\n")

    def add_proc(self, pid: int, comm: str, cmdline_args: list[str], stat_state: str | None = None) -> None:
        pdir = self.proc / str(pid)
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "comm").write_text(comm + "\n", encoding="utf-8")
        (pdir / "cmdline").write_bytes(b"\x00".join(a.encode("utf-8") for a in cmdline_args) + b"\x00")
        if stat_state is not None:
            (pdir / "stat").write_text(f"{pid} ({comm}) {stat_state} 1 1 1 0 -1 0\n", encoding="utf-8")

    def remove_proc(self, pid: int) -> None:
        pdir = self.proc / str(pid)
        if pdir.is_dir():
            for child in pdir.iterdir():
                child.unlink()
            pdir.rmdir()


class TestFansDuringJobsThermalControl(unittest.TestCase):
    def _make_controller(
        self,
        env: FakeSensorsEnv,
        clk: FakeClock,
        busy_state: dict[str, Any],
        *,
        status_path: Path,
        mutate_hwmon_on_apply: bool = True,
    ) -> tuple[Any, list[str], list[str]]:
        applied_modes: list[str] = []
        logs: list[str] = []

        def fake_busy() -> tuple[bool | None, str]:
            return busy_state["busy"], busy_state["detail"]

        def fake_apply(mode: str) -> tuple[bool, str]:
            applied_modes.append(mode)
            if mutate_hwmon_on_apply:
                env.set_mode_hwmon(mode)
            return True, f"applied {mode}"

        def fake_log(msg: str, sensors: dict[str, Any] | None = None) -> None:
            logs.append(f"{msg} | {fans_mod.fans(sensors=sensors, sysfs_root=env.sys, proc_root=env.proc)}")

        ctl = fans_mod.FanController(
            sysfs_root=env.sys,
            proc_root=env.proc,
            busy_fn=fake_busy,
            apply_fn=fake_apply,
            log_fn=fake_log,
            status_path=status_path,
            clock=clk,
            wall_clock=clk,
        )
        return ctl, applied_modes, logs

    def test_cpu_temp_74c_engages_full_hysteresis_holds_65c_and_releases_after_45s_at_60c(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(1000.0)
            busy_state = {"busy": False, "detail": "api running=0 leases=0 jobs=[]"}
            ctl, applied, _logs = self._make_controller(env, clk, busy_state, status_path=root / "status.json")

            # Startup cool & idle -> applies stock once (want None -> stock)
            env.set_cpu_c(55.0)
            s0 = ctl.step()
            self.assertEqual(s0["want"], "stock")
            self.assertEqual(applied, ["stock"])

            # gpusched idle + cpu_c=74 C -> engages full
            clk.advance(2.0)
            env.set_cpu_c(74.0)
            s1 = ctl.step()
            self.assertEqual(s1["want"], "full")
            self.assertIn("cpu_temp", s1["reasons"])
            self.assertEqual(applied, ["stock", "full"])

            # Hysteresis hold at 65 C stays full (even after 60 s)
            clk.advance(30.0)
            env.set_cpu_c(65.0)
            s2 = ctl.step()
            self.assertEqual(s2["want"], "full")
            self.assertIn("hysteresis_temp_hold", s2["reasons"])
            self.assertEqual(s2["cool_hold_s"], 0.0)

            clk.advance(30.0)
            s3 = ctl.step()
            self.assertEqual(s3["want"], "full")
            self.assertIn("hysteresis_temp_hold", s3["reasons"])
            self.assertEqual(applied[-1], "full")  # renewed TTL, never stock

            # Cool to 58 C -> starts 45 s cooldown timer, stays full before 45 s
            clk.advance(2.0)
            env.set_cpu_c(58.0)
            s4 = ctl.step()
            self.assertEqual(s4["want"], "full")
            self.assertIn("hysteresis_cooldown_wait", s4["reasons"])

            clk.advance(40.0)
            s5 = ctl.step()
            self.assertEqual(s5["want"], "full")
            self.assertIn("hysteresis_cooldown_wait", s5["reasons"])
            self.assertGreaterEqual(s5["cool_hold_s"], 40.0)

            # Brief blip back above 60 C resets cooldown timer
            clk.advance(2.0)
            env.set_cpu_c(62.0)
            s6 = ctl.step()
            self.assertEqual(s6["want"], "full")
            self.assertEqual(s6["cool_hold_s"], 0.0)

            # Return to <= 60 C for full 45 s continuously -> releases to stock
            clk.advance(2.0)
            env.set_cpu_c(60.0)
            s7 = ctl.step()
            self.assertEqual(s7["want"], "full")
            clk.advance(44.0)
            s8 = ctl.step()
            self.assertEqual(s8["want"], "full")
            clk.advance(1.0)
            s9 = ctl.step()
            self.assertEqual(s9["want"], "stock")
            self.assertIn("cooled_release", s9["reasons"])
            self.assertEqual(applied[-1], "stock")

    def test_gpusched_priority_prevents_release_even_when_cool(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(2000.0)
            busy_state = {"busy": True, "detail": "api running=1 leases=1 jobs=['render']"}
            ctl, applied, _logs = self._make_controller(env, clk, busy_state, status_path=root / "status.json")

            env.set_cpu_c(45.0)
            s1 = ctl.step()
            self.assertEqual(s1["want"], "full")
            self.assertIn("gpusched", s1["reasons"])

            # Still holds full after 120 s while lease is held
            clk.advance(120.0)
            s2 = ctl.step()
            self.assertEqual(s2["want"], "full")
            self.assertNotIn("stock", applied)

            # Lease released -> cooldown hold 45 s then stock
            busy_state["busy"] = False
            busy_state["detail"] = "api running=0 leases=0 jobs=[]"
            clk.advance(2.0)
            s3 = ctl.step()
            self.assertEqual(s3["want"], "full")
            clk.advance(45.0)
            s4 = ctl.step()
            self.assertEqual(s4["want"], "stock")

    def test_fail_closed_zero_rpm_at_72c_even_when_gpusched_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(3000.0)
            busy_state = {"busy": None, "detail": "unknown (api URLError, files FileNotFoundError)"}
            ctl, applied, logs = self._make_controller(env, clk, busy_state, status_path=root / "status.json")

            # Unknown gpusched + cool -> does not engage or release blindly
            env.set_cpu_c(50.0)
            s0 = ctl.step()
            self.assertIsNone(s0["target"])
            self.assertEqual(applied, [])

            # Unknown gpusched + cpu_c=72 C + both fans 0 RPM -> fails closed to full with alert
            clk.advance(2.0)
            env.set_cpu_c(72.0)
            env.set_fans_rpm(0, 0)
            s1 = ctl.step()
            self.assertEqual(s1["want"], "full")
            self.assertIn("thermal_fail_closed_zero_rpm", s1["reasons"])
            self.assertTrue(any("THERMAL_FAIL_CLOSED" in a for a in s1["alerts"]), s1["alerts"])
            self.assertTrue(any("THERMAL_FAIL_CLOSED" in line for line in logs), logs)
            self.assertEqual(applied, ["full"])

    def test_runner_worker_and_sustained_load_triggers_without_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(4000.0)
            busy_state = {"busy": False, "detail": "api running=0 leases=0 jobs=[]"}
            ctl, applied, _logs = self._make_controller(env, clk, busy_state, status_path=root / "status.json")

            # Non-runner process mentioning Runner.Worker in grep arg must NOT trigger
            env.add_proc(5001, "grep", ["grep", "Runner.Worker", "notes.txt"])
            s0 = ctl.step()
            self.assertEqual(s0["want"], "stock")
            self.assertEqual(s0["sensors"]["runner_worker_pids"], [])

            # Actual native Runner.Worker binary triggers full immediately
            env.add_proc(5002, "Runner.Worker", ["/opt/actions-runner/bin/Runner.Worker", "spawnclient"])
            clk.advance(2.0)
            s1 = ctl.step()
            self.assertEqual(s1["want"], "full")
            self.assertIn("runner_worker", s1["reasons"])
            self.assertEqual(s1["sensors"]["runner_worker_pids"], [5002])

            # Dotnet-hosted Runner.Worker.dll also detected
            env.remove_proc(5002)
            env.add_proc(5003, "dotnet", ["dotnet", "/opt/actions-runner/bin/Runner.Worker.dll"])
            clk.advance(2.0)
            s2 = ctl.step()
            self.assertEqual(s2["want"], "full")
            self.assertEqual(s2["sensors"]["runner_worker_pids"], [5003])

            # Remove runner, cool down 45 s -> releases to stock
            env.remove_proc(5003)
            env.set_cpu_c(50.0)
            clk.advance(2.0)
            ctl.step()
            clk.advance(45.0)
            s3 = ctl.step()
            self.assertEqual(s3["want"], "stock")

            # Brief loadavg spike (< 10 s) does NOT trigger; sustained (>= 10 s) DOES trigger
            env.set_load1(5.2)
            clk.advance(2.0)
            s4 = ctl.step()
            self.assertEqual(s4["want"], "stock")
            clk.advance(10.0)
            s5 = ctl.step()
            self.assertEqual(s5["want"], "full")
            self.assertIn("sustained_load", s5["reasons"])
            self.assertIn("full", applied)

    def test_quiet_profile_fan2_zero_emits_clear_ec_gate_alert_and_clears_on_performance(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(5000.0)
            busy_state = {"busy": False, "detail": "api running=0 leases=0 jobs=[]"}
            ctl, _applied, logs = self._make_controller(env, clk, busy_state, status_path=root / "status.json")

            # quiet + fan2=0 + active dGPU -> clear EC_GATE_QUIET_GPU_FAN_ZERO alert
            env.set_profile("quiet")
            env.set_fans_rpm(3500, 0)
            env.set_dgpu_power("active")
            env.set_cpu_c(76.0)
            s1 = ctl.step()
            self.assertEqual(s1["want"], "full")
            self.assertTrue(
                any("EC_GATE_QUIET_GPU_FAN_ZERO" in a and "platform_profile=quiet" in a for a in s1["alerts"]),
                s1["alerts"],
            )
            self.assertTrue(any("EC_GATE_QUIET_GPU_FAN_ZERO" in ln for ln in logs), logs)

            # Switch to performance + gpu_fan un-gates to 4100 RPM -> alert clears
            clk.advance(4.0)
            env.set_profile("performance")
            env.set_fans_rpm(4400, 4100)
            s2 = ctl.step()
            self.assertEqual(s2["alerts"], [])

    def test_ttl_renewal_and_readback_drift_repair(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(6000.0)
            busy_state = {"busy": False, "detail": "api running=0 leases=0 jobs=[]"}
            ctl, applied, logs = self._make_controller(env, clk, busy_state, status_path=root / "status.json")

            env.set_cpu_c(78.0)
            ctl.step()
            self.assertEqual(applied, ["full"])

            # Simulate readback drift (e.g., dead-man fired or external reset) -> re-applies full immediately
            clk.advance(4.0)
            env.set_mode_hwmon("stock")
            ctl.step()
            self.assertEqual(applied, ["full", "full"])
            self.assertTrue(any("drift: -> full" in ln for ln in logs), logs)

            # Simulate RENEW_S (45 s) elapsed -> renews full TTL
            clk.advance(45.0)
            ctl.step()
            self.assertEqual(applied, ["full", "full", "full"])

    def test_simulated_sensor_e2e_lifecycle_and_status_json_persistence(self) -> None:
        """Full simulated GA401QM Runner.Worker + EC-gate recovery + cooldown lifecycle."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(7000.0)
            status_path = root / "state/status.json"
            busy_state = {"busy": False, "detail": "api running=0 leases=0 jobs=[]"}
            ctl, applied, _logs = self._make_controller(env, clk, busy_state, status_path=status_path)

            # 1. Idle start
            env.set_cpu_c(49.0)
            env.set_profile("performance")
            ctl.step()
            self.assertEqual(json.loads(status_path.read_text(encoding="utf-8"))["want"], "stock")

            # 2. Runner.Worker launches + CPU climbs to 80 C + rogue quiet profile gates fan2=0
            clk.advance(2.0)
            env.add_proc(9001, "Runner.Worker", ["/opt/runner/bin/Runner.Worker", "spawnclient"])
            env.set_cpu_c(80.0)
            env.set_profile("quiet")
            env.set_fans_rpm(3200, 0)
            st = ctl.step()
            self.assertEqual(st["want"], "full")
            self.assertIn("cpu_temp", st["reasons"])
            self.assertIn("runner_worker", st["reasons"])
            self.assertTrue(any("EC_GATE_QUIET_GPU_FAN_ZERO" in a for a in st["alerts"]))

            # 3. Profile restored to performance -> fan2 un-gates -> alert clears while full stays engaged
            clk.advance(4.0)
            env.set_profile("performance")
            env.set_fans_rpm(5200, 4800)
            st2 = ctl.step()
            self.assertEqual(st2["want"], "full")
            self.assertEqual(st2["alerts"], [])

            # 4. Runner finishes; CPU drops to 64 C -> holds full (hysteresis)
            clk.advance(20.0)
            env.remove_proc(9001)
            env.set_cpu_c(64.0)
            st3 = ctl.step()
            self.assertEqual(st3["want"], "full")
            self.assertIn("hysteresis_temp_hold", st3["reasons"])

            # 5. CPU drops to 57 C for 45 s -> cleanly restores stock
            clk.advance(10.0)
            env.set_cpu_c(57.0)
            ctl.step()
            clk.advance(45.0)
            st4 = ctl.step()
            self.assertEqual(st4["want"], "stock")
            self.assertEqual(st4["readback"], "stock")
            persisted = json.loads(status_path.read_text(encoding="utf-8"))
            self.assertEqual(persisted["want"], "stock")
            self.assertEqual(persisted["alerts"], [])
            self.assertEqual(applied[:2], ["stock", "full"])
            self.assertEqual(applied[-1], "stock")

    def test_alert_rate_limiter_deduplicates_fluctuating_cpu_temp(self) -> None:
        """P1-1: 0.1 C fluctuations inside renew_s must not spam log every poll."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(8000.0)
            busy_state = {"busy": False, "detail": "api running=0 leases=0 jobs=[]"}
            ctl, _applied, logs = self._make_controller(env, clk, busy_state, status_path=root / "status.json")

            env.set_profile("quiet")
            env.set_fans_rpm(3400, 0)
            env.set_dgpu_power("active")
            env.set_cpu_c(76.1)
            ctl.step()
            alert_lines = [ln for ln in logs if "ALERT: EC_GATE_QUIET_GPU_FAN_ZERO" in ln]
            self.assertEqual(len(alert_lines), 1)

            # Fluctuate CPU temp 0.1-0.3 C every 2 s within renew_s (45 s) -> still 1 alert log
            for temp in (76.2, 76.4, 76.0, 76.5):
                clk.advance(2.0)
                env.set_cpu_c(temp)
                ctl.step()
            alert_lines = [ln for ln in logs if "ALERT: EC_GATE_QUIET_GPU_FAN_ZERO" in ln]
            self.assertEqual(len(alert_lines), 1)

            # After renew_s (45 s) elapsed, logs one reminder
            clk.advance(45.0)
            env.set_cpu_c(76.3)
            ctl.step()
            alert_lines = [ln for ln in logs if "ALERT: EC_GATE_QUIET_GPU_FAN_ZERO" in ln]
            self.assertEqual(len(alert_lines), 2)

    def test_hysteresis_survives_transient_apply_failure_and_daemon_restart_while_full(self) -> None:
        """P1-4: transient apply('full') failure at 73 C -> 71 C retries full; restart while hwmon=full at 66 C holds full."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(9000.0)
            busy_state = {"busy": False, "detail": "api running=0 leases=0 jobs=[]"}
            attempts: list[tuple[str, bool]] = []
            fail_next = {"full": True}

            def flaky_apply(mode: str) -> tuple[bool, str]:
                if mode == "full" and fail_next["full"]:
                    fail_next["full"] = False
                    attempts.append((mode, False))
                    return False, "transient sudo error"
                attempts.append((mode, True))
                env.set_mode_hwmon(mode)
                return True, "ok"

            ctl = fans_mod.FanController(
                sysfs_root=env.sys,
                proc_root=env.proc,
                busy_fn=lambda: (busy_state["busy"], busy_state["detail"]),
                apply_fn=flaky_apply,
                log_fn=lambda _m, _s=None: None,
                status_path=root / "status.json",
                clock=clk,
                wall_clock=clk,
            )
            env.set_cpu_c(50.0)
            ctl.step()
            self.assertEqual(ctl.want, "stock")

            # Spike to 73 C; first apply('full') fails transiently
            clk.advance(2.0)
            env.set_cpu_c(73.0)
            s_fail = ctl.step()
            self.assertEqual(s_fail["target"], "full")
            self.assertFalse(s_fail["apply_ok"])
            self.assertEqual(ctl.want, "stock")

            # Next poll at 71 C (hysteresis band): must retry full rather than drop back to stock
            clk.advance(2.0)
            env.set_cpu_c(71.0)
            s_retry = ctl.step()
            self.assertEqual(s_retry["want"], "full")
            self.assertTrue(s_retry["apply_ok"])
            self.assertIn("hysteresis_temp_hold", s_retry["reasons"])

            # Simulate daemon restart (fresh controller, want=None) while hwmon is already full and cpu_c=66 C
            env.set_cpu_c(66.0)
            ctl2, applied2, _logs2 = self._make_controller(env, clk, busy_state, status_path=root / "status2.json")
            s_restart = ctl2.step()
            self.assertEqual(s_restart["want"], "full")
            self.assertIn("hysteresis_temp_hold", s_restart["reasons"])
            self.assertEqual(applied2, ["full"])

    def test_transient_load_spike_no_false_ec_alert_and_zombie_runner_ignored_and_env_float_finite(self) -> None:
        """P2-2, P2-3, Nit-1: brief <10 s load spike no EC alert; zombie Runner.Worker ignored; non-finite env float rejected."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(9500.0)
            busy_state = {"busy": False, "detail": "api running=0 leases=0 jobs=[]"}
            ctl, _applied, _logs = self._make_controller(env, clk, busy_state, status_path=root / "status.json")

            # Zombie Runner.Worker (state Z) must be ignored
            env.add_proc(7777, "Runner.Worker", [], stat_state="Z")
            # Brief loadavg >= 4.0 spike (< 10 s) while quiet + fan2=0 + dgpu=suspended + cool
            env.set_profile("quiet")
            env.set_fans_rpm(2000, 0)
            env.set_dgpu_power("suspended")
            env.set_cpu_c(48.0)
            env.set_load1(5.5)
            s0 = ctl.step()
            self.assertEqual(s0["sensors"]["runner_worker_pids"], [])
            self.assertEqual(s0["want"], "stock")
            self.assertEqual(s0["alerts"], [])

            # Non-finite _env_float values fall back to default
            old_val = os.environ.get("FANS_CPU_ENGAGE_C")
            try:
                for bad in ("nan", "inf", "-inf", "not-a-number"):
                    os.environ["FANS_CPU_ENGAGE_C"] = bad
                    self.assertEqual(fans_mod._env_float("FANS_CPU_ENGAGE_C", 72.0), 72.0)
            finally:
                if old_val is None:
                    os.environ.pop("FANS_CPU_ENGAGE_C", None)
                else:
                    os.environ["FANS_CPU_ENGAGE_C"] = old_val

    def test_stock_apply_failure_resets_cool_since_to_prevent_thrash(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(9800.0)
            busy_state = {"busy": False, "detail": "api running=0 leases=0 jobs=[]"}
            stock_calls: list[float] = []
            fail_stock = {"fail": True}

            def flaky_stock(mode: str) -> tuple[bool, str]:
                if mode == "stock":
                    stock_calls.append(clk())
                    if fail_stock["fail"]:
                        fail_stock["fail"] = False
                        return False, "transient stock error"
                env.set_mode_hwmon(mode)
                return True, "ok"

            ctl = fans_mod.FanController(
                sysfs_root=env.sys,
                proc_root=env.proc,
                busy_fn=lambda: (busy_state["busy"], busy_state["detail"]),
                apply_fn=flaky_stock,
                log_fn=lambda _m, _s=None: None,
                status_path=root / "status.json",
                clock=clk,
                wall_clock=clk,
            )
            env.set_cpu_c(76.0)
            self.assertEqual(ctl.step()["want"], "full")

            # Cool to 55 C and hold full release_hold_s (45 s) -> first stock apply fails and resets cool_since
            clk.advance(2.0)
            env.set_cpu_c(55.0)
            ctl.step()
            clk.advance(45.0)
            s_fail = ctl.step()
            self.assertEqual(s_fail["target"], "stock")
            self.assertFalse(s_fail["apply_ok"])
            self.assertEqual(len(stock_calls), 1)
            self.assertEqual(ctl.cool_since, clk())

            # 2 s and 44 s later must NOT retry stock; only after a full 45 s cooldown
            clk.advance(2.0)
            ctl.step()
            self.assertEqual(len(stock_calls), 1)
            clk.advance(42.0)
            ctl.step()
            self.assertEqual(len(stock_calls), 1)
            clk.advance(1.0)
            s_ok = ctl.step()
            self.assertEqual(s_ok["want"], "stock")
            self.assertTrue(s_ok["apply_ok"])
            self.assertEqual(len(stock_calls), 2)

    def test_stock_drift_retry_throttled_while_want_is_stock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            clk = FakeClock(9900.0)
            busy_state = {"busy": False, "detail": "api running=0 leases=0 jobs=[]"}
            stock_calls: list[float] = []
            full_calls: list[float] = []
            allow_stock_restore = {"ok": False}

            def stubborn_apply(mode: str) -> tuple[bool, str]:
                if mode == "stock":
                    stock_calls.append(clk())
                    if allow_stock_restore["ok"]:
                        env.set_mode_hwmon("stock")
                        return True, "ok"
                    return False, "stuck hwmon"
                full_calls.append(clk())
                env.set_mode_hwmon("full")
                return True, "ok"

            ctl = fans_mod.FanController(
                sysfs_root=env.sys,
                proc_root=env.proc,
                busy_fn=lambda: (busy_state["busy"], busy_state["detail"]),
                apply_fn=stubborn_apply,
                log_fn=lambda _m, _s=None: None,
                status_path=root / "status.json",
                clock=clk,
                wall_clock=clk,
            )
            env.set_cpu_c(48.0)
            allow_stock_restore["ok"] = True
            self.assertEqual(ctl.step()["want"], "stock")
            self.assertEqual(len(stock_calls), 1)

            allow_stock_restore["ok"] = False
            env.set_mode_hwmon("full")
            clk.advance(2.0)
            s_drift = ctl.step()
            self.assertTrue(s_drift["applied"])
            self.assertFalse(s_drift["apply_ok"])
            self.assertEqual(len(stock_calls), 2)

            clk.advance(2.0)
            s_throttled1 = ctl.step()
            self.assertFalse(s_throttled1["applied"])
            self.assertEqual(len(stock_calls), 2)

            clk.advance(40.0)
            s_throttled2 = ctl.step()
            self.assertFalse(s_throttled2["applied"])
            self.assertEqual(len(stock_calls), 2)

            allow_stock_restore["ok"] = True
            clk.advance(3.0)
            s_recover = ctl.step()
            self.assertTrue(s_recover["applied"])
            self.assertTrue(s_recover["apply_ok"])
            self.assertEqual(s_recover["readback"], "stock")
            self.assertEqual(len(stock_calls), 3)

            env.set_mode_hwmon("full")
            clk.advance(2.0)
            s_new_drift = ctl.step()
            self.assertTrue(s_new_drift["applied"])
            self.assertEqual(len(stock_calls), 4)

            allow_stock_restore["ok"] = False
            env.set_mode_hwmon("full")
            clk.advance(2.0)
            ctl.step()
            env.set_cpu_c(76.0)
            clk.advance(2.0)
            s_full = ctl.step()
            self.assertEqual(s_full["want"], "full")
            self.assertEqual(len(full_calls), 1)

    def test_load_thresholds_and_controller_validate_relations_and_signs(self) -> None:
        self.assertEqual(
            fans_mod.load_thresholds({}),
            (72.0, 60.0, 45.0, 4.0, 10.0, True),
        )
        self.assertEqual(
            fans_mod.load_thresholds(
                {
                    "FANS_CPU_ENGAGE_C": "65",
                    "FANS_CPU_RELEASE_C": "70",
                    "FANS_RELEASE_HOLD_S": "-5",
                    "FANS_LOAD_ENGAGE": "0",
                    "FANS_LOAD_SUSTAIN_S": "-1",
                    "FANS_RUNNER_WORKER_ENGAGE": "0",
                }
            ),
            (72.0, 60.0, 45.0, 4.0, 10.0, False),
        )
        self.assertEqual(
            fans_mod.load_thresholds({"FANS_CPU_ENGAGE_C": "60", "FANS_CPU_RELEASE_C": "60"})[:2],
            (72.0, 60.0),
        )
        self.assertEqual(
            fans_mod.load_thresholds({"FANS_LOAD_ENGAGE": "-2.5"})[3],
            4.0,
        )
        self.assertEqual(
            fans_mod.load_thresholds(
                {
                    "FANS_CPU_ENGAGE_C": "75",
                    "FANS_CPU_RELEASE_C": "62",
                    "FANS_RELEASE_HOLD_S": "0",
                    "FANS_LOAD_ENGAGE": "3.5",
                    "FANS_LOAD_SUSTAIN_S": "0",
                }
            ),
            (75.0, 62.0, 0.0, 3.5, 0.0, True),
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            for kwargs in (
                {"cpu_engage_c": 60.0, "cpu_release_c": 60.0},
                {"cpu_engage_c": 60.0, "cpu_release_c": 65.0},
                {"release_hold_s": -1.0},
                {"load_engage": 0.0},
                {"load_engage": -2.0},
                {"load_sustain_s": -0.1},
                {"renew_s": 0.0},
                {"cpu_engage_c": float("nan")},
                {"renew_s": float("inf")},
            ):
                with self.assertRaises(ValueError, msg=f"expected ValueError for {kwargs}"):
                    fans_mod.FanController(
                        sysfs_root=env.sys,
                        proc_root=env.proc,
                        busy_fn=lambda: (False, "idle"),
                        apply_fn=lambda _m: (True, "ok"),
                        log_fn=lambda _m, _s=None: None,
                        status_path=None,
                        **kwargs,
                    )


class TestRogThermalCapTemplateAndContracts(unittest.TestCase):
    def _run_cap(self, env_obj: FakeSensorsEnv, cfg_path: Path, *extra_args: str) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["ROG_THERMAL_CAP_CONFIG"] = str(cfg_path)
        env["ROG_THERMAL_CAP_SYSFS_ROOT"] = str(env_obj.sys)
        return subprocess.run(
            ["bash", str(ROG_CAP_SH), *extra_args],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_rog_thermal_cap_syntax_and_dry_run_makes_no_writes(self) -> None:
        subprocess.run(["bash", "-n", str(ROG_CAP_SH)], check=True, timeout=15)
        with tempfile.TemporaryDirectory() as td:
            env = FakeSensorsEnv(Path(td))
            env.set_profile("balanced")
            res = self._run_cap(env, ROG_CAP_TPL, "--dry-run")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("[dry-run] write performance ->", res.stdout)
            self.assertIn("[dry-run] write 0 ->", res.stdout)
            # Dry-run must NOT mutate fake sysfs
            self.assertEqual((env.sys / "firmware/acpi/platform_profile").read_text(encoding="utf-8").strip(), "balanced")
            self.assertEqual((env.sys / "devices/system/cpu/cpufreq/boost").read_text(encoding="utf-8").strip(), "1")

    def test_rog_thermal_cap_default_template_sets_performance_and_boost_zero_not_quiet(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = FakeSensorsEnv(Path(td))
            env.set_profile("quiet")
            res = self._run_cap(env, ROG_CAP_TPL)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual((env.sys / "firmware/acpi/platform_profile").read_text(encoding="utf-8").strip(), "performance")
            self.assertEqual((env.sys / "devices/system/cpu/cpufreq/boost").read_text(encoding="utf-8").strip(), "0")
            self.assertEqual(
                (env.sys / "class/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value")
                .read_text(encoding="utf-8")
                .strip(),
                "35",
            )
            self.assertEqual(
                (env.sys / "class/firmware-attributes/asus-armoury/attributes/ppt_pl2_sppt/current_value")
                .read_text(encoding="utf-8")
                .strip(),
                "45",
            )

    def test_rog_thermal_cap_preserve_does_not_clobber_active_profile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            env.set_profile("performance")
            cfg = root / "rog-thermal-cap"
            cfg.write_text("PPT_PL1=35\nPPT_PL2=45\nDISABLE_BOOST=1\nPLATFORM_PROFILE=preserve\n", encoding="utf-8")
            res = self._run_cap(env, cfg)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual((env.sys / "firmware/acpi/platform_profile").read_text(encoding="utf-8").strip(), "performance")
            self.assertEqual((env.sys / "devices/system/cpu/cpufreq/boost").read_text(encoding="utf-8").strip(), "0")

    def test_rog_thermal_cap_quiet_warns_and_invalid_config_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)
            env.set_profile("performance")

            # Explicit quiet emits clear EC-gate warning
            cfg_quiet = root / "quiet.cfg"
            cfg_quiet.write_text("PLATFORM_PROFILE=quiet\n", encoding="utf-8")
            rq = self._run_cap(env, cfg_quiet, "--dry-run")
            self.assertEqual(rq.returncode, 0, rq.stdout + rq.stderr)
            self.assertIn("EC-gates gpu_fan", rq.stderr)

            # Invalid profile fails closed (exit 2) without mutating sysfs
            cfg_bad = root / "bad.cfg"
            cfg_bad.write_text("PLATFORM_PROFILE=turbo-invalid\n", encoding="utf-8")
            rb = self._run_cap(env, cfg_bad)
            self.assertEqual(rb.returncode, 2)
            self.assertEqual((env.sys / "firmware/acpi/platform_profile").read_text(encoding="utf-8").strip(), "performance")

            # Out-of-range PPT fails closed (exit 2)
            cfg_ppt = root / "bad_ppt.cfg"
            cfg_ppt.write_text("PPT_PL1=999\n", encoding="utf-8")
            rp = self._run_cap(env, cfg_ppt)
            self.assertEqual(rp.returncode, 2)

            # Symlink config rejected fail-closed (exit 2)
            sym_cfg = root / "sym.cfg"
            sym_cfg.symlink_to(ROG_CAP_TPL)
            rs = self._run_cap(env, sym_cfg)
            self.assertEqual(rs.returncode, 2)

            # Dangling symlink config also rejected fail-closed (exit 2) (P1-3)
            dangling_cfg = root / "dangling.cfg"
            dangling_cfg.symlink_to(root / "nonexistent-target.cfg")
            rd = self._run_cap(env, dangling_cfg)
            self.assertEqual(rd.returncode, 2)

            # Non-writable sysfs path without --dry-run fails closed (exit 2) (P1-2)
            if os.geteuid() != 0:
                prof_path = env.sys / "firmware/acpi/platform_profile"
                prof_path.chmod(0o444)
                try:
                    rnw = self._run_cap(env, ROG_CAP_TPL)
                    self.assertEqual(rnw.returncode, 2)
                    self.assertIn("sudo", rnw.stderr)
                finally:
                    prof_path.chmod(0o644)

    def test_rog_thermal_cap_rejects_unknown_key_and_normalizes_leading_zero_ppt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = FakeSensorsEnv(root)

            # Unknown config key fails closed (exit 2)
            cfg_unk = root / "unknown.cfg"
            cfg_unk.write_text("PLATFROM_PROFILE=preserve\n", encoding="utf-8")
            ru = self._run_cap(env, cfg_unk, "--dry-run")
            self.assertEqual(ru.returncode, 2, ru.stdout + ru.stderr)
            self.assertIn("unknown config key 'PLATFROM_PROFILE'", ru.stderr)

            # Leading-zero valid PPT values normalize cleanly to base-10 (035 -> 35, 045 -> 45)
            cfg_lz = root / "leading_zero.cfg"
            cfg_lz.write_text("PPT_PL1=035\nPPT_PL2=045\n", encoding="utf-8")
            rlz = self._run_cap(env, cfg_lz)
            self.assertEqual(rlz.returncode, 0, rlz.stdout + rlz.stderr)
            self.assertEqual(
                (env.sys / "class/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value")
                .read_text(encoding="utf-8")
                .strip(),
                "35",
            )
            self.assertEqual(
                (env.sys / "class/firmware-attributes/asus-armoury/attributes/ppt_pl2_sppt/current_value")
                .read_text(encoding="utf-8")
                .strip(),
                "45",
            )

            # Leading-zero out-of-range PPT values (008, 009) fail closed without octal error
            for bad_val in ("008", "009"):
                cfg_bad_lz = root / f"bad_lz_{bad_val}.cfg"
                cfg_bad_lz.write_text(f"PPT_PL1={bad_val}\n", encoding="utf-8")
                rblz = self._run_cap(env, cfg_bad_lz, "--dry-run")
                self.assertEqual(rblz.returncode, 2, f"{bad_val}: {rblz.stdout}{rblz.stderr}")
                self.assertIn("out of safe range", rblz.stderr)

    def test_rog_thermal_cap_writes_platform_profile_before_ppt_caps(self) -> None:
        """P1-2: platform_profile must be written before boost and PPT SPL/SPPT so EC does not clobber caps."""
        with tempfile.TemporaryDirectory() as td:
            env = FakeSensorsEnv(Path(td))
            res = self._run_cap(env, ROG_CAP_TPL, "--dry-run")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            lines = [ln for ln in res.stdout.splitlines() if ln.startswith("[dry-run] write ")]
            self.assertGreaterEqual(len(lines), 4, lines)
            self.assertIn("platform_profile", lines[0])
            self.assertIn("cpufreq/boost", lines[1])
            self.assertIn("ppt_pl1_spl", lines[2])
            self.assertIn("ppt_pl2_sppt", lines[3])

    def test_brand_neutral_lock_and_owner_dry_run_snippet_preserved(self) -> None:
        brand = json.loads(BRAND_JSON.read_text(encoding="utf-8"))
        self.assertEqual(brand.get("brandName"), "Example Studio")
        manifest = json.loads(BRAND_MANIFEST.read_text(encoding="utf-8"))
        self.assertIs(manifest.get("rerender_locked_episodes"), False)
        spec_txt = DETAILED_SPEC.read_text(encoding="utf-8")
        self.assertIn("rog-thermal-cap.sh --dry-run", spec_txt)
        self.assertIn("/etc/default/rog-thermal-cap", spec_txt)
        self.assertIn("PLATFORM_PROFILE", spec_txt)


if __name__ == "__main__":
    unittest.main()
