# SPDX-License-Identifier: Apache-2.0
"""Unit tests for webshot_cube_lut_scopes_and_nle_exporter (OPF-CUT-S2)."""
from __future__ import annotations

import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import webshot_cube_lut_scopes_and_nle_exporter as exp  # noqa: E402


class TestWebShotCubeLutScopesAndNleExporter(unittest.TestCase):
    def test_identity_2x2x2_cube_lut(self) -> None:
        lut = [
            (r, g, b)
            for b in (0.0, 1.0)
            for g in (0.0, 1.0)
            for r in (0.0, 1.0)
        ]
        out = exp.eval_cube_lut_trilinear(lut, 2, (0.25, 0.5, 0.75))
        for got, want in zip(out, (0.25, 0.5, 0.75)):
            self.assertAlmostEqual(got, want, places=6)

    def test_lut_and_scopes_reject_non_finite_inputs(self) -> None:
        lut = [(r, g, b) for b in (0.0, 1.0) for g in (0.0, 1.0) for r in (0.0, 1.0)]
        with self.assertRaises(ValueError):
            exp.eval_cube_lut_trilinear(lut, 2, (float("nan"), 0.5, 0.5))
        with self.assertRaises(ValueError):
            exp.compute_rec709_scopes([(float("inf"), 0.0, 0.0)])
        with self.assertRaises(ValueError):
            exp.export_fcpxml_110_with_opacity("hook", 90, 30, float("nan"))
        with self.assertRaises(ValueError):
            exp.export_fcpxml_110_with_opacity("hook", 0, 30, 50.0)
        with self.assertRaises(ValueError):
            exp.export_fcpxml_110_with_opacity("hook", 90, 0, 50.0)

    def test_rec709_scopes_compute_luma_and_parade(self) -> None:
        scopes = exp.compute_rec709_scopes([(1.0, 0.0, 0.0), (0.0, 1.0, 0.0)])
        self.assertAlmostEqual(scopes["luma_min"], 0.2126, places=4)
        self.assertAlmostEqual(scopes["luma_max"], 0.7152, places=4)
        self.assertEqual(scopes["rgb_parade_mean"], (0.5, 0.5, 0.0))

    def test_ffmpeg_args_whitelist_and_no_aeval(self) -> None:
        args = exp.build_ffmpeg_loudness_args()
        joined = " ".join(args)
        self.assertIn("file,pipe", joined)
        self.assertIn("alimiter=limit=0.794328:level=0", joined)
        self.assertIn("aresample=48000", joined)
        self.assertNotIn("aeval=", joined)

    def test_loudness_master_rejects_overshoot_and_non_finite(self) -> None:
        self.assertTrue(exp.validate_loudness_master(-14.0, -1.6))
        self.assertFalse(exp.validate_loudness_master(-14.0, -0.4))
        self.assertFalse(exp.validate_loudness_master(-13.0, -1.8))
        self.assertFalse(exp.validate_loudness_master(float("nan"), -1.6))
        self.assertFalse(exp.validate_loudness_master(-14.0, float("nan")))
        self.assertFalse(exp.validate_loudness_master(float("-inf"), -1.6))

    def test_fcpxml_110_preserves_clip_opacity(self) -> None:
        xml = exp.export_fcpxml_110_with_opacity("hook", 90, 30, 62.5)
        root = ET.fromstring(xml)
        self.assertEqual(root.attrib["version"], "1.10")
        blend = root.find(".//adjust-blend")
        self.assertIsNotNone(blend)
        assert blend is not None
        self.assertEqual(blend.attrib["amount"], "0.6250")


if __name__ == "__main__":
    unittest.main()
