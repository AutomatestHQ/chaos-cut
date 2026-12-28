#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for provider-neutral stage contract (#57) and launch storyboard template (#56)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
import stage_contract  # noqa: E402

LQA_PATH = REPO_ROOT / "skills/video-qa-gate/scripts/launch_video_qa.py"
spec = importlib.util.spec_from_file_location("launch_video_qa", LQA_PATH)
lqa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lqa)

TMPL = REPO_ROOT / "shared/templates/automatest-launch-video"


class TestStageContract57(unittest.TestCase):
    def setUp(self) -> None:
        base = REPO_ROOT / ".chaos-engine-state" / "logs"
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="stage-contract-test-", dir=base))

    def tearDown(self) -> None:
        if self.tmp.exists():
            shutil.rmtree(self.tmp)

    def test_hash_stamp_skips_unchanged_and_reruns_on_input_change(self) -> None:
        ep = self.tmp / "ep1"
        ep.mkdir()
        inp = ep / "input.txt"
        out = ep / "out.txt"
        inp.write_text("v1\n", encoding="utf-8")
        runs = []

        def _work() -> None:
            runs.append(1)
            out.write_text(inp.read_text(encoding="utf-8").upper(), encoding="utf-8")

        r1 = stage_contract.run_stage(
            episode_dir=ep, stage="S3", capability="cpu",
            inputs=[inp], outputs=[out], action=_work, host_class="host-A",
        )
        self.assertFalse(r1["skipped"])
        self.assertEqual(len(runs), 1)
        stamp_path = ep / "stages/S3.done.json"
        self.assertTrue(stamp_path.is_file())
        stamp = json.loads(stamp_path.read_text(encoding="utf-8"))
        self.assertEqual(stamp["capability"], "cpu")
        self.assertEqual(stamp["host_class"], "host-A")
        self.assertRegex(stamp["started_at"], r"[+-]\d\d:\d\d$|Z$")
        self.assertIn("input.txt", stamp["inputs"])
        self.assertIn("out.txt", stamp["outputs"])

        # Re-run on another host with identical inputs skips without running action
        r2 = stage_contract.run_stage(
            episode_dir=ep, stage="S3", capability="cpu",
            inputs=[inp], outputs=[out], action=_work, host_class="host-B",
        )
        self.assertTrue(r2["skipped"])
        self.assertEqual(len(runs), 1)

        # Input change forces re-run and produces deterministic identical hash on second host
        inp.write_text("v2\n", encoding="utf-8")
        r3 = stage_contract.run_stage(
            episode_dir=ep, stage="S3", capability="cpu",
            inputs=[inp], outputs=[out], action=_work, host_class="host-B",
        )
        self.assertFalse(r3["skipped"])
        self.assertEqual(len(runs), 2)

        # Clean cross-host rerun in fresh folder matches output hash byte-for-byte
        ep2 = self.tmp / "ep2"
        ep2.mkdir()
        inp2 = ep2 / "input.txt"
        out2 = ep2 / "out.txt"
        inp2.write_text("v2\n", encoding="utf-8")
        r4 = stage_contract.run_stage(
            episode_dir=ep2, stage="S3", capability="cpu",
            inputs=[inp2], outputs=[out2],
            action=lambda: out2.write_text(inp2.read_text(encoding="utf-8").upper(), encoding="utf-8"),
            host_class="host-C",
        )
        self.assertEqual(r3["stamp"]["outputs"]["out.txt"], r4["stamp"]["outputs"]["out.txt"])

    def test_invalid_capability_rejected(self) -> None:
        ep = self.tmp / "ep_bad"
        ep.mkdir()
        inp = ep / "a.txt"
        inp.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            stage_contract.run_stage(
                episode_dir=ep, stage="S1", capability="workstation-only",
                inputs=[inp], outputs=[ep / "b.txt"], action=lambda: None,
            )

    def test_deterministic_30s_chunks_and_local_profile(self) -> None:
        p1 = stage_contract.plan_chunks(95.0, fps=60, chunk_s=30.0, concurrency=4, seed=77)
        p2 = stage_contract.plan_chunks(95.0, fps=60, chunk_s=30.0, concurrency=4, seed=77)
        self.assertEqual(p1, p2)
        self.assertEqual(len(p1["chunks"]), 4)
        self.assertEqual(p1["chunks"][0]["start_frame"], 0)
        self.assertEqual(p1["chunks"][0]["end_frame"], 1800)
        self.assertEqual(p1["chunks"][-1]["end_frame"], 5700)
        self.assertEqual(p1["concurrency"], 4)

        prof = stage_contract.load_local_profile(TMPL / "profile.local.example.yaml")
        self.assertIn("host_class", prof)

    def test_hygiene_gate_fails_on_drive_id_home_path_and_local_profile(self) -> None:
        bad_dir = self.tmp / "bad_repo"
        bad_dir.mkdir()
        (bad_dir / "profile.local.yaml").write_text("host_class: x\n", encoding="utf-8")
        (bad_dir / "leak.py").write_text(
            "DRIVE_FOLDER_ID = '" + "1ABCDEFGHIJ" + "KLMNOPQRSTUVWXYZ999'\n"
            + f"PATH = {'/' + 'home/alice/x'}\n",
            encoding="utf-8",
        )
        hits = stage_contract.check_tracked_hygiene(
            [bad_dir / "profile.local.yaml", bad_dir / "leak.py"], bad_dir
        )
        self.assertGreaterEqual(len(hits), 3, hits)

    def test_launch_template_example_storyboard_and_run_stage_sh(self) -> None:
        sb = yaml.safe_load((TMPL / "storyboard.example.yaml").read_text(encoding="utf-8"))
        res = lqa.check_storyboard_pacing(sb)
        self.assertTrue(res["ok"], res)
        ep = self.tmp / "ep_cli"
        ep.mkdir()
        inp = ep / "in.txt"
        out = ep / "out.txt"
        inp.write_text("hello", encoding="utf-8")
        p = subprocess.run(
            [
                "bash", str(TMPL / "run_stage.sh"),
                "--episode", str(ep), "--stage", "S1", "--capability", "cpu",
                "--input", str(inp), "--output", str(out),
                "--cmd", f"cp {inp} {out}",
            ],
            capture_output=True, text=True,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((ep / "stages/S1.done.json").is_file())


if __name__ == "__main__":
    unittest.main()
