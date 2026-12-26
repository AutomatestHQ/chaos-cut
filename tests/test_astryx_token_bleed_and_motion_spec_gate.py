#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for Wave AST Chaos Cut Remotion Effect-ban, kebab target, bleed & light-dark gate."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import unittest

_MOD_PATH = Path(__file__).resolve().parents[1] / "shared" / "scripts" / "astryx_token_bleed_and_motion_spec_gate.py"
_SPEC = importlib.util.spec_from_file_location("astryx_token_bleed_and_motion_spec_gate", _MOD_PATH)
assert _SPEC and _SPEC.loader
gate = importlib.util.module_from_spec(_SPEC)
sys.modules["astryx_token_bleed_and_motion_spec_gate"] = gate
_SPEC.loader.exec_module(gate)


class AstryxTokenBleedAndMotionSpecGateTests(unittest.TestCase):
    def test_remotion_effect_ban_blocks_hooks_aliases_and_ignores_comments(self) -> None:
        bad = gate.audit_remotion_react_effects("export const Scene = () => { useEffect(() => {}, []); return null; };")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["violations"][0]["hook"], "useEffect")

        aliased = gate.audit_remotion_react_effects(
            'import { useLayoutEffect as runLayout } from "react";\nexport const S = () => { runLayout(() => {}); return null; };'
        )
        self.assertFalse(aliased["ok"])
        self.assertEqual(aliased["violations"][0]["hook"], "useLayoutEffect")

        ns = gate.audit_remotion_react_effects("export const S = () => { React.useInsertionEffect?.(() => {}); return null; };")
        self.assertFalse(ns["ok"])
        self.assertEqual(ns["violations"][0]["hook"], "useInsertionEffect")

        bypasses = [
            "import React from 'react'; const { useEffect: fx } = React; fx(() => {});",
            "const { useEffect } = require('react'); useEffect(() => {});",
            "import * as R from 'react'; R['useEffect'](() => {});",
            "export const S = () => (useEffect as any)(() => {});",
            "export const S = () => useEffect.call(null, () => {});",
            "export const S = () => useEffect!(() => {});",
            "export const S = () => useEffect<() => void>(() => {});",
            "export const S = () => `${useEffect(() => {})}`;",
            "export const S = () => <div>https://example.com {useEffect(() => {})}</div>;",
            "export const S = () => <p>users' {useEffect(() => {})}</p>;",
            "export const S = () => <div>ok</div>{useEffect(() => {})}<span>end</span>;",
            "export const S = () => <div>{a} / {useEffect(() => {})} / {b}</div>;",
            "export const S = () => <div>/ {useEffect(() => {})} /</div>;",
            "export const S = () => (useEffect)(() => {});",
            "export const S = () => (useEffect as (f: () => void) => void)(() => {});",
            "export const S = () => useEffect?.call(null, () => {});",
            "export const S = () => (0, useEffect)(() => {});",
            "import * as R from 'react'; R['useEffect'].call(null, () => {});",
            "import * as R from 'react'; R['useEffect']!(() => {});",
            "export const S = () => { return'a/*'; useEffect(() => {}); // */",
        ]
        for snippet in bypasses:
            res = gate.audit_remotion_react_effects(snippet)
            self.assertFalse(res["ok"], msg=f"Missed Effect bypass: {snippet}")

        ignored = gate.audit_remotion_react_effects(
            '// useEffect(() => {})\nconst note = "do not call useEffect()";\n'
            "export const S = () => { return'useEffect()'; };\n"
            "import React from 'react'; const s = \"React['useEffect'](() => {})\";\n"
            "const imp = 'import { useEffect as fx } from \"react\"'; const fx = () => {}; fx();\n"
            "export const ok = () => useCurrentFrame();"
        )
        self.assertTrue(ignored["ok"])

        justified = gate.audit_remotion_react_effects(
            "export const S = () => { useEffect(() => {}, []); return null; };",
            allowlisted_reasons=["DOM measurement bridge outside frame render"],
        )
        self.assertTrue(justified["ok"])
        self.assertTrue(justified["justifiedException"])

        with self.assertRaises(ValueError):
            gate.audit_remotion_react_effects("useEffect(() => {})", allowlisted_reasons="not-a-list")

    def test_mechanical_kebab_targets_catch_silent_run_together_names(self) -> None:
        miss = gate.derive_and_validate_theme_target("ProgressBar", candidate_selector="caliber-progressbar")
        self.assertFalse(miss["ok"])
        self.assertEqual(miss["code"], "SILENT_RUN_TOGETHER_COMPOUND_TARGET")

        miss_plural = gate.derive_and_validate_theme_target("TabList", candidate_selector="caliber-tablist")
        self.assertFalse(miss_plural["ok"])
        self.assertEqual(miss_plural["code"], "SILENT_RUN_TOGETHER_COMPOUND_TARGET")

        miss_dots = gate.derive_and_validate_theme_target("ProgressBar", candidate_selector="..caliber-progress-bar")
        self.assertFalse(miss_dots["ok"])
        miss_empty = gate.derive_and_validate_theme_target("---")
        self.assertFalse(miss_empty["ok"])
        self.assertEqual(miss_empty["code"], "EMPTY_COMPONENT_NAME")

        miss_part = gate.derive_and_validate_theme_target(
            "CheckboxInput", "HelperText", candidate_selector="caliber-checkbox-input-helpertext"
        )
        self.assertFalse(miss_part["ok"])
        self.assertEqual(miss_part["code"], "SILENT_RUN_TOGETHER_COMPOUND_TARGET")

        hit = gate.derive_and_validate_theme_target("CheckboxInput", "label")
        self.assertTrue(hit["ok"])
        self.assertEqual(hit["expected"], "caliber-checkbox-input-label")

        tab = gate.derive_and_validate_theme_target("TabList")
        self.assertEqual(tab["expected"], "caliber-tab")

        self.assertEqual(gate.to_kebab_case("XMLHttpRequest"), "xml-http-request")
        bad_pref = gate.derive_and_validate_theme_target("Button", prefix="bad;prefix")
        self.assertFalse(bad_pref["ok"])
        self.assertEqual(bad_pref["code"], "INVALID_THEME_PREFIX")

    def test_zero_runtime_light_dark_compiler_rejects_single_mode_injection_dupes_and_bloat(self) -> None:
        css = gate.compile_zero_runtime_theme_css(
            "caliber",
            {"surfaceCanvas": ["#F2F7FC", "#0F172A"], "accentRgb": ["rgb(196, 22, 42)", "#DC2626"]},
        )
        self.assertIn("@layer caliber-base", css)
        self.assertIn("light-dark(#F2F7FC, #0F172A)", css)
        self.assertIn("light-dark(rgb(196, 22, 42), #DC2626)", css)
        bad_tokens = [
            ["#0F172A"],
            ["#FFF; color:red", "#000"],
            ["#FFF), var(--evil", "#000"],
            ["url(https://example.invalid/x)", "#000"],
            ["#FFF\x0c--evil:1", "#000"],
            ["#FFF\\3b", "#000"],
            ["'unclosed", "#000"],
            ["</style><script>alert(1)</script>", "#000"],
            [None, "#000"],
        ]
        for pair in bad_tokens:
            with self.assertRaises(ValueError, msg=f"Accepted unsafe pair {pair!r}"):
                gate.compile_zero_runtime_theme_css("caliber", {"surfaceCanvas": pair})  # type: ignore[dict-item]
        with self.assertRaises(ValueError):
            gate.compile_zero_runtime_theme_css("caliber';}body{color:red", {"surfaceCanvas": ["#FFF", "#000"]})
        with self.assertRaises(ValueError):
            gate.compile_zero_runtime_theme_css("caliber", {"accentColor": ["#FFF", "#000"], "accent_color": ["#EEE", "#111"]})
        with self.assertRaises(ValueError):
            gate.compile_zero_runtime_theme_css(
                "bloated",
                {f"tok{i}": ["#FFFFFF", "#000000"] for i in range(400)},
                max_css_bytes=1024,
            )

    def test_container_edge_bleed_clamps_to_safe_stage(self) -> None:
        safe = gate.compute_container_edge_bleed(16, 16, 16, 16, card_bbox_xyxy=(96, 380, 984, 1540))
        self.assertTrue(safe["withinSafeStage"])
        self.assertIn("margin-block-start", safe["cssVars"])
        self.assertIn("margin-block-end", safe["cssVars"])

        unsafe = gate.compute_container_edge_bleed(40, 40, 16, 16, card_bbox_xyxy=(96, 380, 984, 1540))
        self.assertFalse(unsafe["withinSafeStage"])
        self.assertEqual(unsafe["clampedBboxXyxy"], (72, 364, 1008, 1556))

        disjoint = gate.compute_container_edge_bleed(0, 0, 0, 0, card_bbox_xyxy=(10, 380, 50, 1540))
        self.assertFalse(disjoint["withinSafeStage"])
        self.assertIsNone(disjoint["clampedBboxXyxy"])

        inner_unsafe = gate.compute_container_edge_bleed(
            16, 16, 16, 16, card_bbox_xyxy=(96, 380, 984, 1540), safe_bounds=(144, 339, 936, 1581)
        )
        self.assertFalse(inner_unsafe["withinSafeStage"])

        with self.assertRaises(ValueError):
            gate.compute_container_edge_bleed(-1, 0, 0, 0)
        with self.assertRaises(ValueError):
            gate.compute_container_edge_bleed(True, 0, 0, 0)
        with self.assertRaises(ValueError):
            gate.compute_container_edge_bleed(10**400, 0, 0, 0)

    def test_rtl_logical_props_and_arabic_ligature_guard(self) -> None:
        errs = gate.audit_rtl_logical_props_and_arabic_spans(
            '<Card leftIcon="bolt" style={{ paddingLeft: 12, "margin-right": 4, float: "left", textAlign: "right", borderTopLeftRadius: 8 }}>'
            '<span>\u0642</span><span>\u0635</span></Card>'
        )
        self.assertIn("PHYSICAL_PROP_FORBIDDEN:leftIcon", errs)
        self.assertIn("PHYSICAL_PROP_FORBIDDEN:paddingLeft", errs)
        self.assertIn("PHYSICAL_PROP_FORBIDDEN:margin-right", errs)
        self.assertIn("PHYSICAL_PROP_FORBIDDEN:float:left", errs)
        self.assertIn("PHYSICAL_PROP_FORBIDDEN:textAlign:right", errs)
        self.assertIn("PHYSICAL_PROP_FORBIDDEN:borderTopLeftRadius", errs)
        self.assertIn("ARABIC_PER_CHAR_SPAN_LIGATURE_BREAK", errs)

        jsx_span = gate.audit_rtl_logical_props_and_arabic_spans('<span>{"\u0642"}</span>')
        self.assertIn("ARABIC_PER_CHAR_SPAN_LIGATURE_BREAK", jsx_span)

        fn_span = gate.audit_rtl_logical_props_and_arabic_spans('<span onClick={() => fn()}>\u0628\u064e</span>')
        self.assertIn("ARABIC_PER_CHAR_SPAN_LIGATURE_BREAK", fn_span)

        url_span = gate.audit_rtl_logical_props_and_arabic_spans('<div>https://example.com <span>\u0642</span></div>')
        self.assertIn("ARABIC_PER_CHAR_SPAN_LIGATURE_BREAK", url_span)

        split_call = gate.audit_rtl_logical_props_and_arabic_spans('const chars = "\u0642\u0635\u0629".split("");')
        self.assertIn("ARABIC_STRING_SPLIT_LIGATURE_BREAK", split_call)

        backtick = gate.audit_rtl_logical_props_and_arabic_spans("const s = { textAlign: `left` };")
        self.assertIn("PHYSICAL_PROP_FORBIDDEN:textAlign:left", backtick)

        self.assertNotIn("ARABIC_PER_CHAR_SPAN_LIGATURE_BREAK", gate.audit_rtl_logical_props_and_arabic_spans("<span>\u0642</spanx>"))

        # Regression guard for quadratic ReDoS on unclosed Arabic Array.from(...)
        import time
        t0 = time.monotonic()
        gate.audit_rtl_logical_props_and_arabic_spans('Array.from("' + "\u0642" * 20000 + "!")
        self.assertLess(time.monotonic() - t0, 0.25)

    def test_clean_rtl_component_passes(self) -> None:
        errs = gate.audit_rtl_logical_props_and_arabic_spans(
            '// paddingLeft forbidden in comment\n'
            '<Card startIcon="bolt" style={{ paddingInlineStart: 12 }}>قصة <bdi dir="ltr">60fps</bdi></Card>'
        )
        self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main()
