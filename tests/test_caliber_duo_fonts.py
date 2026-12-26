#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for CAL-FONT-CUT-E1: Caliber Duo v1.0.0 verified subset and wide-header lockups (Related to #61)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECK_PATH = REPO_ROOT / "scripts" / "ci" / "check_caliber_brand.py"

_spec = importlib.util.spec_from_file_location("check_caliber_brand_duo", CHECK_PATH)
assert _spec and _spec.loader
caliber_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(caliber_mod)


def _copy_duo_subset(dst: Path) -> None:
    shutil.copytree(REPO_ROOT / "docs" / "brand", dst / "docs" / "brand")
    shutil.copytree(REPO_ROOT / "shared" / "brand", dst / "shared" / "brand")
    shutil.copytree(REPO_ROOT / "shared" / "brand-logos", dst / "shared" / "brand-logos")
    shutil.copytree(
        REPO_ROOT / "skills" / "remotion-vertical-short" / "templates" / "public",
        dst / "skills" / "remotion-vertical-short" / "templates" / "public",
    )
    shutil.copytree(REPO_ROOT / "assets" / "brand", dst / "assets" / "brand")
    shutil.copytree(REPO_ROOT / "shared" / "fonts" / "caliber-duo", dst / "shared" / "fonts" / "caliber-duo")


