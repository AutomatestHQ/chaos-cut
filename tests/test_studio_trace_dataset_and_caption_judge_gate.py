# SPDX-License-Identifier: Apache-2.0
"""Unit tests for studio_trace_dataset_and_caption_judge_gate (Wave OVM #139)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "shared/scripts"),
)
import house_standards  # noqa: E402
import studio_trace_dataset_and_caption_judge_gate as gate  # noqa: E402


class TestStudioTraceGate(unittest.TestCase):
    """Unit tests covering TraceCell, Formula v9.3, leakage, symlink guard, and paired deltas."""

    def _valid_span(self) -> dict[str, object]:
        return {
            "status": "scored",
            "integrated_lufs": -14.1,
            "true_peak_dbtp": -1.6,
            "vram_peak_mib": 4200,
            "palette_hexes": ["#00335C", "#C4162A"],
            "audio_filters": ["deep-filter", "alimiter=level=0:limit=0.84"],
            "bilingual_caption_spans": [
                {
                    "ar_text": "\u0623\u0647\u0644\u0627\u064b",
                    "en_text": "Welcome",
                    "evidence_span_id": "env-001",
                }
            ],
        }

    def test_house_standards_constants_aligned(self) -> None:
        self.assertEqual(gate.VRAM_LIMIT_MIB, house_standards.vram_limits()["guard_mib"])
        self.assertEqual(gate.TARGET_INTEGRATED_LUFS, float(house_standards.get("loudness.integrated_lufs")))
        self.assertEqual(gate.MAX_TRUE_PEAK_DBTP, float(house_standards.get("loudness.true_peak_max_dbtp")))

    def test_immutable_trace_cell_sha256_is_deterministic(self) -> None:
        r1 = [
            {"episode_slug": "ep-a", "aspect": "16:9", "take_id": "t2", "render_sha256": "bbb"},
            {"episode_slug": "ep-a", "aspect": "9:16", "take_id": "t1", "render_sha256": "aaa"},
        ]
        c1 = gate.build_trace_cell("cell-1", "dev", r1)
        c2 = gate.build_trace_cell("cell-1", "dev", list(reversed(r1)))
        self.assertEqual(c1.sha256, c2.sha256)
        self.assertEqual(c1.episode_slugs, ("ep-a",))

    def test_verify_no_episode_leakage(self) -> None:
        dev = gate.build_trace_cell("d", "dev", [{"episode_slug": "ep-1", "aspect": "9:16"}])
        final_ok = gate.build_trace_cell(
            "f", "held_out_final", [{"episode_slug": "ep-2", "aspect": "16:9"}]
        )
        final_bad = gate.build_trace_cell(
            "f2", "held_out_final", [{"episode_slug": "ep-1", "aspect": "16:9"}]
        )
        self.assertTrue(gate.verify_no_episode_leakage(dev, final_ok))
        with self.assertRaises(ValueError):
            gate.verify_no_episode_leakage(dev, final_bad)

    def test_evaluate_studio_trace_span_passes_valid(self) -> None:
        result = gate.evaluate_studio_trace_span(self._valid_span())
        self.assertTrue(result["passed"])
        self.assertEqual(result["status"], "scored")
        self.assertEqual(result["score"], 1.0)

    def test_evaluate_studio_trace_span_catches_violations_and_non_finite(self) -> None:
        bad = self._valid_span()
        bad["integrated_lufs"] = -12.0
        bad["true_peak_dbtp"] = -0.5
        bad["vram_peak_mib"] = 5000
        bad["palette_hexes"] = ["#" + "005596"]
        bad["audio_filters"] = ["anull"]
        bad["bilingual_caption_spans"] = [{"ar_text": "hi", "en_text": "hi"}]
        res = gate.evaluate_studio_trace_span(bad)
        self.assertFalse(res["passed"])
        for reason in (
            "lufs_out_of_range",
            "true_peak_exceeded",
            "vram_budget_exceeded",
            "banned_legacy_blue",
            "missing_deep_filter",
            "missing_alimiter_level_0",
            "ungrounded_caption_span",
        ):
            self.assertIn(reason, res["reasons"])

        nan_span = self._valid_span()
        nan_span["integrated_lufs"] = float("nan")
        nan_res = gate.evaluate_studio_trace_span(nan_span)
        self.assertFalse(nan_res["passed"])
        self.assertIn("lufs_out_of_range", nan_res["reasons"])

    def test_paired_adapter_delta_excludes_degraded_states(self) -> None:
        base = [
            {"row_id": "1", "status": "scored", "score": 0.6},
            {"row_id": "2", "status": "token_exhausted", "score": 0.0},
            {"row_id": "3", "status": "scored", "score": 0.5},
        ]
        cand = [
            {"row_id": "1", "status": "scored", "score": 0.8},
            {"row_id": "2", "status": "scored", "score": 0.9},
            {"row_id": "3", "status": "score_error", "score": 0.0},
        ]
        out = gate.compute_paired_adapter_delta(base, cand)
        self.assertEqual(out["paired_scored_count"], 1)
        self.assertAlmostEqual(out["mean_delta"], 0.2)
        self.assertEqual(out["excluded_counts"]["token_exhausted"], 1)
        self.assertEqual(out["excluded_counts"]["score_error"], 1)
        self.assertEqual(out["excluded_cell_ids"], ["2", "3"])

    def test_export_trace_cell_manifest_atomic_and_rejects_symlink(self) -> None:
        cell = gate.build_trace_cell("cell-export", "dev", [{"episode_slug": "ep-x", "aspect": "9:16"}])
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "out" / "trace_cell.json"
            written = gate.export_trace_cell_manifest(cell, dest)
            self.assertTrue(written.is_file())
            loaded = json.loads(written.read_text(encoding="utf-8"))
            self.assertEqual(loaded["sha256"], cell.sha256)
            self.assertEqual(loaded["episode_slugs"], ["ep-x"])

            link_path = Path(td) / "evil_link.json"
            os.symlink(dest, link_path)
            with self.assertRaises(ValueError):
                gate.export_trace_cell_manifest(cell, link_path)

            # Immutable overwrite refusal by default
            with self.assertRaises(FileExistsError):
                gate.export_trace_cell_manifest(cell, dest)

            # Ancestor directory symlink refusal
            real_dir = Path(td) / "real_dir"
            real_dir.mkdir()
            dir_link = Path(td) / "dir_link"
            os.symlink(real_dir, dir_link)
            with self.assertRaises(ValueError):
                gate.export_trace_cell_manifest(cell, dir_link / "nested" / "trace.json")

    def test_none_coercion_bare_string_and_zero_paired_delta_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            gate.build_trace_cell(None, "dev", [{"episode_slug": "ep-1", "aspect": "9:16"}])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            gate.build_trace_cell("c", "dev", [{"episode_slug": None, "aspect": "9:16"}])

        # Bare string palette_hexes must not silently bypass banned_legacy_blue
        bad = self._valid_span()
        bad["palette_hexes"] = "#" + "005596"
        res = gate.evaluate_studio_trace_span(bad)
        self.assertFalse(res["passed"])
        self.assertIn("invalid_palette_hexes", res["reasons"])

        # Zero scored rows -> mean_delta is None (never 0.0) and duplicate row_id raises
        zero_out = gate.compute_paired_adapter_delta(
            [{"row_id": "1", "status": "token_exhausted", "score": 0.0}],
            [{"row_id": "1", "status": "scored", "score": 0.9}],
        )
        self.assertEqual(zero_out["paired_scored_count"], 0)
        self.assertIsNone(zero_out["mean_delta"])
        with self.assertRaises(ValueError):
            gate.compute_paired_adapter_delta(
                [{"row_id": "1", "status": "scored", "score": 0.5}, {"row_id": "1", "status": "scored", "score": 0.6}],
                [{"row_id": "1", "status": "scored", "score": 0.7}],
            )

        # Case-insensitive slug & identical render_sha256 leakage blocked
        dev = gate.build_trace_cell("d", "dev", [{"episode_slug": "Ep-Alpha", "aspect": "9:16", "render_sha256": "abc123"}])
        held_case = gate.build_trace_cell("f", "held_out_final", [{"episode_slug": "ep-alpha", "aspect": "9:16", "render_sha256": "xyz999"}])
        held_sha = gate.build_trace_cell("f2", "held_out_final", [{"episode_slug": "ep-other", "aspect": "9:16", "render_sha256": "abc123"}])
        with self.assertRaises(ValueError):
            gate.verify_no_episode_leakage(dev, held_case)
        with self.assertRaises(ValueError):
            gate.verify_no_episode_leakage(dev, held_sha)


if __name__ == "__main__":
    unittest.main()
