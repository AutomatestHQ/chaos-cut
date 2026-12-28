"""Regression checks for Sonic v1 -> v2 lessons: black-anchored grading, dark-hair wrap protection, centered overlays, B-roll & Pixel Ahmed rules."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # noqa: E402  private brand overlay fallback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/matte-temporal-smoothing/scripts"))
import light_wrap as lw  # noqa: E402


class TestSonicV2Lessons(unittest.TestCase):
    def test_house_grade_keeps_black_anchor_and_allows_zero_wrap(self) -> None:
        h = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
        self.assertIn("0/0 ", h["picture"]["grade_look_vf"])
        self.assertNotIn("0/0.02", h["picture"]["grade_look_vf"])
        self.assertEqual(h["matte"]["light_wrap"]["strength"][0], 0.0)

    def test_dark_hair_protect_dark_and_spill_clamp(self) -> None:
        fg = np.full((64, 64, 3), 18, dtype=np.uint8)
        fg[:, 28:35] = (200, 200, 200)  # cream bedroom wall spill in semi-transparent boundary
        bg = np.full((64, 64, 3), 240, dtype=np.uint8)
        alpha = np.zeros((64, 64), dtype=np.uint8)
        alpha[:, 34:] = 255
        alpha[:, 31:34] = 160
        fg_clean, _ = lw.clean_edge(fg, alpha)
        # Eroded-core + dark-boundary clamp must strip the 200 wall spill well below 45
        self.assertLess(fg_clean[32, 32].mean(), 45.0)
        out = lw.wrap_composite(fg, alpha, bg, width=2.5, strength=0.05, protect_dark=True)
        # Edge dark hair under protect_dark=True should stay deep dark without grey haze
        self.assertLess(out[32, 35].mean(), 25.0)

    def test_layout_center_safe_box_and_templates_symmetric(self) -> None:
        lay = (ROOT / "skills/remotion-vertical-short/templates/layout.ts").read_text(encoding="utf-8")
        self.assertIn("export function centerSafeBox", lay)
        self.assertIn("centerSafeBox(g)", lay)
        cold = (ROOT / "skills/short-cold-open/templates/ColdOpen.tsx").read_text(encoding="utf-8")
        self.assertIn("left: 144, right: 144", cold)
        endc = (ROOT / "skills/end-card-stinger/templates/EndCard.tsx").read_text(encoding="utf-8")
        self.assertIn("left: 144, width: 792", endc)

    def test_sonic_episode_config_uses_v2_and_non_glitching_pop(self) -> None:
        cfg = json.loads(overlay_path("episodes/sonic-why-blue/data/episode_config.json").read_text(encoding="utf-8"))  # skips only when the private overlay is absent
        self.assertEqual(cfg["outputVideoFilename"], "OMG - Sonic Short (v2 final).mp4")
        for b in cfg["beats"]:
            if "pixelMotion" in b:
                self.assertEqual(b["pixelMotion"]["mode"], "pop")


if __name__ == "__main__":
    unittest.main()
