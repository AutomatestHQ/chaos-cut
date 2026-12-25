#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for Caliber Design System v2.0 (caliber-v1) ChaosCut brand assets & validator (#43)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECK_PATH = REPO_ROOT / "scripts" / "ci" / "check_caliber_brand.py"
LOGO_USAGE_PATH = REPO_ROOT / "skills" / "brand-kit-manifest" / "scripts" / "logo_usage_check.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


caliber_mod = _load("check_caliber_brand", CHECK_PATH)
logo_usage_mod = _load("logo_usage_check_caliber", LOGO_USAGE_PATH)


def _copy_brand_subset(dst_root: Path) -> None:
    shutil.copytree(REPO_ROOT / "docs" / "brand", dst_root / "docs" / "brand")
    shutil.copytree(REPO_ROOT / "shared" / "brand", dst_root / "shared" / "brand")
    shutil.copytree(REPO_ROOT / "shared" / "brand-logos", dst_root / "shared" / "brand-logos")
    shutil.copytree(
        REPO_ROOT / "skills" / "remotion-vertical-short" / "templates" / "public",
        dst_root / "skills" / "remotion-vertical-short" / "templates" / "public",
    )


class TestCaliberBrand(unittest.TestCase):
    def test_repo_caliber_brand_audit_passes(self) -> None:
        findings = caliber_mod.audit_caliber_brand(REPO_ROOT)
        self.assertEqual(findings, [], f"Caliber brand audit findings: {findings}")

    def test_rejects_sapphire_in_chaoscut_svg(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            sym = root / "docs" / "brand" / "symbol-primary.svg"
            sym.write_text(sym.read_text(encoding="utf-8").replace("#00335C", "#005596"), encoding="utf-8")
            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("Krypton Sapphire" in f for f in findings), findings)

    def test_rejects_garnet_in_shaft_svg(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            shaft = root / "shared" / "brand-logos" / "first-party" / "shaft-engine" / "shaft-mark-adaptive.svg"
            shaft.write_text(shaft.read_text(encoding="utf-8").replace("#005596", "#C4162A"), encoding="utf-8")
            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("Cyber Garnet" in f for f in findings), findings)

    def test_rejects_legacy_hex_and_unlisted_svg_and_script_tag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            rogue = root / "docs" / "brand" / "rogue.svg"
            rogue.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><rect width="64" height="64" fill="#06080D"/><script>alert(1)</script></svg>',
                encoding="utf-8",
            )
            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("legacy Quantum Mandate hex #06080D" in f for f in findings), findings)
            self.assertTrue(any("forbidden SVG element <script>" in f for f in findings), findings)
            self.assertTrue(any("unlisted SVG docs/brand/rogue.svg" in f for f in findings), findings)

    def test_rejects_non_neutral_brand_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            bj = root / "shared" / "brand" / "brand.json"
            data = json.loads(bj.read_text(encoding="utf-8"))
            data["brandName"] = "Automatest Production"
            bj.write_text(json.dumps(data, indent=2), encoding="utf-8")
            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("Example Studio" in f for f in findings), findings)

    def test_logo_usage_check_rejects_rerender_locked_episodes_true(self) -> None:
        failures: list[str] = []
        kit = {
            "design_system": "caliber-v2",
            "geometry_id": "caliber-v1",
            "rerender_locked_episodes": True,
            "caliber_palette": {"calm_canvas": "#06080D", "tile_keyline": "#CBD5E1"},
            "logos": {"usage_rules": {"plate_background": "#00335C"}},
        }
        logo_usage_mod._check_caliber_v2(kit, REPO_ROOT, failures)
        self.assertTrue(any("rerender_locked_episodes" in f for f in failures), failures)
        self.assertTrue(any("calm_canvas" in f for f in failures), failures)
        self.assertTrue(any("plate_background" in f for f in failures), failures)


if __name__ == "__main__":
    unittest.main()
