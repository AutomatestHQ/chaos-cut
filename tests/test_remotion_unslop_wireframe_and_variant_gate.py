# SPDX-License-Identifier: MIT
"""Unit tests for remotion_unslop_wireframe_and_variant_gate (UNS-CUT-E1)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

_P = Path(__file__).resolve().parents[1] / "shared" / "scripts" / "remotion_unslop_wireframe_and_variant_gate.py"
_S = importlib.util.spec_from_file_location("cut_unslop", _P)
assert _S and _S.loader
gate = importlib.util.module_from_spec(_S)
_S.loader.exec_module(gate)


class TestRemotionUnslopGate(unittest.TestCase):
    def test_safe_zone_9x16_symmetric(self) -> None:
        r = gate.verify_wireframe_stage_safe_zone(
            {
                "aspect": "9:16",
                "max_oklch_chroma": 0.004,
                "content_bbox": (120, 420, 960, 1500),
                "luminance_tiers": [0.15, 0.4, 0.8],
            }
        )
        self.assertTrue(r["ok"])
        self.assertEqual(r["center"], (540.0, 960.0))

    def test_safe_zone_16x9_rejects_drift(self) -> None:
        r = gate.verify_wireframe_stage_safe_zone(
            {
                "aspect": "16:9",
                "max_oklch_chroma": 0.02,
                "content_bbox": (10, 10, 1900, 1070),
                "luminance_tiers": [0.2, 0.25],
            }
        )
        self.assertFalse(r["ok"])
        self.assertIn("outside_safe_zone", r["reasons"])

    def test_domain_chrome_slop_gate_and_obfuscation(self) -> None:
        self.assertTrue(
            gate.audit_chrome_and_motion_slop(["topic_hud", "pip_frame"], "Step-by-step trace.", "studio_course")["ok"]
        )
        b = gate.audit_chrome_and_motion_slop(
            ["eyebrow_pill_clutter", "infinite_bounce"], "A revolutionary workflow!", "studio_course"
        )
        self.assertFalse(b["ok"])
        self.assertTrue({"eyebrow_pill_clutter", "infinite_bounce", "hype_copy"}.issubset(set(b["findings"])))
        obf = gate.audit_chrome_and_motion_slop(["infinite\u200b_bounce"], "A revol&#x75;tionary clip!", "studio_course")
        self.assertFalse(obf["ok"])
        self.assertTrue({"infinite_bounce", "hype_copy"}.issubset(set(obf["findings"])))

    def test_shot_variant_recombinator(self) -> None:
        vs = [
            {
                "id": f"s{i}",
                "est_tokens": 90,
                "scores": {"framing": i, "typography": 9 - i, "palette": (i * 2) % 10, "motion": (i * 3) % 10},
            }
            for i in range(10)
        ]
        r = gate.recombine_shot_variants(vs)
        self.assertEqual(r["recombined"]["framing_winner"], "s9")
        self.assertEqual(r["recombined"]["typography_winner"], "s0")

    def test_cpu_failover_parity_and_ffmpeg_whitelist(self) -> None:
        ok = gate.verify_cloud_cpu_failover_parity(
            {
                "vram_mib": 0,
                "video_codec_remux": "copy",
                "integrated_lufs": -14.0,
                "true_peak_dbtp": -1.5,
                "alimiter_level_in_out_neutral": True,
                "alimiter_limit_linear": 0.794328,
                "ffmpeg_args": ["-protocol_whitelist", "file,pipe", "-i", "in.mp4", "-c:v", "copy", "out.mp4"],
            }
        )
        self.assertTrue(ok["ok"])
        bad = gate.verify_cloud_cpu_failover_parity(
            {
                "vram_mib": 512,
                "video_codec_remux": "libx264",
                "integrated_lufs": -10.0,
                "true_peak_dbtp": -0.5,
                "alimiter_level_in_out_neutral": False,
                "ffmpeg_args": ["-i", "in.mp4", "-protocol_whitelist", "file,http"],
            }
        )
        self.assertFalse(bad["ok"])
        self.assertIn("invalid_ffmpeg_protocol_whitelist", bad["reasons"])

    def test_hardening_rejects_bool_nan_and_raw_str_tags(self) -> None:
        with self.assertRaises(ValueError):
            gate.verify_cloud_cpu_failover_parity({"vram_mib": False, "video_codec_remux": "copy"})
        with self.assertRaises(ValueError):
            gate.verify_wireframe_stage_safe_zone(
                {"aspect": "9:16", "max_oklch_chroma": float("nan"), "content_bbox": (100, 400, 900, 1500)}
            )
        with self.assertRaises(ValueError):
            gate.audit_chrome_and_motion_slop("infinite_bounce", "clean", "studio_course")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
