#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""E2E and contract tests for Epic #129 Caliber v2.1 Remotion template, RetroKaraokeCaption,
pixel-level TopAppBar header-chrome overlap detection, and real two-pass loudnorm mastering.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
CI_DIR = REPO_ROOT / "scripts" / "ci"
for p in (SCRIPTS_DIR, CI_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import astryx_token_bleed_and_motion_spec_gate as astryx_gate  # noqa: E402
import check_caliber_brand  # noqa: E402
import house_standards  # noqa: E402

CALIBER_TEMPLATE = REPO_ROOT / "shared" / "remotion-template" / "CaliberV21Template.tsx"
RETRO_CAPTION = REPO_ROOT / "shared" / "remotion-template" / "RetroKaraokeCaption.tsx"
OVERLAP_SCRIPT = REPO_ROOT / "skills" / "video-qa-gate" / "scripts" / "overlay_face_overlap.py"
LOUDNORM_SCRIPT = REPO_ROOT / "skills" / "loudness-mastering" / "scripts" / "loudnorm_master.sh"

HAS_NODE = shutil.which("node") is not None
HAS_FFMPEG = shutil.which("ffmpeg") is not None
HAS_PIL = importlib.util.find_spec("PIL") is not None
HAS_NUMPY = importlib.util.find_spec("numpy") is not None

SCALE_ZERO_RE = re.compile(r"\bscale(?:3d|x|y|z)?\(\s*0+(?:\.0+)?\s*[,)]", re.IGNORECASE)
BARE_100VH_RE = re.compile(r"\b100(?:\.0+)?vh\b", re.IGNORECASE)


def _extract_pure_ts_section() -> str:
    src = CALIBER_TEMPLATE.read_text(encoding="utf-8")
    pure = src.split("// === CALIBER_V21_REACT_COMPONENTS ===", 1)[0]
    pure = re.sub(r'^import\s+React\s+from\s+"react";\s*\n', "", pure, flags=re.MULTILINE)
    pure = re.sub(
        r'^import\s+\{[^}]*\}\s+from\s+"remotion";\s*\n',
        "",
        pure,
        flags=re.MULTILINE,
    )
    return pure


def _render_ui_frame(path: Path, size: tuple[int, int], header_box: tuple[int, int, int, int], *, notch: bool = False, badge: bool = False) -> None:
    from PIL import Image, ImageDraw

    w, h = size
    hx, hy, hw, hh = header_box
    img = Image.new("RGB", (w, h), (15, 23, 42))
    draw = ImageDraw.Draw(img)

    # Live TopAppBar header band (neutral dark slate surface + crisp bottom keyline).
    draw.rectangle((hx, hy, hx + hw - 1, hy + hh - 1), fill=(22, 32, 51), outline=(51, 65, 85), width=2)
    draw.rectangle((hx + 24, hy + 18, hx + 160, hy + hh - 18), fill=(255, 255, 255))
    draw.rectangle((hx + hw - 140, hy + 20, hx + hw - 28, hy + hh - 20), fill=(74, 222, 50))

    # Main content body below header.
    draw.rectangle((hx, hy + hh + 28, hx + hw - 1, h - 280), fill=(30, 41, 59))

    # Mixed AR/EN <=2-line caption strip safely inside bottom safe zone.
    cap_y1 = h - (480 if h > w else 120)
    cap_y0 = cap_y1 - 120
    draw.rectangle((hx + 20, cap_y0, hx + hw - 20, cap_y1), fill=(15, 23, 42), outline=(51, 65, 85), width=2)
    draw.rectangle((hx + 80, cap_y0 + 24, hx + hw - 80, cap_y0 + 50), fill=(255, 255, 255))
    draw.rectangle((hx + 140, cap_y0 + 68, hx + hw - 140, cap_y0 + 94), fill=(74, 222, 50))

    if notch:
        # Synthetic camera-notch dot painted directly over live TopAppBar pixels.
        cx = hx + hw // 2
        cy = hy + min(hh // 2, 22)
        draw.ellipse((cx - 18, cy - 18, cx + 18, cy + 18), fill=(0, 0, 0))
    if badge:
        # Redundant corner badge overlapping live TopAppBar left edge.
        draw.rectangle((hx + 12, hy + 8, hx + 172, hy + hh - 8), fill=(196, 22, 42))

    img.save(path, format="PNG")


class TestEpic129CaliberRemotionNodeRuntime(unittest.TestCase):
    @unittest.skipUnless(HAS_NODE, "node runtime required")
    def test_frame_budgets_safe_zones_and_mixed_bidi_caption_utils(self) -> None:
        sz_9x16 = house_standards.get("safe_zones_1080x1920")
        sz_16x9 = house_standards.get("safe_zones_1920x1080")
        sc_9x16 = house_standards.get("framing.screen_center_1080x1920")

        pure_ts = _extract_pure_ts_section()
        script = f"""
import assert from "node:assert/strict";
{pure_ts}

// 1. Frame budgets [11]..[20] at 30fps and 60fps
assert.equal(CALIBER_V21_FRAME_BUDGETS[30].length, 10);
assert.equal(CALIBER_V21_FRAME_BUDGETS[60].length, 10);
for (const fps of [30, 60] as const) {{
  const table = CALIBER_V21_FRAME_BUDGETS[fps];
  const ids = table.map((e) => e.id);
  assert.deepEqual(ids, ["11", "12", "13", "14", "15", "16", "17", "18", "19", "20"]);
  for (const entry of table) {{
    assert.ok(Number.isInteger(entry.frames) && entry.frames >= 0);
    assert.ok(Number.isInteger(entry.syncFrames) && entry.syncFrames >= 0);
    assert.equal(entry.reducedMotionFrames, 0);
    assert.equal(entry.rtlLogical, true);
    if (entry.id === "17") {{
      assert.equal(entry.frames, 0);
      assert.equal(entry.syncFrames, 0);
    }} else {{
      assert.ok(entry.frames > 0);
    }}
  }}
}}

// Law [17] FrequencyZeroGate strictly 0 frames hard-cut
assert.equal(resolveFrequencyZeroGateFrame().durationFrames, 0);
assert.equal(resolveFrequencyZeroGateFrame({{ highFrequency: true }}).hardCut, true);
assert.equal(msToCaliberFrames(240, 30, {{ reducedMotion: true }}), 0);
assert.equal(msToCaliberFrames(240, 60, {{ highFrequency: true }}), 0);
assert.equal(msToCaliberFrames(300, 30), 9);
assert.equal(msToCaliberFrames(300, 60), 18);

// Laws [11], [15], [16]: finite, non-zero scale, reducedMotion -> 0f
const p30 = resolveConfirmPulseFrame(3, 30);
assert.ok(Number.isFinite(p30.scale) && p30.scale >= 1.0 && p30.scale <= 1.04);
assert.equal(resolveConfirmPulseFrame(3, 60, {{ reducedMotion: true }}).frames, 0);

const rLtr = resolveMaskedDirectionalRevealFrame(4, 30, {{ direction: "ltr" }});
const rRtl = resolveMaskedDirectionalRevealFrame(4, 30, {{ direction: "rtl" }});
assert.match(rLtr.clipPath, /^inset\\(0 [0-9.]+% 0 0%\\)$/);
assert.match(rRtl.clipPath, /^inset\\(0 0% 0 [0-9.]+%\\)$/);
assert.equal(resolveMaskedDirectionalRevealFrame(0, 60, {{ reducedMotion: true }}).frames, 0);
assert.equal(resolveMaskedDirectionalRevealFrame(0, 60, {{ reducedMotion: true }}).clipPath, "inset(0 0% 0 0%)");

const s60 = resolveStagedFocusScrimFrame(2, 60);
assert.ok(Number.isFinite(s60.contentScale) && s60.contentScale >= 0.96 && s60.contentScale <= 1.0);
assert.equal(s60.hasExplicitCloseControl, true);
assert.equal(resolveStagedFocusScrimFrame(2, 60, {{ reducedMotion: true }}).frames, 0);

// Laws [18]..[20] guards
assert.equal(guardFittsHitTarget("android_dp", 48).ok, true);
assert.equal(guardFittsHitTarget("android_dp", 40).ok, false);
assert.equal(guardHicksProgressiveDisclosure(1).ok, true);
assert.equal(guardHicksProgressiveDisclosure(2).ok, false);
assert.equal(guardDohertyFlowBudget(100, 400).ok, true);
assert.equal(guardDohertyFlowBudget(101, 400).ok, false);

// 2. Safe-zone parity with shared/house-standards.json
const expected9 = {json.dumps(sz_9x16)};
const expected16 = {json.dumps(sz_16x9)};
const expectedSc = {json.dumps(sc_9x16)};
assert.equal(CALIBER_SAFE_ZONES.portrait9x16.top, expected9.top);
assert.equal(CALIBER_SAFE_ZONES.portrait9x16.bottom, expected9.bottom);
assert.equal(CALIBER_SAFE_ZONES.portrait9x16.right, expected9.right);
assert.equal(CALIBER_SAFE_ZONES.portrait9x16.left, expected9.left);
assert.deepEqual([...CALIBER_SAFE_ZONES.portrait9x16.stageXBounds], expectedSc.stage_x_bounds_px);
assert.equal(CALIBER_SAFE_ZONES.portrait9x16.stageWidth, expectedSc.stage_width_px);
assert.deepEqual([...CALIBER_SAFE_ZONES.portrait9x16.bodyYBounds], expectedSc.body_y_bounds_px);
assert.deepEqual([...CALIBER_SAFE_ZONES.portrait9x16.spokenOutroYBounds], expectedSc.spoken_outro_y_bounds_px);

assert.equal(CALIBER_SAFE_ZONES.landscape16x9.top, expected16.top);
assert.equal(CALIBER_SAFE_ZONES.landscape16x9.bottom, expected16.bottom);
assert.equal(CALIBER_SAFE_ZONES.landscape16x9.left, expected16.left);
assert.equal(CALIBER_SAFE_ZONES.landscape16x9.right, expected16.right);
assert.equal(CALIBER_SAFE_ZONES.landscape16x9.youtubeHostedBottomMin, expected16.youtube_hosted_bottom_min);

// 3. Acronym normalization (CHB1, ES256, AG-UI) incl. newline safety & extraMap override
assert.equal(
  normalizeDisplayAcronyms("فحص C H B 1 مع E S 2 5 6 وبث A G U I ثم A G dash U I و age-ui اليوم"),
  "فحص CHB1 مع ES256 وبث AG-UI ثم AG-UI و AG-UI اليوم",
);
assert.equal(normalizeDisplayAcronyms("line1 C H B\\n1 line2"), "line1 C H B\\n1 line2");
assert.equal(normalizeDisplayAcronyms("C H B 1", {{ "C H B 1": "CUSTOM$1" }}), "CUSTOM$1");

// 4. Mixed AR/EN long caption proportional <= 2-line chunking (ZERO dropped words)
const longMixed = "أولاً، اربط الجهاز مع إشارة C H B 1 المشفرة، ثم تحقق من توقيع E S 2 5 6 بدقة، وبعد ذلك اعرض أحداث A G U I مباشرة بدون فقد أي كلمة.";
const cues = chunkCaptionTwoLines(longMixed, {{ maxCharsPerLine: 36, maxLines: 2 }});
assert.ok(cues.length >= 2);
for (const cue of cues) {{
  assert.ok(cue.lines.length <= 2, `cue exceeded 2 lines: ${{cue.text}}`);
}}
const expectedWords = normalizeDisplayAcronyms(longMixed).split(/\\s+/);
const emittedWords = cues.flatMap((c) => c.words);
assert.deepEqual(emittedWords, expectedWords);

// Timed WordToken[] multi-token acronym merging preserves timestamps
const timedTokens = [
  {{ word: "تحقق", start: 0.0, end: 0.4, lang: "ar" as const }},
  {{ word: "من", start: 0.4, end: 0.6, lang: "ar" as const }},
  {{ word: "C", start: 0.6, end: 0.7, lang: "en" as const }},
  {{ word: "H", start: 0.7, end: 0.8, lang: "en" as const }},
  {{ word: "B", start: 0.8, end: 0.9, lang: "en" as const }},
  {{ word: "1", start: 0.9, end: 1.0, lang: "en" as const }},
  {{ word: "و", start: 1.0, end: 1.1, lang: "ar" as const }},
  {{ word: "A", start: 1.1, end: 1.2, lang: "en" as const }},
  {{ word: "G", start: 1.2, end: 1.3, lang: "en" as const }},
  {{ word: "U", start: 1.3, end: 1.4, lang: "en" as const }},
  {{ word: "I", start: 1.4, end: 1.5, lang: "en" as const }},
];
const tokCues = chunkCaptionTwoLines(timedTokens, {{ maxCharsPerLine: 36, maxLines: 2 }});
const flatToks = tokCues.flatMap((c) => c.tokens);
assert.equal(flatToks[2].word, "CHB1");
assert.equal(flatToks[2].start, 0.6);
assert.equal(flatToks[2].end, 1.0);
assert.equal(flatToks[4].word, "AG-UI");
assert.equal(flatToks[4].start, 1.1);
assert.equal(flatToks[4].end, 1.5);

// 5. Arabic-aware contiguous LTR <bdi> run grouping & ligature preservation
const runs = groupMixedBidiRuns([
  {{ word: "تشغيل", lang: "ar" as const }},
  {{ word: "النظام", lang: "ar" as const }},
  {{ word: "CHB1", lang: "en" as const }},
  {{ word: "ES256", lang: "en" as const }},
  {{ word: "AG-UI", lang: "en" as const }},
  {{ word: "بنجاح", lang: "ar" as const }},
]);
assert.equal(runs.length, 4);
assert.equal(runs[0].dir, "rtl");
assert.equal(runs[0].text, "تشغيل");
assert.equal(runs[1].dir, "rtl");
assert.equal(runs[1].text, "النظام");
assert.equal(runs[2].dir, "ltr");
assert.equal(runs[2].text, "CHB1 ES256 AG-UI");
assert.equal(runs[3].dir, "rtl");
assert.equal(runs[3].text, "بنجاح");

// 6. R1 #6: Arabic punctuation attached to acronyms stays LTR <bdi> with lang="en"
const arPunctRuns = groupMixedBidiRuns([
  {{ word: "اختبار", lang: "ar" as const }},
  {{ word: "CHB1،", lang: "en" as const }},
  {{ word: "AG-UI؟", lang: "en" as const }},
  {{ word: "هنا", lang: "ar" as const }},
]);
assert.equal(arPunctRuns.length, 3);
assert.equal(arPunctRuns[0].dir, "rtl");
assert.equal(arPunctRuns[1].dir, "ltr");
assert.equal(arPunctRuns[1].text, "CHB1، AG-UI؟");
assert.equal(arPunctRuns[2].dir, "rtl");

const arPunctTokens = chunkCaptionTwoLines([
  {{ word: "CHB1،", start: 0.0, end: 0.4, lang: "ar" as const }},
  {{ word: "A", start: 0.55, end: 0.65, lang: "en" as const }},
  {{ word: "G", start: 0.65, end: 0.75, lang: "en" as const }},
  {{ word: "U", start: 0.75, end: 0.85, lang: "en" as const }},
  {{ word: "I؟", start: 0.85, end: 1.0, lang: "ar" as const }},
], {{ maxCharsPerLine: 36, maxLines: 2 }});
assert.equal(arPunctTokens[0].tokens[0].word, "CHB1،");
assert.equal(arPunctTokens[0].tokens[0].lang, "en");
assert.equal(arPunctTokens[0].tokens[1].word, "AG-UI؟");
assert.equal(arPunctTokens[0].tokens[1].lang, "en");

// 7. R1 #13: Inter-word gap cue stability (matches cue [start, end], zero flicker)
const gapCue = findActiveCaptionCue(arPunctTokens, 0.48);
assert.ok(gapCue, "Expected active cue during inter-word gap 0.48s");
assert.equal(gapCue.tokens[0].word, "CHB1،");
assert.equal(findActiveCaptionCue(arPunctTokens, 1.5), undefined);

// 8. R2 #7: Multi-cue frame progression across 2+ timed cues at 30fps and 60fps
const multiCueWords = [
  {{ word: "أولاً", start: 0.0, end: 0.3, lang: "ar" as const }},
  {{ word: "نبدأ", start: 0.32, end: 0.6, lang: "ar" as const }},
  {{ word: "تشغيل", start: 0.62, end: 0.9, lang: "ar" as const }},
  {{ word: "النظام.", start: 0.92, end: 1.2, lang: "ar" as const }},
  {{ word: "ثانياً", start: 1.3, end: 1.6, lang: "ar" as const }},
  {{ word: "نتحقق", start: 1.62, end: 1.9, lang: "ar" as const }},
  {{ word: "من", start: 1.92, end: 2.1, lang: "ar" as const }},
  {{ word: "التوقيع.", start: 2.12, end: 2.5, lang: "ar" as const }},
];
const multiCues = chunkCaptionTwoLines(multiCueWords, {{ maxCharsPerLine: 18, maxLines: 2 }});
assert.equal(multiCues.length, 2);
for (const fps of [30, 60] as const) {{
  const firstCue = findActiveCaptionCue(multiCues, Math.round(0.5 * fps) / fps) ?? multiCues[0];
  const secondCue = findActiveCaptionCue(multiCues, Math.round(1.8 * fps) / fps) ?? multiCues[0];
  assert.equal(firstCue.words[0], "أولاً");
  assert.equal(secondCue.words[0], "ثانياً");
}}
console.log("node_epic129_ok");
"""
        proc = subprocess.run(
            ["node", "--input-type=module-typescript", "-e", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("node_epic129_ok", proc.stdout)


class TestEpic129AstAndBrandGates(unittest.TestCase):
    def test_templates_pass_astryx_gate_and_retro_caption_compat(self) -> None:
        for path in (CALIBER_TEMPLATE, RETRO_CAPTION):
            src = path.read_text(encoding="utf-8")
            fx = astryx_gate.audit_remotion_react_effects(src)
            self.assertTrue(fx["ok"], f"{path}: {fx}")
            self.assertEqual(fx["violations"], [], f"{path}: {fx}")
            rtl_issues = astryx_gate.audit_rtl_logical_props_and_arabic_spans(src)
            self.assertEqual(rtl_issues, [], f"{path}: {rtl_issues}")
            self.assertIsNone(SCALE_ZERO_RE.search(src), f"scale(0) found in {path}")
            self.assertIsNone(BARE_100VH_RE.search(src), f"bare 100vh found in {path}")
            self.assertNotIn("\u2014", src, f"U+2014 em-dash found in {path}")
            found_hexes = {h.upper() for h in re.findall(r"#[0-9A-Fa-f]{6}\b", src)}
            banned_hits = sorted(found_hexes & set(check_caliber_brand.BANNED_LEGACY_HEX))
            self.assertEqual(banned_hits, [], f"banned legacy hexes in {path}: {banned_hits}")

        caliber_src = CALIBER_TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("findActiveCaptionCue(cues, frame / fps) ?? cues[0]", caliber_src)
        self.assertIn('flexWrap: "wrap"', caliber_src)
        self.assertIn('maxWidth: "100%"', caliber_src)
        self.assertNotIn('flexWrap: "nowrap"', caliber_src)

        retro_src = RETRO_CAPTION.read_text(encoding="utf-8")
        self.assertIn('alignItems: "baseline"', retro_src)
        self.assertIn("findActiveCaptionCue", retro_src)
        self.assertIn('maxWidth: "100%"', retro_src)
        self.assertIn('flexWrap: "wrap"', retro_src)
        self.assertNotIn("1 + pop", retro_src)

    def test_brand_manifest_and_neutral_example_studio_lock(self) -> None:
        brand = json.loads((REPO_ROOT / "shared" / "brand" / "brand.json").read_text(encoding="utf-8"))
        self.assertEqual(brand["brandName"], "Example Studio")
        manifest = json.loads((REPO_ROOT / "docs" / "brand" / "brand-manifest.json").read_text(encoding="utf-8"))
        self.assertIs(manifest["rerender_locked_episodes"], False)
        findings = check_caliber_brand.audit_caliber_brand(REPO_ROOT)
        self.assertEqual(findings, [], findings)


@unittest.skipUnless(HAS_PIL and HAS_NUMPY, "Pillow and numpy required for pixel-level header QA tests")
class TestEpic129HeaderPixelOverlapE2E(unittest.TestCase):
    def _run_case(self, size: tuple[int, int], header_box: tuple[int, int, int, int]) -> tuple[int, int, int]:
        hx, hy, hw, hh = header_box
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            clean_png = root / "clean.png"
            notch_png = root / "notch.png"
            badge_png = root / "badge.png"
            overlays_json = root / "overlays.json"

            _render_ui_frame(clean_png, size, header_box, notch=False, badge=False)
            _render_ui_frame(notch_png, size, header_box, notch=True, badge=False)
            _render_ui_frame(badge_png, size, header_box, notch=False, badge=True)

            # Clean overlay declaration (no declared notch/badge overlapping header).
            overlays_json.write_text(
                json.dumps([
                    {"id": "hdr", "kind": "TopAppBar", "x": hx, "y": hy, "w": hw, "h": hh, "t0": 0.0, "t1": 5.0},
                    {"id": "cap", "kind": "caption", "x": hx + 20, "y": size[1] - 240, "w": hw - 40, "h": 110, "t0": 0.0, "t1": 5.0},
                ]),
                encoding="utf-8",
            )
            box_arg = f"{hx},{hy},{hw},{hh}"

            ok_res = subprocess.run(
                [sys.executable, str(OVERLAP_SCRIPT), str(overlays_json), "--header-only",
                 "--header-image", str(clean_png), "--header-clean-image", str(clean_png), "--header-box", box_arg],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)
            self.assertEqual(json.loads(ok_res.stdout)["header_pixel_intrusions"], [])

            notch_res = subprocess.run(
                [sys.executable, str(OVERLAP_SCRIPT), str(overlays_json), "--header-only",
                 "--header-image", str(notch_png), "--header-clean-image", str(clean_png), "--header-box", box_arg],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(notch_res.returncode, 1, notch_res.stdout + notch_res.stderr)
            notch_rep = json.loads(notch_res.stdout)
            self.assertEqual(notch_rep["header_pixel_intrusions"][0]["kind"], "header_pixel_intrusion")

            badge_res = subprocess.run(
                [sys.executable, str(OVERLAP_SCRIPT), str(overlays_json), "--header-only",
                 "--header-image", str(badge_png), "--header-clean-image", str(clean_png), "--header-box", box_arg],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(badge_res.returncode, 1, badge_res.stdout + badge_res.stderr)
            badge_rep = json.loads(badge_res.stdout)
            self.assertEqual(badge_rep["header_pixel_intrusions"][0]["kind"], "header_pixel_intrusion")

            # Missing --header-box fails closed with exit 2.
            bad_cli = subprocess.run(
                [sys.executable, str(OVERLAP_SCRIPT), str(overlays_json), "--header-only", "--header-image", str(clean_png)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(bad_cli.returncode, 2)
            return (
                notch_rep["header_pixel_intrusions"][0]["diff_px"],
                badge_rep["header_pixel_intrusions"][0]["diff_px"],
                bad_cli.returncode,
            )

    def test_9x16_header_pixel_overlap_gate(self) -> None:
        notch_px, badge_px, err_rc = self._run_case((1080, 1920), (144, 180, 792, 88))
        self.assertGreater(notch_px, 64)
        self.assertGreater(badge_px, 64)
        self.assertEqual(err_rc, 2)

    def test_16x9_header_pixel_overlap_gate(self) -> None:
        notch_px, badge_px, err_rc = self._run_case((1920, 1080), (64, 48, 1792, 80))
        self.assertGreater(notch_px, 64)
        self.assertGreater(badge_px, 64)
        self.assertEqual(err_rc, 2)

    def test_single_image_mode_light_and_dark_caliber_headers(self) -> None:
        from PIL import Image, ImageDraw

        size = (1080, 1920)
        hbox = (144, 180, 792, 88)
        hx, hy, hw, hh = hbox

        def _make_uniform_header(path: Path, bg: tuple[int, int, int], *, notch: bool = False, badge: bool = False) -> None:
            img = Image.new("RGB", size, bg)
            draw = ImageDraw.Draw(img)
            draw.rectangle((hx, hy, hx + hw - 1, hy + hh - 1), fill=bg)
            if notch:
                cx, cy = hx + hw // 2, hy + 22
                draw.ellipse((cx - 18, cy - 18, cx + 18, cy + 18), fill=(0, 0, 0))
            if badge:
                draw.rectangle((hx + 12, hy + 10, hx + 132, hy + hh - 10), fill=(196, 22, 42))
            img.save(path, format="PNG")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            overlays_json = root / "overlays.json"
            overlays_json.write_text(
                json.dumps([
                    {"id": "hdr", "kind": "TopAppBar", "x": hx, "y": hy, "w": hw, "h": hh, "t0": 0.0, "t1": 5.0},
                ]),
                encoding="utf-8",
            )
            box_arg = f"{hx},{hy},{hw},{hh}"

            def _run(img_path: Path) -> tuple[int, dict]:
                res = subprocess.run(
                    [sys.executable, str(OVERLAP_SCRIPT), str(overlays_json), "--header-only",
                     "--header-image", str(img_path), "--header-box", box_arg],
                    capture_output=True, text=True, timeout=30,
                )
                return res.returncode, json.loads(res.stdout)

            # Light header: clean passes, dark notch fails, corner badge fails.
            light_clean = root / "light_clean.png"
            light_notch = root / "light_notch.png"
            light_badge = root / "light_badge.png"
            _make_uniform_header(light_clean, (255, 255, 255))
            _make_uniform_header(light_notch, (255, 255, 255), notch=True)
            _make_uniform_header(light_badge, (255, 255, 255), badge=True)

            rc, rep = _run(light_clean)
            self.assertEqual(rc, 0, rep)
            self.assertEqual(rep["header_pixel_intrusions"], [])

            rc, rep = _run(light_notch)
            self.assertEqual(rc, 1, rep)
            self.assertEqual(rep["header_pixel_intrusions"][0]["kind"], "header_pixel_intrusion")

            rc, rep = _run(light_badge)
            self.assertEqual(rc, 1, rep)
            self.assertEqual(rep["header_pixel_intrusions"][0]["kind"], "header_pixel_intrusion")

            # Dark Caliber header (#0F172A, luma ~22): dark notch fails, bright/accent badge fails.
            dark_notch = root / "dark_notch.png"
            dark_badge = root / "dark_badge.png"
            _make_uniform_header(dark_notch, (15, 23, 42), notch=True)
            _make_uniform_header(dark_badge, (15, 23, 42), badge=True)

            rc, rep = _run(dark_notch)
            self.assertEqual(rc, 1, rep)
            self.assertEqual(rep["header_pixel_intrusions"][0]["kind"], "header_pixel_intrusion")

            rc, rep = _run(dark_badge)
            self.assertEqual(rc, 1, rep)
            self.assertEqual(rep["header_pixel_intrusions"][0]["kind"], "header_pixel_intrusion")

            # Very dark unreferenced header (bg_luma < 18): fails closed requiring --header-clean-image.
            ultra_dark = root / "ultra_dark.png"
            _make_uniform_header(ultra_dark, (8, 12, 20))
            rc, rep = _run(ultra_dark)
            self.assertEqual(rc, 1, rep)
            self.assertTrue(
                any(item["kind"] == "header_clean_reference_required" for item in rep["header_pixel_intrusions"]),
                rep,
            )

            # R2 #8: Previously blind zones ([0.25w, 0.35w), [0.65w, 0.75w), bottom 35% center) must be caught!
            for label, ix, iy in (
                ("left_gap", int(hx + hw * 0.30), int(hy + hh * 0.75)),
                ("right_gap", int(hx + hw * 0.70), int(hy + hh * 0.40)),
                ("bottom_center", int(hx + hw * 0.50), int(hy + hh * 0.82)),
            ):
                blind_png = root / f"blind_{label}.png"
                img = Image.new("RGB", size, (255, 255, 255))
                draw = ImageDraw.Draw(img)
                draw.rectangle((ix - 12, iy - 12, ix + 12, iy + 12), fill=(196, 22, 42))
                img.save(blind_png, format="PNG")
                rc, rep = _run(blind_png)
                self.assertEqual(rc, 1, f"{label}: {rep}")
                self.assertTrue(
                    any(item["rule"] == "badge_pixel_over_app_header" for item in rep["header_pixel_intrusions"]),
                    f"{label}: {rep}",
                )

    def test_non_uniform_live_app_header_differential_mode(self) -> None:
        from PIL import Image, ImageDraw

        size = (1080, 1920)
        hbox = (144, 180, 792, 88)
        hx, hy, hw, hh = hbox

        def _make_live_topbar(path: Path, *, notch: bool = False, badge: bool = False) -> None:
            img = Image.new("RGB", size, (15, 23, 42))
            draw = ImageDraw.Draw(img)
            # Non-uniform live TopAppBar with background, nav hamburger lines, title text, and search icon.
            draw.rectangle((hx, hy, hx + hw - 1, hy + hh - 1), fill=(22, 32, 51), outline=(51, 65, 85), width=2)
            for row in (28, 42, 56):
                draw.rectangle((hx + 24, hy + row, hx + 62, hy + row + 4), fill=(255, 255, 255))
            draw.text((hx + 88, hy + 30), "Example Studio Live", fill=(255, 255, 255))
            draw.ellipse((hx + hw - 76, hy + 26, hx + hw - 40, hy + 62), outline=(203, 213, 225), width=4)
            draw.line((hx + hw - 44, hy + 58, hx + hw - 26, hy + 74), fill=(203, 213, 225), width=4)
            if notch:
                cx, cy = hx + hw // 2, hy + 22
                draw.ellipse((cx - 18, cy - 18, cx + 18, cy + 18), fill=(0, 0, 0))
            if badge:
                draw.rectangle((hx + 16, hy + 10, hx + 166, hy + hh - 10), fill=(196, 22, 42))
            img.save(path, format="PNG")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            clean_png = root / "live_clean.png"
            notch_png = root / "live_notch.png"
            badge_png = root / "live_badge.png"
            overlays_json = root / "overlays.json"
            _make_live_topbar(clean_png)
            _make_live_topbar(notch_png, notch=True)
            _make_live_topbar(badge_png, badge=True)
            overlays_json.write_text(
                json.dumps([
                    {"id": "hdr", "kind": "TopAppBar", "x": hx, "y": hy, "w": hw, "h": hh, "t0": 0.0, "t1": 5.0},
                ]),
                encoding="utf-8",
            )
            box_arg = f"{hx},{hy},{hw},{hh}"

            def _run_diff(img_path: Path) -> tuple[int, dict]:
                res = subprocess.run(
                    [sys.executable, str(OVERLAP_SCRIPT), str(overlays_json), "--header-only",
                     "--header-image", str(img_path), "--header-clean-image", str(clean_png), "--header-box", box_arg],
                    capture_output=True, text=True, timeout=30,
                )
                return res.returncode, json.loads(res.stdout)

            rc, rep = _run_diff(clean_png)
            self.assertEqual(rc, 0, rep)
            self.assertEqual(rep["header_pixel_intrusions"], [])

            rc, rep = _run_diff(notch_png)
            self.assertEqual(rc, 1, rep)
            self.assertEqual(rep["header_pixel_intrusions"][0]["kind"], "header_pixel_intrusion")

            rc, rep = _run_diff(badge_png)
            self.assertEqual(rc, 1, rep)
            self.assertEqual(rep["header_pixel_intrusions"][0]["kind"], "header_pixel_intrusion")


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg required for real two-pass loudnorm E2E")
class TestEpic129LoudnormMasterE2E(unittest.TestCase):
    def test_two_pass_loudnorm_meets_house_targets(self) -> None:
        target_i = float(house_standards.get("loudness.integrated_lufs"))
        target_tp = float(house_standards.get("loudness.true_peak_max_dbtp"))
        tol_lu = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
        sample_rate = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            in_wav = root / "speech_like.wav"
            in_mp4 = root / "input.mp4"
            out_mp4 = root / "mastered.mp4"
            rep_txt = root / "loudnorm_report.txt"

            # Generate steady speech-like modulated multi-harmonic stereo signal (LRA < 9 so two-pass loudnorm stays linear).
            wav_cmd = [
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi",
                "-i", f"aevalsrc=0.14*sin(2*PI*220*t)+0.08*sin(2*PI*440*t)+0.04*sin(2*PI*880*t):s={sample_rate}:d=6.0:c=stereo",
                "-af", "tremolo=f=4.0:d=0.35,lowpass=f=3600,highpass=f=120",
                str(in_wav),
            ]
            subprocess.run(wav_cmd, check=True, capture_output=True, text=True, timeout=60)

            mux_cmd = [
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=0x0f172a:s=320x180:r=30:d=6.0",
                "-i", str(in_wav),
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "pcm_s16le", "-shortest",
                str(in_mp4),
            ]
            subprocess.run(mux_cmd, check=True, capture_output=True, text=True, timeout=60)

            # Pass FORCE_DYNAMIC=1 because FFmpeg 6.1 emits normalization_type="dynamic" during pass-1 measurement even when headroom exists (input_tp=-11.98, output_tp=-7.70 << -1.5 dBTP).
            res = subprocess.run(
                ["bash", str(LOUDNORM_SCRIPT), str(in_mp4), str(out_mp4), str(rep_txt)],
                env={**os.environ, "FORCE_DYNAMIC": "1"},
                capture_output=True, text=True, timeout=90,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertTrue(out_mp4.is_file())
            rep = rep_txt.read_text(encoding="utf-8")

            m_i = re.search(r"I:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*LUFS", rep)
            m_tp = re.search(r"Peak:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dBFS", rep)
            self.assertIsNotNone(m_i, f"Missing integrated LUFS in report:\n{rep}")
            self.assertIsNotNone(m_tp, f"Missing true peak in report:\n{rep}")
            measured_i = float(m_i.group(1))
            measured_tp = float(m_tp.group(1))
            self.assertAlmostEqual(measured_i, target_i, delta=tol_lu)
            self.assertLessEqual(measured_tp, target_tp)


class TestEpic147NeutralMotionKitAndZeroClsE2E(unittest.TestCase):
    def test_zero_brand_coupling_and_caliber_ast_hygiene_in_remotion_src(self) -> None:
        remotion_src = REPO_ROOT / "remotion" / "src"
        ts_files = sorted(
            p for p in remotion_src.rglob("*") if p.is_file() and p.suffix in {".ts", ".tsx"}
        )
        self.assertGreaterEqual(len(ts_files), 4)
        private_brand_re = re.compile(r"\b(?:automatest|one\s+more\s+game|omg|qissat)\b", re.IGNORECASE)
        for path in ts_files:
            src = path.read_text(encoding="utf-8")
            self.assertIsNone(private_brand_re.search(src), f"Private brand string leaked in {path}")
            self.assertIsNone(SCALE_ZERO_RE.search(src), f"scale(0) found in {path}")
            self.assertIsNone(BARE_100VH_RE.search(src), f"bare 100vh found in {path}")
            self.assertNotIn("\u2014", src, f"U+2014 em-dash found in {path}")
            found_hexes = {h.upper() for h in re.findall(r"#[0-9A-Fa-f]{6}\b", src)}
            banned_hits = sorted(found_hexes & set(check_caliber_brand.BANNED_LEGACY_HEX))
            self.assertEqual(banned_hits, [], f"banned legacy hexes in {path}: {banned_hits}")
            fx = astryx_gate.audit_remotion_react_effects(src)
            self.assertTrue(fx["ok"], f"{path}: {fx}")
            self.assertEqual(fx["violations"], [], f"{path}: {fx}")
            rtl_issues = astryx_gate.audit_rtl_logical_props_and_arabic_spans(src)
            self.assertEqual(rtl_issues, [], f"{path}: {rtl_issues}")

        kit_src = (remotion_src / "caliber" / "CaliberV21MotionKit.tsx").read_text(encoding="utf-8")
        index_src = (remotion_src / "index.ts").read_text(encoding="utf-8")
        for symbol in ("ConfirmPulse", "SharedElementMorph", "OpticalIconSwap", "CaliberZeroClsCaption"):
            self.assertIn(f"export const {symbol}", kit_src)
            self.assertIn(symbol, index_src)
        self.assertIn("reduced_motion_ms: 0", (remotion_src / "caliber" / "CaliberV21MotionPrimitives.ts").read_text(encoding="utf-8"))

    @unittest.skipUnless(HAS_NODE, "node runtime required")
    def test_named_primitives_overlay_tokens_reduced_motion_and_still_frames(self) -> None:
        primitives_uri = (REPO_ROOT / "remotion" / "src" / "caliber" / "CaliberV21MotionPrimitives.ts").as_uri()
        sz_9x16 = house_standards.get("safe_zones_1080x1920")
        sz_16x9 = house_standards.get("safe_zones_1920x1080")
        sc_9x16 = house_standards.get("framing.screen_center_1080x1920")
        script = f"""
import assert from "node:assert/strict";
import {{
  CALIBER_REDUCED_MOTION_MS,
  CALIBER_NEUTRAL_BRAND_NAME,
  CALIBER_BANNED_LEGACY_HEXES,
  CALIBER_SHAFT_SAPPHIRE_HEX,
  CALIBER_SAFE_ZONE_MARGINS,
  resolveOverlayBrandTokens,
  assertZeroClsDimensions,
  computeRtlCaptionBoundingBox,
  evaluateConfirmPulse,
  evaluateSharedElementMorph,
  evaluateOpticalIconSwap,
  wrapMixedScriptBdi,
}} from {json.dumps(primitives_uri)};

assert.equal(CALIBER_REDUCED_MOTION_MS, 0);
assert.equal(CALIBER_NEUTRAL_BRAND_NAME, "Example Studio");
assert.equal(CALIBER_BANNED_LEGACY_HEXES.length, 32);

// Default Obsidian-First dark & Calm Canvas light tokens stay strictly neutral.
const darkTok = resolveOverlayBrandTokens("dark");
assert.equal(darkTok.brandName, "Example Studio");
assert.equal(darkTok.canvas, "#0F172A");
assert.equal(darkTok.border, "#64748B");
assert.equal(darkTok.reduced_motion_ms, 0);
assert.match(darkTok.fontLatin, /IBM Plex Sans/);
assert.match(darkTok.fontArabic, /IBM Plex Sans Arabic/);
assert.match(darkTok.fontMono, /IBM Plex Mono/);

const lightTok = resolveOverlayBrandTokens("light");
assert.equal(lightTok.canvas, "#FFFFFF");
assert.equal(lightTok.border, "#CBD5E1");
assert.equal(lightTok.reduced_motion_ms, 0);

// Custom overlay tokens apply cleanly while rejecting legacy hexes & Chaos* Sapphire partition.
const customTok = resolveOverlayBrandTokens("dark", {{ brandName: "Overlay Partner", accent: "#C4162A" }});
assert.equal(customTok.brandName, "Overlay Partner");
assert.equal(customTok.accent, "#C4162A");
for (const banned of CALIBER_BANNED_LEGACY_HEXES) {{
  assert.throws(() => resolveOverlayBrandTokens("dark", {{ accent: banned }}), RangeError);
}}
assert.throws(() => resolveOverlayBrandTokens("dark", {{ accent: CALIBER_SHAFT_SAPPHIRE_HEX }}), RangeError);
assert.equal(
  resolveOverlayBrandTokens("light", {{ accent: CALIBER_SHAFT_SAPPHIRE_HEX }}, {{ allowShaftSapphire: true }}).accent,
  CALIBER_SHAFT_SAPPHIRE_HEX,
);
assert.throws(() => assertZeroClsDimensions(0, 100), RangeError);
assert.throws(() => assertZeroClsDimensions(100, -4), RangeError);

// Spring curves & reduced-motion static fallback across 30fps and 60fps.
const pulseMid30 = evaluateConfirmPulse(4, 30, {{ startFrame: 0, durationMs: 240 }});
const pulseRm30 = evaluateConfirmPulse(4, 30, {{ startFrame: 0, durationMs: 240, reducedMotion: true }});
assert.ok(pulseMid30.scale > 1.0 && pulseMid30.scale <= 1.04);
assert.equal(pulseRm30.scale, 1);

const morphMid60 = evaluateSharedElementMorph(
  6, 60,
  {{ x: 144, y: 360, scaleX: 0.92, scaleY: 0.92 }},
  {{ x: 220, y: 420, scaleX: 1.0, scaleY: 1.0 }},
  {{ startFrame: 0, durationMs: 320 }},
);
const morphRm60 = evaluateSharedElementMorph(
  6, 60,
  {{ x: 144, y: 360, scaleX: 0.92, scaleY: 0.92 }},
  {{ x: 220, y: 420, scaleX: 1.0, scaleY: 1.0 }},
  {{ startFrame: 0, durationMs: 320, reducedMotion: true }},
);
assert.ok(morphMid60.x > 144 && morphMid60.x < 220);
assert.equal(morphRm60.x, 220);
assert.equal(morphRm60.y, 420);

const swapMid = evaluateOpticalIconSwap(3, 30, {{ startFrame: 0, durationMs: 180 }});
const swapRm = evaluateOpticalIconSwap(3, 30, {{ startFrame: 0, durationMs: 180, reducedMotion: true }});
assert.ok(swapMid.incomingOpacity > 0 && swapMid.incomingOpacity < 1);
assert.equal(swapRm.outgoingOpacity, 0);
assert.equal(swapRm.incomingOpacity, 1);

// Safe-zone parity with shared/house-standards.json for 1080x1920 and 1920x1080.
const exp9 = {json.dumps(sz_9x16)};
const exp16 = {json.dumps(sz_16x9)};
const expSc = {json.dumps(sc_9x16)};
assert.equal(CALIBER_SAFE_ZONE_MARGINS["1080x1920"].top, exp9.top);
assert.equal(CALIBER_SAFE_ZONE_MARGINS["1080x1920"].bottom, exp9.bottom);
assert.equal(CALIBER_SAFE_ZONE_MARGINS["1080x1920"].right, exp9.right);
assert.deepEqual([...CALIBER_SAFE_ZONE_MARGINS["1080x1920"].stageXBounds], expSc.stage_x_bounds_px);
assert.equal(CALIBER_SAFE_ZONE_MARGINS["1920x1080"].left, exp16.left);
assert.equal(CALIBER_SAFE_ZONE_MARGINS["1920x1080"].right, exp16.right);
assert.equal(CALIBER_SAFE_ZONE_MARGINS["1920x1080"].youtubeHostedBottomMin, exp16.youtube_hosted_bottom_min);

const box9 = computeRtlCaptionBoundingBox("1080x1920", {{ heightPx: 160 }});
assert.ok(box9.x >= box9.safeLeft && box9.x + box9.width <= box9.safeRight);
assert.ok(box9.y >= box9.safeTop && box9.y + box9.height <= box9.safeBottom);
assert.equal(box9.zeroCls, true);

const box16 = computeRtlCaptionBoundingBox("1920x1080", {{ heightPx: 128, youtubeHosted: true }});
assert.ok(box16.x >= box16.safeLeft && box16.x + box16.width <= box16.safeRight);
assert.ok(box16.y >= box16.safeTop && box16.y + box16.height <= box16.safeBottom);
assert.equal(box16.safeBottom, 1080 - exp16.youtube_hosted_bottom_min);

const bdiText = wrapMixedScriptBdi("عرض Caliber v2.1 مع 60fps بدون اهتزاز");
assert.equal(bdiText, 'عرض <bdi dir="ltr">Caliber v2.1</bdi> مع <bdi dir="ltr">60fps</bdi> بدون اهتزاز');

console.log(JSON.stringify({{
  darkTok,
  lightTok,
  pulseMid30,
  pulseRm30,
  morphMid60,
  morphRm60,
  box9,
  box16,
}}));
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        state = json.loads(proc.stdout.strip().splitlines()[-1])

        if HAS_PIL and HAS_NUMPY:
            import numpy as np
            from PIL import Image, ImageDraw

            def _hex_rgb(h: str) -> tuple[int, int, int]:
                return (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16))

            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                for layout_name, size, box, tok in (
                    ("9x16_dark", (1080, 1920), state["box9"], state["darkTok"]),
                    ("16x9_light", (1920, 1080), state["box16"], state["lightTok"]),
                ):
                    w, h = size
                    bg = _hex_rgb(tok["canvas"])
                    raised = _hex_rgb(tok["raised"])
                    border = _hex_rgb(tok["border"])
                    accent = _hex_rgb(tok["accent"])

                    def _render_still(path: Path, morph: dict, pulse: dict) -> np.ndarray:
                        img = Image.new("RGB", (w, h), bg)
                        draw = ImageDraw.Draw(img)
                        mx = int(round(morph["x"]))
                        my = int(round(morph["y"]))
                        mw = int(round(220 * morph["scaleX"]))
                        mh = int(round(96 * morph["scaleY"]))
                        draw.rectangle((mx, my, mx + mw, my + mh), fill=raised, outline=border, width=2)
                        bw = int(round(88 * pulse["scale"]))
                        bh = int(round(40 * pulse["scale"]))
                        draw.rectangle((mx + 16, my + 16, mx + 16 + bw, my + 16 + bh), fill=accent)
                        cx0, cy0 = box["x"], box["y"]
                        cx1, cy1 = cx0 + box["width"] - 1, cy0 + box["height"] - 1
                        draw.rectangle((cx0, cy0, cx1, cy1), fill=raised, outline=border, width=2)
                        img.save(path, format="PNG")
                        return np.asarray(img)

                    anim_arr = _render_still(root / f"{layout_name}_anim.png", state["morphMid60"], state["pulseMid30"])
                    rm_arr = _render_still(root / f"{layout_name}_rm.png", state["morphRm60"], state["pulseRm30"])
                    self.assertEqual(anim_arr.shape, (h, w, 3))
                    self.assertEqual(rm_arr.shape, (h, w, 3))
                    self.assertGreater(int(np.count_nonzero(anim_arr != rm_arr)), 100)
                    self.assertTrue(np.all(anim_arr[box["safeBottom"] :, :, :] == bg))
                    self.assertTrue(np.all(anim_arr[:, box["safeRight"] :, :] == bg))

    def test_zero_cls_dual_theme_svg_dimensions_gate(self) -> None:
        self.assertEqual(check_caliber_brand.audit_caliber_brand(REPO_ROOT), [])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Bypass regressions: unquoted self-closing, duplicate attrs (first-wins), quoted '>', <picture><source>, non-int dims
            bad_cases = [
                ("missing_dims", '<img src="assets/brand/chaos-cut-lockup-light.svg#gh-light-mode-only" alt="Chaos Cut">\n'),
                ("self_closing_unquoted", '<img src=logo.svg/>\n'),
                ("duplicate_first_wins", '<img src="logo.svg" width="0" width="100" height="40">\n'),
                ("quoted_gt_in_alt", '<img alt="a > b" src="logo.svg">\n'),
                ("picture_source_svg", '<picture><source media="(prefers-color-scheme: dark)" srcset="dark.svg"><img src="light.png"></picture>\n'),
                ("percent_dims", '<img src="logo.svg" width="100%" height="40">\n'),
                ("cross_comment_fence_swallow", '<!--\n```\n-->\n<img src="unbounded.svg">\n<!--\n```\n-->\n'),
                ("backtick_in_html_attr", '<img src="a.svg" alt="`" width="10" height="10"> <img src="unbounded.svg"> <span title="`">\n'),
                ("empty_fence_before_svg", '```\n```\n<img src="unbounded.svg">\n'),
            ]
            for name, md_text in bad_cases:
                with self.subTest(case=name):
                    (root / "README.md").write_text(md_text, encoding="utf-8")
                    md_findings = check_caliber_brand._audit_zero_cls_markdown_svgs(root)
                    self.assertTrue(any("Zero-CLS violation" in f for f in md_findings), f"{name}: {md_findings}")

            # Valid embeds + fenced code / HTML comments must NOT false-positive.
            (root / "README.md").write_text(
                '```html\n<img src="example-in-code-block.svg">\n```\n'
                '<!-- <img src="commented.svg"> -->\n'
                '<img src="assets/brand/chaos-cut-lockup-light.svg#gh-light-mode-only" alt="a > b" width="263" height="72"/>\n'
                '<picture><source srcset="dark.svg"><img src="light.png" width="263" height="72"></picture>\n',
                encoding="utf-8",
            )
            self.assertEqual(check_caliber_brand._audit_zero_cls_markdown_svgs(root), [])

            svg_no_dims = root / "bad.svg"
            svg_no_dims.write_text(
                '<svg viewBox="0 0 100 100" data-geometry="caliber-v1" data-product="chaos-cut">'
                '<rect width="100" height="100" fill="#FFFFFF"/></svg>',
                encoding="utf-8",
            )
            svg_findings = check_caliber_brand._audit_svg_tree(
                svg_no_dims,
                root,
                is_shaft=False,
                expected_product="chaos-cut",
                require_white_tile=True,
                require_zero_cls_dims=True,
            )
            self.assertTrue(any("Zero-CLS width/height" in f for f in svg_findings), svg_findings)

    @unittest.skipUnless(HAS_NODE, "node runtime required")
    def test_real_react_ssr_render_of_motion_kit_and_root_components(self) -> None:
        node_dir_raw = os.environ.get("REMOTION_NODE_DIR", "").strip()
        node_modules = Path(node_dir_raw) / "node_modules" if node_dir_raw else None
        if not (node_modules and (node_modules / "esbuild").exists() and (node_modules / "react-dom").exists()):
            if os.environ.get("REQUIRE_REMOTION_SSR") == "1":
                self.fail(f"REQUIRE_REMOTION_SSR=1 but REMOTION_NODE_DIR={node_dir_raw!r} lacks esbuild/react-dom")
            self.skipTest("Set REMOTION_NODE_DIR to a Remotion node_modules workspace to run real React SSR E2E")

        with tempfile.TemporaryDirectory() as td:
            out_cjs = Path(td) / "kit_ssr.cjs"
            harness = f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {{ createRequire }} from "node:module";

const req = createRequire(import.meta.url);
const nm = {json.dumps(str(node_modules))};
const esbuild = req(path.join(nm, "esbuild"));
const React = req(path.join(nm, "react"));
const ReactDOMServer = req(path.join(nm, "react-dom/server"));

// Build the actual remotion/src/Root.tsx & CaliberV21MotionKit.tsx with a frame-controlled Remotion shim.
let curFrame = 4;
let curFps = 30;
globalThis.__CE_REMOTION_SHIM__ = {{
  useCurrentFrame: () => curFrame,
  useVideoConfig: () => ({{ fps: curFps, width: 1080, height: 1920, durationInFrames: 90 }}),
  AbsoluteFill: ({{ children, style, ...rest }}) => React.createElement("div", {{ ...rest, style: {{ position: "absolute", inset: 0, ...style }} }}, children),
  Composition: () => null,
}};

const shimPlugin = {{
  name: "remotion-ssr-shim",
  setup(build) {{
    build.onResolve({{ filter: /^remotion$/ }}, () => ({{ path: "remotion", namespace: "shim" }}));
    build.onLoad({{ filter: /.*/, namespace: "shim" }}, () => ({{
      contents: "module.exports = globalThis.__CE_REMOTION_SHIM__;",
      loader: "js",
    }}));
    build.onResolve({{ filter: /^react(\\/.*)?$/ }}, (args) => ({{
      path: req.resolve(path.join(nm, args.path)),
    }}));
  }},
}};

const entrySrc = `
export * from ${{JSON.stringify(path.join({json.dumps(str(REPO_ROOT))}, "remotion/src/caliber/CaliberV21MotionKit.tsx"))}};
export * from ${{JSON.stringify(path.join({json.dumps(str(REPO_ROOT))}, "remotion/src/Root.tsx"))}};
`;
await esbuild.build({{
  stdin: {{ contents: entrySrc, resolveDir: {json.dumps(str(REPO_ROOT))}, loader: "tsx" }},
  bundle: true,
  platform: "node",
  format: "cjs",
  jsx: "automatic",
  outfile: {json.dumps(str(out_cjs))},
  plugins: [shimPlugin],
}});

const kit = req({json.dumps(str(out_cjs))});

// 1. Portrait 9:16 LTR animated mid-frame vs reducedMotion static fallback
curFrame = 4;
curFps = 30;
const htmlAnimLtr = ReactDOMServer.renderToStaticMarkup(
  React.createElement(kit.CaliberKitPreviewComposition, {{ layout: "1080x1920", scheme: "dark", direction: "ltr", reducedMotion: false }})
);
const htmlRmLtr = ReactDOMServer.renderToStaticMarkup(
  React.createElement(kit.CaliberKitPreviewComposition, {{ layout: "1080x1920", scheme: "dark", direction: "ltr", reducedMotion: true }})
);
assert.notEqual(htmlAnimLtr, htmlRmLtr);
assert.match(htmlAnimLtr, /data-caliber-primitive="ConfirmPulse"/);
assert.match(htmlAnimLtr, /data-caliber-primitive="SharedElementMorph"/);
assert.match(htmlAnimLtr, /data-caliber-primitive="OpticalIconSwap"/);
assert.match(htmlAnimLtr, /data-caliber-primitive="CaliberZeroClsCaption"/);
assert.match(htmlAnimLtr, /data-brand="Example Studio"/);
assert.match(htmlAnimLtr, /data-reduced-motion-ms="0"/);
assert.match(htmlAnimLtr, /<bdi dir="ltr"[^>]*>Caliber v2\\.1<\\/bdi>/);
assert.match(htmlAnimLtr, /<bdi dir="ltr"[^>]*>60fps<\\/bdi>/);
assert.match(htmlAnimLtr, /transform-origin:0% 0%/);
assert.match(htmlRmLtr, /transform:scale\\(1\\)/);

// 2. Portrait 9:16 RTL SharedElementMorph negates X and anchors transform-origin:100% 0% (no right-edge clip)
const htmlRtl = ReactDOMServer.renderToStaticMarkup(
  React.createElement(kit.CaliberKitPreviewComposition, {{ layout: "1080x1920", scheme: "dark", direction: "rtl", reducedMotion: true }})
);
assert.match(htmlRtl, /data-direction="rtl"/);
assert.match(htmlRtl, /translate3d\\(-144px, 380px, 0\\)/);
assert.match(htmlRtl, /transform-origin:100% 0%/);

// 3. Landscape 16:9 Calm Canvas light mode renders exact safe-zone attributes
const html16 = ReactDOMServer.renderToStaticMarkup(
  React.createElement(kit.CaliberKitPreviewComposition, {{ layout: "1920x1080", scheme: "light", direction: "ltr", reducedMotion: true }})
);
assert.match(html16, /data-layout="1920x1080"/);
assert.match(html16, /data-safe-x="64"/);
assert.match(html16, /data-safe-w="1792"/);
assert.match(html16, /data-safe-h="152"/);
assert.match(html16, /background-color:#FFFFFF/i);

// 4. ConfirmPulse rejects invalid single-axis zero width
assert.throws(() =>
  ReactDOMServer.renderToStaticMarkup(React.createElement(kit.ConfirmPulse, {{ width: 0 }}, "x")),
  RangeError,
);

console.log("remotion_ssr_e2e_ok");
"""
            proc = subprocess.run(
                ["node", "--input-type=module", "-e", harness],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            self.assertIn("remotion_ssr_e2e_ok", proc.stdout)


if __name__ == "__main__":
    unittest.main()
