#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for reusable anime mouth drawing + kuchipaku timing standard (#66) and #59 layered no-warp rules."""
from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO_ROOT / "skills/anime-drawn-mouth-set"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


timing_mod = _load("mouth_timing", SKILL_DIR / "scripts/mouth_timing.py")
gen_mod = _load("generate_mouth_set", SKILL_DIR / "scripts/generate_mouth_set.py")
qa_mod = _load("mouth_qa", SKILL_DIR / "scripts/mouth_qa.py")


class TestAnimeMouthStandard66And59(unittest.TestCase):
    def setUp(self) -> None:
        base = REPO_ROOT / ".chaos-engine-state" / "logs"
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="mouth-std-test-", dir=base))

    def tearDown(self) -> None:
        if self.tmp.exists():
            shutil.rmtree(self.tmp)

    def test_skill_doc_has_cited_sources_and_first_adopter(self) -> None:
        doc = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("https://", doc)
        self.assertIn("Preston Blair", doc)
        self.assertIn("kuchipaku", doc.lower())
        self.assertIn("<brand-overlay>/characters/<anime-presenter>", doc)
        self.assertNotIn("\u2014", doc)
        # Schemas parse as valid JSON
        t_schema = json.loads((SKILL_DIR / "schemas/mouth-timing-v1.schema.json").read_text(encoding="utf-8"))
        s_schema = json.loads((SKILL_DIR / "schemas/mouth-spec-v1.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(t_schema["properties"]["schema"]["const"], "mouth-timing/v1")
        self.assertEqual(s_schema["properties"]["schema"]["const"], "mouth-spec/v1")

    def test_timing_mapper_zero_holds_under_min_and_keeps_all_protected_cues(self) -> None:
        # Synthetic line with rapid cues, very short protected A (M/B/P), G (F/V), F (OO/W), and wide D
        cues = [
            {"start": 0.00, "end": 0.20, "value": "X"},
            {"start": 0.20, "end": 0.23, "value": "A"},  # 1.8 frames -> must survive and grow to >= 5
            {"start": 0.23, "end": 0.45, "value": "D"},  # long D -> gets C tween
            {"start": 0.45, "end": 0.48, "value": "B"},  # short non-protected -> absorbed into more open neighbour
            {"start": 0.48, "end": 0.51, "value": "G"},  # 1.8 frames protected F/V -> must survive >= 5
            {"start": 0.51, "end": 0.72, "value": "C"},
            {"start": 0.72, "end": 0.75, "value": "F"},  # 1.8 frames protected OO/W -> must survive >= 5
            {"start": 0.75, "end": 1.00, "value": "X"},
        ]
        frames = timing_mod.map_cues(cues, 60, timing_mod.DEFAULT_TIMING_CFG)
        self.assertEqual(len(frames), 60)
        st = timing_mod.timing_stats(frames, cues, timing_mod.DEFAULT_TIMING_CFG)
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["holds_under_min"], 0)
        self.assertEqual(st["protected_dropped"], [])
        self.assertGreaterEqual(st["protected_counts"]["A"], 1)
        self.assertGreaterEqual(st["protected_counts"]["G"], 1)
        self.assertGreaterEqual(st["protected_counts"]["F"], 1)
        self.assertIn("C", frames, "expected C tween before wide D")

    def test_generator_rebuilds_mouth_set_for_new_avatar_and_nowarp_gate(self) -> None:
        # Create a synthetic new avatar head plate (320x320) with warm skin + dark ink brow/moustache
        w, h = 320, 320
        plate = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(plate)
        d.ellipse([60, 40, 260, 280], fill=(226, 188, 160, 255), outline=(26, 20, 18, 255), width=4)
        plate_path = self.tmp / "new_avatar_plate.png"
        plate.save(plate_path)

        spec = {
            "schema": "mouth-spec/v1",
            "canvas": [w, h],
            "mouth_anchor": [160, 200],
            "lip_half_width": 30,
            "mouth_box": [110, 170, 210, 255],
            "ink_width_px": 2.2,
            "smile_asymmetry_px": 2.0,
            "facial_hair": {
                "moustache_y_offset": -4,
                "soul_patch_y_offset": 16,
                "soul_patch_radius": [7, 4],
            },
        }
        out_dir = self.tmp / "mouths"
        written = gen_mod.generate_mouth_set(plate_path, spec, out_dir)
        self.assertEqual(set(written.keys()), set(gen_mod.SHAPES))
        layers = {}
        for sh, p in written.items():
            self.assertTrue(p.is_file())
            im = Image.open(p)
            self.assertEqual(im.size, (w, h), f"mouth_{sh} canvas mismatch")
            self.assertEqual(im.mode, "RGBA")
            layers[sh] = np.asarray(im, dtype=np.uint8)

        # Verify size order: D has more opaque pixels than B and C, and B < C
        area = {sh: int(np.count_nonzero(layers[sh][..., 3] > 32)) for sh in ("B", "C", "D")}
        self.assertGreater(area["D"], area["C"], area)
        self.assertGreater(area["C"], area["B"], area)

        # Contact sheet builds cleanly (old-vs-new mode)
        sheet = qa_mod.build_contact_sheet(plate_path, out_dir, self.tmp / "sheet.png", spec["mouth_box"], old_mouths_dir=out_dir)
        self.assertTrue(sheet.is_file())

        # No-warp identity gate PASSES on rigid composites and FAILS on warped mouth or wrong id
        plate_arr = np.asarray(plate, dtype=np.uint8)
        seq = ["X", "A", "C", "D", "G", "F"]
        rendered = [qa_mod.alpha_over_rgba(plate_arr, layers[m]) for m in seq]
        pass_res = qa_mod.check_nowarp_identity(rendered, plate_arr, layers, seq, spec["mouth_box"])
        self.assertTrue(pass_res["ok"], pass_res)

        # Warp frame 3 vertically (stretch mouth crop) -> must FAIL
        warped = list(rendered)
        x0, y0, x1, y1 = spec["mouth_box"]
        bad_fr = warped[3].copy()
        crop_im = Image.fromarray(bad_fr[y0:y1, x0:x1], mode="RGBA")
        stretched = crop_im.resize((x1 - x0, int((y1 - y0) * 1.25))).crop((0, 0, x1 - x0, y1 - y0))
        bad_fr[y0:y1, x0:x1] = np.asarray(stretched, dtype=np.uint8)
        warped[3] = bad_fr
        fail_warp = qa_mod.check_nowarp_identity(warped, plate_arr, layers, seq, spec["mouth_box"])
        self.assertFalse(fail_warp["ok"], fail_warp)

        # Wrong logged mouth id -> must FAIL
        wrong_ids = ["X", "A", "C", "B", "G", "F"]
        fail_id = qa_mod.check_nowarp_identity(rendered, plate_arr, layers, wrong_ids, spec["mouth_box"])
        self.assertFalse(fail_id["ok"], fail_id)

        # Mismatched / empty logged_ids length -> must FAIL
        fail_len = qa_mod.check_nowarp_identity(rendered, plate_arr, layers, [], spec["mouth_box"])
        self.assertFalse(fail_len["ok"], fail_len)

    def test_first_adopter_v4final2_timing_conforms_to_schema(self) -> None:
        v4_timing = json.loads(
            (overlay_path("shared/characters/anime-presenter-v4/mouths/mouth_timing.json")).read_text(encoding="utf-8")
        )
        self.assertEqual(timing_mod.validate_config(v4_timing), [])


if __name__ == "__main__":
    unittest.main()
