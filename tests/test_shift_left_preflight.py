#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for shift_left_preflight.py and CI workflow shift-left ordering."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
import shift_left_preflight as preflight  # noqa: E402


class TestShiftLeftPreflight(unittest.TestCase):
    def test_preflight_passes_cleanly_on_repo(self) -> None:
        errors = preflight.run_preflight()
        self.assertEqual(errors, [], f"Shift-left preflight errors: {errors}")

    def test_ci_workflow_runs_shift_left_gates_first_with_concurrency(self) -> None:
        ci = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
        self.assertTrue(ci["concurrency"]["cancel-in-progress"])
        jobs = ci["jobs"]
        self.assertIn("shift-left-gates", jobs)
        self.assertIn("shift-left-gates", jobs["cpu-tests"]["needs"])
        self.assertIn("shift-left-gates", jobs["setup-doctor"]["needs"])

    def test_preflight_regexes_cover_cli_flags_and_reverse_token_order(self) -> None:
        for bad_crf in ("--crf 19", "--crf=19", "-crf 19", "CRF 19"):
            self.assertRegex(bad_crf, preflight.CRF19_RE)
        for bad_realesr in (
            "realesr-general-x4v3 -dn 0.35 at 38% zero-mean high-pass blend",
            "Blend 38% zero-mean high-pass Real-ESRGAN (realesr-general-x4v3 -dn 0.35)",
            "lower-face pore residual via realesr-general-x4v3",
        ):
            self.assertRegex(bad_realesr, preflight.REALESRGAN_FACE_RE)

    def test_preflight_catches_readme_missing_test_entry(self) -> None:
        fake_test = REPO_ROOT / "tests/test_temp_unlisted_preflight_probe.py"
        fake_test.write_text("# temp probe\n", encoding="utf-8")
        try:
            errors = preflight.run_preflight()
            self.assertTrue(
                any("test_temp_unlisted_preflight_probe.py" in e for e in errors),
                f"Expected missing README entry error, got: {errors}",
            )
        finally:
            fake_test.unlink(missing_ok=True)

    def test_preflight_flags_unguarded_subprocess_and_allows_timeout_or_exempt(self) -> None:
        bad = (
            "import subprocess\n"
            "import subprocess as sp\n"
            "from subprocess import run as srun\n"
            "subprocess.run(['echo', 'hi'])\n"
            "subprocess.check_output(['echo', 'x'], timeout=None)\n"
            "sp.run(['echo', 'alias'])\n"
            "srun(['echo', 'direct'])\n"
            "subprocess.run(['echo', '# timeout-exempt: fake-in-string'])\n"
            "subprocess.run(['echo', 'empty-reason'])  # timeout-exempt:\n"
        )
        errs = preflight.audit_subprocess_timeouts_in_text(bad, "fake.py")
        self.assertEqual(len(errs), 6, f"Expected 6 violations, got: {errs}")
        ok = (
            "import subprocess\n"
            "subprocess.run(['echo', 'hi'], timeout=5)\n"
            "subprocess.check_call(['echo', 'x'])  # timeout-exempt: interactive\n"
        )
        self.assertEqual(preflight.audit_subprocess_timeouts_in_text(ok, "fake.py"), [])

    def test_gdrive_oauth_error_handles_non_dict_json(self) -> None:
        import io
        import urllib.error
        import gdrive_episode_lifecycle as gl
        for body in (b"[]", b"null", b'"plain-err"', b"123"):
            exc = urllib.error.HTTPError("https://example.invalid", 400, "Bad Request", {}, io.BytesIO(body))
            self.assertEqual(gl._extract_oauth_http_error(exc), body.decode("utf-8"))
        exc_null = urllib.error.HTTPError("https://example.invalid", 400, "Bad Request", {}, io.BytesIO(b'{"error": null}'))
        self.assertEqual(gl._extract_oauth_http_error(exc_null), '{"error": null}')

    def test_episode_dag_rejects_bad_timeout_env_and_fails_closed_on_gpusched_timeout(self) -> None:
        import os
        import subprocess
        import tempfile
        from unittest import mock
        import episode_dag_runner as edr
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            raw = root / "take.mp4"
            raw.write_bytes(b"fake")
            pack = root / "pack"
            pack.mkdir()
            lock = root / "queue.lock"
            with mock.patch.object(edr.pack_validator, "validate_pack", return_value={"ok": True, "error_count": 0, "errors": [], "warnings": []}), \
                 mock.patch.object(edr, "build_dag_spec", return_value={"stages": [], "deliverables": {"finalMp4": str(root / "out.mp4")}}), \
                 mock.patch.object(edr, "_stage_pack_into_workdir", return_value=pack), \
                 mock.patch.object(edr.shutil, "which", return_value="/usr/bin/gpusched"):
                with mock.patch.dict(os.environ, {"GPUSCHED_ACQUIRE_TIMEOUT_S": "not-an-int"}, clear=False):
                    with self.assertRaises(ValueError):
                        edr.run_episode_pack(pack, root / "w1", episode_slug="t", raw_take=raw, lock_path=lock, dry_run=False, skip_workstation_preflight=True)
                with mock.patch.dict(os.environ, {"GPUSCHED_ACQUIRE_TIMEOUT_S": "0"}, clear=False):
                    with self.assertRaises(ValueError):
                        edr.run_episode_pack(pack, root / "w2", episode_slug="t", raw_take=raw, lock_path=lock, dry_run=False, skip_workstation_preflight=True)

                def _fake_run(cmd, **kw):
                    if cmd[0] == "systemctl":
                        return subprocess.CompletedProcess(cmd, 0, stdout="active\n", stderr="")
                    raise subprocess.TimeoutExpired(cmd=cmd, timeout=kw.get("timeout", 1))

                with mock.patch.dict(os.environ, {"GPUSCHED_ACQUIRE_TIMEOUT_S": "7"}, clear=False), \
                     mock.patch.object(edr.subprocess, "run", side_effect=_fake_run):
                    with self.assertRaisesRegex(RuntimeError, "refusing to run unleased"):
                        edr.run_episode_pack(pack, root / "w3", episode_slug="t", raw_take=raw, lock_path=lock, dry_run=False, skip_workstation_preflight=True)

    def test_release_gpusched_lease_raises_on_clean_exit_and_never_masks_active_exc(self) -> None:
        import contextlib
        import subprocess
        from unittest import mock
        import episode_dag_runner as edr
        with mock.patch.object(edr.subprocess, "run", side_effect=subprocess.TimeoutExpired(cmd=["gpusched", "release", "l1"], timeout=30)):
            with self.assertRaisesRegex(RuntimeError, "gpusched_release_failed"):
                with contextlib.ExitStack() as st:
                    st.push(lambda et, _e, _tb: edr._release_gpusched_lease("/usr/bin/gpusched", "l1", et))
            with self.assertRaisesRegex(ValueError, "body boom"):
                with contextlib.ExitStack() as st:
                    st.push(lambda et, _e, _tb: edr._release_gpusched_lease("/usr/bin/gpusched", "l1", et))
                    raise ValueError("body boom")
        with mock.patch.object(edr.subprocess, "run", return_value=subprocess.CompletedProcess(["gpusched"], 1, stdout="", stderr="orphan")):
            with self.assertRaisesRegex(RuntimeError, "gpusched_release_failed"):
                with contextlib.ExitStack() as st:
                    st.push(lambda et, _e, _tb: edr._release_gpusched_lease("/usr/bin/gpusched", "l2", et))

    def test_episode_dag_lock_nofollow_bgm_parts_and_acquire_fail_closed(self) -> None:
        import subprocess
        import tempfile
        from unittest import mock
        import episode_dag_runner as edr

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real_lock = root / "real.lock"
            real_lock.write_text("", encoding="utf-8")
            sym_lock = root / "sym.lock"
            sym_lock.symlink_to(real_lock)
            with self.assertRaises(OSError):
                with edr.EpisodeQueueLock(lock_path=sym_lock, non_blocking=True):
                    pass

            audio_dir = root / "audio"
            audio_dir.mkdir()
            good = audio_dir / "bed.wav"
            good.write_bytes(b"ok")
            (audio_dir / "incomplete.part.wav").write_bytes(b"partial")
            (audio_dir / "raw.part").write_bytes(b"partial")
            (audio_dir / "sym.wav").symlink_to(good)
            self.assertEqual(edr._discover_bgm_candidates(audio_dir), [good])

            raw = root / "take.mp4"
            raw.write_bytes(b"fake")
            pack = root / "pack"
            pack.mkdir()
            lock = root / "queue.lock"
            with mock.patch.object(edr.pack_validator, "validate_pack", return_value={"ok": True, "error_count": 0, "errors": [], "warnings": []}), \
                 mock.patch.object(edr, "build_dag_spec", return_value={"stages": [], "deliverables": {"finalMp4": str(root / "out.mp4")}}), \
                 mock.patch.object(edr, "_stage_pack_into_workdir", return_value=pack), \
                 mock.patch.object(edr.shutil, "which", return_value="/usr/bin/gpusched"):
                for fake_acq in (
                    subprocess.CompletedProcess(["gpusched"], 0, stdout="{not-json\n", stderr=""),
                    subprocess.CompletedProcess(["gpusched"], 1, stdout="", stderr="busy"),
                    subprocess.CompletedProcess(["gpusched"], 0, stdout='{"lease_id": ""}\n', stderr=""),
                ):
                    def _fake_run(cmd, _acq=fake_acq, **kw):
                        if cmd[0] == "systemctl":
                            return subprocess.CompletedProcess(cmd, 0, stdout="active\n", stderr="")
                        return _acq

                    with mock.patch.object(edr.subprocess, "run", side_effect=_fake_run):
                        with self.assertRaisesRegex(RuntimeError, "refusing to run unleased"):
                            edr.run_episode_pack(
                                pack, root / "w_bad", episode_slug="t", raw_take=raw,
                                lock_path=lock, dry_run=False, skip_workstation_preflight=True,
                            )

                # systemctl probe OSError must log structured warning (never silent swallow) and not crash non-systemd host
                import io
                import contextlib
                stderr_buf = io.StringIO()
                with mock.patch.object(edr.subprocess, "run", side_effect=FileNotFoundError("no systemctl")), \
                     mock.patch.object(edr, "_run_episode_pack_body", return_value={"ok": True}), \
                     contextlib.redirect_stderr(stderr_buf):
                    res = edr.run_episode_pack(
                        pack, root / "w_nosys", episode_slug="t", raw_take=raw,
                        lock_path=lock, dry_run=False, skip_workstation_preflight=True,
                    )
                self.assertTrue(res["ok"])
                self.assertIn("gpuwatch_probe_failed", stderr_buf.getvalue())

                # systemctl rc=1 (D-Bus/session error, distinct from inactive=3 / not-found=4) must warn
                stderr_rc1 = io.StringIO()
                with mock.patch.object(edr.subprocess, "run", return_value=subprocess.CompletedProcess(["systemctl"], 1, stdout="", stderr="dbus err")), \
                     mock.patch.object(edr, "_run_episode_pack_body", return_value={"ok": True}), \
                     contextlib.redirect_stderr(stderr_rc1):
                    res2 = edr.run_episode_pack(
                        pack, root / "w_rc1", episode_slug="t", raw_take=raw,
                        lock_path=lock, dry_run=False, skip_workstation_preflight=True,
                    )
                self.assertTrue(res2["ok"])
                self.assertIn("gpuwatch_probe_error", stderr_rc1.getvalue())


if __name__ == "__main__":
    unittest.main()
