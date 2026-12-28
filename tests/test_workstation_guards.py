"""Tests for workstation hygiene and fail-closed preflight guards (E8, E9, S11, S12)."""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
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

    def test_s12_workstation_preflight_fails_closed_when_gpuwatch_inactive_on_workstation(self) -> None:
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

    def test_fans_during_jobs_dmi_allowlist_fail_closed(self) -> None:
        script_path = REPO_ROOT / "skills/workstation-fan-control/scripts/fans-during-jobs"
        subprocess.run(["bash", "-n", str(script_path)], check=True)
        src = script_path.read_text(encoding="utf-8")
        self.assertIn("ALLOW_FILE=/etc/fans-during-jobs/product.allow", src)
        self.assertIn('verify_dmi_allowlist "$ALLOW_FILE" "$DMI_PRODUCT_FILE"', src)
        m = re.search(r"verify_dmi_allowlist\(\)\{.*?\n\}", src, re.S)
        self.assertIsNotNone(m, "verify_dmi_allowlist() helper missing from fans-during-jobs")
        fn_def = m.group(0)

        def run_check(allow: Path, dmi: Path) -> subprocess.CompletedProcess[str]:
            cmd = f'say(){{ echo "fans-during-jobs: $*"; }}\n{fn_def}\nverify_dmi_allowlist "$1" "$2"\n'
            return subprocess.run(["bash", "-c", cmd, "_", str(allow), str(dmi)], capture_output=True, text=True)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dmi = root / "product_name"
            dmi.write_text("TestWorkstation-14\n", encoding="utf-8")
            allow_dir = root / "etc"
            allow_dir.mkdir()
            allow = allow_dir / "product.allow"

            # 1. Missing allowlist -> exit 2 naming path
            r = run_check(allow, dmi)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn(str(allow), r.stdout)

            # 2. Symlink allowlist -> exit 2
            real_target = root / "real.allow"
            real_target.write_text("TestWorkstation-14\n", encoding="utf-8")
            allow.symlink_to(real_target)
            r = run_check(allow, dmi)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            allow.unlink()

            # 3. Symlink parent dir -> exit 2
            sym_dir = root / "etc-link"
            sym_dir.symlink_to(allow_dir)
            allow.write_text("TestWorkstation-14\n", encoding="utf-8")
            r = run_check(sym_dir / "product.allow", dmi)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

            # 4. Empty / comment-only allowlist -> exit 2
            allow.write_text("# comment only\n   \n", encoding="utf-8")
            r = run_check(allow, dmi)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

            # 5. Substring-only or mismatched product -> exit 2
            allow.write_text("TestWorkstation\nOtherModel\n", encoding="utf-8")
            r = run_check(allow, dmi)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

            # 6. Empty DMI product_name -> exit 2
            empty_dmi = root / "empty_dmi"
            empty_dmi.write_text("   \n", encoding="utf-8")
            allow.write_text("TestWorkstation-14\n", encoding="utf-8")
            r = run_check(allow, empty_dmi)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

            # 7. Exact match (with comments and surrounding whitespace) -> exit 0
            allow.write_text("# verified host\n  TestWorkstation-14  \n", encoding="utf-8")
            r = run_check(allow, dmi)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
