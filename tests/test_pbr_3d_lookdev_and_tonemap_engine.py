# SPDX-License-Identifier: Apache-2.0
"""Unit tests for pbr_3d_lookdev_and_tonemap_engine."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

_MOD = Path(__file__).resolve().parents[1] / "shared/scripts/pbr_3d_lookdev_and_tonemap_engine.py"
_SPEC = importlib.util.spec_from_file_location("pbr_3d_lookdev_and_tonemap_engine", _MOD)
assert _SPEC and _SPEC.loader
eng = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(eng)


class _SubInt(int):
    pass


class _SubFloat(float):
    pass


class TestPbr3dLookdevAndTonemapEngine(unittest.TestCase):
    def test_twelve_primitives_present_in_order(self) -> None:
        self.assertEqual(
            eng.PBR_PRIMITIVES,
            (
                "procedural_noise",
                "normal_mapping",
                "roughness_mapping",
                "ambient_occlusion",
                "soft_directional_shadows",
                "subsurface_scattering",
                "planar_reflections",
                "water_caustics",
                "fresnel_effect",
                "volumetric_fog",
                "emissive_bloom",
                "aces_and_agx_tone_mapping",
            ),
        )

    def test_compiles_valid_mobile_and_desktop_configs(self) -> None:
        mobile = eng.compile_threejs_lookdev_config({
            "tone_mapper": "AgX",
            "mobile_budget": True,
            "roughness": 0.01,
            "planar_reflections": 1,
            "water_caustics": True,
            "bloom_pulse_hz": 2.5,
            "map_colorspaces": {"normalMap": "NoColorSpace", "roughnessMap": "NoColorSpace", "map": "SRGBColorSpace"},
        })
        self.assertEqual(mobile["roughness"], 0.045)
        self.assertEqual(mobile["planar_res_scale"], 0.5)
        self.assertEqual(mobile["water_caustics_pass"], "dual_scroll_voronoi_gerstner")
        self.assertEqual(mobile["agx_ev_range"], [-12.47393, 4.026069])
        self.assertEqual(mobile["fog_mode"], "analytical_exp_height")

        desktop = eng.compile_threejs_lookdev_config({
            "tone_mapper": "ACESFilmic",
            "planar_reflections": 2,
            "bloom_pulse_hz": -0.0,
            "roughness": -0.0,
        })
        self.assertEqual(desktop["spdx_license"], "Apache-2.0")
        self.assertIsNone(desktop["agx_ev_range"])
        self.assertEqual(desktop["planar_res_scale"], 1.0)
        self.assertEqual(desktop["water_caustics_pass"], "disabled")
        self.assertEqual(desktop["fog_mode"], "volumetric_beer_lambert")
        self.assertEqual(desktop["bloom_pulse_hz"], 0.0)
        self.assertEqual(desktop["roughness"], 0.0)
        neutral = eng.compile_threejs_lookdev_config({"tone_mapper": "KhronosPBRNeutral", "bloom_pulse_hz": 3.0})
        self.assertIsNone(neutral["agx_ev_range"])
        self.assertEqual(neutral["bloom_pulse_hz"], 3.0)

    def test_rejects_bad_colorspace_aliases_and_inputs(self) -> None:
        for slot in (
            "normalMap",
            "roughnessMap",
            "aoMap",
            "metalnessMap",
            "normal",
            "normalTexture",
            "normal_map",
            "roughness_map",
            "ao_map",
            "occlusionTexture",
            "metalness_map",
            "metallicRoughnessTexture",
            "orm",
            "ormMap",
            "orm_map",
            "normal-map",
        ):
            with self.subTest(linear=slot), self.assertRaisesRegex(
                ValueError, f"INVALID_LINEAR_MAP_COLORSPACE:{slot}"
            ):
                eng.verify_material_colorspaces({slot: "SRGBColorSpace"})
        for slot in ("map", "emissiveMap", "baseColorTexture", "base_color", "emissiveTexture", "emissive_map"):
            with self.subTest(srgb=slot), self.assertRaisesRegex(
                ValueError, f"INVALID_SRGB_MAP_COLORSPACE:{slot}"
            ):
                eng.verify_material_colorspaces({slot: "NoColorSpace"})
        verified = eng.verify_material_colorspaces({
            "metalnessMap": "NoColorSpace",
            "metallicRoughnessTexture": "NoColorSpace",
        })
        self.assertEqual(len(verified), 2)
        for dup in (
            {"normalMap": "NoColorSpace", "normal": "NoColorSpace"},
            {"normalMap": "NoColorSpace", "normal_map": "NoColorSpace"},
            {"normalMap": "NoColorSpace", " normalMap ": "NoColorSpace"},
        ):
            with self.subTest(dup=dup), self.assertRaisesRegex(ValueError, "DUPLICATE_MAP_COLORSPACE"):
                eng.verify_material_colorspaces(dup)
        with self.assertRaisesRegex(ValueError, "INVALID_MAP_COLORSPACES"):
            eng.verify_material_colorspaces(["normalMap"])  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "INVALID_MAP_NAME"):
            eng.verify_material_colorspaces({"": "NoColorSpace"})
        with self.assertRaisesRegex(ValueError, "INVALID_MAP_COLORSPACE:normalMap"):
            eng.verify_material_colorspaces({"normalMap": "NoColorSpace\u200b"})

    def test_enforces_wcag_bloom_planar_and_numeric_guards(self) -> None:
        with self.assertRaisesRegex(ValueError, "INVALID_SPEC"):
            eng.compile_threejs_lookdev_config([])  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "UNSUPPORTED_TONE_MAPPER"):
            eng.compile_threejs_lookdev_config({"tone_mapper": "Reinhard"})
        with self.assertRaisesRegex(ValueError, "INVALID_MOBILE_BUDGET"):
            eng.compile_threejs_lookdev_config({"mobile_budget": "false"})
        with self.assertRaisesRegex(ValueError, "INVALID_WATER_CAUSTICS"):
            eng.compile_threejs_lookdev_config({"water_caustics": 1})
        for over_hz in (3.0001, 3.2):
            with self.assertRaisesRegex(ValueError, "WCAG_BLOOM_EXCEEDED"):
                eng.compile_threejs_lookdev_config({"bloom_pulse_hz": over_hz})
        for bad_hz in (float("nan"), float("inf"), float("-inf"), -0.5, True, "1.0", 10**400, _SubInt(1), _SubFloat(0.5)):
            with self.subTest(bad_hz=bad_hz), self.assertRaisesRegex(ValueError, "INVALID_BLOOM_HZ"):
                eng.compile_threejs_lookdev_config({"bloom_pulse_hz": bad_hz})
        with self.assertRaisesRegex(ValueError, "PLANAR_REFLECTION_BUDGET_EXCEEDED"):
            eng.compile_threejs_lookdev_config({"mobile_budget": True, "planar_reflections": 2})
        with self.assertRaisesRegex(ValueError, "PLANAR_REFLECTION_NEGATIVE"):
            eng.compile_threejs_lookdev_config({"planar_reflections": -1})
        for bad_p in (True, 1.0, "1", _SubInt(1)):
            with self.subTest(bad_p=bad_p), self.assertRaisesRegex(ValueError, "INVALID_PLANAR_REFLECTIONS"):
                eng.compile_threejs_lookdev_config({"planar_reflections": bad_p})
        for bad_r in (-0.1, 1.1, float("nan"), float("inf"), False, "0.5", 10**400, _SubFloat(0.5)):
            with self.subTest(bad_r=bad_r), self.assertRaisesRegex(ValueError, "ROUGHNESS_OUT_OF_RANGE"):
                eng.compile_threejs_lookdev_config({"roughness": bad_r})
        for ok_r in (0.0, 0.045, 1.0):
            self.assertEqual(eng.compile_threejs_lookdev_config({"roughness": ok_r})["roughness"], ok_r)

    def test_spdx_firewall_blocks_copyleft_and_bypasses(self) -> None:
        for lic in (
            "GPL-3.0-or-later",
            "GPL-3",
            "GPLv3",
            "GPL+",
            "GPL_ONLY",
            "MIT,GPL-3.0",
            "MIT OR GPL-3.0-only",
            "LGPL-2.1",
            "AGPL-3.0",
            "CC-BY-SA-4.0",
            "CC-BY-NC-4.0",
            "CC-BY-4.0-SA",
            "CC-BY-4.0-NC",
            "CC-BY-3.0-NC-SA",
            "CC-BY-4.0-ND-SA",
            "MIT OR CC-BY-4.0-SA",
            "CC-BY-NCND-4.0",
            "CC-BY-NCSA-4.0",
            "CC-BY-4.0-NCND",
            "CC-BY-4.0-NCSA",
            "CC-BY-ND-4.0-SA",
            "CC-BY-ND-4.0-NC",
            "CC  BY  SA",
            "CC--BY--SA",
            "MIT OR CC-BY-SA4.0",
            "MIT OR CC-BY-NC4.0",
            "GPL\u20113.0",
            "\uff27\uff30\uff2c-3.0",
            "BLENDER_DERIVATIVE_PROVENANCE_TAINT",
            "BLENDER_DERIVATIVE_TAINT",
            "BLENDER_PROVENANCE_TAINT",
            "UE_CUSTOM_EULA",
            "materialmaker.org",
            "material-maker.org",
        ):
            with self.subTest(blocked=lic), self.assertRaisesRegex(ValueError, "SPDX_FIREWALL_BLOCKED"):
                eng.compile_threejs_lookdev_config({"spdx_license": lic})
        for empty_lic in ("", None, "Apache\u200b-2.0"):
            with self.assertRaisesRegex(ValueError, "SPDX_LICENSE_REQUIRED"):
                eng.compile_threejs_lookdev_config({"spdx_license": empty_lic})
        with self.assertRaisesRegex(ValueError, "SPDX_LICENSE_INVALID"):
            eng.compile_threejs_lookdev_config({"spdx_license": "G\u0420L-3.0"})
        for ok_lic in (
            "Apache-2.0",
            "MIT",
            "BSD-3-Clause",
            "CC0-1.0",
            "CC-BY-4.0",
            "CC-BY-ND-4.0",
            "CC-BY-4.0-SAFE",
            "MPL-2.0",
            "ISC",
            "Unlicense",
            "0BSD",
            "Zlib",
        ):
            with self.subTest(allowed=ok_lic):
                self.assertEqual(
                    eng.compile_threejs_lookdev_config({"spdx_license": ok_lic})["spdx_license"],
                    ok_lic,
                )

    def test_preview_card_csp_safe_and_caliber_v2(self) -> None:
        with self.assertRaisesRegex(ValueError, "INVALID_CONFIG"):
            eng.render_lookdev_preview_card_html("bad")  # type: ignore[arg-type]
        card = eng.render_lookdev_preview_card_html({
            "tone_mapper": "<script>\"'\u202e",
            "fog_mode": "analytical",
            "bloom_pulse_hz": 1.0,
        })
        self.assertNotIn("<script>", card)
        self.assertNotIn("\u202e", card)
        self.assertIn("&lt;script&gt;&quot;&#x27;", card)
        self.assertNotIn("#00" + "5596", card)
        self.assertNotIn("#F2" + "F7FC", card)


if __name__ == "__main__":
    unittest.main()
