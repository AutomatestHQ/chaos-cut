#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Pure-stdlib unit tests for creative_move_gate.py ([AAL-CUT-E1])."""
from __future__ import annotations

import math
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import creative_move_gate as cmg


class TestCreativeMoveGate(unittest.TestCase):
    def test_cross_episode_novelty_blocks_clone_padding_arabic_variants_and_dupes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sd = Path(td)
            r1 = cmg.check_episode_move_novelty(
                sd,
                "ep-01",
                hook_text="Stop shipping slow CI builds",
                cold_open_title="SLOW CI FIX",
                palette_id="caliber-dark",
                layout_id="split-top",
            )
            self.assertTrue(r1["ok"])
            if os.name == "posix":
                mode = stat.S_IMODE(os.stat(sd / "episode_moves.jsonl").st_mode)
                self.assertEqual(mode, 0o600)

            # Duplicate episode_id rejected even with new copy
            dup = cmg.check_episode_move_novelty(
                sd,
                "ep-01",
                hook_text="Totally new hook text about graphics",
                cold_open_title="NEW TITLE",
                palette_id="p2",
                layout_id="l2",
            )
            self.assertFalse(dup["ok"])
            self.assertIn("duplicate_episode_id", dup["errors"])

            # Cloned hook cannot hide behind metadata padding
            padded = cmg.check_episode_move_novelty(
                sd,
                "ep-02",
                hook_text="Stop shipping slow CI builds",
                cold_open_title="BRAND NEW TITLE WORDS HERE NOW",
                palette_id="alpha beta gamma delta epsilon",
                layout_id="zeta eta theta iota kappa",
            )
            self.assertFalse(padded["ok"])
            self.assertEqual(padded["clashing_episode"], "ep-01")

            r3 = cmg.check_episode_move_novelty(
                sd,
                "ep-03",
                hook_text="Why one regex broke our Arabic caption joins",
                cold_open_title="BIDI JOIN BUG",
                palette_id="emerald-signal",
                layout_id="center-stack",
            )
            self.assertTrue(r3["ok"])

            # Arabic alef/taa-marbuta/ZWSP variants still detected as clones
            ar1 = cmg.check_episode_move_novelty(
                sd,
                "ep-04",
                hook_text="إزاي تصلح مشكلة الترجمة العربية في ثواني",
                cold_open_title="ترجمة عربية",
                palette_id="amber-code",
                layout_id="hero-ar",
            )
            self.assertTrue(ar1["ok"])
            ar2 = cmg.check_episode_move_novelty(
                sd,
                "ep-05",
                hook_text="ازاي تصلح مشكله\u200bالترجمه العربيه في ثواني",
                cold_open_title="ترجمه عربيه",
                palette_id="amber-code",
                layout_id="hero-ar",
            )
            self.assertFalse(ar2["ok"])
            self.assertEqual(ar2["clashing_episode"], "ep-04")

    def test_overlay_framing_locked_guard_double_entity_and_xxe_refusal(self) -> None:
        svg = (
            '<svg viewBox="0 0 1080 1920" data-geometry="caliber-v1" xmlns="http://www.w3.org/2000/svg">'
            '<text x="540" y="300" font-size="72" fill="#FFFFFF">SHIP FAST</text>'
            "</svg>"
        )
        ok = cmg.check_short_overlay_and_thumb(svg, subject_center=(540.0, 960.0))
        self.assertTrue(ok["ok"])
        self.assertTrue(ok["has_locked_mark"])

        blocked = cmg.check_short_overlay_and_thumb(svg, allow_mutate_locked=True)
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["exit_code"], cmg.EXIT_BRAND_PROTECTED)

        double_encoded = (
            '<svg viewBox="0 0 1080 1920" data-geometry="caliber&#38;#45;v1" xmlns="http://www.w3.org/2000/svg">'
            '<text x="540" y="300" font-size="72" fill="#FFFFFF">SHIP</text>'
            "</svg>"
        )
        enc_blocked = cmg.check_short_overlay_and_thumb(double_encoded, allow_mutate_locked=True)
        self.assertEqual(enc_blocked["exit_code"], cmg.EXIT_BRAND_PROTECTED)

        off = cmg.check_short_overlay_and_thumb(svg, subject_center=(600.0, 960.0))
        self.assertFalse(off["ok"])
        self.assertTrue(any(e.startswith("off_center_framing:") for e in off["errors"]))

        xxe = (
            '<!DOCTYPE svg [<!ENTITY x "boom">]>'
            '<svg viewBox="0 0 1080 1920">'
            "<text>&x;</text>"
            "</svg>"
        )
        xxe_res = cmg.check_short_overlay_and_thumb(xxe)
        self.assertFalse(xxe_res["ok"])
        self.assertTrue(any("XXE_ENTITY_DECLARATION_REFUSED" in e for e in xxe_res["errors"]))

    def test_nan_params_transforms_style_font_size_viewbox_and_symlinks(self) -> None:
        svg = '<svg viewBox="0 0 1080 1920"><text x="540" y="300" font-size="72">OK</text></svg>'
        self.assertFalse(cmg.check_short_overlay_and_thumb(svg, center_tolerance_px=math.nan)["ok"])
        self.assertFalse(cmg.check_short_overlay_and_thumb(svg, safe_margin_pct=math.nan)["ok"])
        self.assertFalse(cmg.check_short_overlay_and_thumb('<svg viewBox="bad"></svg>')["ok"])

        sci = '<svg viewBox="0 0 1.08e3 1.92e3"><text x="540" y="300" font-size="72">OK</text></svg>'
        self.assertTrue(cmg.check_short_overlay_and_thumb(sci)["ok"])

        shifted = (
            '<svg viewBox="0 0 1080 1920">'
            '<g transform="translate(-5000,-5000)" style="font-size:8px">'
            '<text x="540" y="300"><tspan>TINY</tspan></text>'
            "</g></svg>"
        )
        res = cmg.check_short_overlay_and_thumb(shifted)
        self.assertFalse(res["ok"])
        self.assertTrue(any(e.startswith("safe_zone_clip:") for e in res["errors"]))
        self.assertIn("TINY", res["thumb_illegible"])

        # Style font-size overrides attribute font-size and last duplicate wins
        css_override = '<svg viewBox="0 0 1080 1920"><text x="540" y="300" font-size="72" style="font-size:72px;font-size:8px">TINY2</text></svg>'
        self.assertIn("TINY2", cmg.check_short_overlay_and_thumb(css_override)["thumb_illegible"])

        # Deep nesting handled iteratively without RecursionError
        deep = "<svg viewBox='0 0 1080 1920'>" + ("<g>" * 1200) + "<text x='540' y='300' font-size='72'>OK</text>" + ("</g>" * 1200) + "</svg>"
        self.assertTrue(cmg.check_short_overlay_and_thumb(deep)["ok"])

        # Fullwidth, ZWSP glue, empty-hook title clone, and max_history=1 replay guard
        with tempfile.TemporaryDirectory() as td2:
            sd2 = Path(td2)
            self.assertTrue(
                cmg.check_episode_move_novelty(
                    sd2, "e1", hook_text="Stop shipping slow CI builds", cold_open_title="Same Title Here", palette_id="p1", layout_id="l1", max_history=1
                )["ok"]
            )
            self.assertFalse(
                cmg.check_episode_move_novelty(
                    sd2, "e2", hook_text="Stop\u200bshipping\u200bslow\u200bCI\u200bbuilds", cold_open_title="Other", palette_id="p2", layout_id="l2", max_history=1
                )["ok"]
            )
            self.assertFalse(
                cmg.check_episode_move_novelty(
                    sd2, "e3", hook_text="", cold_open_title="Same Title Here", palette_id="alpha beta gamma delta", layout_id="epsilon zeta eta", max_history=1
                )["ok"]
            )
            self.assertTrue(
                cmg.check_episode_move_novelty(
                    sd2, "e4", hook_text="Unique hardware story", cold_open_title="Chip Fix", palette_id="green", layout_id="grid", max_history=1
                )["ok"]
            )
            # e1 still blocked despite max_history=1 on subsequent write
            replay = cmg.check_episode_move_novelty(
                sd2, "e1", hook_text="Brand new copy", cold_open_title="New", palette_id="blue", layout_id="row", max_history=1
            )
            self.assertFalse(replay["ok"])
            self.assertIn("duplicate_episode_id", replay["errors"])

        with tempfile.TemporaryDirectory() as td:
            sd = Path(td)
            target = sd / "real.jsonl"
            target.write_text("", encoding="utf-8")
            os.symlink(target, sd / "episode_moves.jsonl")
            with self.assertRaises(PermissionError):
                cmg.check_episode_move_novelty(
                    sd,
                    "ep-sym",
                    hook_text="Hook",
                    cold_open_title="Title",
                    palette_id="dark",
                    layout_id="stack",
                )


if __name__ == "__main__":
    unittest.main()
