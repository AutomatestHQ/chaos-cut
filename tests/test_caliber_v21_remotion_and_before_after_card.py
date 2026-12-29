#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for Caliber v2.1 Remotion primitives, BeforeAfterUiPolishCard, and Chaos VR overlay schema (#121)."""
from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import astryx_token_bleed_and_motion_spec_gate as astryx_gate  # noqa: E402
import rapid_catalog_layout as rcl  # noqa: E402
import remotion_math  # noqa: E402

PRIMITIVES_TS = REPO_ROOT / "remotion" / "src" / "caliber" / "CaliberV21MotionPrimitives.ts"
CARD_TSX = REPO_ROOT / "remotion" / "src" / "cards" / "BeforeAfterUiPolishCard.tsx"
SCHEMA_JSON = REPO_ROOT / "shared" / "schemas" / "brand_overlay_chaos_vr_v21.schema.json"

REQUIRED_MOTION_LAWS = [
    ("11", "ConfirmPulse"),
    ("12", "SharedElementMorph"),
    ("13", "OpticalIconSwap"),
    ("14", "RubberBandBoundary"),
    ("15", "MaskedDirectionalReveal"),
    ("16", "StagedFocusScrim"),
    ("17", "FrequencyZeroGate"),
    ("18", "FittsHitTargetGuard"),
    ("19", "HicksProgressiveDisclosure"),
    ("20", "DohertyFlowBudget"),
]

REQUIRED_CALIBER_KIT = [
    "CaliberSquircleBadge",
    "CaliberActionButton",
    "CaliberCalmPill",
    "CaliberCardSurface",
    "CaliberSharedModalSheet",
    "CaliberSegmentedSwitch",
    "CaliberStatusIndicator",
    "CaliberDisclosurePanel",
    "CaliberToastBanner",
    "CaliberSearchCommandBar",
    "CaliberMetricTile",
    "CaliberEmptyErrorState",
]

REQUIRED_8_STATES = [
    "default",
    "hover",
    "focus_visible",
    "active",
    "disabled",
    "loading",
    "empty",
    "error",
]

BANNED_HEX_RE = re.compile(r"#(?:F2F7FC|FFB547|005596)\b", re.IGNORECASE)
HOME_PREFIX = "/" + "home/"
PROD_STRIP_TOKENS = ("dialkit", "__caliber_tuner__", "impeccable.style")
BARE_100VH_RE = re.compile(r"\b100(?:\.0+)?vh\b", re.IGNORECASE)
SCALE_ZERO_RE = re.compile(r"\bscale(?:3d|x|y|z)?\(\s*0+(?:\.0+)?\s*[,)]", re.IGNORECASE)
EM_DASH_ENT_RE = re.compile(r"(?:&mdash;|&#8212;|&#x2014;)", re.IGNORECASE)
LOCKED_FONT_NAMES = {"IBM Plex Sans", "IBM Plex Sans Arabic", "IBM Plex Mono"}


def _canonical_chaos_vr_pack() -> dict[str, Any]:
    return {
        "schemaVersion": "chaos-vr-overlay/v2.1",
        "brand": "Chaos VR",
        "designSystem": "caliber-v2.1",
        "geometry": "caliber-v1",
        "overlayEnvVar": "CHAOSCUT_BRAND_OVERLAY_PATH",
        "rerenderLockedEpisodes": False,
        "emDashBanned": True,
        "emblem": {
            "archetype": "green-lantern-voxel-emerald",
            "replacesLegacyHeadsetIcon": True,
            "pathCommands": "MLZ",
            "upperRailHex": "#526378",
            "lowerRailHex": "#00335C",
            "moatHex": "#FFFFFF",
            "moatPx": 55.57,
            "moatDp": 3.907,
            "emeraldRingHex": "#3C8527",
            "voxelCoreHex": "#4ADE32",
            "forbiddenTokens": [
                "krypton-sapphire",
                "legacy-light-blue",
                "legacy-amber",
            ],
            "svgPaths": [
                "M10 10 L90 10 L90 90 L10 90 Z",
                "M30 30 L70 30 L70 70 L30 70 Z",
            ],
        },
        "surfaces": {
            "light": {
                "canvas": "#FFFFFF",
                "raised": "#F8FAFC",
                "ink": "#0F172A",
                "border": "#CBD5E1",
            },
            "dark": {
                "canvas": "#0F172A",
                "raised": "#162033",
                "border": "#64748B",
                "ink": "#F8FAFC",
            },
        },
        "typography": {
            "textAlign": "start",
            "bodyFontWeight": 400,
            "displayLineHeight": 1.15,
            "metricFontVariantNumeric": "tabular-nums slashed-zero",
            "buttonCase": "sentence",
            "preserveBrandTitleCase": True,
        },
        "motionLaws": [
            {
                "id": law_id,
                "name": law_name,
                "duration_ms": 0 if law_id == "17" else 240,
                "sync_feedback_ms": 0 if law_id == "17" else 40,
                "reduced_motion_ms": 0,
                "rtl_logical": True,
            }
            for law_id, law_name in REQUIRED_MOTION_LAWS
        ],
        "components": [
            {
                "name": comp,
                "states": list(REQUIRED_8_STATES),
                "primary_cta_count": 1 if comp == "CaliberActionButton" else 0,
                "focus_visible_ring": True,
                "min_hit": {
                    "android_dp": 48,
                    "ios_pt": 44,
                    "web_px": 40,
                    "desktop_px": 36,
                },
            }
            for comp in REQUIRED_CALIBER_KIT
        ],
        "responsive": {
            "minViewportPx": 320,
            "mobileAuditWidthPx": 375,
            "mobileViewportUnit": "100svh",
            "stickyFooterSafeArea": "env(safe-area-inset-bottom)",
            "concentricRadiiRule": "R_outer = R_inner + padding",
        },
        "launch": {
            "cachedShellMs": 0,
            "waterfall_depth": 1,
            "parallelBootstrap": True,
        },
    }


