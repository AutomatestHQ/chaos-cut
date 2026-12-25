#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for official brand & mentioned-tool logo registry and authenticity gate (#44)."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image
import yaml
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

REPO_ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = REPO_ROOT / "shared" / "brand-logos" / "registry.json"
CHECK_SCRIPT = REPO_ROOT / "skills" / "brand-kit-manifest" / "scripts" / "brand_logo_authenticity_check.py"
SYNC_SCRIPT = REPO_ROOT / "shared" / "scripts" / "sync_official_logos.py"
CHECK_PLAN = REPO_ROOT / "templates" / "check_plan.py"
OFFICIAL_LOGO_SUITE_TSX = REPO_ROOT / "shared" / "remotion" / "OfficialLogoSuite.tsx"
RENDER_SHORT_SH = REPO_ROOT / "skills" / "remotion-vertical-short" / "scripts" / "render_short.sh"


def _make_valid_pack(root: Path, *, aspect: str = "16:9", include_shaft: bool = True) -> Path:
    pack = root / "pack"
    (pack / "brand" / "automatest").mkdir(parents=True)
    (pack / "brand" / "chaosengine").mkdir(parents=True)
    (pack / "brand" / "shaft").mkdir(parents=True)
    (pack / "plan").mkdir(parents=True)

    shutil.copy2(
        overlay_path("shared/brand-logos/first-party/automatest/wordmark-clean.png"),
        pack / "brand" / "automatest" / "wordmark-clean.png",
    )
    shutil.copy2(
        REPO_ROOT / "shared" / "brand-logos" / "first-party" / "chaosengine" / "symbol-dark.svg",
        pack / "brand" / "chaosengine" / "official-chaosengine-symbol-dark.svg",
    )
    shutil.copy2(
        REPO_ROOT / "shared" / "brand-logos" / "first-party" / "chaosengine" / "lockup-dark.svg",
        pack / "brand" / "chaosengine" / "official-chaosengine-lockup-dark.svg",
    )
    if include_shaft:
        shutil.copy2(
            REPO_ROOT / "shared" / "brand-logos" / "first-party" / "shaft-engine" / "shaft-symbol-dark.svg",
            pack / "brand" / "shaft" / "official-shaft-symbol-dark.svg",
        )
        shutil.copy2(
            REPO_ROOT / "shared" / "brand-logos" / "first-party" / "shaft-engine" / "shaft-lockup-dark.svg",
            pack / "brand" / "shaft" / "official-shaft-lockup-dark.svg",
        )

    brand_kit = {
        "brand_id": "automatest",
        "brand_name": "Automatest",
        "automatest_wordmark": {
            "clean_png_relpath": "brand/automatest/wordmark-clean.png",
            "plate_background": "#FFFFFF",
            "clear_space_units": "1h",
            "raw_on_dark_forbidden": True,
        },
    }
    (pack / "brand" / "brand-kit.json").write_text(json.dumps(brand_kit, indent=2), encoding="utf-8")

    beats = [
        {
            "id": "b01_agents",
            "spoken_text": "One contract across Claude Code, Codex, and Cursor.",
            "first_party_logos": ["automatest:white_plate_wordmark", "chaosengine:official-chaosengine-lockup-dark.svg"],
            "mentioned_tool_logos": ["claude-code", "codex", "cursor"],
        }
    ]
    if include_shaft:
        beats.append(
            {
                "id": "b02_shaft",
                "spoken_text": "That is why I built SHAFT.",
                "first_party_logos": ["shaft-engine:official-shaft-lockup-dark.svg"],
                "logos_shown": ["SHAFT Engine"],
            }
        )
    plan = {"episode": {"slug": "test-ep", "brand": "automatest", "aspect": aspect}, "beats": beats}
    (pack / "plan" / "plan.yaml").write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
    return pack


