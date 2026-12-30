"""Unit tests for Universal Multi-Platform Safe-Grid (v5.0) & Dynamic-Pose Thumbnail Engine."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_SCRIPTS = str(Path(__file__).resolve().parents[1] / "shared" / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import universal_safegrid_thumbnail_engine as engine  # noqa: E402

_ENV_VARS = ("CHAOSCUT_BRAND_OVERLAY", "AUTOMATEST_BRAIN_DIR", "CHAOSCUT_BRAND_OVERLAY_PATH")
_VALID_SHA = "a" * 64


class TestUniversalSafeGridThumbnailEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = {k: os.environ.get(k) for k in _ENV_VARS}
        for k in _ENV_VARS:
            os.environ.pop(k, None)

    def tearDown(self) -> None:
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_neutral_default_has_no_pii_or_drive_ids(self) -> None:
        cfg = engine.load_thumbnail_config()
        self.assertEqual(cfg["_brand_name"], "Example Studio")
        self.assertEqual(cfg["_overlay_source"], "neutral-default")
        self.assertEqual(cfg["poseLock"], "FORBIDDEN")
        self.assertTrue(cfg["stripTrademarkSymbols"])
        self.assertTrue(cfg["mentionedOnly3pLogoFirewall"])
        dumped = json.dumps(cfg).lower()
        for forbidden in ("drive_folder_id", "drive_file_id", "mohab", "ahmed"):
            self.assertNotIn(forbidden, dumped)

    def test_vertical_9x16_geometry_and_gate_pass(self) -> None:
        spec = engine.build_thumbnail_spec(
            aspect="9:16",
            hook_text="TEST HOOK // اختبار",
            requested_logo_id="Playwright®",
            mentioned_entities=["Playwright"],
            crown_y=360,
        )
        ev = engine.evaluate_thumbnail_safegrid(spec)
        self.assertTrue(ev.passed, msg=f"Unexpected failures: {ev.errors}")

        geom = spec["geometry"]
        self.assertEqual((geom["width"], geom["height"]), (1080, 1920))
        self.assertEqual(
            geom["rects"]["brandCornerBug"],
            {"x0": 76, "y0": 312, "x1": 296, "y1": 384},
        )
        self.assertEqual(geom["rects"]["topicLogo"]["y1"], 1396)
        self.assertEqual(
            (geom["rects"]["topicLogo"]["x0"] + geom["rects"]["topicLogo"]["x1"]) // 2,
            540,
        )
        self.assertEqual(geom["rects"]["hookPill"]["y0"], 1416)
        self.assertEqual(geom["rects"]["hookPill"]["y1"], 1496)
        self.assertEqual(
            geom["rects"]["hookPill"]["y1"] - geom["rects"]["hookPill"]["y0"],
            80,
        )
        self.assertEqual(spec["logoFirewall"]["display_label"], "Playwright")

    def test_vertical_9x16_gate_rejects_ig_exclusion_collision(self) -> None:
        spec = engine.build_thumbnail_spec(aspect="9:16", hook_text="SAFE HOOK")
        # Force brandCornerBug into top-right IG Pin/Reel badge exclusion zone
        spec["geometry"]["rects"]["brandCornerBug"] = {"x0": 900, "y0": 260, "x1": 1060, "y1": 330}
        ev = engine.evaluate_thumbnail_safegrid(spec)
        self.assertFalse(ev.passed)
        self.assertTrue(any("ig_pin_reel_badge" in e for e in ev.errors))

        # Force hookPill into bottom-left IG Eye+Views counter exclusion zone
        spec2 = engine.build_thumbnail_spec(aspect="9:16", hook_text="SAFE HOOK")
        spec2["geometry"]["rects"]["hookPill"] = {"x0": 60, "y0": 1580, "x1": 460, "y1": 1660}
        ev2 = engine.evaluate_thumbnail_safegrid(spec2)
        self.assertFalse(ev2.passed)
        self.assertTrue(any("ig_eye_views_counter" in e for e in ev2.errors))

    def test_landscape_16x9_geometry_and_gate_pass_and_yt_collision(self) -> None:
        spec = engine.build_thumbnail_spec(
            aspect="16:9",
            hook_text="ARCHITECTURE // تصميم",
            requested_logo_id="Docker™",
            mentioned_entities=["Docker"],
            crown_y=120,
        )
        ev = engine.evaluate_thumbnail_safegrid(spec)
        self.assertTrue(ev.passed, msg=f"Unexpected failures: {ev.errors}")
        self.assertEqual((spec["geometry"]["width"], spec["geometry"]["height"]), (1920, 1080))
        self.assertEqual(
            spec["geometry"]["safeMargin"],
            {"x0": 96, "y0": 72, "x1": 1824, "y1": 1008},
        )
        self.assertEqual(spec["logoFirewall"]["display_label"], "Docker")

        # Collide with bottom-right YouTube timestamp exclusion zone
        spec["geometry"]["rects"]["hookPill"] = {"x0": 1600, "y0": 950, "x1": 1880, "y1": 1040}
        ev_bad = engine.evaluate_thumbnail_safegrid(spec)
        self.assertFalse(ev_bad.passed)
        self.assertTrue(any("youtube_timestamp" in e for e in ev_bad.errors))

    def test_top_band_headroom_extension_planner(self) -> None:
        no_ext = engine.plan_top_band_headroom_extension(crown_y=360, canvas_width=1080, min_crown_y=345)
        self.assertFalse(no_ext.required)
        self.assertEqual(no_ext.extension_px, 0)
        self.assertTrue(no_ext.preserve_full_bleed_edges)
        self.assertTrue(no_ext.forbid_vertical_flip_hair_reflection)

        ext = engine.plan_top_band_headroom_extension(crown_y=290, canvas_width=1080, min_crown_y=345)
        self.assertTrue(ext.required)
        self.assertEqual(ext.extension_px, 55)
        self.assertEqual(ext.mode, "pure_top_band_seamless_inpaint")
        self.assertEqual(ext.full_bleed_width_px, 1080)
        self.assertTrue(ext.forbid_vertical_flip_hair_reflection)

        spec = engine.build_thumbnail_spec(aspect="9:16", crown_y=290, hook_text="HEADROOM OK")
        ev = engine.evaluate_thumbnail_safegrid(spec)
        self.assertTrue(ev.passed, msg=f"Unexpected failures: {ev.errors}")

    def test_mentioned_only_3p_logo_firewall_and_strip_tm_r(self) -> None:
        self.assertEqual(engine.strip_trademark_markers("ExampleTool™ (R)"), "ExampleTool")

        allowed = engine.evaluate_logo_firewall(
            requested_logo_id="Selenium®",
            mentioned_entities=["selenium"],
            fallback_topic_badge="DEMO // TOPIC",
            strip_tm_r=True,
        )
        self.assertTrue(allowed.allowed_3p)
        self.assertFalse(allowed.used_fallback)
        self.assertEqual(allowed.display_label, "Selenium")

        blocked = engine.evaluate_logo_firewall(
            requested_logo_id="UnmentionedBrand™",
            mentioned_entities=["OtherTool"],
            fallback_topic_badge="DEMO // TOPIC",
            strip_tm_r=True,
        )
        self.assertFalse(blocked.allowed_3p)
        self.assertTrue(blocked.used_fallback)
        self.assertEqual(blocked.display_label, "DEMO // TOPIC")

        empty = engine.evaluate_logo_firewall(None, ["Playwright"], "DEMO // TOPIC")
        self.assertFalse(empty.allowed_3p)
        self.assertTrue(empty.used_fallback)

    def test_font_coverage_checks_arabic_and_catches_tofu(self) -> None:
        fonts = engine.resolve_font_paths()
        ok = engine.check_font_coverage("DEMO // تصميم الذكاء", fonts)
        self.assertTrue(ok["passed"], msg=f"Missing glyphs: {ok['missing_glyphs']}")

        bad = engine.check_font_coverage("BAD \uE001 CHAR", fonts)
        self.assertFalse(bad["passed"])
        self.assertTrue(any(g["codepoint"] == "U+E001" for g in bad["missing_glyphs"]))

    def test_likeness_manifest_resolution_and_dynamic_pose_contract(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            brain = Path(td) / "test-brain"
            ov = brain / "brand" / "automatest"
            likeness_dir = ov / "likeness"
            likeness_dir.mkdir(parents=True)
            (ov / "brand-kit.json").write_text(
                json.dumps(
                    {
                        "brandName": "Test Studio",
                        "brand": {"id": "automatest", "name": "Test Studio"},
                        "thumbnail_system_v5": {
                            "fallbackTopicBadge": "TEST // ARCH",
                            "likenessManifest": "likeness/host_likeness_manifest_v1.json",
                        },
                    }
                ),
                encoding="utf-8",
            )
            good_manifest = {
                "schema_version": "1.0.0",
                "presenter_slug": "host",
                "pose_lock": "FORBIDDEN",
                "reference_portraits": [{"file": "refs/front.png", "sha256": _VALID_SHA}],
            }
            manifest_path = likeness_dir / "host_likeness_manifest_v1.json"
            manifest_path.write_text(json.dumps(good_manifest), encoding="utf-8")

            os.environ["AUTOMATEST_BRAIN_DIR"] = str(brain)

            spec = engine.build_thumbnail_spec(
                aspect="16:9",
                brand_id="automatest",
                presenter_slug="host",
                episode_pose_prompt="Presenter leaning forward pointing at a glowing architecture diagram",
                episode_pose_id="ep02_arch_point",
                prior_pose_id="ep01_studio_wave",
                hook_text="CLEAN ARCH // معمارية",
            )
            self.assertEqual(spec["brandName"], "Test Studio")
            self.assertEqual(spec["likeness"]["manifestPath"], str(manifest_path.resolve()))
            ev = engine.evaluate_thumbnail_safegrid(spec)
            self.assertTrue(ev.passed, msg=f"Unexpected failures: {ev.errors}")

            # Reject path traversal presenter slug
            with self.assertRaises(ValueError):
                engine.resolve_likeness_manifest(presenter_slug="../etc/passwd", brand_id="automatest")

            # Reject repeated static pose
            spec_rep = engine.build_thumbnail_spec(
                aspect="9:16",
                brand_id="automatest",
                presenter_slug="host",
                episode_pose_prompt="Presenter waving at camera in studio lighting",
                episode_pose_id="ep01_studio_wave",
                prior_pose_id="ep01_studio_wave",
                hook_text="REPEAT POSE",
            )
            ev_rep = engine.evaluate_thumbnail_safegrid(spec_rep)
            self.assertFalse(ev_rep.passed)
            self.assertTrue(any("pose_not_repeated" in e for e in ev_rep.errors))

            # Reject pose_lock != FORBIDDEN & bad SHA-256 & private Drive ID
            bad_manifest = {
                "schema_version": "1.0.0",
                "pose_lock": "LOCKED",
                "drive_folder_id": "secret123",
                "reference_portraits": [{"file": "refs/front.png", "sha256": "not-a-sha"}],
            }
            checks = engine.validate_likeness_manifest(
                bad_manifest,
                episode_pose_prompt="short",
                require_no_drive_ids=True,
            )
            failed_ids = {c.gate_id for c in checks if not c.passed}
            self.assertIn("likeness.pose_lock_forbidden", failed_ids)
            self.assertIn("likeness.reference_portraits_sha256", failed_ids)
            self.assertIn("likeness.dynamic_pose_prompt", failed_ids)
            self.assertIn("likeness.no_private_drive_ids", failed_ids)

    def test_cli_status_and_validate_manifest(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = engine.main(["--status", "--aspect", "9:16", "--hook-text", "CLI // تجربة"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["evaluation"]["passed"])

        with tempfile.TemporaryDirectory() as td:
            mp = Path(td) / "manifest.json"
            mp.write_text(
                json.dumps(
                    {
                        "pose_lock": "FORBIDDEN",
                        "reference_portraits": [{"file": "ref.png", "sha256": _VALID_SHA}],
                    }
                ),
                encoding="utf-8",
            )
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = engine.main(
                    [
                        "--validate-manifest",
                        str(mp),
                        "--pose-prompt",
                        "Dynamic presenter mid-gesture explaining test flow",
                        "--pose-id",
                        "ep03_explain",
                        "--prior-pose-id",
                        "ep02_point",
                    ]
                )
            self.assertEqual(rc2, 0)
            self.assertTrue(json.loads(buf2.getvalue())["passed"])


if __name__ == "__main__":
    unittest.main()
