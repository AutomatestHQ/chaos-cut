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

    def test_nested_svg_under_docs_brand_sub_audited_and_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            sub = root / "docs" / "brand" / "sub"
            sub.mkdir(parents=True)
            evil = sub / "evil.svg"
            evil.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><rect width="64" height="64" fill="#FFFFFF"/>'
                '<feImage href="data:image/svg+xml,evil"/><animate attributeName="opacity" to="0"/></svg>',
                encoding="utf-8",
            )
            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("sub/evil.svg: forbidden SVG element <feImage>" in f for f in findings), findings)
            self.assertTrue(any("sub/evil.svg: forbidden SMIL animation element <animate>" in f for f in findings), findings)
            self.assertTrue(any("sub/evil.svg: forbidden URI scheme data:" in f for f in findings), findings)
            self.assertTrue(any("unlisted SVG docs/brand/sub/evil.svg" in f for f in findings), findings)

    def test_rejects_traversal_paths_in_manifest_and_registry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            outside = root / "outside.svg"
            outside.write_text((REPO_ROOT / "docs" / "brand" / "symbol-primary.svg").read_text(encoding="utf-8"), encoding="utf-8")

            man_p = root / "docs" / "brand" / "brand-manifest.json"
            man = json.loads(man_p.read_text(encoding="utf-8"))
            man["assets"]["symbol_primary"]["path"] = "../../outside.svg"
            man["remotion_studio_public"]["favicon_svg"]["path"] = "../outside.svg"
            man_p.write_text(json.dumps(man, indent=2), encoding="utf-8")

            reg_p = root / "shared" / "brand-logos" / "registry.json"
            reg = json.loads(reg_p.read_text(encoding="utf-8"))
            reg["first_party_brands"]["chaoscut"]["symbol_primary"]["file"] = "../../outside.svg"
            reg_p.write_text(json.dumps(reg, indent=2), encoding="utf-8")

            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("brand-manifest:symbol_primary: unsafe or escaping path" in f for f in findings), findings)
            self.assertTrue(any("favicon_svg: unsafe or escaping path" in f for f in findings), findings)
            self.assertTrue(any("registry:chaoscut.symbol_primary: unsafe or escaping path" in f for f in findings), findings)

    def test_rejects_obfuscated_uris_and_unguarded_css_animation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            hero = root / "docs" / "brand" / "chaoscut-hero.svg"
            hero.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><defs><style>@media (prefers-reduced-motion: no-preference){}'
                '.x{animation:spin 1s infinite}</style></defs>'
                '<rect width="64" height="64" fill="#FFFFFF" href="j a v a\tscript:alert(1)"/></svg>',
                encoding="utf-8",
            )
            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("forbidden URI scheme javascript:" in f for f in findings), findings)
            self.assertTrue(any("CSS animation must be wrapped" in f for f in findings), findings)

            # Comment-open, comment-brace, string-brace, and unclosed @media bypasses must all fail closed
            css_bypasses = [
                ("comment-open", "/* @media (prefers-reduced-motion: no-preference) { */ .x{animation:spin 1s infinite}"),
                ("comment-brace", "@media (prefers-reduced-motion: no-preference){ /* { */ } .x{animation:spin 1s infinite}"),
                ("string-brace", '@media (prefers-reduced-motion: no-preference){ .a::before{content:"{"} } .x{animation:spin 1s infinite}'),
                ("unclosed-media", "@media (prefers-reduced-motion: no-preference){ .x{animation:spin 1s infinite}"),
            ]
            for label, css_body in css_bypasses:
                hero.write_text(
                    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" data-geometry="caliber-v1" '
                    f'data-product="chaos-cut"><defs><style>{css_body}</style></defs>'
                    '<rect width="64" height="64" fill="#FFFFFF"/></svg>',
                    encoding="utf-8",
                )
                bypass_findings = caliber_mod.audit_caliber_brand(root)
                self.assertTrue(
                    any("CSS animation must be wrapped" in f or "malformed or unclosed CSS" in f for f in bypass_findings),
                    (label, bypass_findings),
                )

    def test_logo_usage_check_svg_security_traversal_and_list_entries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_svg = root / "bad.svg"
            bad_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" data-geometry="caliber-v1">'
                '<rect width="64" height="64" fill="#FFFFFF" onclick="x()"/>'
                '<object data="vb script:evil"/><feImage href="https://evil.example/x.png"/>'
                '<path d="M 0 0 H 10 Z" fill="#00335C"/>injected-tail</svg>',
                encoding="utf-8",
            )
            failures: list[str] = []
            logo_usage_mod._check_caliber_svg(bad_svg, "bad", scope="chaos", is_lockup=False, failures=failures)
            self.assertTrue(any("forbidden SVG element <object>" in f for f in failures), failures)
            self.assertTrue(any("forbidden SVG element <feImage>" in f for f in failures), failures)
            self.assertTrue(any("forbidden event handler attribute onclick" in f for f in failures), failures)
            self.assertTrue(any("forbidden URI scheme vbscript:" in f for f in failures), failures)
            self.assertTrue(any("forbidden URI scheme https://" in f for f in failures), failures)
            self.assertTrue(any("unexpected trailing text" in f for f in failures), failures)

            # Parent Automatest scope permits #005596 Sapphire + #C4162A Garnet on #FFFFFF, forbids #526378 Titanium
            auto_svg = root / "automatest-a-primary.svg"
            auto_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" data-geometry="caliber-v1">'
                '<rect width="1024" height="1024" rx="220" fill="#FFFFFF"/>'
                '<path fill="#00335C" d="M 100 900 L 512 100 L 600 280 L 260 900 Z"/>'
                '<path fill="#005596" d="M 512 100 L 924 900 L 764 900 L 512 380 Z"/>'
                '<path fill="#C4162A" d="M 440 540 H 584 V 684 H 440 Z"/></svg>',
                encoding="utf-8",
            )
            auto_failures: list[str] = []
            auto_kit = {
                "brand": {"id": "automatest"},
                "design_system": "caliber-v2",
                "geometry_id": "caliber-v1",
                "rerender_locked_episodes": False,
                "logos": {
                    "usage_rules": {"plate_background": "#FFFFFF"},
                    "caliber_v1": {"automatest_a_primary": {"path": "automatest-a-primary.svg"}},
                },
            }
            logo_usage_mod._check_caliber_v2(auto_kit, root, auto_failures)
            self.assertEqual(auto_failures, [], f"Automatest parent mark should pass: {auto_failures}")

            auto_svg.write_text(auto_svg.read_text(encoding="utf-8").replace("#005596", "#526378"), encoding="utf-8")
            auto_ti_failures: list[str] = []
            logo_usage_mod._check_caliber_v2(auto_kit, root, auto_ti_failures)
            self.assertTrue(any("Anodized Titanium" in f for f in auto_ti_failures), auto_ti_failures)

            # P1-2 traversal + P2-2 list entries and logos.caliber_v1
            failures2: list[str] = []
            kit = {
                "design_system": "caliber-v2",
                "geometry_id": "caliber-v1",
                "rerender_locked_episodes": False,
                "logos": {
                    "usage_rules": {"plate_background": "#FFFFFF"},
                    "caliber_v1": {"bad_mark": {"path": "bad.svg"}},
                },
                "related_marks": {
                    "chaoscut": {
                        "entries": [
                            {"name": "escape", "path": "../outside.svg"},
                            {"name": "bad_list_svg", "path": "bad.svg"},
                        ]
                    }
                },
            }
            logo_usage_mod._check_caliber_v2(kit, root, failures2)
            self.assertTrue(any("unsafe or non-relative logo path" in f for f in failures2), failures2)
            self.assertTrue(any("logos.caliber_v1.bad_mark" in f for f in failures2), failures2)
            self.assertTrue(any("related_marks.chaoscut.bad_list_svg" in f for f in failures2), failures2)

    def test_brand_overlay_paths_rejects_traversal_and_absolute(self) -> None:
        bop = _load("brand_overlay_paths_sec", REPO_ROOT / "shared" / "scripts" / "brand_overlay_paths.py")
        with self.assertRaises(ValueError):
            bop.legacy_path("../outside.svg", REPO_ROOT)
        with self.assertRaises(ValueError):
            bop.legacy_path("/etc/passwd", REPO_ROOT)
        with self.assertRaises(ValueError):
            bop.registry_logo_path(REPO_ROOT / "shared" / "brand-logos" / "registry.json", "../../outside.svg")

    def test_training_composition_validates_light_wash_hex(self) -> None:
        tsx = (REPO_ROOT / "shared" / "remotion" / "AutomatestTrainingComposition.tsx").read_text(encoding="utf-8")
        self.assertIn("HEX_COLOR_RE", tsx)
        self.assertIn("safeLightWashHex", tsx)
        self.assertNotIn("${lightWashHex}", tsx)

    def test_non_shaft_automatest_ui_and_templates_forbid_sapphire(self) -> None:
        sapphire_hex = "#" + "005596"
        targets = (
            "shared/remotion/AutomatestShortComposition.tsx",
            "shared/remotion/AutomatestTrainingComposition.tsx",
            "shared/templates/automatest-launch-video/brand-kit.json",
            "shared/templates/automatest-launch-video/RUNBOOK.md",
        )
        for rel in targets:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn(sapphire_hex, text.upper(), f"Unexpected Krypton Sapphire in non-SHAFT file {rel}")
            self.assertIn("#00335C", text.upper(), f"Expected Caliber v2.1 Deep Navy #00335C in {rel}")
        short_tsx = (REPO_ROOT / "shared/remotion/AutomatestShortComposition.tsx").read_text(encoding="utf-8")
        self.assertNotIn(".sapphire", short_tsx)
        brand_kit = json.loads((REPO_ROOT / "shared/templates/automatest-launch-video/brand-kit.json").read_text(encoding="utf-8"))
        self.assertEqual(brand_kit["automatest"]["grid"].upper(), "#00335C")

    def test_rejects_legacy_hex_in_templates_and_navy_dark_slab(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            (root / "shared" / "remotion").mkdir(parents=True)
            (root / "shared" / "remotion" / "Leak.tsx").write_text(
                'export const C = { bg: "#00263F", fg: "rgba(6, 8, 13, 0.9)" };\n',
                encoding="utf-8",
            )
            dark_svg = root / "docs" / "brand" / "lockup-dark.svg"
            dark_svg.write_text(
                dark_svg.read_text(encoding="utf-8").replace(
                    '<rect width="2400" height="1024" fill="#0F172A"/>',
                    '<rect width="2400" height="1024" fill="#00335C"/>',
                ),
                encoding="utf-8",
            )
            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("Leak.tsx: banned legacy hex(es)" in f and "#00263F" in f and "#06080D" in f for f in findings), findings)
            self.assertTrue(any("full dark-mode background slab uses #00335C" in f for f in findings), findings)

    def test_rejects_legacy_hex_in_neutral_brand_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            bj = root / "shared" / "brand" / "brand.json"
            data = json.loads(bj.read_text(encoding="utf-8"))
            data["colors"]["primary"] = "#0060A8"
            bj.write_text(json.dumps(data, indent=2), encoding="utf-8")
            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("shared/brand/brand.json: banned legacy hex #0060A8" in f for f in findings), findings)

    def test_scanner_handles_alpha_hsl_docs_svg_slabs_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            rem = root / "shared" / "remotion"
            rem.mkdir(parents=True)
            (rem / "AlphaHsl.tsx").write_text(
                'export const C = { a: "#06080DE6", b: "hsl(203.8, 100%, 12.35%)" };\n',
                encoding="utf-8",
            )
            outside = root / "outside.tsx"
            outside.write_text("export const x = 1;\n", encoding="utf-8")
            (rem / "escape.tsx").symlink_to(outside)

            # Extended banned hex inside docs/brand/*.svg must be caught
            sym = root / "docs" / "brand" / "symbol-primary.svg"
            sym.write_text(sym.read_text(encoding="utf-8").replace("#00335C", "#0060A8"), encoding="utf-8")

            # Strip rect (height=20) and zero viewBox must NOT false-positive as full #00335C slab
            logos = root / "shared" / "brand-logos"
            strip_svg = logos / "strip-dark.svg"
            strip_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
                '<rect width="100%" height="20" fill="#00335C"/></svg>',
                encoding="utf-8",
            )
            zero_vb = logos / "zero-dark.svg"
            zero_vb.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 0 0">'
                '<rect width="10" height="10" fill="#00335C"/></svg>',
                encoding="utf-8",
            )
            mixed_slab = logos / "mixed-dark.svg"
            mixed_slab.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2400 1024">'
                '<rect width="2400px" height="100%" style="fill:#00335C"/></svg>',
                encoding="utf-8",
            )
            css_slab = logos / "css-dark.svg"
            css_slab.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
                '<style>.bg{fill:#00335C}</style>'
                '<rect class="bg" style="width:100%;height:100%"/></svg>',
                encoding="utf-8",
            )
            bad_xml = logos / "broken-dark.svg"
            bad_xml.write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect>', encoding="utf-8")

            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("AlphaHsl.tsx" in f and "#06080D" in f and "#00263F" in f for f in findings), findings)
            self.assertTrue(any("escape.tsx: symlink forbidden" in f for f in findings), findings)
            self.assertTrue(any("symbol-primary.svg: banned legacy hex(es) ['#0060A8']" in f for f in findings), findings)
            self.assertTrue(any("mixed-dark.svg: full dark-mode background slab uses #00335C" in f for f in findings), findings)
            self.assertTrue(any("css-dark.svg: full dark-mode background slab uses #00335C" in f for f in findings), findings)
            self.assertTrue(any("broken-dark.svg: invalid XML" in f for f in findings), findings)
            self.assertFalse(any("strip-dark.svg" in f for f in findings), findings)
            self.assertFalse(any("zero-dark.svg" in f for f in findings), findings)

    def test_rejects_legacy_rgb_triples_and_invalid_json_in_templates_and_brand(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            kit_dir = root / "skills" / "brand-kit-manifest" / "templates"
            kit_dir.mkdir(parents=True)
            (kit_dir / "valid-plate.json").write_text(
                json.dumps({"colors": {"captionPlateRgb": [17, 17, 17], "bg": "#0F172A"}}),
                encoding="utf-8",
            )
            (kit_dir / "legacy-rgb.json").write_text(
                json.dumps(
                    {
                        "colors": {
                            "bgRgb": [6, 8, 13],
                            "accentObj": {"r": 0, "g": 96, "b": 168},
                            "bg": "16, 20, 28",
                            "swatches": [[0, 38, 63, 255]],
                            "hugeInt": 10**400,
                        }
                    }
                ),
                encoding="utf-8",
            )
            (kit_dir / "deep.json").write_text("{" + '"a":' * 1500 + "1" + "}" * 1500, encoding="utf-8")
            (kit_dir / "broken.json").write_text("{not-json", encoding="utf-8")
            unlisted_fp = root / "shared" / "brand-logos" / "first-party" / "chaoscut" / "unlisted-dark.svg"
            unlisted_fp.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
                '<style>.a, .b { width: 100%; height: 100%; fill: #00335C }</style>'
                '<rect class="b"/><script>alert(1)</script><path fill="#005596" d="M 0 0 H 10 Z"/>'
                '<g fill="#00335C"><rect width="100" height="100" fill="none"/></g></svg>',
                encoding="utf-8",
            )
            (kit_dir / "huge-func.json").write_text(
                json.dumps({"colors": {"x": "rgb(" + "9" * 400 + ", 0, 0) hsl(" + "9" * 400 + ", 50%, 50%)", "arbitrary": [6, 8, 13]}}),
                encoding="utf-8",
            )
            none_svg = root / "shared" / "brand-logos" / "none-dark.svg"
            none_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
                '<g fill="#00335C"><rect width="100" height="100" fill="none"/></g></svg>',
                encoding="utf-8",
            )
            bj = root / "shared" / "brand" / "brand.json"
            data = json.loads(bj.read_text(encoding="utf-8"))
            data["colors"]["legacyTripleRgb"] = [255, 59, 77]
            bj.write_text(json.dumps(data), encoding="utf-8")

            findings = caliber_mod.audit_caliber_brand(root)
            self.assertFalse(any("valid-plate.json" in f for f in findings), findings)
            self.assertFalse(any("none-dark.svg" in f for f in findings), findings)
            self.assertTrue(
                any(
                    "legacy-rgb.json: banned legacy hex(es)" in f
                    and all(hx in f for hx in ("#00263F", "#0060A8", "#06080D", "#10141C"))
                    for f in findings
                ),
                findings,
            )
            self.assertTrue(any("huge-func.json: banned legacy hex(es) ['#06080D']" in f for f in findings), findings)
            self.assertTrue(any("deep.json: invalid JSON" in f for f in findings), findings)
            self.assertTrue(any("registry: unlisted first-party SVG" in f for f in findings), findings)
            self.assertTrue(any("unlisted-dark.svg: forbidden SVG element <script>" in f for f in findings), findings)
            self.assertTrue(any("unlisted-dark.svg: forbidden Krypton Sapphire" in f for f in findings), findings)
            self.assertTrue(any("unlisted-dark.svg: full dark-mode background slab uses #00335C" in f for f in findings), findings)
            self.assertTrue(any("broken.json: invalid JSON" in f for f in findings), findings)
            self.assertTrue(any("shared/brand/brand.json: banned legacy hex #FF3B4D" in f for f in findings), findings)

            pal_p = root / "docs" / "brand" / "palette.json"
            pal_p.unlink()
            pal_p.symlink_to(kit_dir / "valid-plate.json")
            self.assertTrue(any("docs/brand/palette.json: symlink forbidden" in f for f in caliber_mod.audit_caliber_brand(root)))

            bj.unlink()
            bj.symlink_to(kit_dir / "valid-plate.json")
            self.assertTrue(any("shared/brand/brand.json: symlink forbidden" in f for f in caliber_mod.audit_caliber_brand(root)))

    def test_shaft_lockup_dark_subtitle_and_bad_emphasis_meet_wcag_aa(self) -> None:
        import xml.etree.ElementTree as ET

        svg_text = (
            REPO_ROOT / "shared" / "brand-logos" / "first-party" / "shaft-engine" / "shaft-lockup-dark.svg"
        ).read_text(encoding="utf-8")
        tree = ET.fromstring(svg_text)
        sub_elems = [
            el for el in tree.iter()
            if el.tag.rsplit("}", 1)[-1] == "text" and (el.text or "").strip() == "TEST AUTOMATION ENGINE"
        ]
        self.assertEqual(len(sub_elems), 1)
        self.assertEqual(sub_elems[0].attrib.get("fill"), "#CBD5E1")

        def _contrast(fg: str, bg: str) -> float:
            def _lum(hx: str) -> float:
                h = hx.lstrip("#")
                ch = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
                lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in ch]
                return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

            la, lb = _lum(fg), _lum(bg)
            return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)

        self.assertGreaterEqual(_contrast("#CBD5E1", "#0F172A"), 7.0)
        for name in ("brand-kit.example.json", "brand-kit.automatest.example.json", "brand-kit.retro.example.json"):
            kit = json.loads((REPO_ROOT / "skills" / "brand-kit-manifest" / "templates" / name).read_text(encoding="utf-8"))
            bad_hex = kit["colors"]["emphasis"]["bad"]
            self.assertGreaterEqual(_contrast(bad_hex, kit["colors"]["surface"]), 4.5, name)
            self.assertGreaterEqual(_contrast(bad_hex, kit["colors"]["bg"]), 4.5, name)
            self.assertNotEqual(kit["colors"]["primary"].upper(), "#" + "005596", name)

    def test_brand_kit_templates_reject_sapphire(self) -> None:
        auto_path = REPO_ROOT / "skills" / "brand-kit-manifest" / "templates" / "brand-kit.automatest.example.json"
        auto_kit = json.loads(auto_path.read_text(encoding="utf-8"))
        self.assertEqual(auto_kit["colors"]["primary"].upper(), "#00335C")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            tpl_dir = root / "skills" / "brand-kit-manifest" / "templates"
            tpl_dir.mkdir(parents=True)
            tampered = json.loads(auto_path.read_text(encoding="utf-8"))
            tampered["colors"]["primary"] = "#" + "005596"
            (tpl_dir / "brand-kit.automatest.example.json").write_text(json.dumps(tampered, indent=2), encoding="utf-8")
            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(
                any("brand-kit.automatest.example.json: forbidden Krypton Sapphire #005596" in f for f in findings),
                findings,
            )

    def test_shared_scripts_have_no_import_cycles(self) -> None:
        import ast

        scripts_dir = REPO_ROOT / "shared" / "scripts"
        py_files = {p.stem: p for p in scripts_dir.glob("*.py") if p.stem != "__init__"}
        graph: dict[str, set[str]] = {}
        for name, path in py_files.items():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            deps: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top in py_files and top != name:
                            deps.add(top)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    if top in py_files and top != name:
                        deps.add(top)
            graph[name] = deps
        cycles: list[list[str]] = []
        visiting: list[str] = []
        visited: set[str] = set()

        def _dfs(node: str) -> None:
            if node in visiting:
                cycles.append(visiting[visiting.index(node) :] + [node])
                return
            if node in visited:
                return
            visiting.append(node)
            for dep in sorted(graph.get(node, ())):
                _dfs(dep)
            visiting.pop()
            visited.add(node)

        for mod in sorted(graph):
            _dfs(mod)
        self.assertEqual(cycles, [], f"Import cycles found in shared/scripts: {cycles}")

    def test_inline_style_white_tile_case_insensitive_dark_and_neutral_sapphire(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            inline_svg = root / "docs" / "brand" / "inline-white.svg"
            inline_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><rect width="64" height="64" style="fill:#FFFFFF"/>'
                '<path d="M 0 0 H 10 Z" fill="#00335C"/></svg>',
                encoding="utf-8",
            )
            css_svg = root / "docs" / "brand" / "css-white.svg"
            css_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><style>.plate{fill:#ffffff}</style>'
                '<rect width="64" height="64" class="plate"/>'
                '<path d="M 0 0 H 10 Z" fill="#00335C"/></svg>',
                encoding="utf-8",
            )
            upper_dark = root / "docs" / "brand" / "slab-DARK.svg"
            upper_dark.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><rect width="100" height="100" fill="#00335C"/>'
                '<rect x="10" y="10" width="20" height="20" style="fill:#FFF"/></svg>',
                encoding="utf-8",
            )
            bj = root / "shared" / "brand" / "brand.json"
            data = json.loads(bj.read_text(encoding="utf-8"))
            data["colors"]["accent"] = "#" + "005596"
            bj.write_text(json.dumps(data, indent=2), encoding="utf-8")

            findings = caliber_mod.audit_caliber_brand(root)
            self.assertFalse(any("inline-white.svg: missing #FFFFFF" in f for f in findings), findings)
            self.assertFalse(any("css-white.svg: missing #FFFFFF" in f for f in findings), findings)
            self.assertTrue(any("slab-DARK.svg: full dark-mode background slab uses #00335C" in f for f in findings), findings)
            self.assertTrue(any("shared/brand/brand.json: forbidden Krypton Sapphire" in f for f in findings), findings)

    def test_css_hyphenated_props_cascade_order_and_media_blocks_cannot_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            brand_dir = root / "docs" / "brand"
            # 1) stroke-width must not overwrite width="100"
            (brand_dir / "sw-dark.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><rect width="100" height="100" fill="#00335C" style="stroke-width:2px"/></svg>',
                encoding="utf-8",
            )
            # 2) -webkit-text-fill:#FFFFFF must not spoof white tile
            (brand_dir / "webkit-spoof.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><rect width="64" height="64" style="fill:#00335C; -webkit-text-fill:#FFFFFF"/></svg>',
                encoding="utf-8",
            )
            # 3) <style> rule overrides presentation fill= attribute (must NOT invert cascade)
            (brand_dir / "cascade-dark.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><style>rect{fill:#00335C}</style>'
                '<rect width="100" height="100" fill="#FFFFFF"/></svg>',
                encoding="utf-8",
            )
            # 4) @media light block must not overwrite dark-mode #00335C rule
            (brand_dir / "media-dark.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><style>.bg{fill:#00335C}@media (prefers-color-scheme:light){.bg{fill:#FFFFFF}}</style>'
                '<rect class="bg" width="100" height="100"/></svg>',
                encoding="utf-8",
            )

            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("sw-dark.svg: full dark-mode background slab uses #00335C" in f for f in findings), findings)
            self.assertTrue(any("webkit-spoof.svg: missing #FFFFFF" in f for f in findings), findings)
            self.assertTrue(any("cascade-dark.svg: full dark-mode background slab uses #00335C" in f for f in findings), findings)
            self.assertTrue(any("cascade-dark.svg: missing #FFFFFF" in f for f in findings), findings)
            self.assertTrue(any("media-dark.svg: full dark-mode background slab uses #00335C" in f for f in findings), findings)
            self.assertTrue(any("media-dark.svg: missing #FFFFFF" in f for f in findings), findings)

    def test_r2_css_source_order_at_rules_important_strings_and_zero_alpha(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_brand_subset(root)
            bd = root / "docs" / "brand"
            (bd / "order-dark.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><style>.a{fill:#FFFFFF}.b{fill:#00335C}</style>'
                '<rect class="b a" width="100" height="100"/></svg>',
                encoding="utf-8",
            )
            (bd / "supports-dark.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><style>.bg{fill:#00335C}@supports(x:1){.bg{fill:#FFFFFF}}</style>'
                '<rect class="bg" width="100" height="100"/></svg>',
                encoding="utf-8",
            )
            (bd / "desc-dark.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><style>svg rect{fill:#00335C}</style>'
                '<rect width="100" height="100" fill="#FFFFFF"/></svg>',
                encoding="utf-8",
            )
            (bd / "imp-dark.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><style>rect{fill:#00335C !important}</style>'
                '<rect style="width:100% !important;height:100% !important;fill:#FFFFFF"/></svg>',
                encoding="utf-8",
            )
            (bd / "str-dark.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><style>.bg{--x:"}";fill:#00335C}</style>'
                '<rect class="bg" width="100" height="100" style="--note:\'x; fill:#FFFFFF\'"/></svg>',
                encoding="utf-8",
            )
            (bd / "malformed-after-white.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><rect width="64" height="64" fill="#FFFFFF"/>'
                '<rect width="10" height="10" style="/* unclosed"/></svg>',
                encoding="utf-8",
            )
            (bd / "alpha0-white.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" data-geometry="caliber-v1" '
                'data-product="chaos-cut"><rect width="64" height="64" style="fill:#FFFFFF00"/>'
                '<rect width="10" height="10" style="fill:rgba(255,255,255,0)"/></svg>',
                encoding="utf-8",
            )

            findings = caliber_mod.audit_caliber_brand(root)
            self.assertTrue(any("order-dark.svg: full dark-mode background slab uses #00335C" in f for f in findings), findings)
            self.assertTrue(any("supports-dark.svg: malformed or unsupported CSS" in f for f in findings), findings)
            self.assertTrue(any("desc-dark.svg: malformed or unsupported CSS" in f for f in findings), findings)
            self.assertTrue(any("imp-dark.svg: full dark-mode background slab uses #00335C" in f for f in findings), findings)
            self.assertTrue(any("str-dark.svg: full dark-mode background slab uses #00335C" in f for f in findings), findings)
            self.assertTrue(any("str-dark.svg: missing #FFFFFF" in f for f in findings), findings)
            self.assertTrue(any("malformed-after-white.svg: malformed inline CSS style" in f for f in findings), findings)
            self.assertTrue(any("alpha0-white.svg: missing #FFFFFF" in f for f in findings), findings)


if __name__ == "__main__":
    unittest.main()
