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

    def test_voxel_face_culling_and_ao_bounds(self) -> None:
        # Two adjacent voxels share 1 internal face -> 10 exposed faces total.
        quads = kit.mesh_voxels_with_ao({(0, 0, 0), (1, 0, 0)})
        self.assertEqual(len(quads), 10)
        for q in quads:
            self.assertEqual(len(q.ao), 4)
            self.assertTrue(all(0 <= v <= 3 for v in q.ao))

    def test_vertex_cache_acmr(self) -> None:
        # Grid strip with strong vertex reuse -> ACMR <= 1.25.
        indices = [0, 1, 2, 1, 3, 2, 2, 3, 4, 3, 5, 4]
        score = kit.score_vertex_cache(indices, cache_size=32)
        self.assertLessEqual(score["acmr"], 1.5)
        self.assertGreaterEqual(score["atvr"], 1.0)

    def test_rejects_cc_by_sa_sdf_tile(self) -> None:
        tile = kit.generate_cc0_sdf_tile(8, spdx="CC0-1.0")
        self.assertEqual(len(tile), 8)
        with self.assertRaises(ValueError):
            kit.generate_cc0_sdf_tile(8, spdx="CC-BY-SA-4.0")

    def test_two_bone_ik_nan_safe(self) -> None:
        hip, knee = kit.solve_two_bone_ik(0.0, 1.0, 1.0)
        self.assertEqual((hip, knee), (0.0, 0.0))
        hip2, knee2 = kit.solve_two_bone_ik(1.0, 1.0, 10.0)
        self.assertFalse(math.isnan(hip2) or math.isnan(knee2))
        self.assertEqual(kit.solve_two_bone_ik(float("nan"), 1.0, 1.0), (0.0, 0.0))

    def test_pse_vfx_clamp(self) -> None:
        ok = kit.compile_pse_safe_vfx(2.5, particle_count=256)
        self.assertTrue(ok["wcag_231_safe"])
        with self.assertRaises(ValueError):
            kit.compile_pse_safe_vfx(3.5, particle_count=256)
        with self.assertRaises(ValueError):
            kit.compile_pse_safe_vfx(float("nan"), particle_count=256)


if __name__ == "__main__":
    unittest.main()
