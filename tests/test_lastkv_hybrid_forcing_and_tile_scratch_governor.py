# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ChaosCut LastKV Hybrid-Forcing and O(1) tile scratch governor (LKV-CUT-E1)."""
from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import lastkv_hybrid_forcing_and_tile_scratch_governor as cut_gov  # noqa: E402


class TestChaosCutLastKvGovernor(unittest.TestCase):
    def test_valid_cloud_cpu_failover_plan_passes(self) -> None:
        res = cut_gov.plan_hybrid_forcing_and_tile_episode(
            num_clean_chunks=2,
            num_noisy_chunks=3,
            tokens_per_chunk=4096,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["o1_tile_scratch_tokens"], 16_384)
        self.assertEqual(res["tile_passes"], 2)

    def test_quarantines_lastkv_h3_and_nvs_checkpoints(self) -> None:
        for bad in ("ZefanCai/LastKV-H3", "ZefanCai/LastKV-NVS-DL3DV", "ZefanCai/LastKV-NVS-Objaverse"):
            res = cut_gov.plan_hybrid_forcing_and_tile_episode(
                num_clean_chunks=2,
                num_noisy_chunks=1,
                tokens_per_chunk=2048,
                checkpoint_id=bad,
            )
            self.assertFalse(res["ok"])
            self.assertTrue(any("QUARANTINED_MEDIA_CHECKPOINT" in r for r in res["reasons"]))

    def test_rejects_unbounded_tile_bad_alimiter_and_non_finite_loudness(self) -> None:
        res = cut_gov.plan_hybrid_forcing_and_tile_episode(
            num_clean_chunks=1,
            num_noisy_chunks=1,
            tokens_per_chunk=1024,
            tile_scratch_tokens=32_768,
            alimiter_level=1,
            true_peak_dbtp=-0.5,
        )
        self.assertFalse(res["ok"])
        self.assertIn("FORMULA_V93_AUDIO_REMUX_VIOLATION", res["reasons"])
        self.assertIn("LOUDNESS_OR_TRUE_PEAK_OUT_OF_HOUSE_SPEC", res["reasons"])

        res_nan = cut_gov.plan_hybrid_forcing_and_tile_episode(
            num_clean_chunks=1,
            num_noisy_chunks=1,
            tokens_per_chunk=1024,
            lufs_integrated=float("nan"),
        )
        self.assertFalse(res_nan["ok"])
        self.assertIn("LOUDNESS_OR_TRUE_PEAK_OUT_OF_HOUSE_SPEC", res_nan["reasons"])

    def test_tail_shot_preview_does_not_advance_cursor(self) -> None:
        cache = cut_gov.EphemeralTailShotCache(committed_tokens=8192, max_seq_tokens=16384)
        p = cache.preview_tail_shot(2048)
        self.assertFalse(p["cursor_mutated"])
        self.assertEqual(cache.committed_tokens, 8192)
        self.assertEqual(cache.commit_shot(2048), 10240)

    def test_temperature_annealed_chunk_blend_gate(self) -> None:
        self.assertAlmostEqual(cut_gov.compute_chunk_blend_alpha(0.0, 1.0), 0.5, places=7)
        self.assertGreater(cut_gov.compute_chunk_blend_alpha(1.0, 0.01), 0.9999)
        with self.assertRaises(ValueError):
            cut_gov.compute_chunk_blend_alpha(float("nan"), 1.0)
        with self.assertRaises(ValueError):
            cut_gov.compute_chunk_blend_alpha(0.0, -1.0)

    def test_nan_and_bool_rejected_on_int_bounds(self) -> None:
        res = cut_gov.plan_hybrid_forcing_and_tile_episode(
            num_clean_chunks=1,
            num_noisy_chunks=1,
            tokens_per_chunk=1024,
            tile_scratch_tokens=float("nan"),  # type: ignore[arg-type]
            gpu_vram_mib=float("nan"),  # type: ignore[arg-type]
        )
        self.assertFalse(res["ok"])
        self.assertTrue(any("TILE_SCRATCH_OUT_OF_O1_BOUNDS" in r for r in res["reasons"]))
        self.assertIn("CLOUD_CPU_FAILOVER_REQUIRES_ZERO_VRAM", res["reasons"])
        with self.assertRaises(ValueError):
            cut_gov.plan_hybrid_forcing_and_tile_episode(
                num_clean_chunks=True,  # type: ignore[arg-type]
                num_noisy_chunks=1,
                tokens_per_chunk=1024,
            )
        with self.assertRaises(ValueError):
            cut_gov.EphemeralTailShotCache(committed_tokens=float("nan"), max_seq_tokens=16)  # type: ignore[arg-type]
        cache = cut_gov.EphemeralTailShotCache(committed_tokens=8, max_seq_tokens=16)
        with self.assertRaises(ValueError):
            cache.commit_shot(float("nan"))  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