class TestBrandLogoAuthenticity(unittest.TestCase):
    def test_sync_official_logos_verify_passes(self) -> None:
        overlay_path('shared/brand-logos/first-party/automatest/wordmark-clean.png')
        res = subprocess.run(
            [sys.executable, str(SYNC_SCRIPT), "--registry", str(REGISTRY_PATH), "--verify", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        payload = json.loads(res.stdout)
        self.assertTrue(payload["ok"])
        self.assertGreaterEqual(payload["verified_count"], 25)

    def test_positive_sha256_match_passes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = _make_valid_pack(Path(td), aspect="16:9", include_shaft=True)
            res = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(pack / "plan" / "plan.yaml")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual(json.loads(res.stdout)["status"], "PASS_OFFICIAL_LOGOS_VERIFIED")

    def test_standin_svg_rejected_with_rc2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = _make_valid_pack(Path(td), aspect="16:9", include_shaft=False)
            standin = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><polygon points="32,4 60,60 4,60"/><text>ChaosEngine</text></svg>'
            (pack / "brand" / "chaosengine" / "official-chaosengine-symbol-dark.svg").write_text(standin, encoding="utf-8")
            res = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(pack / "plan" / "plan.yaml")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 2, res.stdout)
            self.assertIn("Stand-in SVG", res.stdout)

    def test_typography_pills_only_rejected_unless_explicit_unregistered_opt_out(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = _make_valid_pack(Path(td), aspect="9:16", include_shaft=False)
            plan_path = pack / "plan" / "plan.yaml"
            plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
            plan["beats"][0]["typography_pills_only"] = ["Claude Code", "Cursor"]
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 2, res.stdout)
            self.assertIn("typography_pills_only", res.stdout)

            # Opt-out works ONLY for genuinely unregistered terms without official marks
            plan["beats"][0]["typography_pills_only"] = ["Instruction-Only Bots"]
            plan["beats"][0]["no_official_mark_exists"] = True
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res_ok = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stdout)

    def test_unspoken_brand_and_tool_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = _make_valid_pack(Path(td), aspect="9:16", include_shaft=False)
            plan_path = pack / "plan" / "plan.yaml"
            plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
            # 1) Unspoken SHAFT in 9:16 Short
            plan["beats"][0]["logos_shown"] = ["SHAFT Engine"]
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res1 = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res1.returncode, 2, res1.stdout)
            self.assertIn("Mentioned-Only Firewall", res1.stdout)

            # 2) Unspoken third-party tool in mentioned_tool_logos
            plan["beats"][0]["logos_shown"] = []
            plan["beats"][0]["mentioned_tool_logos"] = ["claude-code", "docker"]
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res2 = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res2.returncode, 2, res2.stdout)
            self.assertIn("Mentioned-Only Firewall", res2.stdout)

    def test_automatest_raw_on_dark_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = _make_valid_pack(Path(td), aspect="9:16", include_shaft=False)
            bk_path = pack / "brand" / "brand-kit.json"
            bk = json.loads(bk_path.read_text(encoding="utf-8"))
            bk["automatest_wordmark"]["raw_on_dark_forbidden"] = False
            bk["automatest_wordmark"]["plate_background"] = "#00263F"
            bk_path.write_text(json.dumps(bk, indent=2), encoding="utf-8")
            res = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(pack / "plan" / "plan.yaml")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 2, res.stdout)
            self.assertIn("white-plate violation", res.stdout)

    def test_check_plan_blocks_typography_pills_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tpl = yaml.safe_load((REPO_ROOT / "templates" / "automatest-anime-short" / "plan.example.yaml").read_text(encoding="utf-8"))
            tpl["timing"]["beats"][1]["typography_pills_only"] = ["Claude Code"]
            p = Path(td) / "plan.yaml"
            p.write_text(yaml.safe_dump(tpl, sort_keys=False), encoding="utf-8")
            res = subprocess.run(
                [sys.executable, str(CHECK_PLAN), str(p)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("typography_pills_only", res.stdout)

    def test_tool_logo_with_no_spoken_text_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = _make_valid_pack(Path(td), aspect="9:16", include_shaft=False)
            plan_path = pack / "plan" / "plan.yaml"
            plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
            plan["beats"][0].pop("spoken_text", None)
            plan["beats"][0]["mentioned_tool_logos"] = ["claude-code"]
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 2, res.stdout)
            self.assertIn("Mentioned-Only Firewall", res.stdout)

            # logos_shown with no spoken text also fails closed
            plan["beats"][0]["mentioned_tool_logos"] = []
            plan["beats"][0]["logos_shown"] = ["Cursor"]
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res2 = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res2.returncode, 2, res2.stdout)
            self.assertIn("Mentioned-Only Firewall", res2.stdout)

    def test_no_voice_requires_non_empty_reason(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = _make_valid_pack(Path(td), aspect="9:16", include_shaft=False)
            plan_path = pack / "plan" / "plan.yaml"
            plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
            plan["beats"][0].pop("spoken_text", None)
            plan["beats"][0]["mentioned_tool_logos"] = ["claude-code"]
            plan["beats"][0]["no_voice"] = True
            plan["beats"][0]["no_voice_reason"] = "   "
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res_fail = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_fail.returncode, 2, res_fail.stdout)
            self.assertIn("no_voice_reason", res_fail.stdout)

            # Providing a non-empty reason allows the intentionally voiceless beat
            plan["beats"][0]["no_voice_reason"] = "Silent cold-open title card displaying spoken episode tools."
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res_ok = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stdout)

    def test_raw_wordmark_with_white_elsewhere_in_tsx_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = _make_valid_pack(Path(td), aspect="9:16", include_shaft=False)
            remotion_src = pack / "remotion" / "src"
            remotion_src.mkdir(parents=True)
            bad_tsx = remotion_src / "BadWordmark.tsx"
            bad_tsx.write_text(
                "\n".join(
                    [
                        'import React from "react";',
                        'import { AbsoluteFill, Img, staticFile } from "remotion";',
                        "// Note: white plate #FFFFFF required elsewhere",
                        "export const BadWordmark: React.FC = () => (",
                        '  <AbsoluteFill style={{ backgroundColor: "#06080D" }}>',
                        '    <span style={{ color: "white" }}>Caption</span>',
                        '    <Img src={staticFile("brand/automatest/wordmark-clean.png")} style={{ height: 40 }} />',
                        "  </AbsoluteFill>",
                        ");",
                    ]
                ),
                encoding="utf-8",
            )
            res = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(pack / "plan" / "plan.yaml")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 2, res.stdout)
            self.assertIn("raw-on-dark violation", res.stdout)

            # Wrapping the wordmark in OfficialLogoSuite.tsx (plate bug) passes
            bad_tsx.unlink()
            shutil.copy2(OFFICIAL_LOGO_SUITE_TSX, remotion_src / "OfficialLogoSuite.tsx")
            res_ok = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(pack / "plan" / "plan.yaml")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stdout)

    def test_registry_no_official_mark_exists_refuses_logo_and_provenance_documented(self) -> None:
        reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        for unavailable_id in ("grok", "antigravity"):
            entry = reg["mentioned_tools"][unavailable_id]
            self.assertTrue(entry.get("no_official_mark_exists"))
            self.assertTrue(str(entry.get("source_note") or "").strip())
            self.assertNotIn("file", entry)
            self.assertNotIn("svg", entry)

        for tid, entry in reg["mentioned_tools"].items():
            if entry.get("no_official_mark_exists") or entry.get("official_mark_unavailable"):
                continue
            if entry.get("upstream_sha256") and entry.get("sha256") != entry.get("upstream_sha256"):
                self.assertTrue(entry.get("recoloured_derivative"), f"{tid} must set recoloured_derivative=true")
                self.assertIn("recolour", str(entry.get("nominal_use_provenance") or "").lower(), tid)

        with tempfile.TemporaryDirectory() as td:
            pack = _make_valid_pack(Path(td), aspect="16:9", include_shaft=False)
            plan_path = pack / "plan" / "plan.yaml"
            plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
            plan["beats"][0]["spoken_text"] = "Works with Claude Code, Grok, and Antigravity."
            plan["beats"][0]["mentioned_tool_logos"] = ["claude-code", "grok"]
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 2, res.stdout)
            self.assertIn("no_official_mark_exists", res.stdout)

            # Typography badge is allowed when registry marks typography_badge_allowed=true
            plan["beats"][0]["mentioned_tool_logos"] = ["claude-code"]
            plan["beats"][0]["typography_pills_only"] = ["Grok", "Antigravity"]
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res_ok = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stdout)

            # Disallowing typography_badge_allowed in registry blocks the badge too
            custom_reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
            custom_reg["mentioned_tools"]["grok"]["typography_badge_allowed"] = False
            custom_reg_path = Path(td) / "registry.json"
            custom_reg_path.write_text(json.dumps(custom_reg, indent=2), encoding="utf-8")
            res_blocked = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(custom_reg_path), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_blocked.returncode, 2, res_blocked.stdout)
            self.assertIn("typography_pills_only", res_blocked.stdout)

    def test_decorative_motion_svg_allowed_and_unbranded_skips_automatest_wordmark(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "unbranded_pack"
            (pack / "assets" / "motion_graphics").mkdir(parents=True)
            (pack / "plan").mkdir(parents=True)
            # Decorative non-brand SVG should NOT be flagged (NB 6)
            (pack / "assets" / "motion_graphics" / "sparkle_arrow.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 12h20"/></svg>',
                encoding="utf-8",
            )
            # Unbranded plan with no Automatest wordmark should pass (NB 7)
            plan_path = pack / "plan" / "plan.yaml"
            plan_path.write_text(
                yaml.safe_dump({"episode": {"slug": "generic-ep"}, "beats": [{"id": "b01", "spoken_text": "Hello."}]}, sort_keys=False),
                encoding="utf-8",
            )
            res_ok = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stdout)

            # Brand-named synthetic SVG in motion_graphics IS flagged
            (pack / "assets" / "motion_graphics" / "chaosengine_fake.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="20" height="20"/></svg>',
                encoding="utf-8",
            )
            res_fail = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_fail.returncode, 2, res_fail.stdout)
            self.assertIn("Stand-in SVG", res_fail.stdout)

    def test_ambiguous_pptx_extraction_raises_unless_sha256_given(self) -> None:
        spec = importlib.util.spec_from_file_location("sync_official_logos_mod", SYNC_SCRIPT)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as td:
            pptx = Path(td) / "ambiguous.pptx"
            p1 = Path(td) / "img1.png"
            p2 = Path(td) / "img2.png"
            Image.new("RGBA", (320, 44), (1, 2, 3, 255)).save(p1)
            Image.new("RGBA", (320, 44), (9, 8, 7, 255)).save(p2)
            raw2 = p2.read_bytes()
            sha2 = mod.sha256_bytes(raw2)
            with zipfile.ZipFile(pptx, "w") as zf:
                zf.write(p1, "ppt/" + "media/image1.png")
                zf.write(p2, "ppt/" + "media/image2.png")

            out = Path(td) / "out.png"
            with self.assertRaises(ValueError):
                mod.extract_pptx_media_by_spec(pptx, out, expected_size=(320, 44))

            res = mod.extract_pptx_media_by_spec(pptx, out, expected_size=(320, 44), expected_sha256=sha2)
            self.assertEqual(res["sha256"], sha2)
            self.assertEqual(out.read_bytes(), raw2)

    def test_missing_registry_prints_skip_and_official_logo_suite_house_rules(self) -> None:
        spec = importlib.util.spec_from_file_location("check_plan_mod", CHECK_PLAN)
        assert spec and spec.loader
        cp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cp)

        rep = cp.Report()
        buf = io.StringIO()
        missing_reg = Path("/nonexistent-registry-for-test/registry.json")
        with contextlib.redirect_stdout(buf):
            cp.check_logo_authenticity({"beats": []}, rep, registry_path=missing_reg)
        self.assertTrue(any("FAIL check_logo_authenticity" in e and str(missing_reg) in e for e in rep.errors))

        rep_w = cp.Report()
        buf_w = io.StringIO()
        with contextlib.redirect_stdout(buf_w):
            cp.check_logo_authenticity(
                {"beats": [], "waivers": {"brand_logo_authenticity": {"reason": "non-brand diagnostic fixture"}}},
                rep_w,
                registry_path=missing_reg,
            )
        self.assertEqual(rep_w.errors, [])
        self.assertIn("WAIVED check_logo_authenticity:", buf_w.getvalue())

        tsx = OFFICIAL_LOGO_SUITE_TSX.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"#[0-9A-Fa-f]{6}\b", tsx), "OfficialLogoSuite.tsx must contain no hex literals")
        self.assertNotIn("delayFrames={i * 3}", tsx)
        self.assertIn("house-standards.json", tsx)
        self.assertIn("mentionedTools", tsx)

        rsh = RENDER_SHORT_SH.read_text(encoding="utf-8")
        self.assertNotIn("SKIP render_short: official brand logo authenticity check skipped", rsh)
        self.assertIn("FAIL render_short: official brand logo authenticity check cannot run", rsh)
        bash_check = subprocess.run(["bash", "-n", str(RENDER_SHORT_SH)], capture_output=True, text=True, check=False)
        self.assertEqual(bash_check.returncode, 0, bash_check.stderr)

    def test_spaced_and_hyphenated_logos_shown_require_verified_svg_and_independent_caliber_policy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = _make_valid_pack(Path(td), aspect="16:9", include_shaft=False)
            plan_path = pack / "plan" / "plan.yaml"
            plan = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
            plan["beats"][0]["logos_shown"] = ["Chaos Cut", "chaos-control"]
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(REGISTRY_PATH), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 2, res.stdout)
            self.assertIn("Plan references 'chaoscut'", res.stdout)
            self.assertIn("Plan references 'chaoscontrol'", res.stdout)

            # P2-3: caliber_tile_bg and automatest_plate_bg are checked independently
            reg_bad = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
            reg_bad["policy"]["caliber_tile_bg"] = "#0F172A"
            reg_bad["policy"]["automatest_plate_bg"] = "#FFFFFF"
            bad_reg_path = Path(td) / "registry_bad_tile.json"
            bad_reg_path.write_text(json.dumps(reg_bad, indent=2), encoding="utf-8")
            plan["beats"][0]["logos_shown"] = []
            plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            res2 = subprocess.run(
                [sys.executable, str(CHECK_SCRIPT), "--registry", str(bad_reg_path), "--pack-dir", str(pack), "--plan", str(plan_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res2.returncode, 2, res2.stdout)
            self.assertIn("caliber_tile_bg", res2.stdout)


if __name__ == "__main__":
    unittest.main()
