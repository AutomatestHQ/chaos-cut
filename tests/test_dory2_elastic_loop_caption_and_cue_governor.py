# SPDX-License-Identifier: Apache-2.0
"""Unit tests for dory2_elastic_loop_caption_and_cue_governor (DRY-CUT-E1)."""
from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import dory2_elastic_loop_caption_and_cue_governor as cut  # noqa: E402


class TestChaosCutElasticLoopGovernor(unittest.TestCase):
    def test_loop_depth_routing_and_zero_vram_cloud_failover(self) -> None:
        lex = cut.select_caption_loop_depth(pass_kind="lexical_asr_bidi", cloud_cpu_failover=True)
        self.assertEqual((lex["loops"], lex["gpu_vram_mib"], lex["kv_mode"]), (1, 0, "last_loop"))
        crit = cut.select_caption_loop_depth(pass_kind="retention_hook_critique", cloud_cpu_failover=False)
        self.assertEqual((crit["loops"], crit["conditioning_max_loops"]), (4, 4))

    def test_adaptive_delta_early_convergence_and_non_finite_guards(self) -> None:
        out = cut.run_adaptive_delta_refinement(
            [0.60, 0.70],
            [[0.80, 0.90], [0.81, 0.91], [0.811, 0.911]],
            [0.50, 0.02, 0.50],
            epsilon=0.005,
        )
        self.assertTrue(out["converged"])
        self.assertEqual(out["loops_executed"], 2)
        with self.assertRaises(ValueError):
            cut.run_adaptive_delta_refinement([float("nan")], [[0.5]], [0.5])
        with self.assertRaises(ValueError):
            cut.run_adaptive_delta_refinement([0.5], [[0.6]], [float("nan")])
        with self.assertRaises(ValueError):
            cut.run_adaptive_delta_refinement([0.5], [[0.6]], [0.5], epsilon=0.0)

    def test_bdi_wrapping_and_remux_contract(self) -> None:
        wrapped = cut.wrap_arz_en_bdi("\u0645\u0648\u062f\u064a\u0644 Dory 2.0 \u0633\u0631\u064a\u0639")
        self.assertIn('<bdi dir="ltr">Dory 2.0</bdi>', wrapped)
        cmd = cut.build_safe_audio_remux_cmd("in.mp4", "clean.wav", "out.mp4")
        self.assertIn("file,pipe", cmd)
        self.assertIn("copy", cmd)
        self.assertIn("192k", cmd)
        self.assertTrue(any("alimiter=limit=0.84:level=0" in part for part in cmd))
        self.assertEqual((cut.SAFE_916_STAGE["center_x"], cut.SAFE_916_STAGE["center_y"]), (540.0, 960.0))

    def test_reject_legacy_blue(self) -> None:
        with self.assertRaises(ValueError):
            cut.build_safe_audio_remux_cmd("a.mp4", "b.wav", "c.mp4", accent_hex="#" + bytes((0x00, 0x55, 0x96)).hex())


if __name__ == "__main__":
    unittest.main()
