# SPDX-License-Identifier: Apache-2.0
"""Unit tests for shotcraft_segment_cache_and_nle_draft_exporter (VSC-CUT-E1)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import shotcraft_segment_cache_and_nle_draft_exporter as mod  # noqa: E402


class TestShotcraftSegmentCacheAndNleDraftExporter(unittest.TestCase):
    def test_dirty_segment_plus_minus_one_neighbor_plan(self) -> None:
        shots = [
            {"id": f"s{i}", "recipe": {"v": 1}, "props": {"i": i}, "override": {}}
            for i in range(6)
        ]
        cached = {i: mod.compute_segment_hash(shots[i], 30) for i in range(6)}
        shots[2]["override"] = {"speed": 1.25}
        plan = mod.plan_dirty_segments_with_neighbors(shots, cached, fps=30)
        self.assertEqual(plan["dirty_indices"], [2])
        self.assertEqual(plan["render_indices"], [1, 2, 3])
        self.assertEqual(plan["reused_indices"], [0, 4, 5])
        self.assertIn("--concurrency=1", plan["render_cmd_flags"])

    def test_segment_hash_rejects_deep_nesting_and_nan(self) -> None:
        nested: dict[str, object] = {}
        cur = nested
        for _ in range(40):
            nxt: dict[str, object] = {}
            cur["a"] = nxt
            cur = nxt
        with self.assertRaises(ValueError):
            mod.compute_segment_hash({"recipe": nested}, 30)
        with self.assertRaises(ValueError):
            mod.compute_segment_hash({"props": {"gain": float("nan")}}, 30)

    def test_validate_foley_rejects_freesound_mp3_and_accepts_wav(self) -> None:
        bad = mod.validate_foley_asset({
            "category": "whoosh",
            "format": "mp3",
            "sample_rate_hz": 44100,
            "bit_depth": 16,
            "license": "CC-BY-NC-4.0",
            "source_url": "https://cdn.freesound.org/previews/123.mp3",
        })
        self.assertFalse(bad["ok"])
        self.assertGreaterEqual(len(bad["errors"]), 4)

        good = mod.validate_foley_asset({
            "category": "impact",
            "format": "wav",
            "sample_rate_hz": 48000,
            "bit_depth": 24,
            "license": "CC0-1.0",
            "source_url": "https://local.vault/sfx/impact.wav",
        })
        self.assertTrue(good["ok"])

    def test_ols_beat_grid_fit_and_invalid_inputs(self) -> None:
        beats = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5]
        fit = mod.fit_ols_beat_grid(beats, cut_frames=[0, 15, 31, 45, 60], fps=30)
        self.assertTrue(fit["ok"])
        self.assertAlmostEqual(fit["bpm"], 120.0, places=1)
        self.assertLessEqual(fit["max_cut_error_frames"], 3)
        self.assertFalse(mod.fit_ols_beat_grid([1.0, 1.0, 1.0], cut_frames=[0], fps=30)["ok"])
        self.assertFalse(mod.fit_ols_beat_grid([0.0, float("nan")], cut_frames=[0], fps=30)["ok"])

    def test_house_loudness_and_silent_master(self) -> None:
        self.assertTrue(mod.check_house_loudness_gate(-6.8, -14.0, -1.5)["ok"])
        self.assertFalse(mod.check_house_loudness_gate(-2.0, -11.0, -0.3)["ok"])
        self.assertFalse(mod.check_house_loudness_gate(float("nan"), -14.0, -1.5)["ok"])
        self.assertFalse(mod.check_house_loudness_gate(-6.8, float("nan"), -1.5)["ok"])
        self.assertFalse(mod.check_house_loudness_gate(-6.8, -14.0, float("inf"))["ok"])
        self.assertTrue(mod.check_house_loudness_gate(0.0, 0.0, 0.0, silent_master=True)["ok"])

    def test_cross_os_seven_track_draft_export(self) -> None:
        shots = [{"id": "s0", "dur_frames": 30}, {"id": "s1", "dur_frames": 45}]
        for os_name in ("linux", "macos", "windows"):
            out = mod.export_cross_os_nle_drafts(shots, fps=30, target_os=os_name)
            self.assertFalse(out["uses_pyjianyingdraft"])
            self.assertEqual(out["track_count"], 7)
            seg0 = out["capcut_draft_content"]["tracks"][0]["segments"][0]
            self.assertEqual(seg0["target_timerange"]["duration"], 1_000_000)

    def test_contact_sheet_token_budget_and_qa_cap(self) -> None:
        ok = mod.evaluate_contact_sheet_and_qa_cap(160_000, 40_000, qa_round=1, p0_p1_fixes=3)
        self.assertTrue(ok["ok"])
        self.assertAlmostEqual(ok["token_reduction_ratio"], 0.75)

        bad = mod.evaluate_contact_sheet_and_qa_cap(160_000, 100_000, qa_round=2, p0_p1_fixes=4)
        self.assertFalse(bad["ok"])
        self.assertEqual(len(bad["issues"]), 3)
        with self.assertRaises(ValueError):
            mod.evaluate_contact_sheet_and_qa_cap(160_000, 40_000, qa_round=float("nan"), p0_p1_fixes=0)  # type: ignore[arg-type]
        self.assertFalse(mod.validate_foley_asset({
            "category": "impact",
            "format": "wav",
            "sample_rate_hz": 48000.9,
            "bit_depth": 24,
            "license": "CC0-1.0",
        })["ok"])


if __name__ == "__main__":
    unittest.main()
