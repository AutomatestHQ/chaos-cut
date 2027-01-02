# SPDX-License-Identifier: MIT
"""Unit tests for aib_interface_motion_foley (AIB-CUT-E1)."""
from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import aib_interface_motion_foley as m  # noqa: E402


class TestAibInterfaceMotionFoley(unittest.TestCase):
    def test_gooey_melt_smin(self) -> None:
        self.assertLess(m.gooey_melt_smin(4.0, 4.0, 16.0), 4.0)
        self.assertAlmostEqual(m.gooey_melt_smin(0.0, 100.0, 16.0), 0.0)

    def test_voice_glow_and_ring(self) -> None:
        sr = 8000
        pcm = [math.sin(2.0 * math.pi * 300.0 * i / sr) for i in range(256)]
        env = m.voice_glow_envelope(pcm, sr)
        self.assertGreater(env["rms"], 0.5)
        self.assertGreater(env["bands"][0], env["bands"][2])
        radii = m.voice_ring_radii(40.0, env["bands"], [0.0, 1.57, 3.14])
        self.assertEqual(len(radii), 3)

    def test_accordion_conserves_width(self) -> None:
        widths = m.image_accordion_widths(1080.0, 5, 2, 2.5)
        self.assertAlmostEqual(sum(widths), 1080.0, places=9)
        self.assertGreater(widths[2], widths[0])

    def test_border_beam_and_reduced_motion(self) -> None:
        f = m.border_beam_frame(18, fps=30.0, period_s=2.4)
        self.assertTrue(0.0 <= f["angle_deg"] < 360.0)
        rm = m.border_beam_frame(18, reduced_motion=True)
        self.assertTrue(rm["static_fallback"])
        self.assertTrue(rm["aria_busy"])

    def test_flip_fresnel_bezier_orbs_wave(self) -> None:
        rx, ry = m.create_menu_flip_radii(16.0, 2.0, 0.5)
        self.assertEqual((rx, ry), (8.0, 32.0))
        lm = m.liquid_metal_fresnel(10.0, 0.0, 100.0)
        self.assertGreaterEqual(lm["fresnel"], 0.88)
        cx, cy = m.follow_through_bezier((0.0, 0.0), (100.0, 0.0), 50.0, -20.0)
        self.assertNotEqual(cx, 50.0)
        self.assertEqual(len(m.AGENTIC_STATES), 9)
        for st in m.AGENTIC_STATES:
            self.assertEqual(len(m.thinking_orbs_kinematics(st, 0.5)), 3)
        wu, wv = m.distortion_wave_uv(0.6, 0.5, 0.5, 0.5, 0.1)
        self.assertNotEqual((wu, wv), (0.6, 0.5))

    def test_foley_peak_ceiling(self) -> None:
        for kind in ("tick", "pop", "whoosh", "confirm"):
            pcm = m.synthesize_ui_foley_pcm16(kind, 48000)
            self.assertGreater(len(pcm), 0)
            self.assertLessEqual(max(abs(x) for x in pcm), 27525)

    def test_license_firewall_and_hardening(self) -> None:
        for bad in (
            "Libraries.dev Model License 1.8",
            "Bencho Pro",
            "bencho\u200b pro",
            "UNVERIFIED_LICENSE",
            "cc-by-nc-4.0\n",
            "MIT OR CC-BY-NC-4.0",
            "Apache-2.0 WITH Commons Clause",
            "(MIT AND Bencho-Pro)",
            "GPL-3.0-only",
            "AGPL-3.0-only",
            "MIT AND GPL-3.0-only",
            "MIT OR GPL-3.0-only",
            "NOASSERTION",
            "PROPRIETARY",
            "SSPL-1.0",
            "G\u200bPL-3.0-only",
            "NO\u200dASSERTION",
            "G\u0420L-3.0-only",
        ):
            with self.assertRaises(ValueError):
                m.assert_clean_license(bad)
        m.assert_clean_license("MIT OR Apache-2.0")
        with self.assertRaises(ValueError):
            m.border_beam_frame(True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            m.gooey_melt_smin(float("nan"), 1.0)
        with self.assertRaises(ValueError):
            m.synthesize_ui_foley_pcm16("tick", 999_999_999)


if __name__ == "__main__":
    unittest.main()
