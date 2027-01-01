#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for DEMO-01 top HUD collision prevention and DEMO-02 tmux Plan pane safe zones."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))
import live_demo_hud_and_split_pane_safe_zone as hsz  # noqa: E402

try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

LEFT_SHOT = "CHAOS ENGINE LIVE DEMO | STEP 2: BUILD CHAOS BRAIN"
RIGHT_SHOT = "Grok 4.7 session · SessionStart hook + mechanical guards"
PLAN_PANE = (0, 860, 1920, 1080)


def _font(sz: int, *, bold: bool = True):
    paths = (
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
        if bold
        else ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
    )
    for p in paths:
        if Path(p).is_file():
            return ImageFont.truetype(p, size=sz)
    return ImageFont.load_default()


def _pixel_bbox(arr: "np.ndarray", color_rgb: tuple[int, int, int], tol: int = 24) -> tuple[int, int, int, int]:
    """Return rendered pixel bounding box (x0, y0, x1, y1) for pixels matching color_rgb."""
    diff = np.abs(arr[:, :, :3].astype(np.int16) - np.array(color_rgb, dtype=np.int16)).max(axis=2)
    mask = diff <= tol
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return (0, 0, 0, 0)
    return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)


def _channel_delta_bbox(
    hud_arr: "np.ndarray",
    bg_rgb: tuple[int, int, int],
    *,
    channel: int,
    min_delta: int = 16,
) -> tuple[int, int, int, int]:
    """Return full pixel bbox including anti-aliased fringe pixels along an orthogonal RGB channel delta."""
    mask = (hud_arr[:, :, channel].astype(np.int16) - bg_rgb[channel]) > min_delta
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return (0, 0, 0, 0)
    return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)


