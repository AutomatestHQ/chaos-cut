"""Text alignment and symmetry (owner rule 2026-12-12): house keys, shared layout code, the text_alignment.py gate on synthetic good and bad frames, templates."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "skills/video-qa-gate/scripts"
sys.path.insert(0, str(ROOT / "shared/scripts"))
import house_standards as hs  # noqa: E402
import text_layout as tl  # noqa: E402
import broadcast_text as bt  # noqa: E402

TOOLS = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_tools = unittest.skipUnless(TOOLS or os.environ.get("REQUIRE_TOOLS") == "1", "ffmpeg required")
FONT_PATHS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"]


def font(size: int):
    for p in FONT_PATHS:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size)  # Pillow >= 10.1 ships a scalable fallback face


WHITE, GREY, GOLD, DARK, BG = (248, 250, 252), (203, 213, 225), (255, 213, 79), (11, 16, 27), (11, 16, 27)
PLATE = dict(fill=(11, 16, 27, 255), outline=(245, 158, 11, 255), text_fill=GREY + (255,), spoken_fill=WHITE + (255,), active_fill=DARK + (255,), pill_fill=GOLD + (255,))
CAP_REGION = {"kind": "caption", "inset": 4, "text_colors": [list(WHITE), list(GREY)], "highlight_colors": [list(GOLD)], "color_tol": 48}


def run_gate(regions: list[dict], *extra: str, layout: dict | None = None) -> tuple[int, str]:
    state = ROOT / ".chaos-engine-state"
    with tempfile.TemporaryDirectory(dir=state if state.is_dir() else None) as d:
        rp = Path(d) / "regions.json"
        rp.write_text(json.dumps({"regions": regions}), encoding="utf-8")
        args = [sys.executable, str(QA / "text_alignment.py"), "check", str(rp), *extra]
        if layout is not None:
            lp = Path(d) / "layout.json"
            lp.write_text(json.dumps(layout), encoding="utf-8")
            args += ["--layout", str(lp)]
        r = subprocess.run(args, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr


def frame(w: int, h: int) -> Image.Image:
    return Image.new("RGB", (w, h), BG)


def paste_plate(im: Image.Image, arr: np.ndarray, x: int, y: int) -> None:
    rgba = Image.fromarray(arr, "RGBA")
    im.paste(rgba, (x, y), rgba)


def good_caption(words, active, w=1920, h=1080, x=64, y=940, size=(1368, 92), size_px=34):
    im = frame(w, h)
    arr, lay = bt.caption_plate(words, active, fonts=[font(size_px)], size=size, **PLATE)
    paste_plate(im, arr, x, y)
    return im, lay


def old_style_caption(words, active, w=1920, h=1080, x=64, y=940, size=(1368, 92), size_px=34):
    """The WW2 renderer's way: every word centred by its OWN ink box, drawn at the origin, highlight pill with its own padding."""
    im = frame(w, h)
    d = ImageDraw.Draw(im)
    f = font(size_px)
    cy = y + size[1] // 2
    ms = [(wd, d.textbbox((0, 0), wd, font=f)) for wd in words]
    tot = sum((bb[2] - bb[0]) + 18 for _, bb in ms) + 12 * (len(words) - 1)
    cx = x + (size[0] - tot) // 2
    for i, (wd, bb) in enumerate(ms):
        th = bb[3] - bb[1]
        ty = cy - th // 2 - bb[1] - 2
        if i == active:
            d.rounded_rectangle((cx, cy - 26, cx + (bb[2] - bb[0]) + 18, cy + 26), radius=11, fill=GOLD)
            d.text((cx + 9, ty), wd, font=f, fill=DARK)
        else:
            d.text((cx + 9, ty), wd, font=f, fill=GREY)
        cx += (bb[2] - bb[0]) + 18 + 12
    return im


def region(rid, im_path, **kw):
    r = {"id": rid, "image": str(im_path), "box": {"x": 64, "y": 940, "w": 1368, "h": 92}, "container": {"x": 64, "y": 940, "w": 1368, "h": 92}}
    r.update(CAP_REGION)
    r.update(kw)
    return r


