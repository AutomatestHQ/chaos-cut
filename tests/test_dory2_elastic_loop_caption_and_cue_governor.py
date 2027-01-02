# SPDX-License-Identifier: Apache-2.0
"""Unit tests for dory2_elastic_loop_caption_and_cue_governor (DRY-CUT-E1)."""
from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import _cut3_hardening as h  # noqa: E402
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
        self.assertEqual(h.validate_ffmpeg_protocol_whitelist(cmd), cmd)
        self.assertEqual(cmd.count("-protocol_whitelist"), 2)
        self.assertIn("file,pipe", cmd)
        self.assertIn("copy", cmd)
        self.assertIn("192k", cmd)
        self.assertTrue(any("alimiter=limit=0.84:level=0" in part for part in cmd))
        self.assertEqual((cut.SAFE_916_STAGE["center_x"], cut.SAFE_916_STAGE["center_y"]), (540.0, 960.0))

    def test_bdi_escapes_html_and_drops_cf_only(self) -> None:
        mixed = cut.wrap_arz_en_bdi("اختبار <img src=x onerror=alert(1)> hello")
        self.assertNotIn("<img", mixed)
        self.assertIn("&lt;", mixed)
        self.assertIn("&gt;", mixed)
        self.assertIn('<bdi dir="ltr">hello</bdi>', mixed)
        self.assertEqual(cut.wrap_arz_en_bdi("<svg onload=alert(1)>"), "&lt;svg onload=alert(1)&gt;")
        self.assertEqual(cut.wrap_arz_en_bdi("\u200b\u200d"), "")

    def test_reject_legacy_blue_and_unsafe_ffmpeg_operands(self) -> None:
        with self.assertRaises(ValueError):
            cut.build_safe_audio_remux_cmd("a.mp4", "b.wav", "c.mp4", accent_hex="#" + bytes((0x00, 0x55, 0x96)).hex())
        cf_legacy_blue = "#" + bytes((0x00,)).hex() + "\u200b" + bytes((0x55, 0x96)).hex()
        with self.assertRaises(ValueError):
            cut.build_safe_audio_remux_cmd("a.mp4", "b.wav", "c.mp4", accent_hex=cf_legacy_blue)
        with self.assertRaises(ValueError):
            cut.build_safe_audio_remux_cmd("a.mp4", "b.wav", "c.mp4", accent_hex="#3C8527\n")
        for bad_op in (
            "http://example.invalid/ssrf",
            "file:///etc/passwd",
            "concat:a.mp4|b.mp4",
            "-i",
            "\u200b-i",
            "\u200bhttp://example.invalid/",
            "bad\n.mp4",
        ):
            with self.assertRaises(ValueError, msg=f"video_in={bad_op!r}"):
                cut.build_safe_audio_remux_cmd(bad_op, "b.wav", "c.mp4")
            with self.assertRaises(ValueError, msg=f"audio_in={bad_op!r}"):
                cut.build_safe_audio_remux_cmd("a.mp4", bad_op, "c.mp4")
            with self.assertRaises(ValueError, msg=f"video_out={bad_op!r}"):
                cut.build_safe_audio_remux_cmd("a.mp4", "b.wav", bad_op)


if __name__ == "__main__":
    unittest.main()
