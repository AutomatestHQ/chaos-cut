#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Positive and failing-negative tests for Episode 1 distilled production gates."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared/scripts"))
sys.path.insert(0, str(ROOT / "shared/scripts/narration_render"))

import broadcast_text as bt  # noqa: E402
import house_standards as hs  # noqa: E402
import narr_common as nc  # noqa: E402
import sync_official_logos as sl  # noqa: E402
import text_layout as tl  # noqa: E402

QA_TA = ROOT / "skills/video-qa-gate/scripts/text_alignment.py"
STINGER_SCRIPT = ROOT / "skills/end-card-stinger/scripts/conform_spoken_stinger.py"
FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
]


def _font(size: int = 34):
    for p in FONT_PATHS:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size)


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Ep1StationaryCoplanarSubtitleTests(unittest.TestCase):
    def test_stationary_slots_and_coplanar_cap_band_pass_across_descenders(self) -> None:
        words = ["When", "guard.py", "returns", "exit"]
        f = _font(36)
        lay = tl.layout_caption(words, [f], 1000, 120)
        slots = lay["lines"][0]["slots"]
        # Every word pill shares identical vertical bounds aligned to cap-band midpoint, even on 'guard.py'
        y_pairs = {(s["slot"][1], s["slot"][3]) for s in slots}
        self.assertEqual(len(y_pairs), 1)
        sy0, sy1 = next(iter(y_pairs))
        cap_t, cap_b = tl.cap_band(f, "HE")
        expected_mid = lay["lines"][0]["baseline"] + (cap_t + cap_b) / 2.0
        self.assertLessEqual(abs((sy0 + sy1) / 2.0 - expected_mid), 0.5)

        with tempfile.TemporaryDirectory() as d:
            regs = []
            for idx in range(len(words)):
                im = Image.new("RGB", (1920, 1080), (11, 16, 27))
                arr, _ = bt.caption_plate(
                    words, idx, fonts=[f], size=(1000, 120),
                    fill=(11, 16, 27, 255), outline=(245, 158, 11, 255),
                    text_fill=(203, 213, 225, 255), spoken_fill=(248, 250, 252, 255),
                    active_fill=(11, 16, 27, 255), pill_fill=(255, 213, 79, 255),
                )
                rgba = Image.fromarray(arr, "RGBA")
                im.paste(rgba, (460, 880), rgba)
                fp = Path(d) / f"f_{idx}.png"
                im.save(fp)
                regs.append({
                    "id": f"s{idx}",
                    "kind": "caption",
                    "group": "g1",
                    "image": str(fp),
                    "box": {"x": 460, "y": 880, "w": 1000, "h": 120},
                    "container": {"x": 460, "y": 880, "w": 1000, "h": 120},
                    "inset": 4,
                    "text_colors": [[248, 250, 252], [203, 213, 225]],
                    "highlight_colors": [[255, 213, 79]],
                    "color_tol": 48,
                })
            rp = Path(d) / "regions.json"
            rp.write_text(json.dumps({"regions": regs}), encoding="utf-8")
            res = subprocess.run([sys.executable, str(QA_TA), "check", str(rp)], capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_negative_active_word_padding_reflow_and_descender_sag_fail_closed(self) -> None:
        """Prove both highlight stability and pill_coplanar go RED on a jittering / descender-sagging renderer."""
        words = ["When", "guard.py", "returns", "exit"]
        f = _font(36)
        with tempfile.TemporaryDirectory() as d:
            regs = []
            for active_idx in (0, 1):
                im = Image.new("RGB", (1920, 1080), (11, 16, 27))
                draw = ImageDraw.Draw(im)
                # Buggy renderer: adds +28 px width ONLY on active word AND centres pill on descender ink box (+9 px sag)
                x = 560
                base_y = 950
                for i, wd in enumerate(words):
                    l, t, r, b = tl.ink_box(f, wd)
                    w_ink = r - l
                    if i == active_idx:
                        # Sagging pill dragged down by descenders + extra horizontal padding pushing neighbours
                        draw.rounded_rectangle((x, base_y + t - 2, x + w_ink + 28, base_y + b + 18), radius=10, fill=(255, 213, 79))
                        draw.text((x + 14 - l, base_y), wd, font=f, fill=(11, 16, 27), anchor="ls")
                        x += w_ink + 28 + 18
                    else:
                        draw.text((x - l, base_y), wd, font=f, fill=(248, 250, 252), anchor="ls")
                        x += w_ink + 18
                fp = Path(d) / f"bad_{active_idx}.png"
                im.save(fp)
                regs.append({
                    "id": f"bad{active_idx}",
                    "kind": "caption",
                    "group": "g_bad",
                    "image": str(fp),
                    "box": {"x": 460, "y": 880, "w": 1000, "h": 120},
                    "inset": 4,
                    "text_colors": [[248, 250, 252]],
                    "highlight_colors": [[255, 213, 79]],
                    "color_tol": 48,
                })
            rp = Path(d) / "bad_regions.json"
            rp.write_text(json.dumps({"regions": regs}), encoding="utf-8")
            res = subprocess.run([sys.executable, str(QA_TA), "check", str(rp)], capture_output=True, text=True, timeout=60)
            self.assertNotEqual(res.returncode, 0)
            out = res.stdout + res.stderr
            self.assertIn("FAIL", out)
            self.assertTrue("highlight" in out or "pill_coplanar" in out, out)


    def test_negative_pill_coplanar_alone_fails_on_descender_sagging_pill(self) -> None:
        """Stationary words on one baseline still fail pill_coplanar when pill sags with descenders."""
        words = ["When", "guard.py", "returns", "exit"]
        f = _font(36)
        with tempfile.TemporaryDirectory() as d:
            im = Image.new("RGB", (1920, 1080), (11, 16, 27))
            draw = ImageDraw.Draw(im)
            x, base_y = 560, 950
            for i, wd in enumerate(words):
                l, t, r, b = tl.ink_box(f, wd)
                w_ink = r - l
                if i == 1:  # 'guard.py' pill shifted down by descender depth (+12 px)
                    draw.rounded_rectangle((x - 10, base_y + t + 6, x + w_ink + 10, base_y + b + 16), radius=10, fill=(255, 213, 79))
                    draw.text((x - l, base_y), wd, font=f, fill=(11, 16, 27), anchor="ls")
                else:
                    draw.text((x - l, base_y), wd, font=f, fill=(248, 250, 252), anchor="ls")
                x += w_ink + 28
            fp = Path(d) / "sag_only.png"
            im.save(fp)
            rp = Path(d) / "sag_regions.json"
            rp.write_text(json.dumps({"regions": [{
                "id": "sag1",
                "kind": "caption",
                "checks": ["baseline", "pill_coplanar"],
                "image": str(fp),
                "box": {"x": 460, "y": 880, "w": 1000, "h": 120},
                "inset": 4,
                "text_colors": [[248, 250, 252]],
                "highlight_colors": [[255, 213, 79]],
                "color_tol": 48,
            }]}), encoding="utf-8")
            res = subprocess.run([sys.executable, str(QA_TA), "check", str(rp)], capture_output=True, text=True, timeout=60)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("pill_coplanar", res.stdout + res.stderr)


class Ep1LexiconLogosAndStingerTests(unittest.TestCase):
    def test_code_extension_tts_expansion_and_phonetic_leak_firewall(self) -> None:
        rows = nc.load_lexicon()
        script = "When guard.py blocks config.json in Automatest, hooks win."
        tts_in = nc.apply_lexicon(script, rows, {"always", "on_slip"})
        self.assertIn("guard dot pie", tts_in)
        self.assertIn("config dot jay-son", tts_in)
        self.assertIn("Auto-muh-test", tts_in)
        # ASR transcript saying 'guard dot pie' and 'auto ma test' matches canonical script with 0 edit distance!
        ref_toks = nc.norm_tokens(script, rows)
        hyp_toks = nc.norm_tokens("When guard dot pie blocks config dot jay son in auto ma test hooks win", rows)
        self.assertEqual(ref_toks, hyp_toks)
        # Canonical captions pass leak check; leaked TTS phonetics fail closed
        self.assertEqual(nc.find_tts_respelling_leaks(script, rows), [])
        leaks = nc.find_tts_respelling_leaks("When guard dot pie runs in Auto-muh-test", rows)
        self.assertIn("dot pie", leaks)
        self.assertIn("Auto-muh-test", leaks)

    def test_logo_ink_recall_passes_dual_region_and_rejects_blank_or_half_clipped(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            good = Path(d) / "good.png"
            im = Image.new("RGBA", (300, 100), (0, 0, 0, 0))
            draw = ImageDraw.Draw(im)
            draw.ellipse((15, 15, 85, 85), fill=(56, 189, 248, 255))
            draw.rectangle((110, 32, 280, 68), fill=(248, 250, 252, 255))
            im.save(good)
            self.assertTrue(sl.verify_logo_ink_recall(good, require_dual_regions=True)["ok"])

            clipped = Path(d) / "clipped.png"
            im2 = Image.new("RGBA", (300, 100), (0, 0, 0, 0))
            ImageDraw.Draw(im2).ellipse((15, 15, 85, 85), fill=(56, 189, 248, 255))
            im2.save(clipped)
            rep_bad = sl.verify_logo_ink_recall(clipped, require_dual_regions=True)
            self.assertFalse(rep_bad["ok"])
            self.assertEqual(rep_bad["reason"], "missing_symbol_or_wordmark_ink")

    def test_spoken_stinger_subcaption_erase_cleans_to_under_3_luma(self) -> None:
        stinger = _load_mod("conform_spoken_stinger", STINGER_SCRIPT)
        arr = np.full((360, 640, 3), (12, 16, 26), dtype=np.uint8)
        # Main wordmark untouched at y=110..170; unwanted 'NEW ROUND' subcaption at y=220..255
        arr[110:170, 180:460] = (56, 189, 248)
        arr[225:250, 240:400] = (245, 245, 250)
        cleaned, rep = stinger.erase_subcaption_rect(arr, (230, 218, 410, 258), max_residual_luma=3.0)
        self.assertTrue(rep["ok"], rep)
        self.assertLessEqual(rep["residual_luma_max"], 3.0)
        # Main wordmark remains intact
        self.assertEqual(tuple(cleaned[130, 220]), (56, 189, 248))


if __name__ == "__main__":
    unittest.main()
