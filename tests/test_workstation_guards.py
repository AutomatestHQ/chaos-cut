"""Tests for workstation hygiene and fail-closed preflight guards (E8, E9, S11, S12)."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


workstation_preflight = _load("workstation_preflight_wg", "shared/scripts/workstation_preflight.py")
if str(REPO_ROOT / "skills/gpu-watch/scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "skills/gpu-watch/scripts"))
from gpuwatch import jobqueue  # noqa: E402


class TestWorkstationGuards(unittest.TestCase):
    def test_e9_jobqueue_env_keep_preserves_dbus_and_xdg_runtime(self) -> None:
        self.assertIn("DBUS_SESSION_BUS_ADDRESS", jobqueue.ENV_KEEP)
        self.assertIn("XDG_RUNTIME_DIR", jobqueue.ENV_KEEP)

    def test_s12_workstation_preflight_fails_closed_when_gpuwatch_inactive_on_rog(self) -> None:
        r = workstation_preflight.check_workstation_preflight(
            mock={
                "is_workstation_host": True,
                "throttle_thermal_policy": 0,
                "power_profile": "power-saver",
                "gpuwatch_service_active": False,
                "fans_during_jobs_active": True,
                "in_gpusched_job": True,
            },
            which=lambda _: None,
        )
        self.assertFalse(r["ok"])
        self.assertTrue(any("gpuwatch.service is not active" in e for e in r["errors"]), r["errors"])

    def test_e8_workstation_preflight_rejects_ntfs_tmpdir_and_allows_ext4(self) -> None:
        base = {
            "is_workstation_host": True,
            "throttle_thermal_policy": 0,
            "power_profile": "power-saver",
            "gpuwatch_service_active": True,
            "gpuwatch_doctor_ok": True,
            "gpusched_action": "run",
            "fans_during_jobs_active": True,
            "in_gpusched_job": True,
        }
        r_ntfs = workstation_preflight.check_workstation_preflight(
            mock={**base, "tmpdir": "/mnt/win/tmp", "tmpdir_fstype": "fuseblk"},
            which=lambda _: None,
        )
        self.assertFalse(r_ntfs["ok"])
        self.assertTrue(any("non-POSIX filesystem" in e for e in r_ntfs["errors"]), r_ntfs["errors"])

        r_ext4 = workstation_preflight.check_workstation_preflight(
            mock={**base, "tmpdir": "/tmp", "tmpdir_fstype": "ext4"},
            which=lambda _: None,
        )
        self.assertTrue(r_ext4["ok"], r_ext4)

    def test_s11_check_env_warns_loudly_when_workstation_preflight_skipped(self) -> None:
        env = dict(os.environ)
        env["SKIP_WORKSTATION_PREFLIGHT"] = "1"
        p = subprocess.run(
            ["bash", str(REPO_ROOT / "skills/brand-video-pipeline/scripts/check_env.sh"), str(REPO_ROOT)],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertIn("NON-DELIVERABLE", p.stderr)
        self.assertIn("SKIP_WORKSTATION_PREFLIGHT", p.stderr)


if __name__ == "__main__":
    unittest.main()
