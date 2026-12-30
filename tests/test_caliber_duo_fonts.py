#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for CAL-FONT-CUT-E1: complete Caliber Duo v1.0.0 suite and wide-header lockups (Closes #61)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        self.assertNotIn("<picture>", readme)
        self.assertNotIn("<source ", readme)
        self.assertIn("assets/brand/chaos-cut-lockup-light.svg#gh-light-mode-only", readme)
        self.assertIn("assets/brand/chaos-cut-lockup-dark.svg#gh-dark-mode-only", readme)
        self.assertIn('width="263" height="72"', readme)
        self.assertIn('</a><a href="https://github.com/AutomatestHQ/chaos-cut#gh-dark-mode-only">', readme)
        endorsement = (
            '<sub>by <a href="https://www.automatest.org/">'
            "<strong>Automatest</strong></a></sub>"
        )
        self.assertIn(endorsement, readme)
        self.assertNotIn("\n# Chaos Cut ", readme)

    def test_manifest_woff2_ttf_and_css_complete(self) -> None:
        fd = REPO_ROOT / "shared" / "fonts" / "caliber-duo"
        man = json.loads((fd / "caliber-duo-font-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(man["schema"], "caliber-font-manifest/v1")
        self.assertEqual(man["license"], "MIT OR OFL-1.1")
        self.assertEqual(man["namingAndCasingRule"]["canonicalNames"]["chaos-cut"], "Chaos Cut")
        self.assertNotIn("pendingUpstream", man)
        expected_woff2 = {
            "CaliberDisplay-Bold.woff2": (3504, "d3b3cecc85144a915fd491552df144804591939157b4354d8febcc92c3b3ce31"),
            "CaliberDisplay-SemiBold.woff2": (3480, "83b6920ba5acbdad10f682b60ff8e4a8c27f4c7cea34f96962f5195db43547ec"),
            "CaliberText-Medium.woff2": (3952, "17bac170c7a0a3197c4520844452e5ae56e72536401a2b5cd0e386385f67b350"),
            "CaliberText-Regular.woff2": (4832, "6f0f5df375a4bb02c858ca0442a0f302f4a0cb47788824372b03003c928bdbe5"),
        }
        expected_ttf = {
            "CaliberDisplay-Bold.ttf": (8076, "d2bb192e105cab655f994dc8d05ffd6c05692679c4cf8ea3a56c7c1ff9d10103"),
            "CaliberDisplay-SemiBold.ttf": (8152, "c7505163ccbb416bfc1d366fe00483146a7d4f8127d4315f1409f775fc848871"),
            "CaliberText-Medium.ttf": (9404, "e6764964dd36e892f7decf14a3fcdc3b09761014796e950bb8c7bd76226e63d6"),
            "CaliberText-Regular.ttf": (10464, "a090ddf5f2051a67bf31ba1a3b27a580e80c64980e3b3d00f3855a20ad346891"),
        }
        for fname, (size, sha) in expected_woff2.items():
            raw = (fd / fname).read_bytes()
            self.assertEqual(len(raw), size, fname)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), sha, fname)
            self.assertIsNone(caliber_mod._woff2_header_ok(raw), fname)
        for fname, (size, sha) in expected_ttf.items():
            raw = (fd / fname).read_bytes()
            self.assertEqual(len(raw), size, fname)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), sha, fname)
            self.assertEqual(raw[:4], b"\x00\x01\x00\x00", fname)
        css_raw = (fd / "caliber-duo.css").read_text(encoding="utf-8")
        css_clean, ok = caliber_mod._strip_css_comments(css_raw)
        self.assertTrue(ok)
        for fname in expected_woff2:
            self.assertIn(fname, css_clean)
        self.assertIn("'JetBrains Mono'", css_clean)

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
        # 1. Corrupt WOFF2, tampered TTF, reintroduced pending Bold + bad CSS remote URL
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            fd = root / "shared" / "fonts" / "caliber-duo"
            man_p = fd / "caliber-duo-font-manifest.json"
            man = json.loads(man_p.read_text(encoding="utf-8"))
            man["pendingUpstream"] = {"corruptWoff2": [{"file": "CaliberDisplay-Bold.woff2"}], "missingTtfMasters": []}
            man_p.write_text(json.dumps(man), encoding="utf-8")
            (fd / "CaliberText-Medium.woff2").write_bytes(b"wOF2bad")
            (fd / "CaliberText-Medium.ttf").write_bytes(b"BAD!")
            (fd / "CaliberDisplay-Bold.woff2").write_bytes(b"corrupt")
            (fd / "extra.woff2").write_bytes(b"x")
            css = fd / "caliber-duo.css"
            css.write_text(
                css.read_text(encoding="utf-8")
                + "\n@font-face { font-family: 'Caliber Display'; src: url('https://cdn.example/b.woff2') format('woff2'); font-weight: 700; font-style: normal; font-display: swap; }\n",
                encoding="utf-8",
            )
            findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("CaliberText-Medium.woff2" in f for f in findings), findings)
            self.assertTrue(any("CaliberText-Medium.ttf" in f and "invalid TrueType magic" in f for f in findings), findings)
            self.assertTrue(any("CaliberDisplay-Bold.woff2" in f and "pendingUpstream" in f for f in findings), findings)
            self.assertTrue(any("extra.woff2" in f for f in findings), findings)
            self.assertTrue(any("forbidden URI scheme https://" in f for f in findings), findings)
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

    def test_r1_adversarial_parser_and_manifest_bypasses(self) -> None:
        # 1. CSS bypasses: duplicate prop, 2nd url fallback, @import, string-embedded @font-face, weight range
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            fd = root / "shared" / "fonts" / "caliber-duo"
            base_css = (fd / "caliber-duo.css").read_text(encoding="utf-8")
            cases = [
                ("dup-prop", base_css.replace("font-weight: 600;", "font-weight: 600;\n  font-weight: 700;"), "duplicate @font-face property"),
                ("multi-url", base_css.replace("url('./CaliberDisplay-SemiBold.woff2') format('woff2');", "url('./CaliberDisplay-SemiBold.woff2') format('woff2'), url('./CaliberDisplay-Bold.woff2') format('woff2');"), "invalid or multi-source src"),
                ("weight-range", base_css.replace("font-weight: 600;", "font-weight: 600 900;"), "invalid font-weight"),
                ("import-remote", '@import "https://cdn.example/evil.css";\n' + base_css, "forbidden @import"),
                ("string-face", base_css.replace("@font-face {\n  font-family: 'Caliber Display';\n  src: url('./CaliberDisplay-SemiBold.woff2') format('woff2');\n  font-weight: 600;\n  font-style: normal;\n  font-display: swap;\n}", ":root { --x: \"@font-face { font-family: 'Caliber Display'; src: url('./CaliberDisplay-SemiBold.woff2') format('woff2'); font-weight: 600; font-style: normal; font-display: swap; }\"; }"), "@font-face set"),
                ("missing-spdx", base_css.replace("SPDX-License-Identifier: MIT OR OFL-1.1", ""), "missing SPDX-License-Identifier"),
                ("unclosed-cmt", base_css + "\n/* unclosed", "unclosed CSS comment"),
            ]
            for label, payload, expected in cases:
                (fd / "caliber-duo.css").write_text(payload, encoding="utf-8")
                findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
                self.assertTrue(any(expected in f for f in findings), (label, findings))

        # 2. Non-UTF-8 CSS & SVG, empty subdirs, deleted wordmark path, hidden keyline, symlink
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            ab = root / "assets" / "brand"
            fd = root / "shared" / "fonts" / "caliber-duo"
            (ab / "chaos-cut-lockup-dark.svg").write_bytes(b"\xff\xfe\x00")
            (fd / "caliber-duo.css").write_bytes(b"\xff\xfe\x00")
            (ab / "empty_sub").mkdir()
            (fd / "empty_sub").mkdir()
            light = ab / "chaos-cut-lockup-light.svg"
            light_txt = light.read_text(encoding="utf-8")
            light.write_text(
                light_txt.replace('stroke-width="18"', 'stroke-width="0"').replace('fill="#181D27"', 'fill="none"'),
                encoding="utf-8",
            )
            outside = root / "outside.woff2"
            outside.write_bytes(b"x")
            (fd / "link.woff2").symlink_to(outside)
            findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("chaos-cut-lockup-dark.svg: invalid UTF-8" in f for f in findings), findings)
            self.assertTrue(any("caliber-duo.css: invalid UTF-8" in f for f in findings), findings)
            self.assertTrue(any("assets/brand: unexpected subdirectory" in f for f in findings), findings)
            self.assertTrue(any("shared/fonts/caliber-duo: unexpected subdirectory" in f for f in findings), findings)
            self.assertTrue(any("dual-region vector groups" in f for f in findings), findings)
            self.assertTrue(any("visible keyline stroke" in f for f in findings), findings)
            self.assertTrue(any("link.woff2: symlink forbidden" in f for f in findings), findings)

        # 3. Malformed pendingUpstream + corrupt manifest still flags CSS faces
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            fd = root / "shared" / "fonts" / "caliber-duo"
            man_p = fd / "caliber-duo-font-manifest.json"
            man = json.loads(man_p.read_text(encoding="utf-8"))
            man["pendingUpstream"] = {"corruptWoff2": ["CaliberDisplay-Bold.woff2"], "missingTtfMasters": []}
            man["fonts"].append({"family": "", "weight": 9999})
            man_p.write_text(json.dumps(man), encoding="utf-8")
            findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("corruptWoff2 entry must be object" in f for f in findings), findings)
            self.assertTrue(any("missing valid family" in f for f in findings), findings)

            man_p.write_text("{broken", encoding="utf-8")
            findings2 = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("invalid JSON" in f for f in findings2), findings2)
            self.assertTrue(any("@font-face set" in f for f in findings2), findings2)

        # 4. WOFF2 header spec guards (flavor, alignment, uint32 UIntBase128, meta/priv bounds)
        good = bytearray((REPO_ROOT / "shared" / "fonts" / "caliber-duo" / "CaliberDisplay-SemiBold.woff2").read_bytes())
        bad_flavor = bytes(good[:4] + b"\xde\xad\xbe\xef" + good[8:])
        self.assertIn("flavor", caliber_mod._woff2_header_ok(bad_flavor) or "")
        bad_align = bytearray(good + b"\x00")
        bad_align[8:12] = len(bad_align).to_bytes(4, "big")
        self.assertIn("4-byte aligned", caliber_mod._woff2_header_ok(bytes(bad_align)) or "")
        bad_meta = bytearray(good)
        bad_meta[28:40] = (99999).to_bytes(4, "big") + (16).to_bytes(4, "big") + (32).to_bytes(4, "big")
        self.assertIn("metadata block", caliber_mod._woff2_header_ok(bytes(bad_meta)) or "")
        self.assertIn("uint32", str(caliber_mod._read_woff2_u128(bytes([0x90, 0x80, 0x80, 0x80, 0x00]), 0, "t")))

    def test_r2_escapes_nesting_visibility_alignment_and_orphan_woff2(self) -> None:
        # 1. CSS backslash escapes, protocol-relative string, nested @font-face, unclosed :root
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            fd = root / "shared" / "fonts" / "caliber-duo"
            base_css = (fd / "caliber-duo.css").read_text(encoding="utf-8")
            for label, payload, exp in (
                ("esc-import", '@\\69 mport "//cdn.example/evil.css";\n' + base_css, "backslash escape"),
                ("proto-rel", ':root { --u: "//cdn.example/e.css"; }\n' + base_css, "forbidden URI scheme //"),
                ("nested-face", "@media (max-width: 0px) {\n" + base_css + "\n}", "nested, or unclosed @font-face"),
                ("unclosed-root", base_css + "\n:root { --x: 1;", "nested, or unclosed @font-face"),
            ):
                (fd / "caliber-duo.css").write_text(payload, encoding="utf-8")
                findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
                self.assertTrue(any(exp in f for f in findings), (label, findings))

        # 2. SVG visibility bypasses (opacity=".0", ancestor display="none", style stroke-width:0)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            light = root / "assets" / "brand" / "chaos-cut-lockup-light.svg"
            orig = light.read_text(encoding="utf-8")
            for label, mutated, exp in (
                ("path-op", orig.replace('fill="#181D27"', 'fill="#181D27" opacity=".0"'), "dual-region vector groups"),
                ("g-display", orig.replace('transform="translate(283.2,170.4)', 'display="none" transform="translate(283.2,170.4)'), "dual-region vector groups"),
                ("rect-style", orig.replace('stroke-width="18"', 'stroke-width="18" style="stroke-width:0"'), "visible keyline stroke"),
            ):
                light.write_text(mutated, encoding="utf-8")
                findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
                self.assertTrue(any(exp in f for f in findings), (label, findings))

        # 3. WOFF2 metadata junk gap vs valid padded metadata
        base = bytes((REPO_ROOT / "shared" / "fonts" / "caliber-duo" / "CaliberDisplay-SemiBold.woff2").read_bytes())
        gap_woff = bytearray(base + b"\xde\xad\xbe\xef" + b"M" * 4)
        gap_woff[8:12] = len(gap_woff).to_bytes(4, "big")
        gap_woff[28:40] = (len(base) + 4).to_bytes(4, "big") + (4).to_bytes(4, "big") + (4).to_bytes(4, "big")
        self.assertIn("misaligned", caliber_mod._woff2_header_ok(bytes(gap_woff)) or "")
        pad_meta = bytearray(base + b"MM\x00\x00")
        pad_meta[8:12] = len(pad_meta).to_bytes(4, "big")
        pad_meta[28:40] = len(base).to_bytes(4, "big") + (2).to_bytes(4, "big") + (2).to_bytes(4, "big")
        self.assertIsNone(caliber_mod._woff2_header_ok(bytes(pad_meta)))

        # 4. Undeclared orphan WOFF2 removed from both manifest and CSS
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            fd = root / "shared" / "fonts" / "caliber-duo"
            man_p = fd / "caliber-duo-font-manifest.json"
            man = json.loads(man_p.read_text(encoding="utf-8"))
            man["fonts"] = [f for f in man["fonts"] if (f.get("woff2") or {}).get("file") != "CaliberText-Regular.woff2"]
            man_p.write_text(json.dumps(man), encoding="utf-8")
            css_p = fd / "caliber-duo.css"
            css_p.write_text(
                css_p.read_text(encoding="utf-8").replace(
                    "@font-face {\n  font-family: 'Caliber Text';\n  src: url('./CaliberText-Regular.woff2') format('woff2');\n  font-weight: 400;\n  font-style: normal;\n  font-display: swap;\n}\n",
                    "",
                ),
                encoding="utf-8",
            )
            findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("CaliberText-Regular.woff2: undeclared orphan WOFF2" in f for f in findings), findings)

        # 5. Adv R1 regression guards: empty/null pendingUpstream, omitted ttf, comment-only JetBrains Mono
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            fd = root / "shared" / "fonts" / "caliber-duo"
            man_p = fd / "caliber-duo-font-manifest.json"
            base_man = json.loads(man_p.read_text(encoding="utf-8"))
            m_empty = dict(base_man, pendingUpstream={})
            man_p.write_text(json.dumps(m_empty), encoding="utf-8")
            f1 = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("pendingUpstream must not be empty" in f for f in f1), f1)

            m_null = dict(base_man, pendingUpstream=None)
            man_p.write_text(json.dumps(m_null), encoding="utf-8")
            f2 = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("invalid pendingUpstream object" in f for f in f2), f2)

            m_no_ttf = json.loads(json.dumps(base_man))
            for ent in m_no_ttf["fonts"]:
                ent.pop("ttf", None)
            man_p.write_text(json.dumps(m_no_ttf), encoding="utf-8")
            f3 = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("missing ttf object" in f for f in f3), f3)
            self.assertTrue(any("ttf coverage" in f for f in f3), f3)

            man_p.write_text(json.dumps(base_man), encoding="utf-8")
            css_p = fd / "caliber-duo.css"
            css_p.write_text(
                "/* 'JetBrains Mono' */\n" + css_p.read_text(encoding="utf-8").replace("'JetBrains Mono'", "'IBM Plex Mono'"),
                encoding="utf-8",
            )
            f4 = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(any("--caliber-font-mono must preserve 'JetBrains Mono'" in f for f in f4), f4)

    def test_rsi_pdca1_oserror_and_mono_declaration_guards(self) -> None:
        # 1. Fail-closed OSError diagnostics on WOFF2 and TTF read_bytes()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            orig_read_bytes = Path.read_bytes

            def _fail_fonts(self_path: Path) -> bytes:
                if self_path.name in ("CaliberDisplay-Bold.woff2", "CaliberText-Regular.ttf"):
                    raise OSError("simulated EIO")
                return orig_read_bytes(self_path)

            with mock.patch.object(Path, "read_bytes", _fail_fonts):
                findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(
                any("CaliberDisplay-Bold.woff2: failed to read file: simulated EIO" in f for f in findings),
                findings,
            )
            self.assertTrue(
                any("CaliberText-Regular.ttf: failed to read file: simulated EIO" in f for f in findings),
                findings,
            )

        # 2. Declaration-level :root --caliber-font-mono rejects string spoofs and overrides
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            css_p = root / "shared" / "fonts" / "caliber-duo" / "caliber-duo.css"
            base_css = css_p.read_text(encoding="utf-8")
            mono_line = "  --caliber-font-mono: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;"
            bad_cases = [
                (
                    "quoted-spoof-with-override",
                    base_css.replace(
                        mono_line,
                        "  --spoof: \"; --caliber-font-mono: 'JetBrains Mono'\";\n  --caliber-font-mono: 'IBM Plex Mono', monospace;",
                    ),
                ),
                (
                    "quoted-spoof-missing",
                    base_css.replace(
                        mono_line,
                        "  --spoof: \"; --caliber-font-mono: 'JetBrains Mono'\";",
                    ),
                ),
                (
                    "non-root-selector",
                    base_css.replace(mono_line, "") + "\n.fake { --caliber-font-mono: 'JetBrains Mono', monospace; }\n",
                ),
                (
                    "conflicting-override",
                    base_css.replace(
                        mono_line,
                        mono_line + "\n  --caliber-font-mono: 'IBM Plex Mono', monospace;",
                    ),
                ),
                (
                    "nested-rule-in-root",
                    base_css.replace(
                        mono_line,
                        mono_line + "\n  & .x { --caliber-font-mono: 'IBM Plex Mono', monospace; }",
                    ),
                ),
                (
                    "wrong-case-prop",
                    base_css.replace("--caliber-font-mono:", "--CALIBER-FONT-MONO:"),
                ),
                (
                    "trailing-junk",
                    base_css.replace("'JetBrains Mono',", "'JetBrains Mono' sans-serif,"),
                ),
                (
                    "mismatched-quotes",
                    base_css.replace(mono_line, "  --caliber-font-mono: 'JetBrains Mono\", \"x';"),
                ),
                (
                    "media-override",
                    base_css + "\n@media all { :root { --caliber-font-mono: 'IBM Plex Mono', monospace; } }\n",
                ),
                (
                    "supports-override",
                    base_css + "\n@supports (--a: 0) { :root { --caliber-font-mono: 'IBM Plex Mono', monospace; } }\n",
                ),
                (
                    "layer-override",
                    base_css + "\n@layer ov { :root { --caliber-font-mono: 'IBM Plex Mono', monospace; } }\n",
                ),
                (
                    "html-override",
                    base_css + "\nhtml { --caliber-font-mono: 'IBM Plex Mono', monospace; }\n",
                ),
                (
                    "root-attr-override",
                    base_css + "\n:root[lang] { --caliber-font-mono: 'IBM Plex Mono', monospace; }\n",
                ),
                (
                    "is-root-override",
                    base_css + "\n:is(:root) { --caliber-font-mono: 'IBM Plex Mono', monospace; }\n",
                ),
                (
                    "empty-selector-part",
                    base_css.replace(":root {", ", :root {"),
                ),
            ]
            for label, payload in bad_cases:
                css_p.write_text(payload, encoding="utf-8")
                findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
                self.assertTrue(
                    any("--caliber-font-mono must preserve 'JetBrains Mono'" in f for f in findings),
                    (label, findings),
                )

            # Valid :root with a decoy quoted string (including fake @media override) still passes
            css_p.write_text(
                base_css.replace(
                    mono_line,
                    mono_line + "\n  --note: \"@media all { :root { --caliber-font-mono: 'IBM Plex Mono'; } }\";",
                ),
                encoding="utf-8",
            )
            self.assertEqual(caliber_mod.audit_caliber_brand(root, require_caliber_duo=True), [])

    def test_rsi_pdca2_css_and_oserror_edge_cases(self) -> None:
        # 1. Trailing comma, stray foo; before :root, trailing text, and @property initial-value
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono',;"))
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono',"))
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono', monospace,"))
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono', var(--missing)"))
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono', monospace !important"))
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono', foo:bar"))
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono', a/b"))
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono', [foo]"))
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono'\n"))
        self.assertIsNotNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono'"))
        self.assertIsNotNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono', 'Foo, Bar', monospace"))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            css_p = root / "shared" / "fonts" / "caliber-duo" / "caliber-duo.css"
            base_css = css_p.read_text(encoding="utf-8")
            mono_line = "  --caliber-font-mono: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;"
            bad_cases = [
                ("trailing-comma", base_css.replace(mono_line, "  --caliber-font-mono: 'JetBrains Mono',;")),
                ("empty-fallback", base_css.replace(mono_line, "  --caliber-font-mono: 'JetBrains Mono', , monospace;")),
                ("malformed-prefix-stmt", "foo; " + base_css),
                ("hyphen-at-stmt", "@layer-evil foo; " + base_css),
                ("empty-layer-stmt", "@layer ; " + base_css),
                ("unquoted-charset-stmt", "@charset utf-8; " + base_css),
                ("var-fallback-mono", base_css.replace(mono_line, "  --caliber-font-mono: 'JetBrains Mono', var(--missing);")),
                ("stray-semicolon", "; " + base_css),
                ("trailing-garbage", base_css + "\nfoo"),
                (
                    "property-initial-value-override",
                    base_css + "\n@property --caliber-font-mono { syntax: '*'; inherits: true; initial-value: 'IBM Plex Mono', monospace; }\n",
                ),
                (
                    "property-initial-value-trailing-comma",
                    base_css + "\n@property --caliber-font-mono { syntax: '*'; inherits: true; initial-value: 'JetBrains Mono',; }\n",
                ),
                (
                    "property-malformed-prelude",
                    base_css + "\n@property --caliber-font-mono extra { syntax: '*'; inherits: true; }\n",
                ),
                (
                    "property-malformed-body",
                    base_css + "\n@property --caliber-font-mono { syntax }\n",
                ),
            ]
            for label, payload in bad_cases:
                css_p.write_text(payload, encoding="utf-8")
                findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
                self.assertTrue(
                    any("--caliber-font-mono must preserve 'JetBrains Mono'" in f for f in findings),
                    (label, findings),
                )

            # Valid @property matching JetBrains Mono still passes
            css_p.write_text(
                base_css + "\n@property --caliber-font-mono { syntax: '*'; inherits: true; initial-value: 'JetBrains Mono', monospace; }\n",
                encoding="utf-8",
            )
            self.assertEqual(caliber_mod.audit_caliber_brand(root, require_caliber_duo=True), [])

        # 2. Fail-closed OSError diagnostics on svg_p and css_p read_text()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            orig_read_text = Path.read_text

            def _fail_svg_css(self_path: Path, *args, **kwargs) -> str:
                if self_path.name in ("chaos-cut-lockup-dark.svg", "caliber-duo.css"):
                    raise OSError("simulated EIO")
                return orig_read_text(self_path, *args, **kwargs)

            with mock.patch.object(Path, "read_text", _fail_svg_css):
                findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(
                any("chaos-cut-lockup-dark.svg: failed to read file: simulated EIO" in f for f in findings),
                findings,
            )
            self.assertEqual(
                sum("chaos-cut-lockup-dark.svg: failed to read file: simulated EIO" in f for f in findings),
                1,
                findings,
            )
            self.assertTrue(
                any("caliber-duo.css: failed to read file: simulated EIO" in f for f in findings),
                findings,
            )

    def test_rsi_pdca3_css_stmt_property_and_oserror_hardening(self) -> None:
        # 1. _MONO_VAL_RE excludes \r, \n, \f inside quoted fallback branches; _CSS_STMT_AT_RE rejects mismatched quotes / bad idents
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono', 'Foo\nBar'"))
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono', \"Foo\rBar\""))
        self.assertIsNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono', 'Foo\x0cBar'"))
        self.assertIsNone(caliber_mod._CSS_PROP_SYNTAX_RE.match("'a\x0cb'"))
        self.assertIsNotNone(caliber_mod._MONO_VAL_RE.match("'JetBrains Mono', 'Foo Bar', monospace"))
        self.assertIsNone(caliber_mod._CSS_STMT_AT_RE.match("@charset 'utf-8\""))
        self.assertIsNone(caliber_mod._CSS_STMT_AT_RE.match('@namespace foo "bar\nbaz"'))
        self.assertIsNone(caliber_mod._CSS_STMT_AT_RE.match('@namespace foo "bar\x0cbaz"'))
        self.assertIsNone(caliber_mod._CSS_STMT_AT_RE.match("@namespace foo bar baz"))
        self.assertIsNone(caliber_mod._CSS_STMT_AT_RE.match("@layer -1"))
        self.assertIsNotNone(caliber_mod._CSS_STMT_AT_RE.match('@charset "utf-8"'))
        self.assertIsNotNone(caliber_mod._CSS_STMT_AT_RE.match('@namespace svg "caliber"'))

        # 2. Tightened _CSS_STMT_AT_RE and stricter @property missing-semicolon checks
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            css_p = root / "shared" / "fonts" / "caliber-duo" / "caliber-duo.css"
            base_css = css_p.read_text(encoding="utf-8")
            bad_cases = [
                ("charset-invalid-token", '@charset "utf 8";\n' + base_css),
                ("charset-after-rule", base_css + '\n@charset "utf-8";\n'),
                ("namespace-after-rule", base_css + '\n@namespace svg "caliber";\n'),
                ("namespace-garbage", "@namespace foo bar baz;\n" + base_css),
                ("namespace-newline", '@namespace foo "bar\nbaz";\n' + base_css),
                ("layer-leading-dot", "@layer .bad;\n" + base_css),
                ("layer-trailing-dot", "@layer bad.;\n" + base_css),
                ("layer-double-dot", "@layer a..b;\n" + base_css),
                ("layer-dash-digit", "@layer -1;\n" + base_css),
                ("nested-charset", '@media all { @charset "utf-8"; }\n' + base_css),
                (
                    "property-syntax-missing-semi-hides-initial",
                    base_css + "\n@property --caliber-font-mono { syntax: '*'\n initial-value: 'IBM Plex Mono'; }\n",
                ),
                (
                    "property-inherits-missing-semi-hides-initial",
                    base_css + "\n@property --caliber-font-mono { syntax: '*'; inherits: true\n initial-value: 'IBM Plex Mono'; }\n",
                ),
                (
                    "property-syntax-missing-semi-before-inherits",
                    base_css + "\n@property --caliber-font-mono { syntax: '*' inherits: true; initial-value: 'JetBrains Mono'; }\n",
                ),
                (
                    "property-initial-missing-semi-before-inherits",
                    base_css + "\n@property --caliber-font-mono { initial-value: 'JetBrains Mono' inherits: true; }\n",
                ),
                (
                    "property-dup-descriptor",
                    base_css + "\n@property --caliber-font-mono { syntax: '*'; syntax: '*'; inherits: true; }\n",
                ),
                (
                    "property-unknown-descriptor",
                    base_css + "\n@property --caliber-font-mono { syntax: '*'; bogus: 1; }\n",
                ),
                (
                    "property-invalid-custom-name",
                    base_css + "\n@property bad-name { syntax: '*'; inherits: true; }\n",
                ),
                (
                    "property-nested-in-media",
                    base_css + "\n@media all { @property --caliber-font-mono { syntax: '*'; inherits: true; initial-value: 'JetBrains Mono'; } }\n",
                ),
                (
                    "property-other-missing-semi",
                    base_css + "\n@property --other { syntax: '*'; inherits: true; initial-value: 1px inherits: false; }\n",
                ),
            ]
            for label, payload in bad_cases:
                css_p.write_text(payload, encoding="utf-8")
                findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
                self.assertTrue(
                    any("--caliber-font-mono must preserve 'JetBrains Mono'" in f for f in findings),
                    (label, findings),
                )

            # Valid top-level @charset, @namespace, @layer, and well-formed @property still pass
            valid_css = (
                '@charset "utf-8";\n'
                '@namespace svg "caliber";\n'
                "@layer base, theme.dark;\n"
                + base_css
                + "\n@property --other { syntax: '<length>'; inherits: false; initial-value: 0px; }\n"
                + "@property --caliber-font-mono { syntax: '*'; inherits: true; initial-value: 'JetBrains Mono', monospace; }\n"
            )
            css_p.write_text(valid_css, encoding="utf-8")
            self.assertEqual(caliber_mod.audit_caliber_brand(root, require_caliber_duo=True), [])

            # @charset/@namespace ordering: after @font-face (before :root) or @charset after @namespace must fail
            root_idx = base_css.index(":root")
            for label, payload in (
                ("charset-after-font-face", base_css[:root_idx] + '@charset "utf-8";\n' + base_css[root_idx:]),
                ("namespace-after-font-face", base_css[:root_idx] + '@namespace svg "caliber";\n' + base_css[root_idx:]),
                ("charset-after-namespace", '@namespace svg "caliber";\n@charset "utf-8";\n' + base_css),
            ):
                css_p.write_text(payload, encoding="utf-8")
                findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
                self.assertTrue(
                    any("--caliber-font-mono must preserve 'JetBrains Mono'" in f for f in findings),
                    (label, findings),
                )

            # Nested or malformed @font-face rejected by _scan_css_mono_decls directly
            for bad_ff in (
                "@media all { @font-face { font-family: 'Caliber Display'; } }\n:root { --caliber-font-mono: 'JetBrains Mono'; }",
                "@font-face { @media all {} }\n:root { --caliber-font-mono: 'JetBrains Mono'; }",
                '@font-face { @charset "utf-8"; }\n:root { --caliber-font-mono: \'JetBrains Mono\'; }',
                "@font-face { --caliber-font-mono: 'IBM Plex Mono'; }\n:root { --caliber-font-mono: 'JetBrains Mono'; }",
            ):
                rm: list[str] = []
                am: list[str] = []
                self.assertFalse(caliber_mod._scan_css_mono_decls(bad_ff, is_top=True, root_mono=rm, all_mono=am), bad_ff)

            # Token-glued foo@font-face { must not be extracted as @font-face
            glued = base_css.replace("@font-face {", "foo@font-face {", 1)
            bodies, outside, ff_ok = caliber_mod._extract_font_face_blocks(glued)
            self.assertTrue(ff_ok)
            self.assertEqual(len(bodies), 3)
            self.assertIn("foo@font-face", outside)
            css_p.write_text(glued, encoding="utf-8")
            glued_findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(
                any("unexpected url(...) outside @font-face" in f for f in glued_findings),
                glued_findings,
            )
            self.assertTrue(
                any("@font-face set" in f for f in glued_findings),
                glued_findings,
            )

        # 3. Pre-existing read_text/read_bytes OSError guards across audit_caliber_brand
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _copy_duo_subset(root)
            (root / "shared" / "brand-logos" / "sample.svg").write_text("<svg/>", encoding="utf-8")
            (root / "shared" / "brand-logos" / "sample.json").write_text("{}", encoding="utf-8")
            orig_read_text = Path.read_text
            orig_read_bytes = Path.read_bytes

            def _fail_text(self_path: Path, *args, **kwargs) -> str:
                if self_path.name in ("palette.json", "brand.json", "sample.svg", "sample.json"):
                    raise OSError("simulated text EIO")
                return orig_read_text(self_path, *args, **kwargs)

            def _fail_bytes(self_path: Path) -> bytes:
                rel = self_path.as_posix()
                if (
                    self_path.name in ("symbol-primary.svg", "apple-touch-icon.png")
                    or rel.endswith("public/favicon.svg")
                    or "/first-party/chaoscut/" in rel
                ):
                    raise OSError("simulated bytes EIO")
                return orig_read_bytes(self_path)

            with mock.patch.object(Path, "read_text", _fail_text), mock.patch.object(Path, "read_bytes", _fail_bytes):
                findings = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            for needle in (
                "docs/brand/palette.json: failed to read file: simulated text EIO",
                "shared/brand/brand.json: failed to read file: simulated text EIO",
                "shared/brand-logos/sample.svg: failed to read file: simulated text EIO",
                "shared/brand-logos/sample.json: failed to read file: simulated text EIO",
                "brand-manifest:",
                "failed to read file symbol-primary.svg: simulated bytes EIO",
                "Remotion Studio public/favicon.svg: failed to read file: simulated bytes EIO",
                "Remotion Studio public/apple-touch-icon.png: failed to read file: simulated bytes EIO",
                "registry:chaoscut.",
            ):
                self.assertTrue(any(needle in f for f in findings), (needle, findings))

            # Separate pass verifying docs/brand/favicon.svg OSError branch when public/favicon.svg succeeds
            def _fail_docs_fav(self_path: Path) -> bytes:
                if self_path.as_posix().endswith("docs/brand/favicon.svg"):
                    raise OSError("simulated docs-fav EIO")
                return orig_read_bytes(self_path)

            with mock.patch.object(Path, "read_bytes", _fail_docs_fav):
                findings_fav = caliber_mod.audit_caliber_brand(root, require_caliber_duo=True)
            self.assertTrue(
                any("docs/brand/favicon.svg: failed to read file: simulated docs-fav EIO" in f for f in findings_fav),
                findings_fav,
            )


if __name__ == "__main__":
    unittest.main()