class TestCaliberDuoFonts(unittest.TestCase):
    def test_repo_passes_full_caliber_duo_audit(self) -> None:
        self.assertEqual(caliber_mod.audit_caliber_brand(REPO_ROOT, require_caliber_duo=True), [])

    def test_lockups_and_readme_hero(self) -> None:
        for name in ("chaos-cut-lockup-light.svg", "chaos-cut-lockup-dark.svg"):
            p = REPO_ROOT / "assets" / "brand" / name
            self.assertTrue(p.is_file(), f"Missing {p}")
            text = p.read_text(encoding="utf-8")
            self.assertIn('data-geometry="caliber-v1"', text)
            self.assertIn('aria-label="Chaos Cut"', text)
            self.assertIn('viewBox="0 0 876.8 240"', text)
            self.assertNotIn("#005596", text.upper())
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("<picture>", readme)
        self.assertIn("assets/brand/chaos-cut-lockup-dark.svg", readme)
        self.assertIn("assets/brand/chaos-cut-lockup-light.svg", readme)
        self.assertIn("# Chaos Cut ", readme)

    def test_manifest_woff2_css_and_pending_upstream(self) -> None:
        fd = REPO_ROOT / "shared" / "fonts" / "caliber-duo"
        man = json.loads((fd / "caliber-duo-font-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(man["schema"], "caliber-font-manifest/v1")
        self.assertEqual(man["license"], "MIT OR OFL-1.1")
        self.assertEqual(man["namingAndCasingRule"]["canonicalNames"]["chaos-cut"], "Chaos Cut")
        corrupt = man["pendingUpstream"]["corruptWoff2"]
        self.assertEqual(corrupt[0]["file"], "CaliberDisplay-Bold.woff2")
        self.assertEqual(corrupt[0]["driveFileId"], "1L1TP2_GBbolctWyJ8m7n-CFrv9ADqkaK")
        self.assertFalse((fd / "CaliberDisplay-Bold.woff2").exists())
        for ttf in man["pendingUpstream"]["missingTtfMasters"]:
            self.assertFalse((fd / ttf).exists(), f"Unexpected missing TTF master: {ttf}")
        expected_woff2 = {
            "CaliberDisplay-SemiBold.woff2": (3480, "83b6920ba5acbdad10f682b60ff8e4a8c27f4c7cea34f96962f5195db43547ec"),
            "CaliberText-Medium.woff2": (3952, "17bac170c7a0a3197c4520844452e5ae56e72536401a2b5cd0e386385f67b350"),
            "CaliberText-Regular.woff2": (4832, "6f0f5df375a4bb02c858ca0442a0f302f4a0cb47788824372b03003c928bdbe5"),
        }
        for fname, (size, sha) in expected_woff2.items():
            raw = (fd / fname).read_bytes()
            self.assertEqual(len(raw), size, fname)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), sha, fname)
            self.assertIsNone(caliber_mod._woff2_header_ok(raw), fname)
        css_raw = (fd / "caliber-duo.css").read_text(encoding="utf-8")
        css_clean, ok = caliber_mod._strip_css_comments(css_raw)
        self.assertTrue(ok)
        self.assertNotIn("CaliberDisplay-Bold.woff2", css_clean)
        self.assertIn("CaliberDisplay-SemiBold.woff2", css_clean)
        self.assertIn("CaliberText-Medium.woff2", css_clean)
        self.assertIn("CaliberText-Regular.woff2", css_clean)

    def test_existing_arabic_and_pixel_fonts_preserved_and_brand_neutral(self) -> None:
        fonts_dir = REPO_ROOT / "shared" / "fonts"
        for kept in (
            "fonts-manifest.json",
            "Handjet-VF.ttf",
            "PressStart2P-Regular.ttf",
            "PixelifySans-VF.ttf",
            "IBMPlexSansArabic-Regular.ttf",
            "IBMPlexSansArabic-SemiBold.ttf",
            "IBMPlexSansArabic-Bold.ttf",
            "IBMPlexSans-VF.ttf",
            "IBMPlexMono-Regular.ttf",
            "IBMPlexMono-SemiBold.ttf",
        ):
            self.assertTrue((fonts_dir / kept).is_file(), f"Missing existing font asset: {kept}")
        brand = json.loads((REPO_ROOT / "shared" / "brand" / "brand.json").read_text(encoding="utf-8"))
        self.assertEqual(brand["brandName"], "Example Studio")
        manifest = json.loads((REPO_ROOT / "docs" / "brand" / "brand-manifest.json").read_text(encoding="utf-8"))
        self.assertIs(manifest["rerender_locked_episodes"], False)

    def test_negative_mutations_fail_audit(self) -> None:
        # 1. Corrupt WOFF2 + reintroduced pending Bold + bad CSS remote URL
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            fd = root / "shared" / "fonts" / "caliber-duo"
            (fd / "CaliberText-Medium.woff2").write_bytes(b"wOF2bad")
            (fd / "CaliberDisplay-Bold.woff2").write_bytes(b"corrupt")
            (fd / "extra.woff2").write_bytes(b"x")
            css = fd / "caliber-duo.css"
            css.write_text(
                css.read_text(encoding="utf-8")
                + "\n@font-face { font-family: 'Caliber Display'; src: url('https://cdn.example/b.woff2'); font-weight: 700; }\n",
                encoding="utf-8",
            )
            findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("CaliberText-Medium.woff2" in f for f in findings), findings)
            self.assertTrue(any("CaliberDisplay-Bold.woff2" in f and "pendingUpstream" in f for f in findings), findings)
            self.assertTrue(any("extra.woff2" in f for f in findings), findings)
            self.assertTrue(any("non-local or invalid font url" in f for f in findings), findings)

        # 2. Bad lockup aria-label, sapphire bleed, unlisted asset
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            ab = root / "assets" / "brand"
            light = ab / "chaos-cut-lockup-light.svg"
            light.write_text(
                light.read_text(encoding="utf-8").replace('aria-label="Chaos Cut"', 'aria-label="ChaosCut"').replace("#00335C", "#005596"),
                encoding="utf-8",
            )
            (ab / "rogue.svg").write_text("<svg/>", encoding="utf-8")
            findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("aria-label='Chaos Cut'" in f for f in findings), findings)
            self.assertTrue(any("Krypton Sapphire" in f for f in findings), findings)
            self.assertTrue(any("unlisted asset assets/brand/rogue.svg" in f for f in findings), findings)

        # 3. Missing directories when require_caliber_duo=True
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            shutil.rmtree(root / "assets" / "brand")
            shutil.rmtree(root / "shared" / "fonts" / "caliber-duo")
            findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("missing assets/brand" in f for f in findings), findings)
            self.assertTrue(any("missing shared/fonts/caliber-duo" in f for f in findings), findings)


if __name__ == "__main__":
    unittest.main()
