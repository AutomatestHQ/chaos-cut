# SPDX-License-Identifier: Apache-2.0
"""Unit tests for sub30s_twenty_terms_micro_explainer (CDT-CUT-E1)."""
from __future__ import annotations

import importlib.util
import math
import pathlib
import sys
import unittest

MOD_PATH = pathlib.Path(__file__).resolve().parents[1] / "shared/scripts/sub30s_twenty_terms_micro_explainer.py"
spec = importlib.util.spec_from_file_location("micro_explainer", MOD_PATH)
assert spec is not None and spec.loader is not None
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)


class TestSub30sTwentyTermsMicroExplainer(unittest.TestCase):
    def test_stage_and_safe_area_invariants(self) -> None:
        scene = mod.compile_micro_explainer_scene(active_index=20, duration_frames=950)
        self.assertEqual(scene["fps"], 30)
        self.assertEqual(scene["duration_frames"], 900)
        self.assertEqual(scene["vram_mib"], 0)
        self.assertEqual(scene["stage_center"], (540.0, 960.0))
        self.assertLessEqual(scene["stage_bounds"][3], 1581)
        self.assertLess(scene["flip_demo_card"]["x1"], mod.REELS_RIGHT_RAIL_MAX_X)
        self.assertLessEqual(scene["flip_demo_card"]["x1"], mod.COMPANION_SAFE_MAX_X)
        self.assertEqual(scene["companion_safe_max_x"], mod.COMPANION_SAFE_MAX_X)

    def test_fade_the_rest_checklist_two_columns(self) -> None:
        scene = mod.compile_micro_explainer_scene(active_index=7)
        items = scene["checklist"]
        self.assertEqual(len(items), 20)
        self.assertEqual(sum(1 for i in items if i["column"] == 1), 10)
        self.assertEqual(sum(1 for i in items if i["column"] == 2), 10)
        opacities = {i["index"]: i["opacity"] for i in items}
        self.assertEqual(opacities[7], 1.0)
        self.assertEqual(opacities[20], 0.40)

    def test_banner_and_red_timer_ban(self) -> None:
        scene = mod.compile_micro_explainer_scene(
            active_index=20,
            include_cut_timer_guide=True,
            master_render=True,
        )
        self.assertIn("One element grows into the next", scene["banner_pill"]["text"])
        self.assertIn("\u00A0view", scene["banner_pill"]["text"])
        self.assertLessEqual(scene["banner_pill"]["chars"], 38)
        self.assertTrue(scene["red_7seg_timer_banned"])
        self.assertFalse(scene["cut_timer_guide"]["enabled"])
        self.assertTrue(scene["cut_timer_guide"]["stripped_in_master"])
        self.assertEqual(scene["progress_rail"]["font_variant_numeric"], "tabular-nums lining-nums")

    def test_creator_guide_visible_only_non_master(self) -> None:
        scene = mod.compile_micro_explainer_scene(
            active_index=3,
            include_cut_timer_guide=True,
            master_render=False,
        )
        self.assertTrue(scene["cut_timer_guide"]["enabled"])
        self.assertFalse(scene["cut_timer_guide"]["stripped_in_master"])

    def test_flip_radius_compensation_unique_names_and_guards(self) -> None:
        names = set()
        for idx in range(1, 21):
            scene = mod.compile_micro_explainer_scene(active_index=idx)
            card = scene["flip_demo_card"]
            names.add(card["view_transition_name"])
            self.assertEqual(card["compensated_radius_px"], round(card["border_radius_px"] / card["scale"], 3))
        self.assertEqual(len(names), 20)
        with self.assertRaises(ValueError):
            mod.compile_micro_explainer_scene(active_index=0)
        with self.assertRaises(ValueError):
            mod.compile_micro_explainer_scene(active_index=True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            mod.build_flip_demo_card("DT20", scale=math.nan)
        with self.assertRaises(ValueError):
            mod.build_flip_demo_card("DT20", scale=-5.0)
        with self.assertRaises(ValueError):
            mod.build_flip_demo_card("DT20", scale=10**400)
        with self.assertRaises(ValueError):
            mod.build_flip_demo_card("DT20; background:url(x)")
        with self.assertRaises(ValueError):
            mod.compile_micro_explainer_scene(duration_frames=0)
        with self.assertRaises(ValueError):
            mod.compile_micro_explainer_scene(duration_frames=-50)
        card_round = mod.build_flip_demo_card("DT20", scale=1.0004, base_radius_px=24.0)
        self.assertEqual(card_round.scale, 1.0)
        self.assertEqual(card_round.compensated_radius_px, 24.0)


if __name__ == "__main__":
    unittest.main()