class TestDemoHudAndSplitPaneSafeZone(unittest.TestCase):
    def test_1080p_and_720p_exact_screenshot_hud_fit(self) -> None:
        for W, m, br, lsz, rsz, mode in ((1920, 64, 220, 28, 24, "tail"), (1280, 40, 180, 26, 22, "middle")):
            fit = hsz.measure_and_fit_hud_row(W, m, LEFT_SHOT, RIGHT_SHOT, badge_right_x=br, gap=22, left_font_size=lsz, right_font_size=rsz, min_center_gap=32, ellipsis_mode=mode)
            self.assertTrue(fit["ok"], msg=fit)
            self.assertLessEqual(fit["left_end_x"] + 32.0, fit["right_start_x"] + 1e-6)
        self.assertEqual(hsz.check_hud_row_collision((240, 20, 1020, 56), (940, 20, 1856, 56))["verdict"], "TOP_HUD_TEXT_COLLISION")

    def test_hud_edge_cases_no_infinite_loop_and_bounds(self) -> None:
        # Regression for P0: left_font_size < min_font_size < right_font_size must terminate cleanly.
        fit = hsz.measure_and_fit_hud_row(400, 40, LEFT_SHOT, RIGHT_SHOT, left_font_size=10, right_font_size=24, min_font_size=14, min_center_gap=32)
        self.assertTrue(fit["ok"], msg=fit)
        self.assertLessEqual(fit["right_font_size"], 14)
        self.assertLessEqual(fit["left_end_x"] + 32.0, fit["right_start_x"] + 1e-6)

        # Zero usable width & empty strings must not crash.
        zero_fit = hsz.measure_and_fit_hud_row(100, 60, LEFT_SHOT, RIGHT_SHOT, min_center_gap=32)
        self.assertFalse(zero_fit["ok"])
        self.assertEqual(zero_fit["left_text"], "")
        self.assertEqual(zero_fit["right_text"], "")
        empty_fit = hsz.measure_and_fit_hud_row(1280, 40, "", "")
        self.assertTrue(empty_fit["ok"])

        with self.assertRaises(ValueError):
            hsz.check_hud_row_collision((1000, 20, 200, 56), (940, 20, 1856, 56))
        with self.assertRaises(ValueError):
            hsz.measure_and_fit_hud_row(1280, 40, "a", "b", left_font_size=0)

    def test_plan_pane_occlusion_gutter_relocate_and_edge_cases(self) -> None:
        naive = (64, 936, 1856, 1032)
        self.assertEqual(hsz.check_caption_plan_pane_occlusion(naive, PLAN_PANE, gutter_gap=16)["verdict"], "CAPTION_OCCLUDES_PLAN_PANE")
        g = hsz.plan_terminal_demo_caption_safe_zone(plan_pane_rect=PLAN_PANE, gutter_gap=16, strategy="reserve_gutter")
        self.assertTrue(g["ok"], msg=g)
        self.assertLessEqual(g["terminal_bottom_y"] + 16, g["caption_top_y"])
        self.assertEqual(hsz.rect_intersection_area(g["caption_rect"], g["mapped_plan_pane_rect"]), 0.0)
        r = hsz.plan_terminal_demo_caption_safe_zone(plan_pane_rect=PLAN_PANE, gutter_gap=16, strategy="relocate_above_pane")
        self.assertTrue(r["ok"], msg=r)
        self.assertEqual(hsz.rect_intersection_area(r["caption_rect"], PLAN_PANE), 0.0)

        # Auto strategy picks reserve_gutter on overlap and standard_bottom when already clear.
        auto_overlap = hsz.plan_terminal_demo_caption_safe_zone(plan_pane_rect=PLAN_PANE, gutter_gap=16, strategy="auto")
        self.assertEqual(auto_overlap["strategy_used"], "reserve_gutter")
        auto_clear = hsz.plan_terminal_demo_caption_safe_zone(plan_pane_rect=(0, 600, 1920, 760), gutter_gap=16, strategy="auto")
        self.assertEqual(auto_clear["strategy_used"], "standard_bottom")

        # Horizontally disjoint side-by-side pane is not occluded by bottom caption.
        disjoint = hsz.check_caption_plan_pane_occlusion((200, 936, 1856, 1032), (0, 860, 160, 1080), gutter_gap=16)
        self.assertTrue(disjoint["ok"], msg=disjoint)

        # Short frame in reserve_gutter and relocate_above_pane consistently fail with TOP_HUD_TEXT_COLLISION.
        short_g = hsz.plan_terminal_demo_caption_safe_zone(frame_h=150, top_hud_height=76, caption_height=96, bottom_margin=20, gutter_gap=16, plan_pane_rect=(0, 90, 1920, 150), strategy="reserve_gutter")
        self.assertFalse(short_g["ok"])
        self.assertEqual(short_g["verdict"], "TOP_HUD_TEXT_COLLISION")
        short_r = hsz.plan_terminal_demo_caption_safe_zone(frame_h=400, top_hud_height=76, caption_height=96, gutter_gap=16, plan_pane_rect=(0, 140, 1920, 400), strategy="relocate_above_pane")
        self.assertFalse(short_r["ok"])
        self.assertEqual(short_r["verdict"], "TOP_HUD_TEXT_COLLISION")

        # Negative gutter_gap, degenerate margins/frame_w, and inverted rects must fail fast with ValueError.
        with self.assertRaises(ValueError):
            hsz.plan_terminal_demo_caption_safe_zone(plan_pane_rect=PLAN_PANE, gutter_gap=-8, strategy="reserve_gutter")
        with self.assertRaises(ValueError):
            hsz.check_caption_plan_pane_occlusion(naive, (0, 1080, 1920, 860), gutter_gap=16)
        with self.assertRaises(ValueError):
            hsz.plan_terminal_demo_caption_safe_zone(frame_w=128, margin_x=64)
        with self.assertRaises(ValueError):
            hsz.plan_terminal_demo_caption_safe_zone(frame_w=100, margin_x=64)
        with self.assertRaises(ValueError):
            hsz.plan_terminal_demo_caption_safe_zone(margin_x=-1)
        with self.assertRaises(ValueError):
            hsz.plan_terminal_demo_caption_safe_zone(bottom_margin=-1)
        with self.assertRaises(ValueError):
            hsz.plan_terminal_demo_caption_safe_zone(top_hud_height=-1)

    def test_standard_bottom_ultra_short_frame_and_boundary(self) -> None:
        top_hud, gutter, cap_h, bottom_m = 76, 16, 96, 48
        exact_h = top_hud + gutter + cap_h + bottom_m  # 236

        # Exact boundary passes with plan_pane_rect=None and with non-occluding pane under auto.
        ok_none = hsz.plan_terminal_demo_caption_safe_zone(
            frame_h=exact_h, top_hud_height=top_hud, gutter_gap=gutter, caption_height=cap_h, bottom_margin=bottom_m,
            plan_pane_rect=None,
        )
        self.assertTrue(ok_none["ok"], msg=ok_none)
        self.assertEqual(ok_none["verdict"], "PASS")
        self.assertEqual(ok_none["strategy_used"], "standard_bottom")
        self.assertEqual(ok_none["caption_top_y"], float(top_hud + gutter))
        self.assertEqual(ok_none["min_caption_top_y"], float(top_hud + gutter))

        side_pane = (0, 92, 48, exact_h)  # horizontally disjoint from caption_rect x0=64
        ok_side = hsz.plan_terminal_demo_caption_safe_zone(
            frame_h=exact_h, top_hud_height=top_hud, gutter_gap=gutter, caption_height=cap_h, bottom_margin=bottom_m,
            plan_pane_rect=side_pane, strategy="auto",
        )
        self.assertTrue(ok_side["ok"], msg=ok_side)
        self.assertEqual(ok_side["strategy_used"], "standard_bottom")
        self.assertEqual(ok_side["mapped_plan_pane_rect"], tuple(float(v) for v in side_pane))

        # 1px shorter fails closed with TOP_HUD_TEXT_COLLISION for both plan_pane_rect=None and non-occluding auto.
        bad_none = hsz.plan_terminal_demo_caption_safe_zone(
            frame_h=exact_h - 1, top_hud_height=top_hud, gutter_gap=gutter, caption_height=cap_h, bottom_margin=bottom_m,
            plan_pane_rect=None,
        )
        self.assertFalse(bad_none["ok"])
        self.assertEqual(bad_none["verdict"], "TOP_HUD_TEXT_COLLISION")
        self.assertEqual(bad_none["strategy_used"], "standard_bottom")
        self.assertIsNone(bad_none["mapped_plan_pane_rect"])
        self.assertEqual(bad_none["terminal_scale_y"], 1.0)
        self.assertEqual(bad_none["caption_top_y"], float(top_hud + gutter - 1))
        self.assertEqual(bad_none["min_caption_top_y"], float(top_hud + gutter))

        bad_side = hsz.plan_terminal_demo_caption_safe_zone(
            frame_h=exact_h - 1, top_hud_height=top_hud, gutter_gap=gutter, caption_height=cap_h, bottom_margin=bottom_m,
            plan_pane_rect=side_pane, strategy="auto",
        )
        self.assertFalse(bad_side["ok"])
        self.assertEqual(bad_side["verdict"], "TOP_HUD_TEXT_COLLISION")
        self.assertEqual(bad_side["strategy_used"], "standard_bottom")
        self.assertEqual(bad_side["mapped_plan_pane_rect"], tuple(float(v) for v in side_pane))

        # Ultra-short frame where naive.y0 < 0 also fails closed with TOP_HUD_TEXT_COLLISION.
        neg_y = hsz.plan_terminal_demo_caption_safe_zone(
            frame_h=100, top_hud_height=top_hud, gutter_gap=gutter, caption_height=cap_h, bottom_margin=bottom_m,
            plan_pane_rect=None,
        )
        self.assertFalse(neg_y["ok"])
        self.assertEqual(neg_y["verdict"], "TOP_HUD_TEXT_COLLISION")
        self.assertLess(neg_y["caption_top_y"], 0.0)

    def test_rect_and_planner_reject_bool_non_numeric_nan_inf_and_pane_out_of_frame(self) -> None:
        bad_vals = (True, False, "10", None, float("nan"), float("inf"), float("-inf"))
        for bad in bad_vals:
            with self.assertRaises(ValueError, msg=f"Rect direct {bad!r}"):
                hsz.Rect(bad, 0, 10, 10)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"Rect x1 {bad!r}"):
                hsz.Rect(0, 0, bad, 10)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"tuple _rect {bad!r}"):
                hsz.check_hud_row_collision((bad, 0, 10, 10), (50, 0, 100, 10))  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"min_center_gap {bad!r}"):
                hsz.check_hud_row_collision((0, 0, 10, 10), (50, 0, 100, 10), min_center_gap=bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"gutter_gap {bad!r}"):
                hsz.check_caption_plan_pane_occlusion((0, 0, 10, 10), (0, 20, 10, 30), gutter_gap=bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"frame_w {bad!r}"):
                hsz.plan_terminal_demo_caption_safe_zone(frame_w=bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"frame_h {bad!r}"):
                hsz.plan_terminal_demo_caption_safe_zone(frame_h=bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"measure frame_w {bad!r}"):
                hsz.measure_and_fit_hud_row(bad, 40, "a", "b")  # type: ignore[arg-type]

        # Non-4-tuple sequence fails closed.
        with self.assertRaises(ValueError):
            hsz.check_hud_row_collision((0, 0, 10), (50, 0, 100, 10))  # type: ignore[arg-type]

        # reserve_gutter overflow when pane.y0 > frame_h fails closed with PLAN_PANE_OUT_OF_FRAME (schema parity).
        oof_g = hsz.plan_terminal_demo_caption_safe_zone(
            frame_w=1920, frame_h=1080, top_hud_height=76, bottom_margin=48, caption_height=96, gutter_gap=16,
            plan_pane_rect=(0, 1200, 1920, 1400), strategy="reserve_gutter",
        )
        self.assertFalse(oof_g["ok"])
        self.assertEqual(oof_g["verdict"], "PLAN_PANE_OUT_OF_FRAME")
        self.assertEqual(oof_g["strategy_used"], "reserve_gutter")
        self.assertIsNone(oof_g["mapped_plan_pane_rect"])
        self.assertEqual(oof_g["terminal_scale_y"], 0.0)
        for key in ("caption_rect", "terminal_bottom_y", "caption_top_y", "naive_check"):
            self.assertIn(key, oof_g)

        # relocate_above_pane when pane.y0 > frame_h or extreme non-finite offset fails closed with PLAN_PANE_OUT_OF_FRAME.
        oof_r = hsz.plan_terminal_demo_caption_safe_zone(
            frame_w=1920, frame_h=1080, top_hud_height=76, bottom_margin=48, caption_height=96, gutter_gap=16,
            plan_pane_rect=(0, 1200, 1920, 1400), strategy="relocate_above_pane",
        )
        self.assertFalse(oof_r["ok"])
        self.assertEqual(oof_r["verdict"], "PLAN_PANE_OUT_OF_FRAME")
        self.assertEqual(oof_r["strategy_used"], "relocate_above_pane")
        self.assertIsNone(oof_r["caption_rect"])
        self.assertFalse(oof_r["fits_below_top_hud"])

        huge_r = hsz.plan_terminal_demo_caption_safe_zone(
            frame_w=1920, frame_h=1080, top_hud_height=76, bottom_margin=48, caption_height=1e308, gutter_gap=16,
            plan_pane_rect=(0, -1e308, 1920, 1080), strategy="relocate_above_pane",
        )
        self.assertFalse(huge_r["ok"])
        self.assertEqual(huge_r["verdict"], "PLAN_PANE_OUT_OF_FRAME")

    def test_r1_strict_int_boundary_subclass_precision_and_overflow(self) -> None:
        # Strict int enforcement on font sizes and step_px (reject bool and float).
        for kw_name in ("left_font_size", "right_font_size", "min_font_size", "step_px"):
            for bad in (True, False, 0.5, 14.0):
                with self.assertRaises(ValueError, msg=f"{kw_name}={bad!r}"):
                    hsz.measure_and_fit_hud_row(1280, 40, LEFT_SHOT, RIGHT_SHOT, **{kw_name: bad})  # type: ignore[arg-type]

        # Exact lower-edge boundary pane.y0 == frame_h fails closed for both strategies.
        for strat in ("reserve_gutter", "relocate_above_pane"):
            res = hsz.plan_terminal_demo_caption_safe_zone(
                frame_w=1920, frame_h=1080, top_hud_height=76, bottom_margin=48, caption_height=96, gutter_gap=16,
                plan_pane_rect=(0, 1080, 1920, 1200), strategy=strat,
            )
            self.assertFalse(res["ok"], msg=(strat, res))
            self.assertEqual(res["verdict"], "PLAN_PANE_OUT_OF_FRAME", msg=(strat, res))
            self.assertEqual(res["strategy_used"], strat)

        # Float64 precision-loss inversion on large ints must fail before float coercion.
        with self.assertRaises(ValueError):
            hsz.Rect(10**20 + 1, 0, 10**20, 10)
        with self.assertRaises(ValueError):
            hsz.Rect(0, 10**20 + 1, 10, 10**20)

        # Rect subclass bypassing __post_init__ must be re-validated in _rect().
        class BypassRect(hsz.Rect):
            def __post_init__(self) -> None:
                pass

        for bad_rect in (
            BypassRect(100, 0, 10, 10),
            BypassRect(True, 0, 10, 10),  # type: ignore[arg-type]
            BypassRect(float("nan"), 0, 10, 10),
            BypassRect(10**20 + 1, 0, 10**20, 10),
        ):
            with self.assertRaises(ValueError, msg=f"BypassRect {bad_rect!r}"):
                hsz.rect_intersection_area(bad_rect, (0, 0, 20, 20))
            with self.assertRaises(ValueError, msg=f"BypassRect hud {bad_rect!r}"):
                hsz.check_hud_row_collision(bad_rect, (200, 0, 300, 20))
            with self.assertRaises(ValueError, msg=f"BypassRect occ {bad_rect!r}"):
                hsz.check_caption_plan_pane_occlusion(bad_rect, (0, 0, 20, 20))

        # 1e308 subtraction/addition overflow fails closed across collision/intersection/occlusion/fit.
        with self.assertRaises(ValueError):
            hsz.check_hud_row_collision((-1e308, 0, -1e308, 10), (1e308, 0, 1e308, 10))
        with self.assertRaises(ValueError):
            hsz.rect_intersection_area((-1e308, 0, 1e308, 10), (-1e308, 0, 1e308, 10))
        with self.assertRaises(ValueError):
            hsz.check_caption_plan_pane_occlusion((0, -1e308, 10, -1e308), (0, 1e308, 10, 1e308))
        with self.assertRaises(ValueError):
            hsz.measure_and_fit_hud_row(1e308, -1e308, "a", "b")

        # estimate_text_width_px and ellipsize_to_width reject bool/nan/inf.
        for bad in (True, False, float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError, msg=f"estimate font_size={bad!r}"):
                hsz.estimate_text_width_px("hello", bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"estimate avg_char_ratio={bad!r}"):
                hsz.estimate_text_width_px("hello", 20, avg_char_ratio=bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"ellipsize font_size={bad!r}"):
                hsz.ellipsize_to_width("hello", bad, 100.0)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"ellipsize max_width={bad!r}"):
                hsz.ellipsize_to_width("hello", 20, bad)  # type: ignore[arg-type]

        # Non-finite and negative finite measure_fn returns fail closed in ellipsize_to_width and measure_and_fit_hud_row.
        for bad_w in (float("nan"), float("inf"), float("-inf"), -1.0, -0.01):
            bad_fn = lambda _t, _s, _w=bad_w: _w
            with self.assertRaises(ValueError, msg=f"ellipsize measure_fn->{bad_w!r}"):
                hsz.ellipsize_to_width("hello world", 20, 50.0, measure_fn=bad_fn)
            with self.assertRaises(ValueError, msg=f"fit measure_fn->{bad_w!r}"):
                hsz.measure_and_fit_hud_row(1280, 40, LEFT_SHOT, RIGHT_SHOT, measure_fn=bad_fn)

        # Negative finite avg_char_ratio fails closed; zero ratio stays non-negative.
        for bad_ratio in (-1.0, -0.001):
            with self.assertRaises(ValueError, msg=f"avg_char_ratio={bad_ratio!r}"):
                hsz.estimate_text_width_px("hello", 20, avg_char_ratio=bad_ratio)
        self.assertGreaterEqual(hsz.estimate_text_width_px("abc", 20, avg_char_ratio=0.0), 0.0)

        # Huge integer font sizes (10**308 and 10**309) fail closed with ValueError (never OverflowError or hang).
        const_fn = lambda _t, _s: 10000.0
        for kw_name in ("left_font_size", "right_font_size", "min_font_size"):
            for huge in (10**308, 10**309):
                with self.assertRaises(ValueError, msg=f"{kw_name}={huge}"):
                    hsz.measure_and_fit_hud_row(
                        1280, 40, LEFT_SHOT, RIGHT_SHOT, measure_fn=const_fn, **{kw_name: huge}
                    )
        with self.assertRaises(ValueError, msg="step_px=10**309"):
            hsz.measure_and_fit_hud_row(1280, 40, LEFT_SHOT, RIGHT_SHOT, measure_fn=const_fn, step_px=10**309)

    def test_caliber_v21_palette_and_end_to_end_qa(self) -> None:
        self.assertEqual(hsz.validate_caliber_v21_palette(["#0F172A", "#005596"])["verdict"], "LEGACY_BLUE_TOKEN_FORBIDDEN")
        self.assertEqual(hsz.validate_caliber_v21_palette(["#0F172A", "#005596FF"])["verdict"], "LEGACY_BLUE_TOKEN_FORBIDDEN")
        qa = hsz.evaluate_demo_hud_qa(left_text=LEFT_SHOT, right_text=RIGHT_SHOT, plan_pane_rect=PLAN_PANE)
        self.assertTrue(qa["ok"], msg=qa)

    def test_neutral_brand_json_and_locked_episodes_invariants(self) -> None:
        brand_raw = (ROOT / "shared" / "brand" / "brand.json").read_text(encoding="utf-8")
        brand = json.loads(brand_raw)
        self.assertEqual(brand["brandName"], "Example Studio")
        self.assertNotIn("#005596", brand_raw.upper())
        logo_check = (ROOT / "skills" / "brand-kit-manifest" / "scripts" / "logo_usage_check.py").read_text(encoding="utf-8")
        self.assertIn("rerender_locked_episodes", logo_check)

    @unittest.skipUnless(HAS_PIL, "Pillow optional")
    def test_broadcast_text_hud_row_pil_non_overlap_and_bitmap_font(self) -> None:
        import broadcast_text as bt
        for W in (1920, 1280):
            img = Image.new("RGBA", (W, 76), (15, 23, 42, 255))
            dr = ImageDraw.Draw(img)
            out = bt.hud_row(dr, W, 76, 40, badge="LIVE DEMO", badge_font=_font(20), badge_fill=(196, 22, 42, 255), badge_text=(248, 250, 252, 255), chapter=LEFT_SHOT, chapter_font=_font(26), chapter_fill=(248, 250, 252, 255), clock=RIGHT_SHOT, clock_font=_font(22), clock_fill=(248, 250, 252, 255), min_center_gap=32)
            self.assertLessEqual(out["chapter_ink"][2] + 32, out["clock_ink"][0] + 1)

        # Default bitmap font (no font_variant, size=10) paired with large TTF clock font must terminate and not overlap.
        img_bm = Image.new("RGBA", (640, 76), (15, 23, 42, 255))
        dr_bm = ImageDraw.Draw(img_bm)
        out_bm = bt.hud_row(
            dr_bm, 640, 76, 24,
            badge="DEMO", badge_font=ImageFont.load_default(), badge_fill=(196, 22, 42, 255), badge_text=(248, 250, 252, 255),
            chapter=LEFT_SHOT, chapter_font=ImageFont.load_default(), chapter_fill=(248, 250, 252, 255),
            clock=RIGHT_SHOT, clock_font=_font(24), clock_fill=(248, 250, 252, 255), min_center_gap=32,
        )
        self.assertTrue(out_bm["hud_fit"]["ok"], msg=out_bm["hud_fit"])
        self.assertLessEqual(out_bm["chapter_ink"][2] + 32, out_bm["clock_ink"][0] + 1)

    @unittest.skipUnless(HAS_PIL, "Pillow optional")
    def test_frame_e2e_pixel_bboxes_across_resolutions_and_mixed_weights(self) -> None:
        """Render full 16:9 RGBA frames and verify rendered pixel bounding boxes (incl. AA fringes) have zero HUD collision and zero Plan-pane occlusion."""
        import broadcast_text as bt

        bg_obsidian = (15, 23, 42, 255)      # #0F172A
        plan_surface = (30, 120, 90, 255)    # orthogonal test mask for Plan split-pane pixel bbox isolation
        badge_red = (196, 22, 42, 255)       # #C4162A
        left_rgb = (255, 23, 42)             # R-only delta over #0F172A for exact AA-inclusive pixel bbox isolation
        right_rgb = (15, 255, 42)            # G-only delta over #0F172A for exact AA-inclusive pixel bbox isolation
        cap_plate_rgb = (0, 51, 92)          # #00335C

        configs = [
            (1280, 720, 40, 64, 72, 32, (0, 560, 1280, 720), "middle"),
            (1920, 1080, 64, 76, 96, 48, (0, 860, 1920, 1080), "tail"),
            (2560, 1440, 80, 92, 112, 60, (0, 1140, 2560, 1440), "tail"),
        ]
        for W, H, margin, bar_h, cap_h, bottom_m, plan_pane, mode in configs:
            for strategy in ("reserve_gutter", "relocate_above_pane"):
                frame = Image.new("RGBA", (W, H), bg_obsidian)
                dr = ImageDraw.Draw(frame)

                out = bt.hud_row(
                    dr, W, bar_h, margin,
                    badge="LIVE DEMO",
                    badge_font=_font(20, bold=True),
                    badge_fill=badge_red,
                    badge_text=(255, 255, 255, 255),
                    chapter=LEFT_SHOT,
                    chapter_font=_font(28, bold=True),
                    chapter_fill=left_rgb + (255,),
                    clock=RIGHT_SHOT,
                    clock_font=_font(22, bold=False),
                    clock_fill=right_rgb + (255,),
                    min_center_gap=32,
                    ellipsis_mode=mode,
                )
                self.assertTrue(out["hud_fit"]["ok"], msg=(W, H, out["hud_fit"]))

                sz_plan = hsz.plan_terminal_demo_caption_safe_zone(
                    frame_w=W, frame_h=H, margin_x=margin, bottom_margin=bottom_m,
                    caption_height=cap_h, top_hud_height=bar_h,
                    plan_pane_rect=plan_pane, gutter_gap=16, strategy=strategy,
                )
                self.assertTrue(sz_plan["ok"], msg=(W, H, strategy, sz_plan))

                mp = tuple(int(round(v)) for v in sz_plan["mapped_plan_pane_rect"])
                cp = tuple(int(round(v)) for v in sz_plan["caption_rect"])
                dr.rectangle((mp[0], mp[1], mp[2] - 1, mp[3] - 1), fill=plan_surface)

                cap_w, cap_h_actual = cp[2] - cp[0], cp[3] - cp[1]
                plate_arr, _ = bt.caption_plate(
                    ["ChaosEngine", "Plan", "pane", "stays", "visible"],
                    active=1,
                    fonts=[_font(26, bold=True), _font(20, bold=True)],
                    size=(cap_w, cap_h_actual),
                    fill=cap_plate_rgb + (255,),
                    outline=badge_red,
                    text_fill=(248, 250, 252, 255),
                    active_fill=(15, 23, 42, 255),
                    pill_fill=(248, 250, 252, 255),
                )
                plate_img = Image.fromarray(plate_arr, "RGBA")
                frame.paste(plate_img, (cp[0], cp[1]), plate_img)

                arr = np.asarray(frame)
                badge_x1 = int(out["badge"]["rect"][2])
                hud_arr = arr[:bar_h, badge_x1:, :]
                left_px_rel = _channel_delta_bbox(hud_arr, bg_obsidian[:3], channel=0)
                right_px_rel = _channel_delta_bbox(hud_arr, bg_obsidian[:3], channel=1)
                left_px = (left_px_rel[0] + badge_x1, left_px_rel[1], left_px_rel[2] + badge_x1, left_px_rel[3])
                right_px = (right_px_rel[0] + badge_x1, right_px_rel[1], right_px_rel[2] + badge_x1, right_px_rel[3])
                self.assertGreater(left_px[2], left_px[0], msg=f"Missing left HUD pixels at {W}x{H}")
                self.assertGreater(right_px[2], right_px[0], msg=f"Missing right HUD pixels at {W}x{H}")
                # Allow 1px AA subpixel fringe tolerance on >= 32px visual gap.
                hud_check = hsz.check_hud_row_collision(left_px, right_px, min_center_gap=31)
                self.assertTrue(hud_check["ok"], msg=f"Rendered HUD pixel collision at {W}x{H}: {hud_check}")

                pane_px = _pixel_bbox(arr, plan_surface[:3], tol=2)
                cap_px = _pixel_bbox(arr, cap_plate_rgb, tol=2)
                self.assertGreater(pane_px[3], pane_px[1], msg=f"Missing plan pane pixels at {W}x{H} {strategy}")
                self.assertGreater(cap_px[3], cap_px[1], msg=f"Missing caption plate pixels at {W}x{H} {strategy}")
                occ_check = hsz.check_caption_plan_pane_occlusion(cap_px, pane_px, gutter_gap=16)
                self.assertTrue(occ_check["ok"], msg=f"Rendered caption/pane overlap at {W}x{H} {strategy}: {occ_check}")
                self.assertEqual(occ_check["overlap_px2"], 0.0)
                self.assertGreaterEqual(cap_px[1], bar_h + 16, msg=f"Caption collides with top HUD at {W}x{H} {strategy}")


if __name__ == "__main__":
    unittest.main()