def ink_bottom(f, text):
    return tl.ink_box(f, text)[3]


class HouseKeys(unittest.TestCase):
    def test_text_alignment_keys(self) -> None:
        ta = hs.get("text_alignment")
        for k in ("baseline_dev_px_max", "center_offset_px_max_1080w", "pad_lr_diff_px_max", "pad_tb_diff_px_max", "word_gap_cv_max", "word_gap_spread_px_max",
                  "min_words_for_gap", "highlight_shift_px_max", "line_pitch_dev_px_max", "line_balance_min_ratio", "edge_dev_px_max", "rules", "scope", "measure", "decided"):
            self.assertIn(k, ta, k)
        self.assertLessEqual(ta["baseline_dev_px_max"], 2)
        self.assertLessEqual(ta["center_offset_px_max_1080w"], 4)
        self.assertLessEqual(ta["pad_lr_diff_px_max"], 2)
        self.assertGreater(ta["min_words_for_gap"], 2)
        z = hs.get("safe_zones_1920x1080")
        for k in ("top", "bottom", "left", "right"):
            self.assertIn(k, z)
        self.assertEqual(hs.get("safe_zones_1080x1920.top"), 180)  # the vertical zones are untouched

    def test_youtube_hosted_16x9_bottom_rule(self) -> None:
        """YouTube-hosted 16:9 video keeps text at least 96 px above the bottom (progress bar and controls); never below the plain bottom margin."""
        z = hs.get("safe_zones_1920x1080")
        self.assertGreaterEqual(z["youtube_hosted_bottom_min"], 96)
        self.assertGreaterEqual(z["youtube_hosted_bottom_min"], z["bottom"])
        self.assertEqual((z["top"], z["bottom"], z["left"], z["right"]), (48, 48, 64, 64))
        self.assertIn("controls", z["youtube_hosted_bottom_reason"])

    def test_gate_reads_every_number_from_the_house_file(self) -> None:
        src = (QA / "text_alignment.py").read_text(encoding="utf-8")
        for k in ("baseline_dev_px_max", "center_offset_px_max_1080w", "pad_lr_diff_px_max", "word_gap_cv_max", "highlight_shift_px_max", "safe_zones_1920x1080"):
            self.assertIn(k, src, k)

    def test_qa_gate_runs_it_and_uses_horizontal_zones(self) -> None:
        g = (QA / "qa_gate.sh").read_text(encoding="utf-8")
        for s in ("text_alignment.py", "TEXT_REGIONS_JSON", "need text_alignment", "safe_zones_1920x1080"):
            self.assertIn(s, g, s)


