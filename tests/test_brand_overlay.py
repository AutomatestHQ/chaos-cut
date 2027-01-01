"""Unit tests for ChaosCut optional private brand overlay resolution."""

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
import brand_overlay  # noqa: E402
import brand_overlay_paths  # noqa: E402

_ENV_VARS = ("CHAOSCUT_BRAND_OVERLAY", "AUTOMATEST_BRAIN_DIR", "CHAOSCUT_BRAND_OVERLAY_PATH")


class TestBrandOverlayUnittest(unittest.TestCase):
    """Unittest coverage so `python3 -m unittest tests.test_brand_overlay` executes in CI."""

    # assert-justified: converted 4 module-level pytest functions (bare assert) into unittest methods (self.assert*) so CI unittest executes all of them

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

    def test_neutral_default_loads_without_overlay(self) -> None:
        self.assertIsNone(brand_overlay.resolve_overlay_dir("automatest"))
        self.assertIsNone(brand_overlay.resolve_overlay_dir("omg"))
        self.assertFalse(brand_overlay.is_overlay_active())
        kit = brand_overlay.load_brand_kit()
        self.assertEqual(kit["_overlay_source"], "neutral-default")
        self.assertEqual(kit["brandName"], "Example Studio")
        self.assertNotIn("drive_folder_id", json.dumps(kit))

    def test_explicit_overlay_env_takes_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            overlay_dir = Path(td) / "custom-brand"
            overlay_dir.mkdir()
            (overlay_dir / "brand-kit.json").write_text(
                json.dumps({"brand": {"id": "custom", "name": "Custom Brand"}}),
                encoding="utf-8",
            )
            os.environ["CHAOSCUT_BRAND_OVERLAY"] = str(overlay_dir)
            self.assertTrue(brand_overlay.is_overlay_active())
            self.assertIsNone(brand_overlay.resolve_overlay_dir("automatest"))
            kit = brand_overlay.load_brand_kit()
            self.assertEqual(kit["brand"]["id"], "custom")
            self.assertTrue(kit["_overlay_source"].endswith("brand-kit.json"))

    def test_brain_dir_env_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            retro_root = Path(td) / "retro-brain"
            omg_brand = retro_root / "brand" / "retro"
            omg_brand.mkdir(parents=True)
            (omg_brand / "brand.json").write_text(
                json.dumps({"brandName": "Private OMG Test", "shortName": "OMG"}),
                encoding="utf-8",
            )
            os.environ["CHAOSCUT_BRAND_OVERLAY_PATH"] = str(omg_brand)
            kit = brand_overlay.load_brand_kit("omg")
            self.assertEqual(kit["shortName"], "OMG")
            self.assertTrue(brand_overlay.is_overlay_active("omg"))
            self.assertFalse(brand_overlay.is_overlay_active("automatest"))

    def test_overlay_path_list_picks_matching_brand(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            first = Path(td) / "overlays" / "school"
            second = Path(td) / "overlays" / "retro"
            first.mkdir(parents=True)
            second.mkdir(parents=True)
            (first / "brand.json").write_text(json.dumps({"brandName": "School"}), encoding="utf-8")
            (second / "brand.json").write_text(json.dumps({"brandName": "Retro", "shortName": "Retro"}), encoding="utf-8")
            os.environ["CHAOSCUT_BRAND_OVERLAY_PATH"] = os.pathsep.join([str(first), str(second)])
            self.assertEqual(brand_overlay.overlay_path_entries(), [first.resolve(), second.resolve()])
            self.assertEqual(brand_overlay.resolve_overlay_dir("retro"), second.resolve())
            self.assertEqual(brand_overlay.resolve_overlay_dir("school"), first.resolve())
            self.assertIsNone(brand_overlay.resolve_overlay_dir("automatest"))
            self.assertEqual(brand_overlay.resolve_overlay_dir(), first.resolve())

    def test_unconfigured_stays_neutral_even_with_sibling_brains(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            fake_cc = ws / "chaos-cut"
            fake_cc.mkdir()
            sib_overlay = ws / "alpha-brain" / "brand" / "automatest"
            sib_overlay.mkdir(parents=True)
            (sib_overlay / "brand-kit.json").write_text(
                json.dumps({"brand": {"id": "automatest", "name": "Private"}}),
                encoding="utf-8",
            )
            self.assertIsNone(brand_overlay.resolve_overlay_dir("automatest"))
            status = brand_overlay.overlay_status("automatest", repo_root=fake_cc)
            self.assertFalse(status["active"])
            self.assertEqual(status["mode"], "neutral-default")
            self.assertIn(str(sib_overlay.resolve()), status["sibling_candidates"])
            self.assertIn("CHAOSCUT_BRAND_OVERLAY_PATH=", status["suggested_export"])

    def test_brain_roots_auto_expand_and_resolve_nested_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            ab_root = ws / "automatest-brain"
            ab_ov = ab_root / "brand" / "automatest"
            (ab_ov / "skills" / "automatest-shorts").mkdir(parents=True)
            (ab_root / "skills" / "14-owner-rules").mkdir(parents=True)
            (ab_ov / "brand-kit.json").write_text(
                json.dumps({"brand": {"id": "automatest", "name": "Automatest"}}),
                encoding="utf-8",
            )
            (ab_ov / "skills" / "automatest-shorts" / "SKILL.md").write_text("---\nname: automatest-shorts\n---\n", encoding="utf-8")
            (ab_root / "skills" / "14-owner-rules" / "SKILL.md").write_text("---\nname: automatest-owner-rules\n---\n", encoding="utf-8")

            retro_root = ws / "retro-brain"
            retro_ov = retro_root / "brand" / "retro"
            (retro_ov / "from-chaos-cut" / "fan-control" / "workstation-fan-control").mkdir(parents=True)
            (retro_ov / "brand.json").write_text(
                json.dumps({"brandName": "Retro Channel", "shortName": "OMG"}),
                encoding="utf-8",
            )
            fan_skill = retro_ov / "from-chaos-cut" / "fan-control" / "workstation-fan-control" / "SKILL.md"
            fan_skill.write_text("---\nname: workstation-fan-control\n---\n", encoding="utf-8")

            os.environ["CHAOSCUT_BRAND_OVERLAY_PATH"] = os.pathsep.join([str(ab_root), str(retro_root)])
            self.assertEqual(brand_overlay.resolve_overlay_dir("automatest"), ab_ov.resolve())
            self.assertEqual(brand_overlay.resolve_overlay_dir("omg"), retro_ov.resolve())
            self.assertEqual(brand_overlay.resolve_overlay_dir("retro"), retro_ov.resolve())
            self.assertEqual(
                brand_overlay_paths.legacy_path("skills/workstation-fan-control/SKILL.md", repo_root=ws / "empty-cc"),
                fan_skill.resolve(),
            )
            self.assertEqual(
                brand_overlay_paths.legacy_path("skills/14-owner-rules/SKILL.md", repo_root=ws / "empty-cc"),
                (ab_root / "skills" / "14-owner-rules" / "SKILL.md").resolve(),
            )

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = brand_overlay.main(["--status", "--brand", "omg"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["active"])
            self.assertEqual(payload["brand_name"], "Retro Channel")

    def test_resolve_asset_blocks_traversal_absolute_and_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            ov = ws / "overlay"
            ov.mkdir()
            (ov / "brand-kit.json").write_text(json.dumps({"brand": {"id": "custom"}}), encoding="utf-8")
            secret = ws / "secret.txt"
            secret.write_text("nope", encoding="utf-8")
            (ov / "escape.txt").symlink_to(secret)
            os.environ["CHAOSCUT_BRAND_OVERLAY"] = str(ov)

            self.assertIsNone(brand_overlay.resolve_asset("/etc/passwd"))
            self.assertIsNone(brand_overlay.resolve_asset("../secret.txt"))
            self.assertIsNone(brand_overlay.resolve_asset("escape.txt"))
            self.assertEqual(brand_overlay.resolve_asset("brand-kit.json"), (ov / "brand-kit.json").resolve())

    def test_overlay_brand_names_skips_symlink_and_oversized_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            ov = ws / "ov"
            ov.mkdir()
            secret = ws / "secret.json"
            secret.write_text(json.dumps({"brandId": "spoofed"}), encoding="utf-8")
            (ov / "brand.json").symlink_to(secret)
            (ov / "brand-kit.json").write_text(" " * (brand_overlay.MAX_BRAND_JSON_BYTES + 16), encoding="utf-8")
            names = brand_overlay.overlay_brand_names(ov)
            self.assertEqual(names, {"ov"})

    def test_resolve_chaos_uri_blocks_legacy_symlink_and_bad_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            real_ov = ws / "real-ov"
            real_ov.mkdir()
            outside = ws / "outside"
            outside.mkdir()
            (real_ov / "characters").symlink_to(outside)
            sym_ov = ws / "sym-ov"
            sym_ov.symlink_to(real_ov)

            old_legacy = os.environ.get("CHAOS_BRAND_OVERLAY")
            try:
                os.environ["CHAOS_BRAND_OVERLAY"] = str(sym_ov)
                res_sym = brand_overlay.resolve_chaos_uri("chaos://brand-overlay/characters/<rig>", repo_root=ws)
                self.assertEqual(res_sym["status"], "BROKEN")
                self.assertEqual(res_sym["reason"], "symlink_overlay")

                (real_ov / "sub").mkdir()
                os.environ["CHAOS_BRAND_OVERLAY"] = f"{sym_ov}/sub/.."
                res_dotdot = brand_overlay.resolve_chaos_uri("chaos://brand-overlay/safe/<rig>", repo_root=ws)
                self.assertEqual(res_dotdot["status"], "BROKEN")
                self.assertEqual(res_dotdot["reason"], "symlink_overlay")

                os.environ["CHAOS_BRAND_OVERLAY"] = str(sym_ov / "sub")
                res_parent = brand_overlay.resolve_chaos_uri("chaos://brand-overlay/safe/<rig>", repo_root=ws)
                self.assertEqual(res_parent["status"], "BROKEN")
                self.assertEqual(res_parent["reason"], "symlink_overlay")

                os.environ["CHAOS_BRAND_OVERLAY"] = str(real_ov)
                res_del = brand_overlay.resolve_chaos_uri("chaos://brand-overlay/safe\x7f/<rig>", repo_root=ws)
                self.assertEqual(res_del["status"], "BROKEN")
                self.assertEqual(res_del["reason"], "control_char")

                os.environ["CHAOS_BRAND_OVERLAY"] = str(real_ov)
                res_pref = brand_overlay.resolve_chaos_uri("chaos://brand-overlay/characters/<rig>", repo_root=ws)
                self.assertEqual(res_pref["status"], "BROKEN")
                self.assertEqual(res_pref["reason"], "symlink_prefix")

                res_bad = brand_overlay.resolve_chaos_uri("chaos://brand-overlay/safe/<..>", repo_root=ws)
                self.assertEqual(res_bad["status"], "BROKEN")

                res_bad2 = brand_overlay.resolve_chaos_uri("chaos://brand-overlay/safe/a<b>c", repo_root=ws)
                self.assertEqual(res_bad2["status"], "BROKEN")

                res_ok = brand_overlay.resolve_chaos_uri("chaos://brand-overlay/safe/<anime-presenter>", repo_root=ws)
                self.assertEqual(res_ok["status"], "RESOLVED")

                # AUTOMATEST_BRAIN_DIR symlink must be rejected by resolve_overlay_dir
                os.environ.pop("CHAOS_BRAND_OVERLAY", None)
                brain_real = ws / "brain-real"
                (brain_real / "brand" / "automatest").mkdir(parents=True)
                brain_sym = ws / "brain-sym"
                brain_sym.symlink_to(brain_real)
                old_ab = os.environ.get("AUTOMATEST_BRAIN_DIR")
                try:
                    os.environ["AUTOMATEST_BRAIN_DIR"] = str(brain_sym)
                    self.assertIsNone(brand_overlay.resolve_overlay_dir("automatest"))
                    self.assertIsNone(brand_overlay.resolve_overlay_dir())
                    os.environ.pop("AUTOMATEST_BRAIN_DIR", None)
                    os.environ["CHAOSCUT_BRAND_OVERLAY"] = str(sym_ov / "sub")
                    self.assertIsNone(brand_overlay.resolve_overlay_dir())
                    os.environ["CHAOSCUT_BRAND_OVERLAY"] = f"{sym_ov}/sub/.."
                    self.assertIsNone(brand_overlay.resolve_overlay_dir())
                finally:
                    os.environ.pop("CHAOSCUT_BRAND_OVERLAY", None)
                    if old_ab is None:
                        os.environ.pop("AUTOMATEST_BRAIN_DIR", None)
                    else:
                        os.environ["AUTOMATEST_BRAIN_DIR"] = old_ab
            finally:
                if old_legacy is None:
                    os.environ.pop("CHAOS_BRAND_OVERLAY", None)
                else:
                    os.environ["CHAOS_BRAND_OVERLAY"] = old_legacy

    def test_brand_overlay_v1_channel_schema_sync_and_fail_closed(self) -> None:
        channel_kit = {
            "schema": "brand-overlay/v1",
            "brandId": "retro-demo",
            "brandName": "Retro Demo Channel",
            "shortName": "RDC",
            "handle": "@retro-demo",
            "endorsementScope": "none",
            "creatorCredit": "- Demo Host -",
            "seriesBadgeEn": "RDC // STORY",
            "includeEpisodeNumbers": False,
            "taglineAr": "قصة كل لعبة",
            "end_card": {"show_series_subtitle": False, "brandMark": "RDC"},
            "audioDefaults": {"integratedLufs": -14.0, "truePeakMaxDbtp": -1.5},
            "collageLoreTokens": {"enabled": True, "cutoutBorderPx": 4},
            "glossaryKvPrefix": {"schema": "demo-glossary/v1", "locale": "ar-EG"},
            "introSourceUrl": "https://example.com/intro",
            "videoSpec": {
                "width": 1080,
                "height": 1920,
                "fps": 30,
                "aspectRatio": "9:16",
                "_house": "shared/house-standards.json",
            },
            "colors": {"bgCanvas": "#1E2022", "accentGold": "#FFD54F"},
            "fonts": {
                "arabicPixelPrimary": "Handjet",
                "englishPixelDisplay": "Press Start 2P",
                "englishPixelUi": "Pixelify Sans",
            },
            "zonesPx": {"topDangerMaxY": 180},
            "sources": {"default_source": "drive-job-folder"},
            "thumbnail_system_v5": {"schemaVersion": "5.0.0", "poseLock": "FORBIDDEN"},
            "waveETraceCellContract": {"schema": "chaos-cut/studio-trace-cell/v1"},
        }
        self.assertEqual(brand_overlay.validate_brand_overlay_v1(channel_kit), [])
        # Strict Caliber v2.1 still rejects non-Caliber custom channel kits.
        self.assertTrue(brand_overlay.validate_brand_overlay_v1(channel_kit, require_caliber_v21=True))

        with tempfile.TemporaryDirectory() as td:
            ov = Path(td) / "brand" / "retro-demo"
            ov.mkdir(parents=True)
            (ov / "brand.json").write_text(json.dumps(channel_kit, indent=2), encoding="utf-8")
            os.environ["CHAOSCUT_BRAND_OVERLAY_PATH"] = str(Path(td))
            loaded = brand_overlay.load_brand_kit("retro-demo", strict_schema=True)
            self.assertEqual(loaded["brandName"], "Retro Demo Channel")

        # Fail-closed checks on unknown key, missing palettes/colors, invalid colors hex, bad URL, non-object.
        for mutate in (
            lambda d: d.update({"unknownExtraKey": True}),
            lambda d: d.pop("colors"),
            lambda d: d["colors"].update({"bad": "not-a-hex"}),
            lambda d: d.update({"introSourceUrl": "javascript:alert(1)"}),
            lambda d: d.update({"introSourceUrl": "https:///nohost"}),
            lambda d: d.update({"introSourceUrl": "https://?x=1"}),
            lambda d: d.update({"introSourceUrl": "https://example.com\u202e/path"}),
            lambda d: d.update({"introSourceUrl": "https://example.com\x85/path"}),
            lambda d: d.update({"endorsementScope": "   "}),
            lambda d: d.update({"audioDefaults": "not-an-object"}),
            lambda d: d["videoSpec"].update({"_house": 123}),
            lambda d: d["fonts"].update({"arabicPixelPrimary": ""}),
        ):
            bad = json.loads(json.dumps(channel_kit))
            mutate(bad)
            self.assertTrue(brand_overlay.validate_brand_overlay_v1(bad), msg=f"expected error for {bad}")

        schema_doc = brand_overlay.load_brand_overlay_v1_schema()
        for key in (
            "audioDefaults", "collageLoreTokens", "colors", "end_card",
            "endorsementScope", "glossaryKvPrefix", "introSourceUrl",
            "sources", "taglineAr", "thumbnail_system_v5", "waveETraceCellContract",
        ):
            self.assertIn(key, schema_doc["properties"])
        self.assertIn("_house", schema_doc["properties"]["videoSpec"]["properties"])
        # Verify caliber-v2.1 `then` branch uses `propertyNames.enum` (never bare `additionalProperties: false` without local `properties`).
        then_fonts = schema_doc["then"]["properties"]["fonts"]
        self.assertNotIn("additionalProperties", then_fonts)
        self.assertEqual(
            set(then_fonts["propertyNames"]["enum"]),
            {"latinPrimary", "arabicPrimary", "mono", "displayPrimary", "rtl"},
        )


if __name__ == "__main__":
    unittest.main()
