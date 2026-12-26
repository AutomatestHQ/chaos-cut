#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for remotion_scene_registry_and_ae_gate.py (RMC-CUT-E1)."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))

from remotion_scene_registry_and_ae_gate import (  # noqa: E402
    STAGE_X_BOUNDS_9X16,
    audit_ae_determinism_and_drift,
    audit_arabic_rtl_and_safe_stage,
    check_remotion_version_hold,
    clamp_box_to_safe_stage,
    validate_two_tier_component_contract,
)


class TestRemotionSceneRegistryAndAeGate(unittest.TestCase):
    def test_animation_tier_scales_30_to_60fps(self) -> None:
        res = validate_two_tier_component_contract(
            {"tier": "animation", "props": {"duration_30fps": 45, "speed": 1.0}, "tsx": "<TransitionSeries.Transition />"},
            fps=60,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["scaled_duration_frames"], 90)

    def test_ui_primitive_rejects_speed_and_lowercase_factory(self) -> None:
        res = validate_two_tier_component_contract(
            {"tier": "ui_primitive", "props": {"speed": 1.2}, "tsx": "<transitionSeries.transition />"},
            fps=30,
        )
        self.assertFalse(res["ok"])
        self.assertIn("UI_PRIMITIVE_FORBIDS_SPEED", res["errors"])
        self.assertIn("TRANSITION_SERIES_LOWERCASE_FACTORY", res["errors"])
        bad_props = validate_two_tier_component_contract({"tier": "ui_primitive", "props": "speed=1"})
        self.assertIn("INVALID_PROPS_TYPE", bad_props["errors"])
        min_frame = validate_two_tier_component_contract({"tier": "animation", "props": {"duration_30fps": 1}}, fps=10)
        self.assertEqual(min_frame["scaled_duration_frames"], 1)

    def test_ae_determinism_blocks_nondet_layout_and_multi_willchange(self) -> None:
        bad = (
            'const a = Math.random(); const t = Date.now(); setTimeout(fn, 10); '
            'const s = { left: interpolate(f, [0, 30], [0, 100]), willChange: "transform" }; '
            'const s2 = { willChange: "transform" };'
        )
        res = audit_ae_determinism_and_drift(bad, headless_cpu=True, uses_webgl2_shader=True)
        self.assertFalse(res["ok"])
        for code in (
            "BANNED_MATH_RANDOM",
            "BANNED_DATE_NOW",
            "BANNED_TIMER",
            "BANNED_LAYOUT_ANIM",
            "MULTI_WILL_CHANGE_JITTER:2",
            "MISSING_CPU_GRADIENT_FALLBACK",
        ):
            self.assertIn(code, res["findings"])

    def test_ae_determinism_clean_cpu_fallback_passes(self) -> None:
        good = 'const s = { background: "linear-gradient(#0E1015, #141820)", willChange: "transform" }; const r = random("seed");'
        res = audit_ae_determinism_and_drift(good, headless_cpu=True, uses_webgl2_shader=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["uses_seeded_random"])

        commented = '// linear-gradient(#000, #fff)\nconst r = Math.random; const s1 = { willChange: "transform, opacity" }; const s2 = { willChange: "transform" };'
        bad = audit_ae_determinism_and_drift(commented, headless_cpu=True, uses_webgl2_shader=True)
        self.assertIn("BANNED_MATH_RANDOM", bad["findings"])
        self.assertIn("MULTI_WILL_CHANGE_JITTER:2", bad["findings"])
        self.assertIn("MISSING_CPU_GRADIENT_FALLBACK", bad["findings"])

        for trick in (
            r"const re = /https?:\/\//; const b = Math.random();",
            r"const re = /[//]/; const b = Math.random();",
            "const re = /a/*/; const b = Math.random();",
            "<div>It's fine</div>\nconst sep = '/*';\nconst bad = Math.random();",
            "return/*comment*/Math.random();",
        ):
            self.assertIn("BANNED_MATH_RANDOM", audit_ae_determinism_and_drift(trick)["findings"], msg=trick)
        self.assertTrue(audit_ae_determinism_and_drift("<div>Don't wait</div>\n// Math.random()\nconst x = 1;")["ok"])

    def test_arabic_char_split_missing_bdi_and_safe_stage_caught(self) -> None:
        bad = 'const c = "مرحبا".split("").map((x)=>x);\n<div>تشغيل Remotion هنا</div>'
        res = audit_arabic_rtl_and_safe_stage(bad, [{"name": "card", "role": "companion_lower_card", "x_min": 72, "x_max": 820}])
        self.assertFalse(res["ok"])
        for code in (
            "ARABIC_CHAR_SPLIT_SHATTERS_SHAPING",
            "MISSING_BDI_LTR_ISOLATION",
            "SAFE_STAGE_VIOLATION:card",
            "COMPANION_CLEARANCE_VIOLATION:card",
        ):
            self.assertIn(code, res["findings"])

        arr_from = audit_arabic_rtl_and_safe_stage('const g = Array.from("مرحبا");')
        self.assertIn("ARABIC_CHAR_SPLIT_SHATTERS_SHAPING", arr_from["findings"])
        for bypass_src in (
            'const s = [..."مرحبا"];',
            'const t = "مرحبا"; const x = t.split("");',
            '<bdi dir="ltr">OK\nمرحبا Remotion الآن\n</bdi>',
            '<bdi dir="ltr" dir="rtl">مرحبا Remotion</bdi>',
            '<bdi dir="ltr">a <bdi dir="rtl">مرحبا Remotion</bdi></bdi>',
            '<div>تشغيل AI هنا</div>',
            '<div>تشغيل remotion هنا</div>',
            '<div>مرحبا <a && b < 2 ? Remotion : "" ></div>',
            '<bdi data-dir="ltr">مرحبا Remotion</bdi>',
            '<bdi dir="ltr" /><span>مرحبا Remotion</span></bdi>',
            '<div>مرحبا <bdi dir="ltr">نص Remotion</bdi></div>',
            'const s = "مرحبا"; const p = s.split(``);',
        ):
            out = audit_arabic_rtl_and_safe_stage(bypass_src)
            self.assertFalse(out["ok"], msg=bypass_src)

        import time
        t0 = time.monotonic()
        audit_arabic_rtl_and_safe_stage("مرحبا <div " + (" " * 2000) + "x")
        self.assertLess(time.monotonic() - t0, 0.25)
        nested_jsx = '<div style={{ color: "red" }}>مرحبا <bdi dir="ltr">Remotion</bdi></div>'
        self.assertTrue(audit_arabic_rtl_and_safe_stage(nested_jsx)["ok"])

    def test_arabic_with_bdi_safe_stage_clamp_and_remotion_hold(self) -> None:
        self.assertEqual(STAGE_X_BOUNDS_9X16, (144.0, 936.0))
        good = '<Card title="Intro">تشغيل <bdi dir="ltr">Remotion</bdi> هنا</Card>'
        res = audit_arabic_rtl_and_safe_stage(good, [{"name": "card", "role": "companion_lower_card", "x_min": 144, "x_max": 772}])
        self.assertTrue(res["ok"])
        self.assertEqual(res["stage_center"], (540.0, 960.0))

        clamped = clamp_box_to_safe_stage({"role": "companion_lower_card", "x_min": 20, "x_max": 999, "y_min": 100, "y_max": 1800})
        self.assertEqual(clamped, {"x_min": 144.0, "x_max": 772.0, "y_min": 339.0, "y_max": 1581.0})

        pkg_path = ROOT / "skills" / "remotion-vertical-short" / "templates" / "package.json"
        pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
        self.assertTrue(check_remotion_version_hold(pkg)["ok"])

        bad_pkg = {
            "dependencies": {"remotion": "5.0.0", "@remotion/cli": "^4.0.550"},
            "optionalDependencies": {"remotion-next": "npm:remotion@5.0.0"},
            "overrides": {"remotion": "5.1.0"},
        }
        bad_hold = check_remotion_version_hold(bad_pkg)
        self.assertFalse(bad_hold["ok"])
        self.assertIn("REMOTION_MAJOR_HOLD_VIOLATION:remotion=5.0.0>=5.0.0", bad_hold["findings"])
        self.assertIn("UNPINNED_REMOTION_SPEC:@remotion/cli=^4.0.550", bad_hold["findings"])
        self.assertIn("REMOTION_MAJOR_HOLD_VIOLATION:optionalDependencies:remotion-next=npm:remotion@5.0.0>=5.0.0", bad_hold["findings"])
        self.assertIn("REMOTION_MAJOR_HOLD_VIOLATION:overrides:remotion=5.1.0>=5.0.0", bad_hold["findings"])

        for extra_pkg in (
            {"resolutions": {"**/remotion": "5.0.0"}},
            {"resolutions": {"pkg/@remotion/cli": "5.0.0"}},
            {"overrides": {"remotion@^4.0.0": "5.0.0"}},
            {"overrides": {"remotion": {".": "5.0.0"}}},
            {"overrides": {"some-pkg>remotion": "5.0.0"}},
            {"pnpm": {"overrides": {"remotion": "5.0.0"}}},
            {"dependencies": {"alias": "NPM:remotion@5.0.0"}},
        ):
            self.assertFalse(check_remotion_version_hold(extra_pkg)["ok"], msg=extra_pkg)

        brand_manifest = json.loads((ROOT / "docs" / "brand" / "brand-manifest.json").read_text(encoding="utf-8"))
        self.assertIs(brand_manifest["rerender_locked_episodes"], False)
        brand = json.loads((ROOT / "shared" / "brand" / "brand.json").read_text(encoding="utf-8"))
        self.assertEqual(brand["brandName"], "Example Studio")


if __name__ == "__main__":
    unittest.main()