class SharedLayout(unittest.TestCase):
    def test_caption_layout_is_one_baseline_even_gaps_centred(self) -> None:
        f = font(34)
        lay = tl.layout_caption(["pig", "us", "to", "bag", "fly"], [f], 1368, 92)
        (ln,) = lay["lines"]
        slots = sorted(ln["slots"], key=lambda s: s["ink"][0])
        gaps = [b["ink"][0] - a["ink"][2] for a, b in zip(slots, slots[1:])]
        want = lay["gap"] + 2 * lay["slot_pad"]  # constant ink gap, up to pixel rounding of the slot origins
        for g in gaps:
            self.assertLessEqual(abs(g - want), 1, gaps)
        centre = (slots[0]["ink"][0] + slots[-1]["ink"][2]) / 2
        self.assertLessEqual(abs(centre - 1368 / 2), 1.5)
        for s in slots:  # every word sits on the one baseline
            self.assertEqual(s["ink"][3] - tl.ink_box(f, s["text"])[3], ln["baseline"])

    def test_ink_box_includes_left_bearing(self) -> None:
        l, t, r, b = tl.ink_box(font(60), "j")
        self.assertNotEqual(l, 0)  # the glyph's bearing is part of the ink box, advance width is not

    def test_draw_ink_text_centres_on_ink(self) -> None:
        im = Image.new("L", (300, 200), 0)
        d = ImageDraw.Draw(im)
        tl.draw_ink_text(d, "jig", font(60), 150, 120, 255, anchor="center")
        cols = np.where(np.array(im).max(axis=0) > 100)[0]
        self.assertLessEqual(abs((cols[0] + cols[-1]) / 2 - 150), 1.5)

    def test_visual_order_keeps_ltr_runs_inside_rtl(self) -> None:
        ar1, ar2 = "\u0645\u0631\u062d\u0628\u0627", "\u0628\u0643\u0645"
        self.assertEqual(tl.visual_order([ar1, "Half", "Life", "2", ar2], "rtl"), [4, 1, 2, 3, 0])
        self.assertEqual(tl.visual_order(["Hello", "world"], "ltr"), [0, 1])
        self.assertEqual(tl.visual_order([ar1, ar2], "ltr"), [1, 0])

    def test_balanced_wrap_has_no_orphan(self) -> None:
        self.assertEqual(tl.balanced_lines([100, 100, 100, 100, 100], 330, 10), [[0, 1], [2, 3, 4]])
        lines = tl.balanced_lines([200, 60, 60, 60, 60, 200], 420, 10)
        self.assertTrue(all(len(x) >= 2 for x in lines), lines)

    def test_two_lines_share_one_pitch(self) -> None:
        lay = tl.layout_caption(["alpha", "beta", "gamma", "delta", "omega", "sigma"], [font(26)], 330, 140, pad_x=10, max_lines=3)
        bs = [ln["baseline"] for ln in lay["lines"]]
        self.assertGreater(len(bs), 1)
        self.assertEqual(len({b - a for a, b in zip(bs, bs[1:])}), 1)

    def test_stack_is_centred_by_ink(self) -> None:
        items = tl.stack_layout([{"text": "Hamburgefons", "font": font(40)}, {"text": "Quip jag", "font": font(22), "gap": 20}], 100, 400, cx=500)
        self.assertLessEqual(abs((items[0]["top"] - 100) - (400 - (items[-1]["top"] + items[-1]["h"]))), 1)

    def test_pill_text_has_equal_ink_padding(self) -> None:
        im = Image.new("RGBA", (400, 100), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        r = tl.pill_text(d, "LIVE NOW", font(20), x_left=30, cy=50, pad_x=14, pad_v=9, fill=(245, 158, 11, 255), text_fill=(0, 0, 0, 255))
        self.assertEqual(r["ink"][0] - r["rect"][0], r["rect"][2] - r["ink"][2])

    def test_arabic_run_order_in_layout(self) -> None:
        try:
            tl.require_raqm()
        except Exception:
            self.skipTest("Pillow without libraqm")
        ar = next((p for p in ("/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf") if os.path.exists(p)), None)
        if not ar:
            self.skipTest("no Arabic-capable font")
        w = ["\u0645\u0631\u062d\u0628\u0627", "\u0628\u0643\u0645"]
        lay = tl.layout_caption(w, [ImageFont.truetype(ar, 36)], 800, 100, base="rtl", ref="\u0627")
        slots = lay["lines"][0]["slots"]
        first_logical = next(s for s in slots if s["i"] == 0)
        self.assertGreater(first_logical["ink"][0], next(s for s in slots if s["i"] == 1)["ink"][0])  # first word of RTL text sits on the right


class GateSynthetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        state = ROOT / ".chaos-engine-state"
        cls._tmp = tempfile.TemporaryDirectory(dir=state if state.is_dir() else None)
        cls.d = Path(cls._tmp.name)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def save(self, im, name):
        p = self.d / name
        im.save(p)
        return p

    def test_good_caption_passes_in_every_highlight_state(self) -> None:
        words = ["pig", "us", "to", "bag"]
        regs = []
        for a in range(len(words)):
            im, _ = good_caption(words, a)
            regs.append(region("c%d" % a, self.save(im, "good%d.png" % a), group="chunk"))
        rc, out = run_gate(regs)
        self.assertEqual(rc, 0, out)

    def test_old_per_word_centring_fails_baseline(self) -> None:
        im = old_style_caption(["pig", "us", "to", "bag"], None, size_px=50)
        rc, out = run_gate([region("old", self.save(im, "old.png"))])
        self.assertEqual(rc, 1, out)
        self.assertIn("baseline", out)

    def test_block_off_axis_fails(self) -> None:
        im, _ = good_caption(["one", "two", "three"], None, x=64 + 20)  # plate moved, region still declared at the old position
        rc, out = run_gate([region("shifted", self.save(im, "shift.png"))])
        self.assertEqual(rc, 1, out)

    def test_highlight_that_moves_the_layout_fails(self) -> None:
        a, _ = good_caption(["one", "two", "three"], 0)
        b = old_style_caption(["one", "two", "three"], 1)  # a different layout in the second state
        rc, out = run_gate([region("s0", self.save(a, "h0.png"), group="g"), region("s1", self.save(b, "h1.png"), group="g")])
        self.assertEqual(rc, 1, out)

    def _card(self, top_extra):
        im = frame(1920, 1080)
        d = ImageDraw.Draw(im)
        x0, y0, x1, y1 = 340, 245, 1580, 835
        d.rounded_rectangle((x0, y0, x1, y1), radius=28, fill=(13, 20, 36), outline=(245, 158, 11), width=4)
        bt.text_card(d, (x0, y0 + top_extra, x1, y1), [
            {"text": "CHAPTER TWO", "font": font(26), "fill": GREY},
            {"text": "THE BLITZ", "font": font(74), "fill": WHITE, "gap": 30},
            {"text": "Reported by Someone", "font": font(26), "fill": GOLD, "gap": 30}], cx=960)
        return im

    def _card_spec(self, rid, p):
        return {"id": rid, "kind": "card", "image": str(p), "box": {"x": 340, "y": 245, "w": 1240, "h": 590}, "inset": 8,
                "text_colors": [list(WHITE), list(GREY), list(GOLD)], "container": {"x": 340, "y": 245, "w": 1240, "h": 590}, "color_tol": 48}

    def test_symmetric_card_passes(self) -> None:
        rc, out = run_gate([self._card_spec("ok", self.save(self._card(0), "card_ok.png"))])
        self.assertEqual(rc, 0, out)

    def test_lopsided_card_fails(self) -> None:
        rc, out = run_gate([self._card_spec("bad", self.save(self._card(120), "card_bad.png"))])  # whole block pushed down in the card
        self.assertEqual(rc, 1, out)
        self.assertIn("pad_tb", out)

    def _hud(self, margin, clock_margin):
        im = frame(1920, 1080)
        d = ImageDraw.Draw(im)
        bt.hud_row(d, 1920, 76, margin, badge="NEWS 1940s", badge_font=font(20), badge_fill=(245, 158, 11), badge_text=DARK, chapter="CH 02/07 THE BLITZ",
                   chapter_font=font(22), chapter_fill=WHITE, clock="01:12 / 04:48", clock_font=font(22), clock_fill=WHITE)
        if clock_margin != margin:  # redraw the clock off the margin, the way hand-typed offsets did
            d.rectangle((1500, 0, 1919, 75), fill=BG)
            tl.draw_ink_text(d, "01:12 / 04:48", font(22), 1920 - clock_margin, 38 + tl.cap_height(font(22)) // 2, WHITE, anchor="right")
        return im

    def test_hud_margins_symmetric_vs_not(self) -> None:
        spec = lambda p: [{"id": "hud_margins", "kind": "hud", "image": str(p), "box": {"x": 0, "y": 0, "w": 1920, "h": 70}, "container": {"x": 0, "y": 0, "w": 1920, "h": 70}, "checks": ["pad_lr"]}]
        rc, out = run_gate(spec(self.save(self._hud(64, 64), "hud_ok.png")))
        self.assertEqual(rc, 0, out)
        rc, out = run_gate(spec(self.save(self._hud(32, 89), "hud_bad.png")))
        self.assertEqual(rc, 1, out)
        self.assertIn("pad_lr", out)

    def test_horizontal_and_vertical_safe_zones(self) -> None:
        low = {"x": 64, "y": 1040, "w": 1368, "h": 40}
        im, _ = good_caption(["one", "two", "three"], None, y=1040, size=(1368, 40), size_px=20)  # ink below the horizontal bottom margin
        rc, out = run_gate([region("low", self.save(im, "low.png"), box=low, container=low)])
        self.assertEqual(rc, 1, out)
        self.assertIn("safe", out)

        def vreg(p, y):
            b = {"x": 80, "y": y, "w": 780, "h": 120}
            return region("v", p, box=b, container=b)
        imv, _ = good_caption(["one", "two", "three"], None, w=1080, h=1920, x=80, y=1700, size=(780, 120), size_px=40)  # inside the bottom UI zone
        rc, out = run_gate([vreg(self.save(imv, "v_low.png"), 1700)])
        self.assertEqual(rc, 1, out)
        self.assertIn("safe", out)
        imv2, _ = good_caption(["one", "two", "three"], None, w=1080, h=1920, x=80, y=1300, size=(780, 120), size_px=40)
        rc, out = run_gate([vreg(self.save(imv2, "v_ok.png"), 1300)])
        self.assertEqual(rc, 0, out)

    def test_missing_text_is_a_failure_not_a_pass(self) -> None:
        rc, out = run_gate([region("empty", self.save(frame(1920, 1080), "empty.png"))])
        self.assertEqual(rc, 1, out)

    def test_bad_input_exits_2(self) -> None:
        rc, _ = run_gate([{"id": "x"}])
        self.assertEqual(rc, 2)

    def test_layout_data_good_and_bad(self) -> None:
        words = ["pig", "us", "to", "bag"]
        lay = tl.layout_caption(words, [font(34)], 1368, 92)
        rec = tl.caption_region("cap", lay, 64, 940, 1368, 92)
        rec["states"] = [rec["lines"] for _ in range(3)]
        spec = [{"id": "cap", "kind": "caption", "box": rec["box"]}]
        rc, out = run_gate(spec, layout=tl.export_regions(1920, 1080, [rec]))
        self.assertEqual(rc, 0, out)
        bad = json.loads(json.dumps(rec))
        bad["lines"][0]["words"][2]["ink"][0] += 12  # one word nudged sideways: uneven gaps, block off its axis
        bad["lines"][0]["words"][2]["ink"][2] += 12
        rc, out = run_gate(spec, layout=tl.export_regions(1920, 1080, [bad]))
        self.assertEqual(rc, 1, out)
        moved = json.loads(json.dumps(rec))
        moved["states"] = [json.loads(json.dumps(rec["lines"])) for _ in range(3)]
        moved["states"][1][0]["words"][0]["ink"][0] += 3  # a highlight state that moves a word
        moved["states"][1][0]["words"][0]["ink"][2] += 3
        im, _ = good_caption(words, None)  # states are cross-checked next to the pixels of the same frame
        rc, out = run_gate([region("cap", self.save(im, "lay_px.png"))], layout=tl.export_regions(1920, 1080, [rec]))
        self.assertEqual(rc, 0, out)
        rc, out = run_gate([region("cap", self.save(im, "lay_px.png"))], layout=tl.export_regions(1920, 1080, [moved]))
        self.assertEqual(rc, 1, out)
        self.assertIn("layout:highlight", out)

    @needs_tools
    def test_video_input_with_time(self) -> None:
        im, _ = good_caption(["pig", "us", "to", "bag"], None)
        png = self.save(im, "vid.png")
        mp4 = self.d / "vid.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", str(png), "-t", "1", "-r", "30", "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv444p", str(mp4)], check=True)
        r = region("v", "x", t=0.5)
        r.pop("image")
        rc, out = run_gate([r], "--video", str(mp4))
        self.assertEqual(rc, 0, out)

    def test_annotation_writes_crops(self) -> None:
        im, _ = good_caption(["one", "two", "three"], 0)
        ann = self.d / "annot"
        rc, out = run_gate([region("a", self.save(im, "ann.png"))], "--annotate", str(ann))
        self.assertEqual(rc, 0, out)
        self.assertTrue(any(ann.iterdir()))

    def test_example_regions_file_is_valid(self) -> None:
        doc = json.loads((QA.parent / "references/text_regions.example.json").read_text(encoding="utf-8"))
        for r in doc["regions"]:
            self.assertTrue({"id", "kind", "box"} <= set(r), r)
            self.assertTrue("t" in r or "image" in r, r)


