#!/usr/bin/env python3
"""Rejected render variants are deleted and scratch stays off the root disk."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))
import render_scratch as rs  # noqa: E402


class TestRenderScratch(unittest.TestCase):
    def test_reject_four_of_five_and_refuse_low_floor(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            scratch = ep / "work" / "scratch"
            scratch.mkdir(parents=True)
            paths = []
            for i in range(5):
                p = scratch / f"v{i}.mkv"
                p.write_bytes(b"variant" + bytes([i]))
                rs.record_variant(ep, p, job=f"job{i}", status="undecided")
                paths.append(p)
            for p in paths[:4]:
                rs.decide(ep, p, "rejected")
            rs.decide(ep, paths[4], "accepted")
            left = sorted(x.name for x in scratch.glob("*.mkv"))
            self.assertEqual(left, ["v4.mkv"])
            self.assertTrue(rs.ledger_path(ep).is_file())
            old = os.environ.pop("CHAOSCUT_ALLOW_CPU_TESTS", None)
            try:
                with mock.patch.object(rs, "free_bytes", return_value=1024):
                    with self.assertRaises(SystemExit):
                        rs.guard(ep, scratch, estimate_bytes=100)
            finally:
                if old is not None:
                    os.environ["CHAOSCUT_ALLOW_CPU_TESTS"] = old
            job = scratch / "jobdir"
            job.mkdir()
            (job / "partial.mkv").write_bytes(b"x")
            rs.sweep_job(job)
            self.assertFalse(job.exists())

    def test_render_short_refuses_tmp_scratch_after_swangle_opt_in(self) -> None:
        script = ROOT / "skills/remotion-vertical-short/scripts/render_short.sh"
        with tempfile.TemporaryDirectory() as td:
            episode = Path(td)
            (episode / "remotion").mkdir()
            env = os.environ.copy()
            env["CHAOSCUT_ALLOW_CPU_TESTS"] = "0"
            env["TMPDIR"] = str(episode / "scratch")
            proc = subprocess.run(
                [
                    "bash", str(script), "--allow-swangle",
                    "--remotion-dir", str(episode / "remotion"),
                    "Short", str(episode / "raw.mp4"), str(episode / "final.mp4"), str(episode / "rep.txt"),
                ],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("root-disk scratch", proc.stderr)

    def test_default_scratch_refuses_tmp_outside_cpu_tests(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            old = os.environ.get("CHAOSCUT_SCRATCH_DIR")
            allow = os.environ.get("CHAOSCUT_ALLOW_CPU_TESTS")
            try:
                os.environ["CHAOSCUT_SCRATCH_DIR"] = "/tmp/chaoscut-scratch-test"
                os.environ.pop("CHAOSCUT_ALLOW_CPU_TESTS", None)
                with self.assertRaises(SystemExit):
                    rs.default_scratch_dir(ep)
            finally:
                if old is None:
                    os.environ.pop("CHAOSCUT_SCRATCH_DIR", None)
                else:
                    os.environ["CHAOSCUT_SCRATCH_DIR"] = old
                if allow is None:
                    os.environ.pop("CHAOSCUT_ALLOW_CPU_TESTS", None)
                else:
                    os.environ["CHAOSCUT_ALLOW_CPU_TESTS"] = allow


if __name__ == "__main__":
    unittest.main()
