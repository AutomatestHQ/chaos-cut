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


def _validate_against_schema(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Minimal pure-stdlib JSON Schema Draft 2020-12 validator covering keywords used by the overlay schema."""
    errs: list[str] = []
    if "const" in schema:
        expected = schema["const"]
        if type(value) is not type(expected) or value != expected:
            errs.append(f"{path}: expected const {expected!r}, got {value!r}")
    if "enum" in schema and not any(type(value) is type(item) and value == item for item in schema["enum"]):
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
            seen = [json.dumps(item, sort_keys=True) for item in value]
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
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            errs.append(f"{path}: {value!r} does not match pattern {schema['pattern']!r}")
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
            if not isinstance(value, list) or not any(
                not _validate_against_schema(item, sub["contains"], path) for item in value
            ):
                errs.append(f"{path}: missing item matching {sub['contains']!r}")
        else:
            errs.extend(_validate_against_schema(value, sub, path))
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
            self.assertNotIn("/home/", text, f"Private path leaked in {path}")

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

        card_text = CARD_TSX.read_text(encoding="utf-8")
        self.assertIn("BEFORE_AFTER_MIN_STATE_HOLD_SEC = 1.35", card_text)
        self.assertIn("tabular-nums slashed-zero", card_text)
        self.assertIn("fontWeight: 400", card_text)
        self.assertIn("lineHeight: 1.15", card_text)
        self.assertIn('textAlign: "start"', card_text)
        self.assertIn('maxBlockSize: "100svh"', card_text)
        self.assertIn('<bdi dir="ltr">', card_text)
        self.assertIn("concentricOuterRadius", card_text)
        self.assertNotIn("dangerouslySetInnerHTML", card_text)
        self.assertNotIn(":hover", card_text)

        # Ensure only locked font families appear in TSX.
        found_fonts = set()
        for m in re.finditer(r"'([A-Z][A-Za-z0-9 ]+)'", card_text):
            if re.search(r"fontFamily[^\n]{0,120}'" + re.escape(m.group(1)) + "'", card_text):
                found_fonts.add(m.group(1))
        self.assertTrue(found_fonts.issubset(LOCKED_FONT_NAMES), found_fonts)

        # Zero banned React effects or physical directional CSS props via repo AST gate.
        fx = astryx_gate.audit_remotion_react_effects(card_text)
        self.assertTrue(fx["ok"], fx)
        self.assertEqual(fx["violations"], [])
        self.assertEqual(astryx_gate.audit_rtl_logical_props_and_arabic_spans(card_text), [])
        self.assertEqual(astryx_gate.audit_rtl_logical_props_and_arabic_spans(prim_text), [])

    @unittest.skipUnless(shutil.which("node"), "node runtime required for TS primitive execution")
    def test_primitives_runtime_behavior_30_and_60_fps(self) -> None:
        js = f"""
import assert from "node:assert/strict";
import {{
  CALIBER_V21_MOTION_LAWS,
  CALIBER_KIT_COMPONENTS,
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

// SharedElementMorph transform-only, non-zero scale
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

// Center-stagger <= 300ms
const delays = computeCenterStaggerDelaysMs(5, 600);
assert.equal(delays[2], 0);
assert.equal(delays[0], delays[4]);
assert.ok(Math.max(...delays) <= 300);

// Fitts, Hicks, Doherty
assert.equal(guardFittsHitTarget("android_dp", 48).ok, true);
assert.equal(guardFittsHitTarget("android_dp", 44).ok, false);
assert.equal(guardFittsHitTarget("ios_pt", 44).ok, true);
assert.equal(guardFittsHitTarget("web_px", 40).ok, true);
assert.equal(guardFittsHitTarget("desktop_px", 36).ok, true);
assert.equal(guardHicksPrimaryCta(1).ok, true);
assert.equal(guardHicksPrimaryCta(2).ok, false);
assert.equal(guardDohertyFlowBudget(100, 400).ok, true);
assert.equal(guardDohertyFlowBudget(101, 400).ok, false);
assert.equal(guardDohertyFlowBudget(100, 401).ok, false);

// Studio-only preview speed scaling
assert.equal(resolveStudioPreviewFrame(20, 0.25, true), 5);
assert.equal(resolveStudioPreviewFrame(20, 0.05, true), 1);
assert.equal(resolveStudioPreviewFrame(20, 0.05, false), 20);

// Mixed-script <bdi dir="ltr"> padding
const bidi = wrapMixedScriptBdi("اختبار Remotion 60fps سريع");
assert.ok(bidi.includes(' <bdi dir="ltr">Remotion</bdi> '));
assert.ok(bidi.includes(' <bdi dir="ltr">60fps</bdi> '));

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

    def test_chaos_vr_overlay_schema_accepts_canonical_and_rejects_violations(self) -> None:
        schema = json.loads(SCHEMA_JSON.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["properties"]["geometry"]["const"], "caliber-v1")
        self.assertEqual(schema["properties"]["overlayEnvVar"]["const"], "CHAOSCUT_BRAND_OVERLAY_PATH")

        good = _canonical_chaos_vr_pack()
        self.assertEqual(_validate_against_schema(good, schema), [])

        # Reject forbidden Krypton Sapphire in Chaos VR lower rail.
        bad_sapphire = copy.deepcopy(good)
        bad_sapphire["emblem"]["lowerRailHex"] = "#005596"
        self.assertTrue(_validate_against_schema(bad_sapphire, schema))

        # Reject legacy light-blue / amber surfaces.
        bad_surface = copy.deepcopy(good)
        bad_surface["surfaces"]["light"]["raised"] = "#F2F7FC"
        self.assertTrue(_validate_against_schema(bad_surface, schema))
        bad_amber = copy.deepcopy(good)
        bad_amber["surfaces"]["dark"]["border"] = "#FFB547"
        self.assertTrue(_validate_against_schema(bad_amber, schema))

        # Reject non-MLZ Bezier/Arc path commands.
        bad_path = copy.deepcopy(good)
        bad_path["emblem"]["svgPaths"] = ["M0 0 C10 10 20 20 30 30 Z"]
        self.assertTrue(_validate_against_schema(bad_path, schema))

        # Reject FrequencyZeroGate (17) non-zero duration.
        bad_law17 = copy.deepcopy(good)
        bad_law17["motionLaws"][6]["duration_ms"] = 120
        self.assertTrue(_validate_against_schema(bad_law17, schema))

        # Reject Hick's Law violation (>1 primary CTA) and Fitts floor violation.
        bad_hicks = copy.deepcopy(good)
        bad_hicks["components"][0]["primary_cta_count"] = 2
        self.assertTrue(_validate_against_schema(bad_hicks, schema))
        bad_fitts = copy.deepcopy(good)
        bad_fitts["components"][0]["min_hit"]["android_dp"] = 44
        self.assertTrue(_validate_against_schema(bad_fitts, schema))

        # Reject launch waterfall depth > 2, bare 100vh, em-dash allowed, unknown key, rerender true.
        bad_depth = copy.deepcopy(good)
        bad_depth["launch"]["waterfall_depth"] = 3
        self.assertTrue(_validate_against_schema(bad_depth, schema))
        bad_vh = copy.deepcopy(good)
        bad_vh["responsive"]["mobileViewportUnit"] = "100vh"
        self.assertTrue(_validate_against_schema(bad_vh, schema))
        bad_extra = copy.deepcopy(good)
        bad_extra["unknownField"] = True
        self.assertTrue(_validate_against_schema(bad_extra, schema))
        bad_rerender = copy.deepcopy(good)
        bad_rerender["rerenderLockedEpisodes"] = True
        self.assertTrue(_validate_against_schema(bad_rerender, schema))


if __name__ == "__main__":
    unittest.main()