class Templates(unittest.TestCase):
    def read(self, p):
        return (ROOT / p).read_text(encoding="utf-8")

    def test_remotion_captions_keep_one_baseline_and_no_layout_change_on_highlight(self) -> None:
        for f in ("shared/remotion/ActivePillCaption.tsx", "shared/remotion-template/RetroKaraokeCaption.tsx"):
            self.assertIn('alignItems: "baseline"', self.read(f), f)
        for f in ("shared/remotion-template/RetroKaraokeCaption.tsx", "skills/remotion-vertical-short/templates/PhraseCaption.tsx"):
            self.assertNotIn("1 + pop", self.read(f), f)

    def test_docs_point_at_the_rule(self) -> None:
        card = self.read("cards/aspects/captions-ar-en.md")
        for s in ("text_layout.py", "text_alignment.py"):
            self.assertIn(s, card, s)
        self.assertTrue((ROOT / "references/house/text-alignment-symmetry.md").is_file())

    def test_phrase_caption_reads_brand_kit_plate_and_yuv420p_arabic_baseline_passes(self) -> None:
        phrase_src = self.read("skills/remotion-vertical-short/templates/PhraseCaption.tsx")
        layout_src = self.read("skills/remotion-vertical-short/templates/layout.ts")
        self.assertIn("captionPlateRgb", phrase_src)
        self.assertIn("captionDimOpacity", phrase_src)
        self.assertIn("captionPlateRgb", layout_src)
        self.assertIn("captionDimOpacity", layout_src)
        kit = json.loads(self.read("skills/brand-kit-manifest/templates/brand-kit.retro.example.json"))
        self.assertEqual(kit["colors"]["captionPlateRgb"], [17, 17, 17])
        self.assertAlmostEqual(kit["colors"]["captionDimOpacity"], 0.62)

        if not TOOLS:
            self.skipTest("ffmpeg required for NVENC-style yuv420p subsampling test")
        handjet = ROOT / "shared/fonts/Handjet-VF.ttf"
        if not handjet.is_file():
            self.skipTest("Handjet-VF.ttf missing")
        # Render narrow Arabic word 'رمز' + 'اللعبة' on [17,17,17] plate, encode through yuv420p 2x2 chroma subsampling
        # at both even and odd Y offsets, and verify text_alignment.py baseline passes cleanly.
        fnt = ImageFont.truetype(str(handjet), 78)
        for y_off in (1360, 1361):
            im = frame(1080, 1920)
            d = ImageDraw.Draw(im)
            d.rectangle((144, 1300, 936, 1480), fill=(17, 17, 17))
            d.text((380, y_off), "رمز", font=fnt, fill=(250, 204, 21))
            d.text((520, y_off), "اللعبة", font=fnt, fill=(255, 255, 255))
            png = ROOT / ".chaos-engine-state"
            with tempfile.TemporaryDirectory(dir=png if png.is_dir() else None) as td:
                in_png = Path(td) / "cap.png"
                mp4 = Path(td) / "cap_yuv420p.mp4"
                im.save(in_png)
                subprocess.run(
                    ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", str(in_png), "-t", "0.2", "-r", "30",
                     "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", str(mp4)],
                    check=True,
                )
                reg = {
                    "id": f"caption_yuv420p_{y_off}",
                    "kind": "caption",
                    "box": {"x": 144, "y": 1300, "w": 792, "h": 180},
                    "t": 0.1,
                    "align": "center",
                    "axis_x": 540,
                    "text_colors": [[255, 255, 255], [250, 204, 21]],
                    "color_tol": 45,
                    "checks": ["baseline", "safe"],
                }
                rc, out = run_gate([reg], "--video", str(mp4))
                self.assertEqual(rc, 0, f"y_off={y_off}: {out}")


if __name__ == "__main__":
    unittest.main()
