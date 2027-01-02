# SPDX-License-Identifier: Apache-2.0
"""Unit and E2E tests for src/chaos_cut/procedural_media_eval_loop.py."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from chaos_cut import procedural_media_eval_loop as pm  # noqa: E402


class ProceduralMediaEvalLoopTests(unittest.TestCase):
    def test_code_scene_manifest_is_deterministic_and_blocks_sapphire_on_chaos(self) -> None:
        scene = {
            "fog": {"gain": 0.42, "density": 0.08},
            "sun": {"elevation_deg": 19.5, "intensity": 1.35},
            "post": {"exposure": 1.05, "contrast": 1.1},
            "camera": {"fov_deg": 50.0, "center_x": 540.0, "center_y": 960.0},
            "palette_hex": ["#0F172A", "#1E293B", "#38BDF8"],
        }
        m1 = pm.compile_code_scene_manifest(scene, brand_surface="chaos")
        m2 = pm.compile_code_scene_manifest(scene, brand_surface="chaos")
        self.assertEqual(m1.scene_sha256, m2.scene_sha256)
        self.assertTrue(m1.brand_ok)

        leaked = dict(scene, palette_hex=["#0F172A", "#" + "005596"])
        leaked_m = pm.compile_code_scene_manifest(leaked, brand_surface="chaos")
        self.assertFalse(leaked_m.brand_ok)
        self.assertNotEqual(leaked_m.scene_sha256, m1.scene_sha256)
        self.assertTrue(pm.compile_code_scene_manifest(leaked, brand_surface="automatest").brand_ok)

        for smuggled_hex in (
            "#\u200b005596",
            "#" + "005596FF",
            "#\x07" + "005596",
            "\uff03" + "005596",
            "%23" + "005596",
            "\uff0523" + "005596",
            "#\u034f" + "005596",
            "#" + "005596\ufe0f",
            "005596",
            "# 005596",
            "#" + "005596;",
            "rgb(0,85,150)",
        ):
            smuggled = dict(scene, palette_hex=[smuggled_hex])
            self.assertFalse(pm.compile_code_scene_manifest(smuggled, brand_surface="chaos").brand_ok, smuggled_hex)

        off_center = dict(scene, camera={"fov_deg": 50.0, "center_x": 500.0, "center_y": 960.0})
        self.assertFalse(pm.compile_code_scene_manifest(off_center, brand_surface="chaos").brand_ok)

        with self.assertRaises(ValueError):
            pm.compile_code_scene_manifest(dict(scene, palette_hex="#" + "005596"))
        with self.assertRaises(ValueError):
            pm.compile_code_scene_manifest(dict(scene, fog={"gain": float("nan")}))

    def test_closed_loop_push_angle_curl_converges_monotonically(self) -> None:
        res = pm.run_closed_loop_parameter_tuning(
            {"push": 0.20, "angle": 12.0, "curl": 0.15},
            {"push": 0.75, "angle": 28.0, "curl": 0.62},
            step_gain=0.75,
            max_tries=5,
            tolerance_rmse=0.02,
        )
        self.assertTrue(res["converged"])
        self.assertTrue(res["monotonic"])
        self.assertLessEqual(res["tries"], 5)
        self.assertEqual(res["history"][-1]["rmse"], res["final_rmse"])
        self.assertEqual(res["history"][-1]["params"], res["final_params"])
        self.assertLessEqual(res["history"][-1]["rmse"], 0.02)
        # Huge finite vectors compute RMSE without float overflow
        self.assertAlmostEqual(pm.compute_target_vector_rmse([1e200], [0.0]), 1e200, delta=1e194)
        # Unconverged sub-rounding tolerance must return converged=False
        unconv = pm.run_closed_loop_parameter_tuning(
            {"x": 0.0}, {"x": 1e-6}, step_gain=0.6, max_tries=1, tolerance_rmse=1e-7
        )
        self.assertFalse(unconv["converged"])

        with self.assertRaises(ValueError):
            pm.run_closed_loop_parameter_tuning({"a": 1.0}, {"b": 2.0})
        with self.assertRaises(ValueError):
            pm.run_closed_loop_parameter_tuning({"a": 1.0}, {"a": 2.0}, max_tries=True)  # type: ignore[arg-type]

    def test_blind_2x2_selector_enforces_house_lufs_and_picks_top_blind_mean(self) -> None:
        grid = [
            {"id": "proto_a", "judge_forward": 6.9, "judge_reverse": 7.1, "integrated_lufs": -14.0, "true_peak_dbtp": -1.8},
            {"id": "proto_b", "judge_forward": 7.9, "judge_reverse": 7.9, "integrated_lufs": -14.02, "true_peak_dbtp": -1.7},
            {"id": "proto_c", "judge_forward": 9.2, "judge_reverse": 9.1, "integrated_lufs": -11.5, "true_peak_dbtp": -0.5},
            {"id": "proto_d", "judge_forward": 7.2, "judge_reverse": 7.0, "integrated_lufs": -13.95, "true_peak_dbtp": -2.0},
        ]
        out = pm.select_blind_2x2_prototype(grid)
        self.assertTrue(out["ok"])
        self.assertEqual(out["winner"], "proto_b")
        self.assertIn("proto_c", out["rejected"])

        dup_grid = [dict(grid[0]), dict(grid[0]), dict(grid[2]), dict(grid[3])]
        with self.assertRaises(ValueError):
            pm.select_blind_2x2_prototype(dup_grid)

        all_bad = [dict(item, integrated_lufs=-10.0) for item in grid]
        out_bad = pm.select_blind_2x2_prototype(all_bad)
        self.assertFalse(out_bad["ok"])
        self.assertIsNone(out_bad["winner"])

        # Missing audio metrics fail closed (never default to passing -14.0 LUFS)
        unmeasured_grid = [
            {"id": "unmeasured", "judge_forward": 9.9, "judge_reverse": 9.9},
            grid[0],
            grid[1],
            grid[3],
        ]
        out_unm = pm.select_blind_2x2_prototype(unmeasured_grid)
        self.assertTrue(out_unm["ok"])
        self.assertIn("unmeasured", out_unm["rejected"])
        self.assertEqual(out_unm["winner"], "proto_b")

        # Large finite scores do not overflow mean calculation
        big_grid = [
            {"id": f"big_{i}", "judge_forward": 1e308, "judge_reverse": 1e308, "integrated_lufs": -14.0, "true_peak_dbtp": -1.8}
            for i in range(4)
        ]
        self.assertTrue(pm.select_blind_2x2_prototype(big_grid)["ok"])

    def test_e2e_tune_compile_and_blind_select_journey(self) -> None:
        tuned = pm.run_closed_loop_parameter_tuning(
            {"gain": 0.1, "density": 0.01, "exposure": 0.6},
            {"gain": 0.45, "density": 0.07, "exposure": 1.15},
            step_gain=0.8,
            max_tries=6,
            tolerance_rmse=0.01,
        )
        self.assertTrue(tuned["converged"])
        best_params = tuned["history"][-1]["params"]
        manifest = pm.compile_code_scene_manifest(
            {
                "fog": {"gain": best_params["gain"], "density": best_params["density"]},
                "post": {"exposure": best_params["exposure"], "contrast": 1.08},
                "camera": {"fov_deg": 48.0, "center_x": 540.0, "center_y": 960.0},
                "palette_hex": ["#0F172A", "#E2E8F0"],
            },
            brand_surface="chaos",
        )
        self.assertTrue(manifest.brand_ok)
        grid = [
            {"id": f"var_{i}", "judge_forward": 7.0 + i * 0.4, "judge_reverse": 7.1 + i * 0.4, "integrated_lufs": -14.0, "true_peak_dbtp": -1.7}
            for i in range(4)
        ]
        choice = pm.select_blind_2x2_prototype(grid, seed=manifest.scene_sha256[:16])
        self.assertTrue(choice["ok"])
        self.assertEqual(choice["winner"], "var_3")


if __name__ == "__main__":
    unittest.main()
