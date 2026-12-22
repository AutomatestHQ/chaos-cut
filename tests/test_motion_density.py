"""Motion density, overlay export, safe-zone/caption collision, and SFX dead-zone gate tests (#145)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TPL = ROOT / "skills/remotion-vertical-short/templates"
QA = ROOT / "skills/video-qa-gate/scripts"
sys.path.insert(0, str(QA))
import motion_density_check as mdc  # noqa: E402


def _balanced_plan_and_overlays() -> tuple[dict, list[dict]]:
    plan = {
        "cold_open_s": 3.0,
        "duration_s": 40.0,
        "last_caption_t1": 36.0,
        "presenter": [
            {"layout": "presenter", "t0": 3.0, "t1": 15.0},
            {"layout": "split", "t0": 15.0, "t1": 27.0},
            {"layout": "presenter", "t0": 27.0, "t1": 36.0},
        ],
        "sfx": [{"t": t, "name": "pop"} for t in (0.5, 6.0, 12.0, 18.0, 24.0, 30.0, 36.0)],
        "sprite": {"style_pack": "omg-retro-8bit", "appearances": [{"id": "s1", "t0": 3.0, "t1": 10.0}]},
    }
    ov = [
        {"id": "cap1", "kind": "caption", "x": 144, "y": 1300, "w": 792, "h": 160, "t0": 3.0, "t1": 36.0},
        {"id": "spr1", "kind": "sprite", "x": 40, "y": 990, "w": 236, "h": 244, "t0": 3.0, "t1": 10.0},
    ]
    # Continuous beat coverage with <= 2.5s bare gap across every presenter segment, >= 3 non-caption kinds
    kinds = ["callout", "prop_pop", "stat_badge", "timeline_card"]
    idx = 0
    t = 3.0
    while t < 36.0:
        t1 = min(36.0, t + 2.5)
        ov.append({"id": f"b{idx}", "kind": kinds[idx % len(kinds)], "x": 160, "y": 900, "w": 700, "h": 180, "t0": t, "t1": t1})
        idx += 1
        t = t1 + 1.0
    return plan, ov


class TestMotionDensityGate(unittest.TestCase):
    def test_balanced_plan_passes_fast(self) -> None:
        plan, ov = _balanced_plan_and_overlays()
        t0 = time.monotonic()
        fails, stats = mdc.check_motion_density(plan, ov, profile="short")
        self.assertLess(time.monotonic() - t0, 0.2)
        self.assertEqual(fails, [], fails)
        self.assertGreaterEqual(len(stats["distinct_non_caption_kinds"]), 3)
        self.assertLessEqual(stats["max_bare_presenter_s"], 3.0)
        self.assertLessEqual(stats["max_sfx_gap_s"], 8.0)

    def test_v1_sparse_plan_catches_all_defects(self) -> None:
        plan = {
            "cold_open_s": 3.0,
            "duration_s": 50.43,
            "last_caption_t1": 48.2,
            "presenter": [
                {"layout": "presenter", "t0": 3.0, "t1": 18.0},
                {"layout": "presenter", "t0": 41.83, "t1": 48.2},
            ],
            "sfx": [{"t": t, "name": "whoosh"} for t in (0.5, 8.0, 16.0, 24.83, 48.23)],
            "sprite": {"style_pack": "omg-retro-8bit", "appearances": [{"id": "s1", "t0": 3.0, "t1": 12.0}]},
        }
        ov = [
            {"id": "cap_tail", "kind": "caption", "x": 144, "y": 1300, "w": 792, "h": 160, "t0": 3.0, "t1": 48.2},
            {"id": "spr1", "kind": "sprite", "x": 40, "y": 990, "w": 236, "h": 244, "t0": 3.0, "t1": 12.0},
            {"id": "call1", "kind": "callout", "x": 160, "y": 920, "w": 700, "h": 150, "t0": 3.5, "t1": 6.0},
        ]
        fails, _ = mdc.check_motion_density(plan, ov, profile="short")
        joined = "\n".join(fails)
        self.assertIn("bare presenter stretch", joined)
        self.assertIn("distinct non-caption overlay kinds", joined)
        self.assertIn("SFX dead zone", joined)

        # Divider colliding with caption + clipped past right safe margin (1080 - 144 = 936)
        ov_div = [*ov, {"id": "div_bad", "kind": "divider", "x": 144, "y": 1340, "w": 840, "h": 20, "t0": 10.0, "t1": 12.0}]
        fails_div, _ = mdc.check_motion_density(plan, ov_div, profile="short")
        joined_div = "\n".join(fails_div)
        self.assertIn("outside safe zones", joined_div)
        self.assertIn("collides with cap_tail", joined_div)

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_export_overlays_emits_custom_beats_and_end_card_fields(self) -> None:
        with tempfile.TemporaryDirectory(prefix="md-exp-") as td:
            d = Path(td)
            (d / "public/data").mkdir(parents=True)
            (d / "public/brand").mkdir(parents=True)
            shutil.copy(ROOT / "shared/house-standards.json", d / "public/brand/house-standards.json")
            shutil.copy(ROOT / "skills/brand-kit-manifest/templates/brand-kit.omg.example.json", d / "public/brand/brand-kit.json")
            sb = json.loads((TPL / "storyboard.example.json").read_text(encoding="utf-8"))
            sb["groups"] = [[0, 1]]
            sb["cta_question"] = "What next?"
            sb["shots"][0]["beats"] = [{"kind": "prop_pop", "t0": 0.2, "t1": 1.4, "title": "BOOM"}]
            sb["custom_overlays"] = [{"id": "stat1", "kind": "stat_badge", "t0": 1.0, "t1": 2.0, "x": 160, "y": 900, "w": 600, "h": 140}]
            (d / "public/data/storyboard.json").write_text(json.dumps(sb), encoding="utf-8")
            (d / "public/data/words.json").write_text(json.dumps({"words": [{"word": "hi", "start": 0.1, "end": 0.5, "lang": "en"}, {"word": "there", "start": 0.6, "end": 1.0, "lang": "en"}]}), encoding="utf-8")
            r = subprocess.run(["node", "--experimental-strip-types", str(TPL / "export_overlays.ts"), str(d), str(d / "out")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            ov = json.loads((d / "out.overlays.json").read_text(encoding="utf-8"))
            kinds = {o["kind"] for o in ov}
            self.assertTrue({"prop_pop", "stat_badge"} <= kinds, kinds)
            plan = json.loads((d / "out.plan.json").read_text(encoding="utf-8"))
            self.assertEqual(plan["end_card_text"], "What next?")
            self.assertEqual(plan["end_card_word_count"], 2)

    def test_malformed_overlays_and_sfx_do_not_crash(self) -> None:
        plan = {"cold_open_s": 0.0, "duration_s": 10.0, "last_caption_t1": 8.0, "presenter": [], "sfx": [{"bad": 1}]}
        with self.assertRaises(ValueError):
            mdc.check_motion_density(plan, [{"id": "bad"}], profile="short")
        plan_ok_sfx = {"cold_open_s": 0.0, "duration_s": 10.0, "last_caption_t1": 8.0, "presenter": [], "sfx": []}
        fails, _ = mdc.check_motion_density(plan_ok_sfx, [{"id": "m1", "kind": "callout"}, {"id": "c1", "kind": "caption"}], profile="short")
        self.assertTrue(any("malformed overlay" in f for f in fails), fails)
        # Reject bool in SFX time & overlay box, and preserve explicit last_caption_t1=0.0
        with self.assertRaises(ValueError):
            mdc.check_motion_density({**plan_ok_sfx, "sfx": [{"t": True}]}, [], profile="short")
        fails_b, stats_b = mdc.check_motion_density(
            {**plan_ok_sfx, "last_caption_t1": 0.0},
            [{"id": "b1", "kind": "callout", "x": True, "y": 200, "w": 100, "h": 100, "t0": 0.0, "t1": 1.0}],
            profile="short",
        )
        self.assertTrue(any("malformed overlay non-numeric" in f for f in fails_b), fails_b)
        self.assertEqual(stats_b["avg_card_gap_s"], 0.0)
        with self.assertRaises(ValueError):
            mdc.check_motion_density({**plan_ok_sfx, "duration_s": True}, [], profile="short")
        with self.assertRaises(ValueError):
            mdc.check_motion_density({**plan_ok_sfx, "cold_open_s": float("nan")}, [], profile="short")
        with self.assertRaises(ValueError):
            mdc.check_motion_density({**plan_ok_sfx, "presenter": [{"t0": True, "t1": 2.0}]}, [], profile="short")


if __name__ == "__main__":
    unittest.main()
