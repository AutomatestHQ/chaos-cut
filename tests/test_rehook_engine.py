# SPDX-License-Identifier: Apache-2.0
"""Unit tests for shared/scripts/rehook_engine.py (`[RHK-CUT-E1]`)."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import rehook_engine as rhk  # noqa: E402


class TestChaosCutRehookEngine(unittest.TestCase):
    def test_catalog_covers_all_20_archetypes_and_5_families(self) -> None:
        cat = rhk.get_rehook_catalog()
        self.assertEqual(len(cat), 20)
        ids = [row["id"] for row in cat]
        self.assertEqual(ids, [f"RHK-{i:02d}" for i in range(1, 21)])
        families = {row["family"] for row in cat}
        self.assertEqual(
            families,
            {
                "curiosity_loop",
                "pattern_interrupt",
                "stakes_escalation",
                "empirical_contrast",
                "convergence_reveal",
            },
        )
        for row in cat:
            self.assertLessEqual(len(row["defaultBadgeEn"].split()), 5)
            self.assertLessEqual(len(row["defaultBadgeAr"].split()), 5)
            self.assertNotIn("\u2014", row["defaultBadgeEn"])
            self.assertNotIn("\u2014", row["defaultBadgeAr"])

    def test_plan_shorts_and_validate_passes_cleanly(self) -> None:
        plan = rhk.plan_episode_rehooks(
            mode="automatest-shorts",
            speech_duration_s=43.2,
            cold_open_end_s=3.2,
            fps=30,
            language="ar",
            spoken_transcript="النهاردة هنجرب بالPlaywright إزاي نمنع الflaky tests",
            requested_logos=["Playwright"],
            theme_mode="dark",
        )
        verdict = rhk.validate_rehook_plan(plan)
        self.assertTrue(verdict["ok"], verdict["violations"])
        self.assertGreaterEqual(verdict["rehookCount"], 4)
        self.assertGreaterEqual(verdict["distinctFamilies"], 2)
        self.assertLessEqual(verdict["maxObservedGapSec"], 9.5)

        tracks = rhk.export_remotion_rehook_tracks(plan)
        self.assertEqual(tracks["schema"], "remotion-rehook-tracks/v1")
        self.assertEqual(len(tracks["rehookOverlays"]), verdict["rehookCount"])
        for ov in tracks["rehookOverlays"]:
            self.assertFalse(ov["motion"]["cssTransitionsAllowed"])
            self.assertEqual(ov["motion"]["noSpringOn"], ["opacity", "colour"])

    def test_pure_latin_callout_isolated_with_bdi_in_rtl_card(self) -> None:
        html_latin = rhk.format_bidi_callout_html("Level 2: Harder", rtl_card=True)
        self.assertEqual(html_latin, '<span><bdi dir="ltr">Level 2: Harder</bdi></span>')
        html_ar = rhk.format_bidi_callout_html("ركز في التفصيلة دي", rtl_card=True)
        self.assertEqual(html_ar, "<span>ركز في التفصيلة دي</span>")

    def test_training_and_launch_16x9_modes_respect_youtube_safe_zones(self) -> None:
        for mode, dur, fps in (("automatest-training", 150.0, 30), ("automatest-launch", 48.0, 60)):
            plan = rhk.plan_episode_rehooks(mode=mode, speech_duration_s=dur, fps=fps, theme_mode="light")
            verdict = rhk.validate_rehook_plan(plan)
            self.assertTrue(verdict["ok"], f"{mode} failed: {verdict['violations']}")
            for ev in plan["rehooks"]:
                self.assertLessEqual(ev["box"][3], 984)
                self.assertEqual(ev["tokens"]["fgHex"], rhk.CALIBER_INK)

    def test_hard_bans_hb1_hb3_hb4_hb5_and_5s_story_cap_fail_closed(self) -> None:
        base = rhk.plan_episode_rehooks(
            mode="omg-shorts",
            speech_duration_s=38.0,
            archetypes=["RHK-11", "RHK-13", "RHK-16", "RHK-20"],
        )
        tampered = copy.deepcopy(base)
        tampered["rehooks"][0]["redStopwatchChrome"] = True
        tampered["rehooks"][0]["tabularNumerals"] = False
        tampered["rehooks"][1]["endFrame"] = tampered["rehooks"][1]["startFrame"] + 165  # 5.5s > 5.0s
        tampered["rehooks"][2]["badgeText"] = "Ep #01 — Option A vs Option B extra"
        tampered["rehooks"][2]["activeWordShiftPx"] = 2
        tampered["companionPackage"] = "legacy_companion_v0"

        verdict = rhk.validate_rehook_plan(tampered)
        self.assertFalse(verdict["ok"])
        codes = {v["code"] for v in verdict["violations"]}
        self.assertIn("HB1_NO_RED_STOPWATCH_CHROME", codes)
        self.assertIn("RHK_COUNTDOWN_NON_TABULAR", codes)
        self.assertIn("RHK_FIVE_SECOND_STORY_OVERFLOW", codes)
        self.assertIn("HB3_ONSCREEN_WORDS_OR_CAPTION_SHIFT", codes)
        self.assertIn("HB4_NO_EPISODE_NUMBERING_OR_LEGACY_V0", codes)
        self.assertIn("HB5_NO_U2014_EM_DASH", codes)

    def test_open_loop_payoff_dissolve_face_alcove_and_logo_firewall(self) -> None:
        base = rhk.plan_episode_rehooks(
            mode="automatest-shorts",
            speech_duration_s=34.0,
            spoken_transcript="Testing clean browser reliability today",
            archetypes=["RHK-01", "RHK-17", "RHK-08", "RHK-15"],
        )
        tampered = copy.deepcopy(base)
        payoff_f = tampered["rehooks"][0]["payoffFrame"]
        tampered["pixelDissolveFrames"] = [[payoff_f - 4, payoff_f + 6]]
        tampered["rehooks"][2]["payoffFrame"] = tampered["speechEndFrame"] + 15
        tampered["rehooks"][1]["requestedLogos"] = ["Cypress"]
        tampered["rehooks"][1]["box"] = [780, 1180, 920, 1280]  # overlaps alcove [792, 1159, 984, 1366]
        tampered["faceKeepoutBoxes"] = [[100, 300, 620, 820]]
        tampered["rehooks"][3]["box"] = [140, 500, 680, 620]  # overlaps faceKeepoutBoxes
        tampered["rehooks"][3]["tokens"]["accentHex"] = "#" + "005596"

        verdict = rhk.validate_rehook_plan(tampered)
        self.assertFalse(verdict["ok"])
        codes = {v["code"] for v in verdict["violations"]}
        self.assertIn("RHK_DISSOLVE_OVER_PAYOFF", codes)
        self.assertIn("RHK_UNRESOLVED_OPEN_LOOP", codes)
        self.assertIn("HB_LOGO_UNMENTIONED", codes)
        self.assertIn("RHK_ALCOVE_OR_SAFEZONE_VIOLATION", codes)
        self.assertIn("RHK_FACE_KEEPOUT_OVERLAP", codes)
        self.assertIn("RHK_CALIBER_BRAND_HEX_FORBIDDEN", codes)

    def test_symlink_plan_file_refused_and_cli_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = rhk.plan_episode_rehooks(mode="automatest-shorts", speech_duration_s=36.0)
            plan_file = root / "rehook_plan.json"
            plan_file.write_text(json.dumps(plan), encoding="utf-8")

            link_file = root / "symlink_plan.json"
            os.symlink(plan_file, link_file)
            with self.assertRaises((OSError, ValueError)):
                rhk.safe_read_regular_json(link_file)

            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "rehook_engine.py"), "validate", "--plan-json", str(plan_file)],
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])

    def test_r1_adversarial_bypasses_fail_closed(self) -> None:
        base = rhk.plan_episode_rehooks(mode="retro-shorts", speech_duration_s=38.0)
        self.assertTrue(rhk.validate_rehook_plan(base)["ok"])

        t = copy.deepcopy(base)
        t["maxRehookGapSec"] = float("nan")
        t["pixelDissolveFrames"] = ["bad"]
        t["faceKeepoutBoxes"] = [[100, 100, 50, 200]]
        t["rehooks"][0]["badgeText"] = "OK"
        t["rehooks"][0]["badgeHtml"] = '<img src=x onerror=alert(1)>&mdash; Ep #01'
        t["rehooks"][0]["family"] = "fake_family"
        t["rehooks"][0]["activeWordShiftPx"] = 0.5
        t["rehooks"][0]["requestedLogos"] = "Playwright"
        t["rehooks"][0]["tokens"]["accentHex"] = "#" + "005596FF"
        t["rehooks"][1]["startFrame"] = t["rehooks"][0]["endFrame"] - 5
        t["rehooks"][1]["tokens"]["bgHex"] = "rgb(0, 85, 150)"
        t["rehooks"][1]["endFrame"] = t["rehooks"][1]["startFrame"] + 200
        # Test 20px alcove gutter violation (x2=780 enters [772, 792] gutter at alcove y) and non-RHK-13 cap (RHK-12 max 3.5s)
        t["rehooks"][2]["box"] = [108, 1168, 780, 1264]
        t["rehooks"][2]["endFrame"] = t["rehooks"][2]["startFrame"] + 150

        verdict = rhk.validate_rehook_plan(t)
        self.assertFalse(verdict["ok"])
        codes = {v["code"] for v in verdict["violations"]}
        for expected in (
            "RHK_SCHEMA_INVALID",
            "HB5_NO_U2014_EM_DASH",
            "RHK_BADGE_HTML_MISMATCH",
            "RHK_FAMILY_MISMATCH",
            "HB3_ONSCREEN_WORDS_OR_CAPTION_SHIFT",
            "HB_LOGO_UNMENTIONED",
            "RHK_CALIBER_BRAND_HEX_FORBIDDEN",
            "RHK_OVERLAPPING_REHOOK",
            "RHK_DURATION_CAP_EXCEEDED",
            "RHK_ALCOVE_OR_SAFEZONE_VIOLATION",
        ):
            self.assertIn(expected, codes, (expected, verdict["violations"]))

    def test_r2_overflow_aspect_and_minimal_export(self) -> None:
        base = rhk.plan_episode_rehooks(mode="automatest-shorts", speech_duration_s=36.0)
        # Huge rgb/hsl tokens must never crash with OverflowError/ValueError
        huge = copy.deepcopy(base)
        huge["rehooks"][0]["badgeText"] = "rgb(" + "9" * 400 + ", 0, 0) hsl(" + "9" * 400 + ", 50%, 50%)"
        huge["rehooks"][0]["badgeHtml"] = rhk.format_bidi_callout_html(huge["rehooks"][0]["badgeText"], rtl_card=False)
        self.assertIsInstance(rhk.validate_rehook_plan(huge), dict)
        # Invalid aspect rejected
        bad_aspect = copy.deepcopy(base)
        bad_aspect["aspect"] = "4:3"
        self.assertFalse(rhk.validate_rehook_plan(bad_aspect)["ok"])
        # Minimal hand-authored validated plan exports without KeyError
        minimal = copy.deepcopy(base)
        for ev in minimal["rehooks"]:
            for k in ("badgeHtml", "preCueFrame", "tabularNumerals", "tokens", "sfxSampleId", "sfxRole"):
                ev.pop(k, None)
        self.assertTrue(rhk.validate_rehook_plan(minimal)["ok"])
        tracks = rhk.export_remotion_rehook_tracks(minimal)
        self.assertEqual(len(tracks["rehookOverlays"]), len(minimal["rehooks"]))

    def test_fps_zero_rejected_and_stage_x_respects_936_right_bound(self) -> None:
        for bad_fps in (0, -30, False):
            with self.assertRaises(ValueError):
                rhk.plan_episode_rehooks(mode="automatest-shorts", speech_duration_s=36.0, fps=bad_fps)
        self.assertEqual(rhk.STAGE_X_9X16, (144, 936))
        self.assertLessEqual(rhk.STAGE_X_9X16[1], rhk.SAFE_BOX_9X16[2])
        self.assertEqual((rhk.STAGE_X_9X16[0] + rhk.STAGE_X_9X16[1]) * 0.5, 540.0)
        plan = rhk.plan_episode_rehooks(
            mode="automatest-shorts",
            speech_duration_s=36.0,
            archetypes=["RHK-16", "RHK-07", "RHK-20", "RHK-15"],
        )
        self.assertTrue(rhk.validate_rehook_plan(plan)["ok"])
        for ev in plan["rehooks"]:
            self.assertLessEqual(ev["box"][2], 936)


if __name__ == "__main__":
    unittest.main()
