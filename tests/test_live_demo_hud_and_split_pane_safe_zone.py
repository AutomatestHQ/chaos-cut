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
    """Return actual rendered pixel bounding box (x0, y0, x1, y1) for pixels matching color_rgb."""
    diff = np.abs(arr[:, :, :3].astype(np.int16) - np.array(color_rgb, dtype=np.int16)).max(axis=2)
    mask = diff <= tol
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

    def test_plan_pane_occlusion_gutter_and_relocate(self) -> None:
        naive = (64, 936, 1856, 1032)
        self.assertEqual(hsz.check_caption_plan_pane_occlusion(naive, PLAN_PANE, gutter_gap=16)["verdict"], "CAPTION_OCCLUDES_PLAN_PANE")
        g = hsz.plan_terminal_demo_caption_safe_zone(plan_pane_rect=PLAN_PANE, gutter_gap=16, strategy="reserve_gutter")
        self.assertTrue(g["ok"], msg=g)
        self.assertLessEqual(g["terminal_bottom_y"] + 16, g["caption_top_y"])
        self.assertEqual(hsz.rect_intersection_area(g["caption_rect"], g["mapped_plan_pane_rect"]), 0.0)
        r = hsz.plan_terminal_demo_caption_safe_zone(plan_pane_rect=PLAN_PANE, gutter_gap=16, strategy="relocate_above_pane")
        self.assertTrue(r["ok"], msg=r)
        self.assertEqual(hsz.rect_intersection_area(r["caption_rect"], PLAN_PANE), 0.0)

    def test_caliber_v21_palette_and_end_to_end_qa(self) -> None:
        self.assertEqual(hsz.validate_caliber_v21_palette(["#0F172A", "#005596"])["verdict"], "LEGACY_BLUE_TOKEN_FORBIDDEN")
        qa = hsz.evaluate_demo_hud_qa(left_text=LEFT_SHOT, right_text=RIGHT_SHOT, plan_pane_rect=PLAN_PANE)
        self.assertTrue(qa["ok"], msg=qa)

    def test_neutral_brand_json_and_locked_episodes_invariants(self) -> None:
        brand = json.loads((ROOT / "shared" / "brand" / "brand.json").read_text(encoding="utf-8"))
        self.assertEqual(brand["brandName"], "Example Studio")
        for kit_path in (ROOT / "skills" / "brand-kit-manifest" / "templates").glob("*.json"):
            kit = json.loads(kit_path.read_text(encoding="utf-8"))
            if "rerender_locked_episodes" in kit:
                self.assertIs(kit["rerender_locked_episodes"], False, msg=str(kit_path))

    @unittest.skipUnless(HAS_PIL, "Pillow optional")
    def test_broadcast_text_hud_row_pil_non_overlap(self) -> None:
        import broadcast_text as bt
        for W in (1920, 1280):
            img = Image.new("RGBA", (W, 76), (15, 23, 42, 255))
            dr = ImageDraw.Draw(img)
            out = bt.hud_row(dr, W, 76, 40, badge="LIVE DEMO", badge_font=_font(20), badge_fill=(196, 22, 42, 255), badge_text=(248, 250, 252, 255), chapter=LEFT_SHOT, chapter_font=_font(26), chapter_fill=(248, 250, 252, 255), clock=RIGHT_SHOT, clock_font=_font(22), clock_fill=(248, 250, 252, 255), min_center_gap=32)
            self.assertLessEqual(out["chapter_ink"][2] + 32, out["clock_ink"][0] + 1)

    @unittest.skipUnless(HAS_PIL, "Pillow optional")
    def test_frame_e2e_pixel_bboxes_across_resolutions_and_mixed_weights(self) -> None:
        """Render full 16:9 RGBA frames and verify rendered pixel bounding boxes have zero HUD collision and zero Plan-pane occlusion."""
        import broadcast_text as bt

        bg_obsidian = (15, 23, 42, 255)      # #0F172A
        plan_surface = (30, 120, 90, 255)    # orthogonal test mask for Plan split-pane pixel bbox isolation
        badge_red = (196, 22, 42, 255)       # #C4162A
        left_rgb = (248, 250, 252)           # #F8FAFC (chapter ink)
        right_rgb = (74, 222, 50)            # #4ADE32 (orthogonal chroma tag for exact pixel bbox isolation)
        cap_plate_rgb = (0, 51, 92)          # #00335C

        configs = [
            # (W, H, margin, bar_h, cap_h, bottom_m, plan_rect, mode)
            (1280, 720, 40, 64, 72, 32, (0, 560, 1280, 720), "middle"),
            (1920, 1080, 64, 76, 96, 48, (0, 860, 1920, 1080), "tail"),
            (2560, 1440, 80, 92, 112, 60, (0, 1140, 2560, 1440), "tail"),
        ]
        for W, H, margin, bar_h, cap_h, bottom_m, plan_pane, mode in configs:
            for strategy in ("reserve_gutter", "relocate_above_pane"):
                frame = Image.new("RGBA", (W, H), bg_obsidian)
                dr = ImageDraw.Draw(frame)

                # 1. Top HUD with bold left chapter vs regular right session label (mixed weights).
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

                # 2. Plan terminal split pane + burned-in caption safe zone.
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
                left_px_rel = _pixel_bbox(hud_arr, left_rgb, tol=8)
                right_px_rel = _pixel_bbox(hud_arr, right_rgb, tol=8)
                left_px = (left_px_rel[0] + badge_x1, left_px_rel[1], left_px_rel[2] + badge_x1, left_px_rel[3])
                right_px = (right_px_rel[0] + badge_x1, right_px_rel[1], right_px_rel[2] + badge_x1, right_px_rel[3])
                self.assertGreater(left_px[2], left_px[0], msg=f"Missing left HUD pixels at {W}x{H}")
                self.assertGreater(right_px[2], right_px[0], msg=f"Missing right HUD pixels at {W}x{H}")
                hud_check = hsz.check_hud_row_collision(left_px, right_px, min_center_gap=32)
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
