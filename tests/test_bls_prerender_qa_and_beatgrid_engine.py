# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ChaosCut 4-frame pre-render QA linter, ducking, and plate adapter."""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

MOD_PATH = pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts" / "bls_prerender_qa_and_beatgrid_engine.py"
SPEC = importlib.util.spec_from_file_location("bls_prerender_qa_and_beatgrid_engine", MOD_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)


class BlsPreRenderQaAndBeatGridTests(unittest.TestCase):
    def test_clean_frame_passes_zero_findings(self) -> None:
        linter = MOD.FourFramePreRenderLinter()
        f0 = linter.inspect_frame(0, [MOD.LayerBox("title", 120, 360, 400, 120, opacity=0.5)], vram_mib=2400)
        self.assertEqual(f0, [])

    def test_invalid_fps_knee_and_nan_contrast_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MOD.FourFramePreRenderLinter(fps=0.0)
        with self.assertRaises(ValueError):
            MOD.FourFramePreRenderLinter(fps=float("nan"))
        with self.assertRaises(ValueError):
            MOD.smoothstep_duck_gain_db(-30.0, knee_db=0.0)
        with self.assertRaises(ValueError):
            MOD.smoothstep_duck_gain_db(-30.0, knee_db=-2.0)
        with self.assertRaises(ValueError):
            MOD.smoothstep_duck_gain_db(float("nan"))
        linter = MOD.FourFramePreRenderLinter()
        nan_res = linter.inspect_frame(0, [MOD.LayerBox("cap", 200, 500, 300, 100, contrast_ratio=float("nan"))])
        self.assertEqual(nan_res, ["f0:NonFinite:cap"])

    def test_safe_zone_cut_and_outside_detected(self) -> None:
        linter = MOD.FourFramePreRenderLinter()
        res = linter.inspect_frame(0, [MOD.LayerBox("badge", 10, 300, 100, 80), MOD.LayerBox("off", -5, 300, 50, 50)])
        self.assertTrue(any("Cut:badge" in x for x in res))
        self.assertTrue(any("Outside:off" in x for x in res))

    def test_overlap_and_low_contrast_detected(self) -> None:
        linter = MOD.FourFramePreRenderLinter()
        a = MOD.LayerBox("cap", 200, 500, 300, 100, contrast_ratio=2.2, font_pt=18.0)
        b = MOD.LayerBox("avatar", 250, 520, 200, 200)
        res = linter.inspect_frame(0, [a, b])
        self.assertTrue(any("Overlap:cap+avatar" in x for x in res))
        self.assertTrue(any("ContrastLow:cap" in x for x in res))

    def test_teleport_popin_and_jiggle_detected(self) -> None:
        linter = MOD.FourFramePreRenderLinter(fps=30.0)
        linter.inspect_frame(0, [MOD.LayerBox("card", 200.0, 400.0, 200, 100, opacity=1.0)])
        linter.inspect_frame(1, [MOD.LayerBox("card", 202.0, 400.0, 200, 100, opacity=1.0)])
        res2 = linter.inspect_frame(
            2,
            [
                MOD.LayerBox("card", 200.0, 400.0, 200, 100, opacity=1.0),
                MOD.LayerBox("pop", 500, 700, 100, 80, opacity=1.0),
            ],
        )
        self.assertTrue(any("Jiggle:card" in x for x in res2))
        self.assertTrue(any("PopIn:pop" in x for x in res2))
        res3 = linter.inspect_frame(3, [MOD.LayerBox("card", 650.0, 900.0, 200, 100, opacity=1.0)])
        self.assertTrue(any("Teleport:card" in x for x in res3))

    def test_vram_ceiling_defaults_from_house_standards(self) -> None:
        linter = MOD.FourFramePreRenderLinter()
        self.assertEqual(linter.max_vram_mib, 4740)
        res = linter.inspect_frame(0, [], vram_mib=4900)
        self.assertEqual(res, ["f0:GpuCapExceeded:4900>4740"])

    def test_smoothstep_vocal_pocket_ducking(self) -> None:
        self.assertEqual(MOD.smoothstep_duck_gain_db(-50.0), 0.0)
        self.assertEqual(MOD.smoothstep_duck_gain_db(-20.0), -4.5)
        mid = MOD.smoothstep_duck_gain_db(-32.0)
        self.assertAlmostEqual(mid, -2.25, places=3)

    def test_hot_param_still_digest_determinism(self) -> None:
        d1 = MOD.compute_still_preview_digest("celadon", 57, {"rim": 0.8, "ior": 1.52})
        d2 = MOD.compute_still_preview_digest("celadon", 57, {"ior": 1.52, "rim": 0.8})
        self.assertEqual(d1, d2)

    def test_hybrid_laptop_and_moving_instance_plate_adapter(self) -> None:
        static_plan = MOD.build_sandboxed_bloodshot_plate_plan(
            "/opt/bloodshot/celadon", "/tmp/f57.png", frame_number=57, params={"ior": "1.52"}
        )
        self.assertEqual(static_plan["env"]["BLOODSHOT_TRACE"], "vulkan")
        self.assertEqual(static_plan["env"]["VK_LOADER_DRIVERS_SELECT"], "*nvidia*")
        moving_plan = MOD.build_sandboxed_bloodshot_plate_plan(
            "/opt/bloodshot/gear", "/tmp/f10.png", frame_number=10, params={}, has_moving_instances=True
        )
        self.assertEqual(moving_plan["env"]["BLOODSHOT_TRACE"], "cpu")
        self.assertIn("file,pipe", moving_plan["ffmpeg_import_prefix"])
        with self.assertRaises(ValueError):
            MOD.build_sandboxed_bloodshot_plate_plan("/opt/bloodshot/gear", "/tmp/f.png", frame_number=-1, params={})


if __name__ == "__main__":
    unittest.main()
