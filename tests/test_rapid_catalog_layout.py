# SPDX-License-Identifier: Apache-2.0
"""Unit tests for rapid_catalog_layout.py and shorts_screen_center_gate --check-rapid-catalog."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "shared" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import house_standards  # noqa: E402
import rapid_catalog_layout as rcl  # noqa: E402
import shorts_screen_center_gate as gate  # noqa: E402


class TestRapidCatalogLayout(unittest.TestCase):
    def test_odd_n_7_items_symmetric_and_passes_gate(self) -> None:
        cfg = house_standards.get("shorts_formula.rapid_catalog")
        items = [f"Hook {i}" for i in range(1, 8)]
        spec = rcl.build_rapid_catalog_layout(items, total_duration_s=42.0, notice_text="Notice the hook gate")
        self.assertTrue(spec["ok"], spec)
        self.assertEqual(spec["indexCentroidX"], 540.0)
        self.assertEqual(spec["noticePill"]["leadFrames"], 5)
        self.assertGreaterEqual(spec["noticePill"]["contrastRatio"], 7.0)
        self.assertLessEqual(spec["demoStageBox"][2], int(cfg["demo_stage_right_edge_max_px"]))

        last = spec["items"][-1]
        self.assertTrue(last["centeredOddLast"])
        last_cx = (last["box"][0] + last["box"][2]) * 0.5
        self.assertAlmostEqual(last_cx, 540.0, delta=2.0)
        self.assertEqual(last["companion"]["action"], "stop_guard")
        self.assertEqual(spec["items"][0]["companion"]["action"], "point")

        res = gate.verify_rapid_catalog_bounds(spec)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["alcove_overlap_px"], 0)

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "rc.json"
            p.write_text(json.dumps(spec), encoding="utf-8")
            self.assertEqual(gate.main(["--check-rapid-catalog", str(p)]), 0)

    def test_hard_bans_contrast_stage_right_edge_and_alcove_overlap(self) -> None:
        items = [f"Step {i}" for i in range(1, 7)]
        bad = rcl.build_rapid_catalog_layout(
            items,
            notice_text="Notice way too many words inside this observation pill now",
            notice_fg_hex="#777777",
            notice_bg_hex="#888888",
            companion_package="legacy_companion_v0",
            demo_stage_box=[108, 1180, 820, 1340],
            red_stopwatch_chrome=True,
            letterboxed_16x9=True,
            episode_badge="#01",
            caption_words=10,
            caption_width_px=900,
            stinger_residue_luma=9,
        )
        self.assertFalse(bad["ok"])
        for code in (
            "HB1_NO_RED_STOPWATCH_CHROME",
            "HB2_NO_LETTERBOXED_16X9",
            "HB3_COPLANAR_STATIONARY_CAPTIONS",
            "HB4_NO_EPISODE_NUMBERING_OR_LEGACY_V0",
            "HB6_NO_NEW_ROUND_STINGER_RESIDUE",
        ):
            self.assertIn(code, bad["hardBanViolations"])

        res = gate.verify_rapid_catalog_bounds(bad)
        self.assertFalse(res["ok"])
        self.assertGreater(res["alcove_overlap_px"], 0)
        self.assertTrue(any("notice_pill_contrast" in v for v in res["violations"]))
        self.assertTrue(any("notice_pill_words" in v for v in res["violations"]))
        self.assertTrue(any("demo_stage_right_edge" in v for v in res["violations"]))

        # HB5 em-dash check
        hb5 = rcl.build_rapid_catalog_layout(items, notice_text="Notice\u2014lock")
        self.assertIn("HB5_NO_U2014_EM_DASH", hb5["hardBanViolations"])

    def test_item_count_bounds_and_odd_n_drift_rejected(self) -> None:
        with self.assertRaises(ValueError):
            rcl.build_rapid_catalog_layout(["a", "b", "c", "d"])
        with self.assertRaises(ValueError):
            rcl.build_rapid_catalog_layout([f"x{i}" for i in range(13)])
        spec = rcl.build_rapid_catalog_layout([f"x{i}" for i in range(5)])
        spec["items"][-1]["box"] = [108, 600, 516, 684]
        res = gate.verify_rapid_catalog_bounds(spec)
        self.assertFalse(res["ok"])
        self.assertTrue(any("odd_n_last_row_centroid_x" in v for v in res["violations"]))


        # Odd-N missing box, inverted demo stage, 772.9 truncation, tampered alcove, missing pill, non-bool flag, case/unknown companion all fail closed.
        good = rcl.build_rapid_catalog_layout([f"x{i}" for i in range(5)])
        for mut_name, mut_fn in (
            ("missing_pill", lambda s: s.pop("noticePill")),
            ("zero_lead", lambda s: s["noticePill"].__setitem__("leadFrames", 0)),
            ("inverted_stage", lambda s: s.__setitem__("demoStageBox", [768, 1360, 108, 1080])),
            ("float_772_9", lambda s: s.__setitem__("demoStageBox", [108, 1080, 772.9, 1360])),
            ("tampered_alcove", lambda s: s.__setitem__("companionAlcoveBox", [999, 1800, 1050, 1900])),
            ("non_bool_hb1", lambda s: s.__setitem__("redStopwatchChrome", "false")),
            ("bad_bans_type", lambda s: s.__setitem__("hardBanViolations", "abc")),
            ("missing_odd_box", lambda s: s["items"][-1].pop("box")),
            ("bad_comp", lambda s: s.__setitem__("companionPackage", "LEGACY_COMPANION_V0")),
            ("unknown_comp", lambda s: s.__setitem__("companionPackage", "evil_unknown_v99")),
            ("em_dash_pill", lambda s: s["noticePill"].__setitem__("text", "Notice\u2014bad")),
        ):
            with self.subTest(case=mut_name):
                copy_spec = json.loads(json.dumps(good))
                mut_fn(copy_spec)
                self.assertFalse(gate.verify_rapid_catalog_bounds(copy_spec)["ok"], mut_name)

        self.assertFalse(rcl.build_rapid_catalog_layout([f"x{i}" for i in range(5)], companion_package="LEGACY_COMPANION_V0")["ok"])
        self.assertFalse(rcl.build_rapid_catalog_layout([f"x{i}" for i in range(5)], companion_package="evil_unknown_v99")["ok"])
        with self.assertRaises(ValueError):
            rcl.build_rapid_catalog_layout([f"x{i}" for i in range(5)], total_duration_s=0.1)
        self.assertEqual(rcl.main(["--items", "a", "b"]), 2)


if __name__ == "__main__":
    unittest.main()
