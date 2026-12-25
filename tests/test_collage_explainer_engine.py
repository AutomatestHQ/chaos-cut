# SPDX-License-Identifier: Apache-2.0
"""Fast synthetic unit tests for shared/scripts/collage_explainer_engine.py."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
ENGINE_PATH = ROOT / "shared" / "scripts" / "collage_explainer_engine.py"
HS_PATH = ROOT / "shared" / "scripts" / "house_standards.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


hs = _load("house_standards_w3", HS_PATH)
cee = _load("collage_explainer_engine_w3", ENGINE_PATH)


class CollageExplainerEngineTests(unittest.TestCase):
    def test_all_14_narrative_arcs_present_and_normalized(self) -> None:
        self.assertEqual(len(cee.NARRATIVE_ARCS_14), 14)
        for arc_id, spec in cee.NARRATIVE_ARCS_14.items():
            beats = spec["beats"]
            self.assertGreaterEqual(len(beats), 3, msg=arc_id)
            total_ratio = sum(b["ratio"] for b in beats)
            self.assertAlmostEqual(total_ratio, 1.0, places=2, msg=arc_id)

    def test_validate_arc_plan_enforces_hook_camera_croll_aroll_watermark_and_cloud_lockin(self) -> None:
        good = [
            {"id": "a1", "mode": "A", "duration_s": 2.4, "camera_move": "push_in", "watermark": False},
            {"id": "b1", "mode": "B", "duration_s": 4.0, "camera_move": "pan_left", "watermark": None},
            {"id": "c1", "mode": "C", "duration_s": 4.5, "camera_move": "static", "anchor_freeze": True, "watermark": ""},
            {"id": "h1", "mode": "Host", "duration_s": 3.0, "camera_move": "pull_out"},
        ]
        # Generator input materialized cleanly (P1-1)
        res = cee.validate_arc_plan("hook_payoff", (b for b in good), source_aroll_ids=["a1"])
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["beat_count"], 4)

        bad = [
            {
                "id": "a1",
                "mode": "A",
                "duration_s": 3.8,
                "camera_move": " Push_In ",
                "watermark": True,
                "nested": {"meta": [{"provider": "AtlasCloud-v2"}]},
            },
            {
                "id": "c1",
                "mode": "C",
                "duration_s": 3.0,
                "camera_move": "push_in",
                "anchor_freeze": "false",  # truthy non-bool must be rejected!
            },
            {"id": "x1", "mode": "Z_INVALID", "duration_s": 2.0, "camera_move": "static"},
        ]
        res_bad = cee.validate_arc_plan("hook_payoff", bad, source_aroll_ids=["a1", "a2"])
        self.assertFalse(res_bad["ok"])
        joined = " ".join(res_bad["errors"])
        self.assertIn("beat1_hook_exceeds_max", joined)
        self.assertIn("adjacent_camera_repeat:1:push_in", joined)
        self.assertIn("croll_missing_anchor_freeze:1", joined)
        self.assertIn("vendor_watermark_forbidden:0", joined)
        self.assertIn("cloud_lockin_forbidden:0", joined)
        self.assertIn("invalid_beat_mode:2", joined)
        self.assertIn("dropped_aroll_beats:a2", joined)

        # Bare string/mapping rejected for beats and source_aroll_ids (P1-1)
        with self.assertRaises(ValueError):
            cee.validate_arc_plan("hook_payoff", "not-a-list")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            cee.validate_arc_plan("hook_payoff", {"id": "a1"})  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            cee.validate_arc_plan("hook_payoff", good, source_aroll_ids="a1")  # type: ignore[arg-type]

        # Overflowing total_dur caught cleanly (P1-1)
        huge = [
            {"id": "a1", "mode": "A", "duration_s": 1.0},
            {"id": "b1", "mode": "B", "duration_s": 1e308},
            {"id": "b2", "mode": "B", "duration_s": 1e308},
        ]
        res_ov = cee.validate_arc_plan("hook_payoff", huge)
        self.assertFalse(res_ov["ok"])
        self.assertIn("total_duration_overflow", res_ov["errors"])

    def test_single_key_style_world_registry(self) -> None:
        self.assertEqual(len(cee.PAPER_STYLE_WORLDS_10), 10)
        resolved = cee.resolve_style_world({"style_world": "quantum-paper-dark"})
        self.assertEqual(resolved["style_world"], "quantum-paper-dark")
        with self.assertRaises(ValueError):
            cee.resolve_style_world({"theme": "newsprint-editorial", "style_world": "newsprint-editorial"})
        with self.assertRaises(ValueError):
            cee.resolve_style_world({"collage_style": "zine-halftone"})
        with self.assertRaises(KeyError):
            cee.resolve_style_world({"style_world": "unknown-world"})

    def test_torn_paper_mask_deterministic_128x192(self) -> None:
        m1 = cee.generate_torn_paper_mask(128, 192, tear_px=8, roughness=0.55, seed=42)
        m2 = cee.generate_torn_paper_mask(128, 192, tear_px=8, roughness=0.55, seed=42)
        m3 = cee.generate_torn_paper_mask(128, 192, tear_px=8, roughness=0.55, seed=99)
        self.assertEqual(len(m1), 192)
        self.assertEqual(len(m1[0]), 128)
        self.assertEqual(m1, m2)
        self.assertNotEqual(m1, m3)
        self.assertEqual(m1[96][64], 255)
        with self.assertRaises(ValueError):
            cee.generate_torn_paper_mask(True, 64)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            cee.generate_torn_paper_mask(64, 64, roughness=math.nan)

    def test_shadow_cache_once_per_layer_content_invalidation_and_mask_validation(self) -> None:
        mask = cee.generate_torn_paper_mask(64, 64, tear_px=6, seed=7)
        mask_mut = cee.generate_torn_paper_mask(64, 64, tear_px=6, seed=8)
        cache = cee.ShadowCache()
        s1 = cache.get_or_build("card_01", mask, blur_radius=2, opacity=0.4)
        s2 = cache.get_or_build("card_01", mask, blur_radius=2, opacity=0.4)
        s3 = cache.get_or_build("card_01", mask_mut, blur_radius=2, opacity=0.4)
        self.assertIs(s1, s2)
        self.assertIsNot(s1, s3)
        self.assertEqual(cache.build_count, 2)
        self.assertEqual(cache.hit_count, 1)

        # P2-1: length-prefixed layer_id + exact op.hex() prevent key collision
        s_a = cache.get_or_build("a", mask, blur_radius=2, opacity=0.40001)
        s_b = cache.get_or_build("a", mask, blur_radius=2, opacity=0.40002)
        self.assertIsNot(s_a, s_b)
        self.assertEqual(cache.build_count, 4)

        # P2-4: reject bool pixels and out-of-range pixels in box_blur_alpha & ShadowCache
        for bad_mask in ([[True, 0]], [[-1, 0]], [[256, 0]], [[12.5, 0]]):
            with self.assertRaises(ValueError):
                cee.box_blur_alpha(bad_mask, radius=1)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                cache.get_or_build("bad", bad_mask)  # type: ignore[arg-type]

    def test_stop_motion_quantization_12fps_on_30fps_and_bounds(self) -> None:
        self.assertAlmostEqual(cee.quantize_stop_motion_time(0.00, 30, 12), 0.0, places=5)
        self.assertAlmostEqual(cee.quantize_stop_motion_time(0.04, 30, 12), 0.0, places=5)
        self.assertAlmostEqual(cee.quantize_stop_motion_time(0.09, 30, 12), 2.0 / 30.0, places=5)
        self.assertAlmostEqual(cee.quantize_stop_motion_time(0.25, 30, 12), 7.0 / 30.0, places=5)
        for bad_t in (math.nan, math.inf, -0.1, True, 1e308):
            with self.assertRaises(ValueError):
                cee.quantize_stop_motion_time(bad_t)  # type: ignore[arg-type]
        # P1-2: fps cap <= 10000
        with self.assertRaises(ValueError):
            cee.quantize_stop_motion_time(1.0, master_fps=10001, posterize_fps=12)

    def test_easings_endpoints_and_finite_guard(self) -> None:
        for name in cee.EASINGS:
            self.assertAlmostEqual(cee.ease(name, 0.0), 0.0, places=4, msg=name)
            self.assertAlmostEqual(cee.ease(name, 1.0), 1.0, places=4, msg=name)
        with self.assertRaises(ValueError):
            cee.ease("smooth", math.nan)
        with self.assertRaises(ValueError):
            cee.ease("smooth", True)  # type: ignore[arg-type]

    def test_dual_plate_host_filtergraph_clipping_and_injection_guards(self) -> None:
        fg = cee.build_dual_plate_host_filtergraph()
        self.assertIn("colorkey=0x00B140:0.20:0.06", fg["video_filter"])
        self.assertIn("despill=type=green:mix=0.5", fg["video_filter"])
        self.assertIn("podcast_voice_isolator.py --studio-dereverb", fg["voice_command"])
        self.assertIn("master_linear.sh", fg["mastering_command"])
        self.assertFalse(fg["alimiter_auto_level"])
        self.assertTrue(fg["forbid_vendor_watermark"])
        with self.assertRaises(ValueError):
            cee.build_dual_plate_host_filtergraph(allow_clipping_volume_boost=True)
        with self.assertRaises(ValueError):
            cee.build_dual_plate_host_filtergraph(target_lufs=-18.0)
        with self.assertRaises(ValueError):
            cee.build_dual_plate_host_filtergraph(true_peak_dbtp=-1.0)
        with self.assertRaises(ValueError):
            cee.build_dual_plate_host_filtergraph(key_hex="0x00B140,volume=2.0")

    def test_bilingual_stepper_hud_strict_safe_zone_x_le_936_and_sanitization(self) -> None:
        # Verify live house-standards.json alignment: safe_zones_1080x1920.right == 144 -> x <= 936
        sz = hs.get("safe_zones_1080x1920")
        stepper_cfg = hs.get("shorts_formula.rapid_catalog.n_pill_stepper")
        self.assertEqual(sz["right"], 144)
        self.assertEqual(1080 - sz["right"], 936)
        self.assertEqual(stepper_cfg["safe_x_max_px"], 936)
        self.assertEqual(stepper_cfg["safe_y_max_px"], 1500)

        hud = cee.compute_bilingual_stepper_hud(
            total_pills=7,
            active_index=3,
            rtl_badge="{\\an8{x}\u202eإضافات",
            ltr_identifier="{\\pos(0,0)}plugins\u202e",
            canvas_w=1080,
            canvas_h=1920,
        )
        self.assertEqual(hud["safe_zone"]["x_max"], 936)
        self.assertEqual(hud["safe_zone"]["y_max"], 1500)
        self.assertEqual(len(hud["pills"]), 7)
        self.assertTrue(hud["pills"][2]["active"])
        self.assertFalse(hud["pills"][0]["active"])
        self.assertEqual(hud["pills"][0]["label"], "01")
        self.assertEqual(hud["pills"][6]["label"], "07")
        for p in hud["pills"]:
            self.assertGreaterEqual(p["x"], 64)
            self.assertLessEqual(p["x"] + p["w"], 936)
            self.assertGreaterEqual(p["y"], 220)
            self.assertLessEqual(p["y"] + p["h"], 1500)

        # Badges must also remain strictly inside x <= 936 and y <= 1500
        self.assertLessEqual(hud["rtl_badge"]["x"] + hud["rtl_badge"]["w"], 936)
        self.assertLessEqual(hud["ltr_identifier"]["x"] + hud["ltr_identifier"]["w"], 936)
        self.assertLessEqual(hud["rtl_badge"]["y"] + hud["rtl_badge"]["h"], 1500)

        # Balanced Unicode isolation + libass/BiDi override stripping
        self.assertEqual(hud["rtl_badge"]["text"], "\u2067إضافات\u2069")
        self.assertEqual(hud["ltr_identifier"]["text"], "\u2066plugins\u2069")

        # Stale unsafe runbook bounds (1016 / 1216) must fail closed on 1080x1920
        for stale_xmax in (1016, 1216):
            with self.assertRaises(ValueError):
                cee.compute_bilingual_stepper_hud(7, 1, "إضافات", "plugins", safe_x_max=stale_xmax)
        # P2-4: cannot exceed house max_pills (9)
        with self.assertRaises(ValueError):
            cee.compute_bilingual_stepper_hud(10, 1, "إضافات", "plugins", max_pills=10)
        # Bool params rejected
        with self.assertRaises(ValueError):
            cee.compute_bilingual_stepper_hud(True, 1, "إضافات", "plugins")  # type: ignore[arg-type]

        # Max 9 pills also fits cleanly inside x <= 936
        hud9 = cee.compute_bilingual_stepper_hud(9, 9, "إضافات", "plugins")
        self.assertEqual(len(hud9["pills"]), 9)
        self.assertLessEqual(hud9["pills"][-1]["x"] + hud9["pills"][-1]["w"], 936)


if __name__ == "__main__":
    unittest.main()
