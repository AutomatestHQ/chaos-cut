#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for shared/scripts/cartoon_creator_suite.py ([CTN-CUT-E1])."""
from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cartoon_creator_suite as ctn  # noqa: E402


class TestCartoonCreatorSuite(unittest.TestCase):
    def _valid_rig_spec(self) -> dict:
        tilt = [round(1.1 * math.sin(2.0 * math.pi * i / 95.0), 4) for i in range(120)]
        hdx = [round(0.42 * v, 4) for v in tilt]
        hdy = [round(1.4 * math.sin(2.0 * math.pi * i / 48.0), 4) for i in range(120)]
        return {
            "brand": "example-studio",
            "status": "approved",
            "approved_by_owner": True,
            "fps": 60,
            "supersample": 2,
            "mouth_method": "drawn_viseme_swap",
            "poses": list(ctn.CANONICAL_CARTOON_POSES),
            "viseme_count": 25,
            "moustache_bottom_y": 1741.5,
            "mouth_center_y": 1773.0,
            "original_lips_erased": True,
            "full_chin_in_head_layer": True,
            "neck_spills_outside_ink": False,
            "face_occluded_by_hands": False,
            "halo_5bg_max_pct": 0.0,
            "tilt_deg": tilt,
            "hdx_px": hdx,
            "hdy_px": hdy,
            "uncoupled_torso_squash_pop": False,
        }

    def test_valid_cartoon_rig_passes(self) -> None:
        self.assertEqual(ctn.SAFE_STAGE_9X16, (144, 339, 936, 1581))
        res = ctn.validate_cartoon_rig_and_motion(self._valid_rig_spec())
        self.assertTrue(res["ok"], res["issues"])

    def test_rca_double_mouth_chin_split_frozen_statue_and_neck_shear_caught(self) -> None:
        bad = self._valid_rig_spec()
        bad["mouth_center_y"] = 1724.0  # sy=562 inside moustache
        bad["original_lips_erased"] = False
        bad["full_chin_in_head_layer"] = False
        bad["neck_spills_outside_ink"] = True
        bad["tilt_deg"] = [2.0] * 120
        bad["hdx_px"] = [4.5] * 120
        bad["hdy_px"] = [-4.0] * 120
        bad["uncoupled_torso_squash_pop"] = True
        bad["provider"] = "mcp.vira" + "lex.ai"
        res = ctn.validate_cartoon_rig_and_motion(bad)
        self.assertFalse(res["ok"])
        for expected in (
            "RCA_DOUBLE_MOUTH_ON_MOUSTACHE",
            "RCA_ORIGINAL_LIPS_NOT_ERASED",
            "RCA_HORIZONTAL_CHIN_SPLIT",
            "RCA_NECK_FLESH_SPILL_OUTSIDE_INK",
            "RCA_HORIZONTAL_NECK_SHEAR_EXCEEDED",
            "RCA_FROZEN_HEAD_STATUE_RUN",
            "RCA_UNCOUPLED_TORSO_DECAPITATION_POP",
        ):
            self.assertIn(expected, res["issues"])
        self.assertTrue(any(x.startswith("FIREWALLED_DEPENDENCY:") for x in res["issues"]))

    def test_retro_scope_and_self_approval_rejected(self) -> None:
        bad = self._valid_rig_spec()
        bad["brand"] = "retro"
        bad["approved_by_owner"] = False
        res = ctn.validate_cartoon_rig_and_motion(bad)
        self.assertFalse(res["ok"])
        self.assertIn("CARTOON_RETRO_SCOPE_FORBIDDEN", res["issues"])
        self.assertIn("CARTOON_SELF_APPROVAL_FORBIDDEN", res["issues"])

    def test_bilingual_arabic_carousel_mirrors_marks_and_isolates_ltr_tokens(self) -> None:
        spec = ctn.compile_bilingual_carousel_spec(
            [
                {"headline": "إزاي نمنع flaky tests في Remotion", "body": "خطوات سريعة مع ChaosCut v4.0", "cartoon_pose": "open_palm"},
                {"headline": "Strict QA Gate", "body": "Zero halo across 5 plates", "cartoon_pose": "approve_thumbsup"},
            ],
            language="ar-EG",
            aspect="4:5",
        )
        self.assertTrue(spec["ok"], spec["violations"])
        self.assertEqual(spec["direction"], "rtl")
        self.assertEqual(spec["centerX"], 540.0)
        s0 = spec["slides"][0]
        self.assertEqual(s0["decorativeMarks"]["accentRuleAnchor"], "inline-end")
        self.assertEqual(s0["decorativeMarks"]["progressFlow"], "right-to-left")
        self.assertEqual(s0["decorativeMarks"]["swipeChevron"], "<-")
        self.assertIn('<bdi dir="ltr">Remotion</bdi>', s0["headlineHtml"])
        self.assertIn('<bdi dir="ltr">Strict QA Gate</bdi>', spec["slides"][1]["headlineHtml"])
        self.assertGreater(spec["loopPosterFrame"], 25)

    def test_carousel_html_escapes_markup_without_splitting_entities(self) -> None:
        spec = ctn.compile_bilingual_carousel_spec(
            [
                {"headline": "إزاي نعرض <script>CI & QA</script> في Remotion", "body": "A & B <test>"},
            ],
            language="ar-EG",
        )
        hl = spec["slides"][0]["headlineHtml"]
        body = spec["slides"][0]["bodyHtml"]
        self.assertNotIn("<script>", hl)
        self.assertIn("&lt;", hl)
        self.assertIn("&amp;", hl)
        self.assertNotIn('<bdi dir="ltr">amp</bdi>', hl)
        self.assertNotIn('<bdi dir="ltr">lt</bdi>', hl)
        self.assertIn('<bdi dir="ltr">Remotion</bdi>', hl)
        self.assertNotIn("<test>", body)
        self.assertIn("&amp;", body)

    def test_style_skin_timeline_enforces_2x_supersample_and_motion_doctrine(self) -> None:
        good = ctn.compile_style_skin_timeline(
            [{"duration_sec": 3.0, "arrival_sec": 0.35, "exit_sec": 0.20, "cartoon_pose": "point_up"}],
            skin_id="caliber_comic_tech_dark",
            aspect="9:16",
            fps=60,
            supersample=2,
        )
        self.assertTrue(good["ok"], good["issues"])
        self.assertEqual(good["renderCanvas"]["width"], 2160)
        self.assertEqual(good["renderCanvas"]["height"], 3840)

        bad = ctn.compile_style_skin_timeline(
            [{"duration_sec": 1.0, "arrival_sec": 0.30, "exit_sec": 0.45, "raster_upscale_factor": 1.35}],
            supersample=1,
            true_peak_dbtp=-0.5,
        )
        self.assertFalse(bad["ok"])
        for code in (
            "SKIN_SUPERSAMPLE_BELOW_2X",
            "SKIN_AUDIO_BUS_OUT_OF_HOUSE_SPEC",
            "BEAT_0_SOFTWARE_UPSCALE_BLUR_TRAP",
            "BEAT_0_EXIT_NOT_FASTER_THAN_ARRIVAL",
            "BEAT_0_MID_HOLD_BELOW_0_35",
        ):
            self.assertIn(code, bad["issues"])

    def test_shotcraft_pagecam_clamps_viewport_and_routes_earshot_sfx(self) -> None:
        plan = ctn.plan_shotcraft_recipe(
            recipe_id="ui_focus_zoom",
            dom_bbox=[40, 60, 420, 310],
            aspect="9:16",
            start_frame=30,
            duration_frames=120,
        )
        self.assertTrue(plan["ok"], plan["issues"])
        self.assertEqual(plan["sfxEvent"]["frame"], 31)
        self.assertEqual(plan["sfxEvent"]["provider"], "earshot-mit")
        zoom = plan["pageCam"]["targetZoom"]
        cx, cy = plan["pageCam"]["focusCenter"]
        self.assertGreaterEqual(cx - (1080 / zoom) * 0.5, -0.05)
        self.assertGreaterEqual(cy - (1920 / zoom) * 0.5, -0.05)

        bad_sfx = ctn.plan_shotcraft_recipe(
            recipe_id="metric_card_reveal",
            dom_bbox=[200, 400, 880, 900],
            sfx_provider="freesound-mp3",
        )
        self.assertFalse(bad_sfx["ok"])
        self.assertEqual(bad_sfx["sfxEvent"]["provider"], "freesound-mp3")

    def test_retake_clause_dedupe_keeps_latest_take_and_pins_cta_last(self) -> None:
        clauses = [
            {"id": 1, "text": "Hi I am Alex founder of Example Studio", "take": 1},
            {"id": 2, "text": "Hi I am Alex Rivera founder of Example Studio", "take": 2},
            {"id": 3, "text": "Follow Example Studio for clean architecture episodes", "is_cta": True},
            {"id": 4, "text": "Every cartoon presenter pose passes a five background halo gate", "take": 1},
        ]
        kept = ctn.dedupe_retake_clauses(clauses, cta_last=True)
        self.assertEqual([c["id"] for c in kept], [2, 4, 3])

    def test_aroll_depth_sandwich_guards_native_4k_punch_and_mouth_occlusion(self) -> None:
        good = ctn.plan_aroll_depth_sandwich({
            "source_height": 2160,
            "delivery_width": 1080,
            "delivery_height": 1920,
            "punch_in_zoom": 1.12,
            "behind_title_box": [120, 250, 960, 410],
            "face_box": [290, 390, 790, 880],
            "mouth_box": [380, 730, 700, 860],
            "clauses": [{"text": "Clean depth sandwich header behind shoulders"}],
        })
        self.assertTrue(good["ok"], good["issues"])
        self.assertEqual(len(good["zPlanes"]), 3)

        bad = ctn.plan_aroll_depth_sandwich({
            "source_height": 1920,
            "delivery_width": 1080,
            "delivery_height": 1920,
            "punch_in_zoom": 1.22,
            "audio_mastering": "single_pass",
            "behind_title_box": [160, 700, 960, 850],
            "face_box": [290, 390, 790, 880],
            "mouth_box": [380, 730, 700, 860],
            "accent": "#" + "005596",
        })
        self.assertFalse(bad["ok"])
        for code in (
            "AROLL_PUNCH_IN_EXCEEDS_NATIVE_RESOLUTION",
            "AROLL_SINGLE_PASS_LOUDNORM_FORBIDDEN",
            "DEPTH_SANDWICH_TITLE_COLLIDES_WITH_MOUTH",
            "DEPTH_SANDWICH_ASYMMETRIC_TITLE_STAGE",
            "CALIBER_HEX_FORBIDDEN:#" + "005596",
        ):
            self.assertIn(code, bad["issues"])

    def test_nan_bool_and_invalid_aspect_guards_fail_closed(self) -> None:
        nan_rig = self._valid_rig_spec()
        nan_rig["halo_5bg_max_pct"] = float("nan")
        nan_rig["mouth_center_y"] = float("nan")
        nan_rig["fps"] = True
        nan_rig["tilt_deg"][0] = float("nan")
        res = ctn.validate_cartoon_rig_and_motion(nan_rig)
        self.assertFalse(res["ok"])
        self.assertIn("CARTOON_FPS_MUST_BE_60", res["issues"])
        self.assertIn("RCA_DOUBLE_MOUTH_ON_MOUSTACHE", res["issues"])
        self.assertIn("CARTOON_5BG_HALO_EXCEEDS_0_05_PCT", res["issues"])
        self.assertIn("CARTOON_TIMELINE_TRACKS_INVALID", res["issues"])

        nan_tl = ctn.compile_style_skin_timeline(
            [{"duration_sec": float("nan"), "raster_upscale_factor": float("nan")}],
            audio_lufs=float("nan"),
        )
        self.assertFalse(nan_tl["ok"])
        self.assertIn("SKIN_AUDIO_BUS_OUT_OF_HOUSE_SPEC", nan_tl["issues"])
        self.assertIn("BEAT_0_INVALID_TIMING", nan_tl["issues"])

        with self.assertRaises(ValueError):
            ctn.plan_shotcraft_recipe(recipe_id="ui_focus_zoom", dom_bbox=[0, 0, 100, 100], aspect="4:3")
        with self.assertRaises(ValueError):
            ctn.plan_shotcraft_recipe(recipe_id="ui_focus_zoom", dom_bbox=[0, 0, float("nan"), 100])
        with self.assertRaises(ValueError):
            ctn.compile_bilingual_carousel_spec([{"headline": "ok"}], fps=0)

        bad_depth = ctn.plan_aroll_depth_sandwich({"behind_title_box": [10, 10, float("nan"), 50], "accent": "#" + "005596FF"})
        self.assertFalse(bad_depth["ok"])
        self.assertIn("DEPTH_SANDWICH_INVALID_BOX", bad_depth["issues"])
        self.assertIn("CALIBER_HEX_FORBIDDEN:#" + "005596", bad_depth["issues"])

    def test_r1_strict_bool_entities_rgb_hsl_bounds_and_fraction_guards(self) -> None:
        # String "false" must NOT bypass bool gates; UPPERCASE status must NOT bypass self-approval
        bad = self._valid_rig_spec()
        bad["status"] = " APPROVED "
        bad["approved_by_owner"] = "false"
        bad["original_lips_erased"] = "false"
        bad["full_chin_in_head_layer"] = "false"
        bad["neck_spills_outside_ink"] = "false"
        bad["poses"] = 123
        bad["note"] = "hello &mdash; rgb(0, 85, 150) hsl(206, 100%, 29.4%)"
        res = ctn.validate_cartoon_rig_and_motion(bad)
        self.assertFalse(res["ok"])
        for code in (
            "CARTOON_SELF_APPROVAL_FORBIDDEN",
            "RCA_ORIGINAL_LIPS_NOT_ERASED",
            "RCA_HORIZONTAL_CHIN_SPLIT",
            "RCA_NECK_FLESH_SPILL_OUTSIDE_INK",
            "CARTOON_MISSING_POSES:" + ",".join(ctn.CANONICAL_CARTOON_POSES),
            "HB5_U2014_EM_DASH_FORBIDDEN",
            "CALIBER_HEX_FORBIDDEN:#" + "005596",
        ):
            self.assertIn(code, res["issues"], res["issues"])

        # Omitted anatomy/halo fields must fail closed
        minimal = self._valid_rig_spec()
        for k in ("moustache_bottom_y", "mouth_center_y", "original_lips_erased", "full_chin_in_head_layer", "halo_5bg_max_pct"):
            minimal.pop(k)
        min_res = ctn.validate_cartoon_rig_and_motion(minimal)
        self.assertFalse(min_res["ok"])
        for code in (
            "RCA_DOUBLE_MOUTH_ON_MOUSTACHE",
            "RCA_ORIGINAL_LIPS_NOT_ERASED",
            "RCA_HORIZONTAL_CHIN_SPLIT",
            "CARTOON_5BG_HALO_EXCEEDS_0_05_PCT",
        ):
            self.assertIn(code, min_res["issues"], min_res["issues"])

        # Carousel rejects premature entrance & narrow settled window (< 3 frames)
        car = ctn.compile_bilingual_carousel_spec(
            [{"headline": "Fast", "entrance_end_frame": 10, "exit_start_frame": 12}],
            fps=60,
        )
        self.assertFalse(car["ok"])
        self.assertIn("CAROUSEL_SLIDE_0_NO_SETTLED_WINDOW", car["violations"])

        # StyleSkin rejects huge exponent Fraction DoS and unknown pose
        tl = ctn.compile_style_skin_timeline(
            [{"duration_sec": "1e99999999", "cartoon_pose": "nonexistent"}, {"duration_sec": 2.0, "cartoon_pose": "bad_pose"}],
        )
        self.assertFalse(tl["ok"])
        self.assertIn("BEAT_0_INVALID_TIMING", tl["issues"])
        self.assertIn("BEAT_1_UNKNOWN_POSE:bad_pose", tl["issues"])

        # Depth sandwich rejects out-of-bounds title box
        oob = ctn.plan_aroll_depth_sandwich({"behind_title_box": [-100, -100, 1180, -10]})
        self.assertFalse(oob["ok"])
        self.assertIn("DEPTH_SANDWICH_TITLE_OUT_OF_BOUNDS", oob["issues"])

        # R2: big-int OverflowError, retro aliases, zero-padded entities, inf diff, speaking_mask bool, huge fps
        r2 = self._valid_rig_spec()
        r2["brand"] = "retro-8bit"
        r2["halo_5bg_max_pct"] = 10**400
        r2["moustache_bottom_y"] = -1e308
        r2["mouth_center_y"] = 1e308
        r2["speaking_mask"] = [0] * len(r2["tilt_deg"])
        r2["note"] = "&#08212; &#x02014;"
        r2_res = ctn.validate_cartoon_rig_and_motion(r2)
        self.assertFalse(r2_res["ok"])
        for code in (
            "CARTOON_RETRO_SCOPE_FORBIDDEN",
            "CARTOON_5BG_HALO_EXCEEDS_0_05_PCT",
            "RCA_DOUBLE_MOUTH_ON_MOUSTACHE",
            "CARTOON_TIMELINE_TRACKS_INVALID",
            "HB5_U2014_EM_DASH_FORBIDDEN",
        ):
            self.assertIn(code, r2_res["issues"], r2_res["issues"])
        r2["brand"] = "OMG"
        self.assertIn("CARTOON_RETRO_SCOPE_FORBIDDEN", ctn.validate_cartoon_rig_and_motion(r2)["issues"])
        with self.assertRaises(ValueError):
            ctn.compile_bilingual_carousel_spec([{"headline": "ok"}], fps=10**400)
        self.assertFalse(ctn.compile_bilingual_carousel_spec(["bad-slide"])["ok"])  # type: ignore[list-item]
        self.assertFalse(ctn.compile_style_skin_timeline(["bad-beat"])["ok"])  # type: ignore[list-item]

    def test_symlink_refused_and_cli_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real = root / "rig.json"
            real.write_text(json.dumps(self._valid_rig_spec()), encoding="utf-8")
            link = root / "link_rig.json"
            link.symlink_to(real)
            with self.assertRaises(OSError):
                ctn.safe_read_regular_json(link)

            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "cartoon_creator_suite.py"), "validate-rig", str(real)],
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertTrue(json.loads(proc.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
