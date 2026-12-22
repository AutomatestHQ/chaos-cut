#!/usr/bin/env python3
"""Motion determinism lint, Arabic bidi rules, seeded pixelfx acting, CPU plates."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/video-qa-gate/scripts"))
sys.path.insert(0, str(ROOT / "skills/avatar-pixel-companion/scripts"))
sys.path.insert(0, str(ROOT / "skills/no-source-documentary-broll/scripts"))
import lint_motion_source as lint  # noqa: E402
import pixelfx_act as fx  # noqa: E402
import procedural_plates as plates  # noqa: E402


class TestMotionLint(unittest.TestCase):
    def test_lint_and_seeded_draw(self) -> None:
        bad = "const x = Math.random(); const t = 'مرحبا hello';"
        fails = lint.lint_text(bad, path="bad.tsx")
        self.assertTrue(any("Math.random" in f for f in fails))
        self.assertTrue(any("rtl" in f for f in fails))
        good = '<div dir="rtl">مرحبا <bdi>API</bdi></div>'
        self.assertEqual(lint.lint_text(good, path="good.tsx"), [])
        fades = "opacity: interpolate(a)\nopacity: interpolate(b)\nopacity: interpolate(c)\nfontSize: 18"
        fade_fails = lint.lint_text(fades, path="fade.tsx")
        self.assertTrue(any("opacity-only" in f for f in fade_fails))
        self.assertTrue(any("18 px" in f for f in fade_fails))
        a = fx.draw(0.25, 7)
        b = fx.draw(0.25, 7)
        self.assertTrue(np.array_equal(a["color"], b["color"]))
        self.assertTrue(np.array_equal(a["light"], b["light"]))
        self.assertFalse(np.array_equal(a["light"], fx.draw(0.25, 8)["light"]))
        with tempfile.TemporaryDirectory() as td:
            paths = plates.render_stages(64, 36, [(2, 2, 20, 10), (20, 10, 40, 18)], Path(td))
            self.assertEqual(len(paths), 2)
            act = Path(td) / "hit.act"
            act.write_text(json.dumps({"windup_ms": 80, "hit_t": 0.2, "freeze_frames": 4, "recovery_ms": 100}), encoding="utf-8")
            self.assertEqual(fx.load_act(act)["freeze_frames"], 4)


if __name__ == "__main__":
    unittest.main()
