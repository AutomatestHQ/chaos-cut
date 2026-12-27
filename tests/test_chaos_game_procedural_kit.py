#!/usr/bin/env python3
"""Unit tests for chaos_game_procedural_kit.py."""
from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import chaos_game_procedural_kit as kit


class TestChaosGameProceduralKit(unittest.TestCase):
    def test_seed_determinism(self) -> None:
        a = kit.fbm_3d(1.2, 3.4, 5.6, seed=42, octaves=4)
        b = kit.fbm_3d(1.2, 3.4, 5.6, seed=42, octaves=4)
        c = kit.fbm_3d(1.2, 3.4, 5.6, seed=99, octaves=4)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertTrue(0.0 <= kit.cellular_2d(0.4, 0.7, seed=7) <= 1.0)
        for bad_oct in (0, -2, False, 1.5, kit.MAX_FBM_OCTAVES + 1, 10**6):
            with self.assertRaises(ValueError):
                kit.fbm_3d(1.0, 2.0, 3.0, seed=7, octaves=bad_oct)  # type: ignore[arg-type]
        self.assertTrue(0.0 <= kit.fbm_3d(1.2, 3.4, 5.6, seed=42, octaves=kit.MAX_FBM_OCTAVES) <= 1.0)
        # Early break when x * freq overflows float64 on higher octaves
        overflow_fbm = kit.fbm_3d(1e308, 0.0, 0.0, seed=7, octaves=4)
        self.assertTrue(math.isfinite(overflow_fbm) and 0.0 <= overflow_fbm <= 1.0)
        # Boundary int strictly below float64 overflow midpoint must not overflow on cx + 1
        for edge_int in (2**1024 - 2**970 - 1, -(2**1024 - 2**970 - 1)):
            c_edge = kit.cellular_2d(edge_int, 0.0, seed=7)
            self.assertTrue(math.isfinite(c_edge) and 0.0 <= c_edge <= 1.0)
        for bad_coord in (float("nan"), float("inf"), float("-inf"), 10**400, True):
            with self.assertRaises(ValueError):
                kit.value_noise_3d(bad_coord, 1.0, 2.0, seed=7)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                kit.fbm_3d(bad_coord, 1.0, 2.0, seed=7, octaves=3)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                kit.cellular_2d(bad_coord, 1.0, seed=7)  # type: ignore[arg-type]
        for bad_seed in (True, 1.5, "7"):
            with self.assertRaises(ValueError):
                kit.value_noise_3d(1.0, 2.0, 3.0, seed=bad_seed)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                kit.fbm_3d(1.0, 2.0, 3.0, seed=bad_seed)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                kit.cellular_2d(1.0, 2.0, seed=bad_seed)  # type: ignore[arg-type]

    def test_voxel_face_culling_and_ao_bounds(self) -> None:
        # Two adjacent voxels share 1 internal face -> 10 exposed faces total.
        quads = kit.mesh_voxels_with_ao({(0, 0, 0), (1, 0, 0)})
        self.assertEqual(len(quads), 10)
        for q in quads:
            self.assertEqual(len(q.ao), 4)
            self.assertTrue(all(0 <= v <= 3 for v in q.ao))

    def test_vertex_cache_acmr(self) -> None:
        # 4-tri strip over 6 verts -> 6 misses -> ACMR = 1.5, ATVR = 1.0.
        indices = [0, 1, 2, 1, 3, 2, 2, 3, 4, 3, 5, 4]
        score = kit.score_vertex_cache(indices, cache_size=32)
        self.assertLessEqual(score["acmr"], 1.5)
        self.assertGreaterEqual(score["atvr"], 1.0)
        for bad_idx, bad_cs in (
            ([0, 1, 2], 0),
            ([0, 1, 2], -5),
            ([0, 1, 2], False),
            ([True, 0, 1], 32),
            ([0.5, 1.5, 2.5], 32),
            ([-1, 0, 1], 32),
        ):
            with self.assertRaises(ValueError):
                kit.score_vertex_cache(bad_idx, cache_size=bad_cs)  # type: ignore[arg-type]

    def test_rejects_cc_by_sa_sdf_tile(self) -> None:
        tile = kit.generate_cc0_sdf_tile(8, spdx="CC0-1.0")
        self.assertEqual(len(tile), 8)
        for bad_args in (
            (8, "CC-BY-SA-4.0", 0.35),
            (8, None, 0.35),
            (True, "CC0-1.0", 0.35),
            (8, "CC0-1.0", float("nan")),
            (8, "CC0-1.0", float("inf")),
            (8, "CC0-1.0", 10**400),
        ):
            with self.assertRaises(ValueError):
                kit.generate_cc0_sdf_tile(*bad_args)  # type: ignore[arg-type]

    def test_two_bone_ik_nan_safe(self) -> None:
        hip, knee = kit.solve_two_bone_ik(0.0, 1.0, 1.0)
        self.assertEqual((hip, knee), (0.0, 0.0))
        hip2, knee2 = kit.solve_two_bone_ik(1.0, 1.0, 10.0)
        self.assertFalse(math.isnan(hip2) or math.isnan(knee2))
        self.assertEqual(kit.solve_two_bone_ik(float("nan"), 1.0, 1.0), (0.0, 0.0))
        self.assertEqual(kit.solve_two_bone_ik(True, 1.0, 1.0), (0.0, 0.0))  # type: ignore[arg-type]
        hip3, knee3 = kit.solve_two_bone_ik(1e200, 1e200, 1e200)
        self.assertTrue(math.isfinite(hip3) and math.isfinite(knee3))
        self.assertEqual(kit.solve_two_bone_ik(1e200, 1e-200, 1e200), (0.0, 0.0))
        self.assertEqual(kit.solve_two_bone_ik(1e-200, 1e200, 1e200), (0.0, 0.0))
        self.assertEqual(kit.solve_two_bone_ik(10**400, 1.0, 1.0), (0.0, 0.0))
        self.assertEqual(kit.solve_two_bone_ik(1.0, 10**400, 1.0), (0.0, 0.0))
        self.assertEqual(kit.solve_two_bone_ik(1.0, 1.0, 10**400), (0.0, 0.0))

    def test_pse_vfx_clamp(self) -> None:
        ok = kit.compile_pse_safe_vfx(2.5, particle_count=256)
        self.assertTrue(ok["wcag_231_safe"])
        for bad_hz, bad_n in (
            (3.5, 256),
            (float("nan"), 256),
            (10**400, 256),
            (True, 256),
            (1.0, True),
            (1.0, 10.7),
            (1.0, 0),
            (1.0, 2049),
        ):
            with self.assertRaises(ValueError):
                kit.compile_pse_safe_vfx(bad_hz, particle_count=bad_n)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