def _json_equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return set(a) == set(b) and all(_json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    return a == b


def _canon_key(val: Any) -> str:
    def _tag(obj: Any) -> Any:
        if isinstance(obj, bool):
            return ["bool", obj]
        if isinstance(obj, (int, float)):
            return ["num", 0.0 if obj == 0 else float(obj)]
        if isinstance(obj, dict):
            return ["obj", {k: _tag(v) for k, v in sorted(obj.items())}]
        if isinstance(obj, list):
            return ["arr", [_tag(x) for x in obj]]
        return ["val", obj]

    return json.dumps(_tag(val), separators=(",", ":"))


def _validate_against_schema(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Pure-stdlib JSON Schema Draft 2020-12 validator covering keywords used by the overlay schema."""
    errs: list[str] = []
    if "const" in schema and not _json_equal(value, schema["const"]):
        errs.append(f"{path}: expected const {schema['const']!r}, got {value!r}")
    if "enum" in schema and not any(_json_equal(value, item) for item in schema["enum"]):
        errs.append(f"{path}: {value!r} not in enum {schema['enum']!r}")

    expected_type = schema.get("type")
    if expected_type == "object" and not isinstance(value, dict):
        return [f"{path}: expected object"]
    if isinstance(value, dict):
        for req in schema.get("required", []):
            if req not in value:
                errs.append(f"{path}: missing required key {req!r}")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for k in value:
                if k not in props:
                    errs.append(f"{path}: unexpected property {k!r}")
        for k, sub_schema in props.items():
            if k in value:
                errs.extend(_validate_against_schema(value[k], sub_schema, f"{path}.{k}"))
    if expected_type == "array":
        if not isinstance(value, list):
            return [f"{path}: expected array"]
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append(f"{path}: len {len(value)} < minItems {schema['minItems']}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append(f"{path}: len {len(value)} > maxItems {schema['maxItems']}")
        if schema.get("uniqueItems"):
            seen = [_canon_key(item) for item in value]
            if len(seen) != len(set(seen)):
                errs.append(f"{path}: items must be unique")
        if "items" in schema:
            for idx, item in enumerate(value):
                errs.extend(_validate_against_schema(item, schema["items"], f"{path}[{idx}]"))
    elif expected_type == "string":
        if not isinstance(value, str):
            return [f"{path}: expected string"]
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append(f"{path}: len {len(value)} < minLength {schema['minLength']}")
        if "pattern" in schema:
            pat = schema["pattern"]
            matched = re.search(pat[:-1] + r"\Z", value) if pat.endswith("$") else re.search(pat, value)
            if matched is None:
                errs.append(f"{path}: {value!r} does not match pattern {pat!r}")
    elif expected_type == "integer":
        if type(value) is not int:
            return [f"{path}: expected integer"]
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: {value} > maximum {schema['maximum']}")

    if "if" in schema and "then" in schema:
        if not _validate_against_schema(value, schema["if"], path):
            errs.extend(_validate_against_schema(value, schema["then"], path))
    for sub in schema.get("allOf", []):
        if "contains" in sub:
            if not isinstance(value, list):
                errs.append(f"{path}: expected array for contains")
                continue
            hits = sum(1 for item in value if not _validate_against_schema(item, sub["contains"], path))
            min_c = sub.get("minContains", 1)
            max_c = sub.get("maxContains")
            if hits < min_c:
                errs.append(f"{path}: contains count {hits} < minContains {min_c} for {sub['contains']!r}")
            if max_c is not None and hits > max_c:
                errs.append(f"{path}: contains count {hits} > maxContains {max_c} for {sub['contains']!r}")
        else:
            errs.extend(_validate_against_schema(value, sub, path))
    return errs


def validate_chaos_vr_overlay_pack(pack: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    """Validate overlay pack against schema plus unique component.name, motionLaw.id, and sync<=duration invariants."""
    errs = _validate_against_schema(pack, schema)
    comps = pack.get("components")
    if isinstance(comps, list):
        names = [c.get("name") for c in comps if isinstance(c, dict)]
        if len(names) != len(set(names)):
            errs.append("$.components: duplicate component name")
    laws = pack.get("motionLaws")
    if isinstance(laws, list):
        ids = [law.get("id") for law in laws if isinstance(law, dict)]
        if len(ids) != len(set(ids)):
            errs.append("$.motionLaws: duplicate motion law id")
        for law in laws:
            if isinstance(law, dict):
                dur = law.get("duration_ms")
                sync = law.get("sync_feedback_ms")
                if type(dur) is int and type(sync) is int and sync > dur:
                    errs.append(f"$.motionLaws[{law.get('id')}]: sync_feedback_ms {sync} > duration_ms {dur}")
    return errs


class TestCaliberV21RemotionAndSchema(unittest.TestCase):
    def test_authored_files_hygiene_and_prod_strip(self) -> None:
        for path in (PRIMITIVES_TS, CARD_TSX, SCHEMA_JSON):
            self.assertTrue(path.is_file(), f"Missing authored file: {path}")
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", text, f"U+2014 em-dash in {path}")
            self.assertIsNone(EM_DASH_ENT_RE.search(text), f"HTML em-dash entity in {path}")
            self.assertIsNone(BANNED_HEX_RE.search(text), f"Banned hex in {path}")
            self.assertIsNone(BARE_100VH_RE.search(text), f"Bare 100vh in {path}")
            self.assertIsNone(SCALE_ZERO_RE.search(text), f"scale(0) pop in {path}")
            low = text.lower()
            for tok in PROD_STRIP_TOKENS:
                self.assertNotIn(tok, low, f"Leaked prod-strip token {tok!r} in {path}")
            self.assertNotIn(HOME_PREFIX, text, f"Private path leaked in {path}")

    def test_primitives_and_card_contracts(self) -> None:
        prim_text = PRIMITIVES_TS.read_text(encoding="utf-8")
        for _, law_name in REQUIRED_MOTION_LAWS:
            self.assertIn(law_name, prim_text)
        for comp in REQUIRED_CALIBER_KIT:
            self.assertIn(comp, prim_text)
        for state in REQUIRED_8_STATES:
            self.assertIn(f'"{state}"', prim_text)
        self.assertIn("caliber-v1", prim_text)
        self.assertIn("bdi dir=", prim_text)

        # WCAG AA contrast checks for light/dark text tokens exported in CALIBER_V21_SURFACES.
        self.assertGreaterEqual(rcl.wcag_contrast_ratio("#2D6A1E", "#F8FAFC"), 4.5)
        self.assertGreaterEqual(rcl.wcag_contrast_ratio("#4ADE32", "#162033"), 4.5)
        self.assertGreaterEqual(rcl.wcag_contrast_ratio("#4ADE32", "#0F172A"), 4.5)
        self.assertGreaterEqual(rcl.wcag_contrast_ratio("#FFFFFF", "#00335C"), 4.5)
        self.assertGreaterEqual(rcl.wcag_contrast_ratio("#0F172A", "#4ADE32"), 4.5)
        self.assertIn('emeraldText: "#4ADE32"', prim_text)

        card_text = CARD_TSX.read_text(encoding="utf-8")
        self.assertIn("BEFORE_AFTER_MIN_STATE_HOLD_SEC = 1.35", card_text)
        self.assertIn("tabular-nums slashed-zero", card_text)
        self.assertIn("fontWeight: 400", card_text)
        self.assertIn("lineHeight: 1.15", card_text)
        self.assertIn('textAlign: "start"', card_text)
        self.assertIn('maxBlockSize: "100svh"', card_text)
        self.assertIn('gridArea: "1 / 1"', card_text)
        self.assertIn("auto-fit, minmax(min(100%, 240px), 1fr)", card_text)
        self.assertIn('<bdi dir="ltr">', card_text)
        self.assertIn("concentricOuterRadius", card_text)
        self.assertNotIn("dangerouslySetInnerHTML", card_text)
        self.assertNotIn("opacity: Math.max(0.45", card_text)
        self.assertNotIn(":hover", card_text)

        # Non-vacuous font lock check (resolves bodyFont/monoFont vars + direct literals).
        font_block = "\n".join(
            re.findall(r"(?:bodyFont|monoFont|fontFamily)\s*[=:][^;]+", card_text, re.S)
        )
        found_fonts = set(re.findall(r"""['"]([A-Z][A-Za-z0-9 ]+)['"]""", font_block))
        self.assertTrue(found_fonts, "Expected at least one declared font family in TSX")
        self.assertTrue(found_fonts.issubset(LOCKED_FONT_NAMES), found_fonts)

        # Zero banned React effects or physical directional CSS props via repo AST gate.
        fx = astryx_gate.audit_remotion_react_effects(card_text)
        self.assertTrue(fx["ok"], fx)
        self.assertEqual(fx["violations"], [])
        self.assertEqual(astryx_gate.audit_rtl_logical_props_and_arabic_spans(card_text), [])
        self.assertEqual(astryx_gate.audit_rtl_logical_props_and_arabic_spans(prim_text), [])

    @unittest.skipUnless(shutil.which("node"), "node runtime required for TS primitive execution")
    def test_primitives_runtime_behavior_30_and_60_fps(self) -> None:
        # Extract pure helper section of BeforeAfterUiPolishCard.tsx (above React component) to test real runtime logic.
        card_src = CARD_TSX.read_text(encoding="utf-8")
        helper_src = (
            card_src.split("function renderMixedScriptText", 1)[0]
            .replace('import React from "react";\n', "")
            .replace('import { useCurrentFrame, useVideoConfig } from "remotion";\n', "")
            .replace('"../caliber/CaliberV21MotionPrimitives"', json.dumps(PRIMITIVES_TS.as_uri()))
        )
        js = f"""
import assert from "node:assert/strict";
import {{
  CALIBER_V21_MOTION_LAWS,
  CALIBER_KIT_COMPONENTS,
  CALIBER_V21_SURFACES,
  REQUIRED_8_STATES,
  sampleDeterministicSpring,
  evaluateConfirmPulse,
  evaluateSharedElementMorph,
  evaluateOpticalIconSwap,
  rubberBandBoundary,
  evaluateMaskedDirectionalReveal,
  evaluateStagedFocusScrim,
  applyFrequencyZeroGate,
  computeCenterStaggerDelaysMs,
  guardFittsHitTarget,
  guardHicksPrimaryCta,
  guardDohertyFlowBudget,
  concentricOuterRadius,
  resolveStudioPreviewFrame,
  wrapMixedScriptBdi,
}} from {json.dumps(PRIMITIVES_TS.as_uri())};

assert.equal(CALIBER_V21_MOTION_LAWS.length, 10);
assert.equal(CALIBER_KIT_COMPONENTS.length, 12);
assert.equal(REQUIRED_8_STATES.length, 8);
assert.equal(CALIBER_V21_SURFACES.light.emeraldText, "#2D6A1E");
assert.equal(CALIBER_V21_SURFACES.dark.emeraldText, "#4ADE32");

// Rubber-band physics d' = 0.55*d*R / (d + 0.55*R)
const rb = rubberBandBoundary(100, 400);
assert.ok(Math.abs(rb - (0.55 * 100 * 400) / (100 + 0.55 * 400)) < 1e-9);
assert.equal(rubberBandBoundary(0, 400), 0);
assert.equal(rubberBandBoundary(100, 0), 0);

// Concentric radius
assert.equal(concentricOuterRadius(12, 20), 32);

// ConfirmPulse never scale(0) and respects reduced-motion / high-frequency
const pulseMid = evaluateConfirmPulse(4, 30, {{ startFrame: 0, durationMs: 240 }});
assert.ok(pulseMid.scale > 1.0 && pulseMid.scale <= 1.04);
assert.equal(evaluateConfirmPulse(4, 30, {{ reducedMotion: true }}).scale, 1);
assert.equal(evaluateConfirmPulse(4, 30, {{ highFrequency: true }}).scale, 1);

// SharedElementMorph validates all coords unconditionally & clamps scale >= 0.5
assert.throws(() => evaluateSharedElementMorph(2, 60, {{ x: NaN, y: 0, scaleX: 1, scaleY: 1 }}, {{ x: 10, y: 0, scaleX: 1, scaleY: 1 }}), RangeError);
const morph0 = evaluateSharedElementMorph(0, 60, {{ x: 0, y: 0, scaleX: 0, scaleY: 0 }}, {{ x: 40, y: 20, scaleX: 1, scaleY: 1 }});
assert.ok(morph0.scaleX >= 0.5 && morph0.scaleY >= 0.5);
const morphEnd = evaluateSharedElementMorph(30, 60, {{ x: 0, y: 0, scaleX: 0.9, scaleY: 0.9 }}, {{ x: 40, y: 20, scaleX: 1, scaleY: 1 }});
assert.equal(morphEnd.x, 40);
assert.equal(morphEnd.y, 20);

// OpticalIconSwap never scale(0)
const swap = evaluateOpticalIconSwap(3, 30, {{ startFrame: 0, durationMs: 180 }});
assert.ok(swap.outgoingScale >= 0.8 && swap.incomingScale >= 0.8);

// MaskedDirectionalReveal logical RTL/LTR mirroring
const revLtr = evaluateMaskedDirectionalReveal(4, 30, {{ durationMs: 300, direction: "ltr" }});
const revRtl = evaluateMaskedDirectionalReveal(4, 30, {{ durationMs: 300, direction: "rtl" }});
assert.match(revLtr.clipPath, /^inset\\(0 [0-9.]+% 0 0%\\)$/);
assert.match(revRtl.clipPath, /^inset\\(0 0% 0 [0-9.]+%\\)$/);
assert.equal(evaluateMaskedDirectionalReveal(0, 30, {{ reducedMotion: true }}).clipPath, "inset(0 0% 0 0%)");

// StagedFocusScrim explicit close control + non-zero scale
const scrim = evaluateStagedFocusScrim(2, 30);
assert.equal(scrim.hasExplicitCloseControl, true);
assert.ok(scrim.contentScale >= 0.96);

// FrequencyZeroGate
assert.equal(applyFrequencyZeroGate(true, false, "anim", "now").durationMs, 0);
assert.equal(applyFrequencyZeroGate(false, true, "anim", "now").durationMs, 0);
assert.equal(applyFrequencyZeroGate(false, false, "anim", "now", 200).durationMs, 200);

// Center-stagger <= 300ms for both odd & even item counts
const oddDelays = computeCenterStaggerDelaysMs(5, 600);
assert.equal(oddDelays[2], 0);
assert.equal(oddDelays[0], oddDelays[4]);
assert.ok(Math.max(...oddDelays) <= 300);
const evenDelays = computeCenterStaggerDelaysMs(4, 300);
assert.deepEqual(evenDelays, [300, 0, 0, 300]);
assert.deepEqual(computeCenterStaggerDelaysMs(2, 300), [0, 0]);

// Fitts, Hicks, Doherty (including unknown platform & sync > settle)
assert.equal(guardFittsHitTarget("android_dp", 48).ok, true);
assert.equal(guardFittsHitTarget("android_dp", 44).ok, false);
assert.equal(guardFittsHitTarget("ios_pt", 44).ok, true);
assert.equal(guardFittsHitTarget("web_px", 40).ok, true);
assert.equal(guardFittsHitTarget("desktop_px", 36).ok, true);
assert.throws(() => guardFittsHitTarget("watch_px", 48), RangeError);
assert.equal(guardHicksPrimaryCta(1).ok, true);
assert.equal(guardHicksPrimaryCta(2).ok, false);
assert.equal(guardDohertyFlowBudget(100, 400).ok, true);
assert.equal(guardDohertyFlowBudget(101, 400).ok, false);
assert.equal(guardDohertyFlowBudget(100, 401).ok, false);
assert.equal(guardDohertyFlowBudget(100, 50).ok, false);

// Studio-only preview speed scaling
assert.equal(resolveStudioPreviewFrame(20, 0.25, true), 5);
assert.equal(resolveStudioPreviewFrame(20, 0.05, true), 1);
assert.equal(resolveStudioPreviewFrame(20, 0.05, false), 20);

// Mixed-script <bdi dir="ltr"> single-run grouping (all R1 + R2 repros)
assert.equal(wrapMixedScriptBdi("اختبار Remotion 60fps سريع"), 'اختبار <bdi dir="ltr">Remotion 60fps</bdi> سريع');
assert.equal(wrapMixedScriptBdi("استخدم flex-direction: row و gap: 12px!"), 'استخدم <bdi dir="ltr">flex-direction: row</bdi> و <bdi dir="ltr">gap: 12px</bdi>!');
assert.equal(wrapMixedScriptBdi("اضبط padding-inline: 16px."), 'اضبط <bdi dir="ltr">padding-inline: 16px</bdi>.');
assert.equal(wrapMixedScriptBdi("اكتب CSS."), 'اكتب <bdi dir="ltr">CSS</bdi>.');
assert.equal(wrapMixedScriptBdi("عرض 1.5rem جاهز"), 'عرض <bdi dir="ltr">1.5rem</bdi> جاهز');
assert.equal(wrapMixedScriptBdi("زمن 1.35s هنا"), 'زمن <bdi dir="ltr">1.35s</bdi> هنا');
assert.equal(wrapMixedScriptBdi("useEffect() ممنوع"), '<bdi dir="ltr">useEffect()</bdi> ممنوع');
assert.equal(wrapMixedScriptBdi("اختبار،Remotion،هنا"), 'اختبار،<bdi dir="ltr">Remotion</bdi>،هنا');
assert.equal(wrapMixedScriptBdi("القيمة (CSS) هنا"), 'القيمة (<bdi dir="ltr">CSS</bdi>) هنا');
assert.equal(wrapMixedScriptBdi("اللون #4ADE32 أو #0F172A."), 'اللون <bdi dir="ltr">#4ADE32</bdi> أو <bdi dir="ltr">#0F172A</bdi>.');
assert.equal(wrapMixedScriptBdi("اللون color: #4ADE32;"), 'اللون <bdi dir="ltr">color: #4ADE32</bdi>;');
assert.equal(wrapMixedScriptBdi("الخاصية border: 1px solid #CBD5E1;"), 'الخاصية <bdi dir="ltr">border: 1px solid #CBD5E1</bdi>;');
assert.equal(wrapMixedScriptBdi("سرعة 2x أفضل"), 'سرعة <bdi dir="ltr">2x</bdi> أفضل');
assert.equal(wrapMixedScriptBdi("أبعاد 3D واضحة"), 'أبعاد <bdi dir="ltr">3D</bdi> واضحة');
assert.equal(wrapMixedScriptBdi("مساحة 0.5fr هنا"), 'مساحة <bdi dir="ltr">0.5fr</bdi> هنا');
assert.equal(wrapMixedScriptBdi("زاوية 45deg هنا"), 'زاوية <bdi dir="ltr">45deg</bdi> هنا');
assert.equal(wrapMixedScriptBdi("عرض 10vmin هنا"), 'عرض <bdi dir="ltr">10vmin</bdi> هنا');
assert.equal(wrapMixedScriptBdi("اختبار 100sabc هنا"), 'اختبار <bdi dir="ltr">100sabc</bdi> هنا');
assert.equal(wrapMixedScriptBdi("اختبار 123abc هنا"), 'اختبار <bdi dir="ltr">123abc</bdi> هنا');
assert.equal(wrapMixedScriptBdi("استخدم --accent-color هنا"), 'استخدم <bdi dir="ltr">--accent-color</bdi> هنا');
assert.equal(wrapMixedScriptBdi("هامش -1px للتحكم"), 'هامش <bdi dir="ltr">-1px</bdi> للتحكم');
assert.equal(wrapMixedScriptBdi("حجم .5rem فقط"), 'حجم <bdi dir="ltr">.5rem</bdi> فقط');
assert.equal(wrapMixedScriptBdi("قاعدة @media مهمة"), 'قاعدة <bdi dir="ltr">@media</bdi> مهمة');
assert.equal(wrapMixedScriptBdi("رقم #124 تم"), 'رقم <bdi dir="ltr">#124</bdi> تم');
assert.equal(wrapMixedScriptBdi("اختبار A, B هنا"), 'اختبار <bdi dir="ltr">A, B</bdi> هنا');
assert.equal(wrapMixedScriptBdi("المعادلة R_outer = R_inner + padding"), 'المعادلة <bdi dir="ltr">R_outer = R_inner + padding</bdi>');
assert.equal(wrapMixedScriptBdi("قيمة calc(100% - 16px) هنا"), 'قيمة <bdi dir="ltr">calc(100% - 16px)</bdi> هنا');
assert.equal(wrapMixedScriptBdi("الدالة rgba(15, 23, 42, 0.06) هنا"), 'الدالة <bdi dir="ltr">rgba(15, 23, 42, 0.06)</bdi> هنا');
assert.equal(wrapMixedScriptBdi("اختبار 1.5rem / 2rem"), 'اختبار <bdi dir="ltr">1.5rem / 2rem</bdi>');
assert.equal(wrapMixedScriptBdi("اختبار 1.5rem: 2rem"), 'اختبار <bdi dir="ltr">1.5rem: 2rem</bdi>');

// Spring parity + cache safety + upper frame guard
assert.throws(() => sampleDeterministicSpring(999999, 60), RangeError);
console.log(JSON.stringify({{
  s30_0: sampleDeterministicSpring(0, 30, {{ damping: 16, stiffness: 220, mass: 0.7 }}),
  s30_5: sampleDeterministicSpring(5, 30, {{ damping: 16, stiffness: 220, mass: 0.7 }}),
  s60_10: sampleDeterministicSpring(10, 60, {{ damping: 16, stiffness: 220, mass: 0.7 }}),
}}));
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", js],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertAlmostEqual(out["s30_0"], remotion_math.spring(0, 30, 16, 220, 0.7), places=6)
        self.assertAlmostEqual(out["s30_5"], remotion_math.spring(5, 30, 16, 220, 0.7), places=6)
        self.assertAlmostEqual(out["s60_10"], remotion_math.spring(10, 60, 16, 220, 0.7), places=6)

        # Execute real pure helpers extracted from BeforeAfterUiPolishCard.tsx via node --input-type=module-typescript
        card_check_js = f"""
import assert from "node:assert/strict";
{helper_src}

assert.equal(BEFORE_AFTER_MIN_STATE_HOLD_SEC, 1.35);
assert.equal(formatCatalogTipBadge(1), "[01]");
assert.equal(formatCatalogTipBadge(20), "[20]");
assert.throws(() => formatCatalogTipBadge(0), RangeError);
assert.throws(() => formatCatalogTipBadge(21), RangeError);
assert.equal(formatPolishRuleId(7), "[T07]");
assert.equal(validateBeforeAfterHold(1.35, 1.35).ok, true);
assert.equal(validateBeforeAfterHold(1.2, 1.35).ok, false);
assert.equal(validateBeforeAfterHold(1.35, NaN).ok, false);

const b30 = resolveBeforeAfterPhase(40, 30, {{ startFrame: 0, beforeHoldSec: 1.35, afterHoldSec: 1.35 }});
assert.equal(b30.phase, "before");
assert.equal(b30.flipStartFrame, 41);
assert.equal(b30.holdValid, true);

const t30 = resolveBeforeAfterPhase(43, 30, {{ startFrame: 0, beforeHoldSec: 1.35, afterHoldSec: 1.35, direction: "rtl" }});
assert.equal(t30.phase, "transition");
assert.match(t30.clipPath, /^inset\\(0 0% 0 [0-9.]+%\\)$/);

const rm = resolveBeforeAfterPhase(41, 30, {{ startFrame: 0, beforeHoldSec: 1.35, afterHoldSec: 1.35, reducedMotion: true }});
assert.equal(rm.phase, "after");
assert.equal(rm.clipPath, "inset(0 0% 0 0%)");

const f120 = resolveBeforeAfterPhase(100, 120, {{ startFrame: 0, beforeHoldSec: 1.35, afterHoldSec: 1.35 }});
assert.equal(f120.phase, "before");
assert.equal(f120.flipStartFrame, 162);

const badNaN = resolveBeforeAfterPhase(NaN, 30, {{ startFrame: 0, beforeHoldSec: 1.35, afterHoldSec: 1.35 }});
assert.equal(badNaN.phase, "before");
assert.throws(() => resolveBeforeAfterPhase(0, 0, {{ startFrame: 0, beforeHoldSec: 1.35, afterHoldSec: 1.35 }}), RangeError);
console.log("card_helpers_ok");
"""
        proc2 = subprocess.run(
            ["node", "--input-type=module-typescript", "-e", card_check_js],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(proc2.returncode, 0, proc2.stderr or proc2.stdout)
        self.assertIn("card_helpers_ok", proc2.stdout)

    def test_chaos_vr_overlay_schema_accepts_canonical_and_rejects_violations(self) -> None:
        schema = json.loads(SCHEMA_JSON.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["properties"]["geometry"]["const"], "caliber-v1")
        self.assertEqual(schema["properties"]["overlayEnvVar"]["const"], "CHAOSCUT_BRAND_OVERLAY_PATH")

        good = _canonical_chaos_vr_pack()
        self.assertEqual(validate_chaos_vr_overlay_pack(good, schema), [])

        # Reject forbidden Krypton Sapphire and legacy light-blue / amber surfaces.
        bad_sapphire = copy.deepcopy(good)
        bad_sapphire["emblem"]["lowerRailHex"] = "#005596"
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_sapphire, schema))

        bad_surface = copy.deepcopy(good)
        bad_surface["surfaces"]["light"]["raised"] = "#F2F7FC"
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_surface, schema))
        bad_amber = copy.deepcopy(good)
        bad_amber["surfaces"]["dark"]["border"] = "#FFB547"
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_amber, schema))

        # Reject missing or malformed svgPaths (non-MLZ, incomplete, trailing newline).
        bad_no_paths = copy.deepcopy(good)
        del bad_no_paths["emblem"]["svgPaths"]
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_no_paths, schema))
        for bad_d in (
            "M0 0 C10 10 20 20 30 30 Z",
            "MLZ",
            "M10 10",
            "M10...,,,++-- L Z Z Z",
            "M10 10 L20 20 Z\n",
            "M10,,20 L30 40 Z",
            "M10 10\tL20 20\nZ",
        ):
            bad_path = copy.deepcopy(good)
            bad_path["emblem"]["svgPaths"] = [bad_d]
            self.assertTrue(validate_chaos_vr_overlay_pack(bad_path, schema), f"Should reject {bad_d!r}")

        # Reject motion law violations (17 non-zero, >400ms, >100ms sync, rtl false, reduced != 0, dup id).
        bad_law17 = copy.deepcopy(good)
        bad_law17["motionLaws"][6]["duration_ms"] = 120
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_law17, schema))
        bad_dur = copy.deepcopy(good)
        bad_dur["motionLaws"][0]["duration_ms"] = 401
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_dur, schema))
        bad_sync = copy.deepcopy(good)
        bad_sync["motionLaws"][0]["sync_feedback_ms"] = 101
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_sync, schema))
        bad_rtl = copy.deepcopy(good)
        bad_rtl["motionLaws"][0]["rtl_logical"] = False
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_rtl, schema))
        bad_rm = copy.deepcopy(good)
        bad_rm["motionLaws"][0]["reduced_motion_ms"] = 10
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_rm, schema))
        bad_dup_law = copy.deepcopy(good)
        bad_dup_law["motionLaws"][1] = copy.deepcopy(bad_dup_law["motionLaws"][0])
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_dup_law, schema))
        bad_sync_gt_dur = copy.deepcopy(good)
        bad_sync_gt_dur["motionLaws"][0]["duration_ms"] = 50
        bad_sync_gt_dur["motionLaws"][0]["sync_feedback_ms"] = 100
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_sync_gt_dur, schema))

        # Reject Hick's Law, Fitts floor, and duplicate component names (even with differing fields).
        bad_hicks = copy.deepcopy(good)
        bad_hicks["components"][0]["primary_cta_count"] = 2
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_hicks, schema))
        bad_fitts = copy.deepcopy(good)
        bad_fitts["components"][0]["min_hit"]["android_dp"] = 44
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_fitts, schema))
        bad_dup_comp = copy.deepcopy(good)
        extra_dup = copy.deepcopy(good["components"][1])
        extra_dup["primary_cta_count"] = 0
        bad_dup_comp["components"].append(extra_dup)
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_dup_comp, schema))

        # Reject launch waterfall depth > 2, bare 100vh, emDashBanned false, unknown key, rerender true.
        bad_depth = copy.deepcopy(good)
        bad_depth["launch"]["waterfall_depth"] = 3
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_depth, schema))
        bad_vh = copy.deepcopy(good)
        bad_vh["responsive"]["mobileViewportUnit"] = "100vh"
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_vh, schema))
        bad_em = copy.deepcopy(good)
        bad_em["emDashBanned"] = False
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_em, schema))
        bad_extra = copy.deepcopy(good)
        bad_extra["unknownField"] = True
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_extra, schema))
        bad_rerender = copy.deepcopy(good)
        bad_rerender["rerenderLockedEpisodes"] = True
        self.assertTrue(validate_chaos_vr_overlay_pack(bad_rerender, schema))


if __name__ == "__main__":
    unittest.main()
