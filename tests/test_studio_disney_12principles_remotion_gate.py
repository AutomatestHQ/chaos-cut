# SPDX-License-Identifier: Apache-2.0
"""Unit tests for studio_disney_12principles_remotion_gate (Wave DMP #142)."""
from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys
import unittest

_SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import house_standards  # noqa: E402

_MODULE_PATH = _SCRIPTS_DIR / "studio_disney_12principles_remotion_gate.py"
_SPEC = importlib.util.spec_from_file_location("studio_disney_12principles_remotion_gate", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
gate = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gate)


class TestStudioDisney12PrinciplesRemotionGate(unittest.TestCase):
    def test_vram_cap_sourced_from_house_standards(self) -> None:
        self.assertEqual(gate.MAX_ROG_VRAM_MIB, house_standards.vram_limits()["guard_mib"])

    def test_valid_deterministic_frame_and_choreography(self) -> None:
        res = gate.evaluate_remotion_motion_gate(
            frame=45,
            fps=30,
            expression="interpolate(frame, [0, 30], [0, 1])",
            scale_x=1.08,
            scale_y=0.9259,
            is_rare_hero=True,
            anticipation_ms=100.0,
            anticipation_scale=0.96,
            palette_hexes=("#0F172A", "#3C8527", "#4ADE32"),
            rog_vram_mib=4200,
            animated_properties=("transform", "opacity", "clip-path", "filter"),
            stagger_ms=55.0,
            stagger_item_count=4,
            animation_fill_mode="both",
            perspective_px=800.0,
            receding_darkening_ratio=0.25,
            enter_ms=300.0,
            exit_ms=165.0,
            rtl_caption_bounce=0.05,
        )
        self.assertTrue(res["ok"])
        self.assertAlmostEqual(res["time_s"], 1.5, places=6)

    def test_rejects_nondeterministic_and_caption_squash(self) -> None:
        res = gate.evaluate_remotion_motion_gate(
            frame=10,
            expression="Math.random() * 10",
            scale_x=1.10,
            scale_y=0.91,
            is_caption_or_subtitle=True,
        )
        self.assertIn("NON_DETERMINISTIC_EXPRESSION_FORBIDDEN", res["violations"])
        self.assertIn("CAPTION_OR_SUBTITLE_SQUASH_FORBIDDEN", res["violations"])

    def test_rejects_rare_hero_anticipation_and_follow_through(self) -> None:
        res = gate.evaluate_remotion_motion_gate(
            frame=15,
            is_rare_hero=True,
            anticipation_ms=60.0,
            anticipation_scale=0.90,
            child_damping_ratio=0.55,
            child_overshoot_ratio=0.06,
        )
        for code in (
            "ANTICIPATION_WINDOW_OUT_OF_RANGE",
            "ANTICIPATION_SCALE_TOO_SMALL",
            "FOLLOW_THROUGH_DAMPING_OUT_OF_RANGE",
            "FOLLOW_THROUGH_OVERSHOOT_EXCEEDED",
        ):
            self.assertIn(code, res["violations"])

    def test_rejects_secondary_action_and_staging_violations(self) -> None:
        res = gate.evaluate_remotion_motion_gate(
            frame=5,
            secondary_amplitude=0.5,
            primary_amplitude=1.0,
            stage_center_xy=(500.0, 960.0),
            scrim_opacity=0.65,
        )
        self.assertIn("SECONDARY_ACTION_AMPLITUDE_EXCEEDED", res["violations"])
        self.assertIn("STAGE_CENTER_OFF_AXIS", res["violations"])
        self.assertIn("STAGING_SCRIM_OUT_OF_RANGE", res["violations"])

    def test_rejects_legacy_blue_and_vram_cap(self) -> None:
        res = gate.evaluate_remotion_motion_gate(
            frame=0,
            palette_hexes=("#" + "005596",),
            rog_vram_mib=4800,
        )
        self.assertIn("LEGACY_FORBIDDEN_BLUE_HEX", res["violations"])
        self.assertIn("ROG_VRAM_CAP_EXCEEDED", res["violations"])

    def test_supports_16x9_canvas_and_rejects_zero_primary_amp_and_bare_str_palette(self) -> None:
        ok_16x9 = gate.evaluate_remotion_motion_gate(
            frame=10,
            fps=30,
            canvas_size=(1920.0, 1080.0),
            stage_center_xy=(960.0, 540.0),
            enter_ms=300.0,
            exit_ms=165.0,  # 0.55x matches house-standards.json [0.5, 0.6]
        )
        self.assertTrue(ok_16x9["ok"], msg=f"violations: {ok_16x9['violations']}")

        bad = gate.evaluate_remotion_motion_gate(
            frame=10,
            primary_amplitude=0.0,
            secondary_amplitude=999.0,
            palette_hexes="#" + "005596",  # type: ignore[arg-type]
        )
        self.assertFalse(bad["ok"])
        self.assertIn("SECONDARY_ACTION_AMPLITUDE_EXCEEDED", bad["violations"])
        self.assertIn("LEGACY_FORBIDDEN_BLUE_HEX", bad["violations"])

    def test_rejects_layout_thrash_stagger_solid_drawing_asymmetric_exit_and_rtl_bounce(self) -> None:
        res = gate.evaluate_remotion_motion_gate(
            frame=12,
            animated_properties=("transform", "width", "top"),
            stagger_ms=95.0,
            stagger_item_count=8,
            animation_fill_mode="forwards",
            perspective_px=400.0,
            receding_darkening_ratio=0.45,
            enter_ms=300.0,
            exit_ms=300.0,
            rtl_caption_bounce=0.15,
        )
        for code in (
            "NON_COMPOSITOR_PROPERTY_FORBIDDEN",
            "STAGGER_DELAY_OUT_OF_RANGE",
            "STAGGER_ITEM_CAP_EXCEEDED",
            "STAGGER_FILL_MODE_NOT_BOTH",
            "SOLID_DRAWING_PERSPECTIVE_OUT_OF_RANGE",
            "SOLID_DRAWING_DARKENING_EXCEEDED",
            "ASYMMETRIC_EXIT_RATIO_OUT_OF_RANGE",
            "RTL_CAPTION_BOUNCE_EXCEEDED",
        ):
            self.assertIn(code, res["violations"])

    def test_cli_roundtrip(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(_MODULE_PATH),
                "--spec-json",
                json.dumps({
                    "frame": 30,
                    "fps": 30,
                    "expression": "spring({ frame, fps })",
                    "animated_properties": ["transform", "opacity"],
                    "rog_vram_mib": 3200,
                }),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["time_s"], 1.0)


if __name__ == "__main__":
    unittest.main()
