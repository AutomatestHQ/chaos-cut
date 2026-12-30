# SPDX-License-Identifier: Apache-2.0
"""Unit tests for multimodal_render_trajectory_and_eval_judge (Wave FAG #140)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "shared", "scripts"))
import house_standards  # noqa: E402
import multimodal_render_trajectory_and_eval_judge as mod  # noqa: E402


class TestMultimodalRenderTrajectoryAndEvalJudge(unittest.TestCase):
    def test_vram_cap_matches_house_standards(self) -> None:
        self.assertEqual(mod.ROG_VRAM_CAP_MIB, house_standards.vram_limits()["guard_mib"])

    def test_valid_render_tree_preserves_unknown_cost(self) -> None:
        spans = [
            mod.RenderSpan("ep01", st, "OK", 1200, 3900, "#4ADE32", None, "unknown")
            for st in mod.REQUIRED_STAGES
        ]
        res = mod.judge_render_span_tree(spans)
        self.assertEqual(res["verdict"], "PASS")
        self.assertEqual(res["cost_kind"], "unknown")
        self.assertIsNone(res["total_cost_usd"])
        self.assertLessEqual(res["peak_vram_mib"], mod.ROG_VRAM_CAP_MIB)

    def test_known_costs_summed_and_mixed_or_missing_fail_closed(self) -> None:
        spans = [
            mod.RenderSpan("ep01", st, "OK", 500, 2000, "#4ADE32", 0.01, "known")
            for st in mod.REQUIRED_STAGES
        ]
        res = mod.judge_render_span_tree(spans)
        self.assertEqual(res["verdict"], "PASS")
        self.assertEqual(res["cost_kind"], "known")
        self.assertAlmostEqual(res["total_cost_usd"], 0.05)

        empty_res = mod.judge_render_span_tree([])
        self.assertEqual(empty_res["verdict"], "FAIL")
        self.assertIn("empty_span_tree", empty_res["reasons"])

        mixed = list(spans)
        mixed[0] = mod.RenderSpan("ep99", mod.REQUIRED_STAGES[0], "OK", 500, 2000, "#4ADE32", 0.01, "known")
        mixed_res = mod.judge_render_span_tree(mixed)
        self.assertEqual(mixed_res["verdict"], "FAIL")
        self.assertIn("mixed_episode_ids", mixed_res["reasons"])

    def test_vram_cap_and_legacy_blue_rejected(self) -> None:
        spans = [
            mod.RenderSpan(
                "ep02",
                st,
                "OK",
                900,
                4800 if st == "matting_4zone" else 2000,
                ("#" + "005596") if st == "remotion_captions" else "#3C8527",
            )
            for st in mod.REQUIRED_STAGES
        ]
        res = mod.judge_render_span_tree(spans)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertTrue(any("vram_exceeded:matting_4zone" in r for r in res["reasons"]))
        self.assertTrue(any("legacy_blue_forbidden:remotion_captions" in r for r in res["reasons"]))

    def test_nan_bool_vram_duration_empty_episode_and_bad_cost_rejected(self) -> None:
        nan_spans = [
            mod.RenderSpan("", st, "OK", float("nan") if st == "ingest" else 500, float("nan") if st == "matting_4zone" else 2000, "#4ADE32", -1.0 if st == "lufs_master" else None, "known" if st == "lufs_master" else "unknown")  # type: ignore[arg-type]
            for st in mod.REQUIRED_STAGES
        ]
        res = mod.judge_render_span_tree(nan_spans)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertIn("empty_episode_id", res["reasons"])
        self.assertIn("invalid_duration:ingest", res["reasons"])
        self.assertIn("invalid_vram:matting_4zone", res["reasons"])
        self.assertIn("invalid_cost:lufs_master", res["reasons"])

        script = Path(__file__).resolve().parents[1] / "shared/scripts/multimodal_render_trajectory_and_eval_judge.py"
        bad_cli = subprocess.run(
            [sys.executable, str(script), "--spans-json", '[{"episode_id":"e1","stage":"ingest","status":"OK","duration_ms":1,"vram_peak_mib":NaN}]'],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad_cli.returncode, 2)

        bare_str_cli = subprocess.run(
            [sys.executable, str(script), "--diff-json", '{"baseline_stages":"ingest","candidate_stages":"ingest"}'],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bare_str_cli.returncode, 2)
        with self.assertRaises(ValueError):
            mod.diff_stage_trajectories_lcs("ingest", ["ingest"])  # type: ignore[arg-type]

    def test_lcs_trajectory_diff_preserves_multiplicity(self) -> None:
        diff = mod.diff_stage_trajectories_lcs(
            ["ingest", "dereverb_df3", "matting_4zone", "lufs_master"],
            ["ingest", "dereverb_df3", "remotion_captions", "lufs_master"],
        )
        self.assertEqual(diff["lcs_length"], 3)
        self.assertEqual(diff["added_stages"], ["remotion_captions"])
        self.assertEqual(diff["removed_stages"], ["matting_4zone"])

        dup_diff = mod.diff_stage_trajectories_lcs(
            ["ingest", "lufs_master"],
            ["ingest", "ingest", "lufs_master"],
        )
        self.assertEqual(dup_diff["lcs_length"], 2)
        self.assertEqual(dup_diff["added_stages"], ["ingest"])
        self.assertEqual(dup_diff["removed_stages"], [])

    def test_cli_eval_roundtrip(self) -> None:
        script = Path(__file__).resolve().parents[1] / "shared/scripts/multimodal_render_trajectory_and_eval_judge.py"
        spans = [
            {
                "episode_id": "demo01",
                "stage": st,
                "status": "OK",
                "duration_ms": 800,
                "vram_peak_mib": 3200,
                "accent_hex": "#4ADE32",
            }
            for st in mod.REQUIRED_STAGES
        ]
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--spans-json",
                json.dumps(spans),
                "--diff-json",
                json.dumps({"baseline_stages": ["ingest", "lufs_master"], "candidate_stages": ["ingest", "lufs_master"]}),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["judge"]["verdict"], "PASS")
        self.assertEqual(out["diff"]["similarity"], 1.0)


if __name__ == "__main__":
    unittest.main()
