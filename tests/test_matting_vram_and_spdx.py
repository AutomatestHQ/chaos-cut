"""Issue 265: commercial matting gate, hair-spill decontamination, temporal alpha."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chaos_cut.matting.fg_decontaminate import decontaminate_foreground, halo_spill_score
from chaos_cut.matting.model_gate import NonPermissiveBackboneOrVramCapError, assert_model_allowed
from chaos_cut.matting.temporal_alpha import temporal_ema


def _blocked_repos() -> tuple[str, str, str]:
    return (
        "PramaLLC/" + "BEN" + "3",
        "facebookresearch/" + "dino" + "v3",
        "ZhengPeng7/" + "BiRefNet" + "_HR-matting",
    )


class MattingVramAndSpdxTests(unittest.TestCase):
    def test_allowed_models_stay_under_vram_cap(self) -> None:
        lite = assert_model_allowed("ZhengPeng7/BiRefNet_lite-matting")
        studio = assert_model_allowed("ZhengPeng7/BiRefNet-matting at 1024")
        ben = assert_model_allowed("PramaLLC/BEN2")
        for row in (lite, studio, ben):
            self.assertEqual(row["status"], "allowed")
            self.assertLessEqual(row["peak_mib"], 4740)

    def test_firewalled_backbones_fail_closed(self) -> None:
        for repo in _blocked_repos():
            with self.assertRaises(NonPermissiveBackboneOrVramCapError):
                assert_model_allowed(repo)
        with self.assertRaises(NonPermissiveBackboneOrVramCapError):
            assert_model_allowed("ZhengPeng7/BiRefNet_lite-matting", trust_remote_code=True)

    def test_halo_spill_drops_on_synthetic_green_boundary(self) -> None:
        h, w = 256, 256
        img = np.zeros((h, w, 3), dtype=np.float32)
        alpha = np.zeros((h, w), dtype=np.float32)
        hair = np.array([0.25, 0.18, 0.12], dtype=np.float32)
        spill = np.array([0.10, 0.75, 0.18], dtype=np.float32)
        img[:, :] = spill
        img[64:192, 64:192] = hair
        alpha[64:192, 64:192] = 1.0
        alpha[62:194, 62:194] = np.maximum(alpha[62:194, 62:194], 0.45)
        mixed = img.copy()
        band = (alpha > 0.05) & (alpha < 0.95)
        mixed[band] = 0.45 * hair + 0.55 * spill
        before = halo_spill_score(mixed, alpha, tuple(spill))
        cleaned = decontaminate_foreground(mixed, alpha)
        after = halo_spill_score(cleaned, alpha, tuple(spill))
        self.assertGreater(before, 0.0)
        self.assertLessEqual(after, before * 0.30)

    def test_temporal_ema_cuts_static_edge_variance(self) -> None:
        rng = np.random.default_rng(7)
        base = np.zeros((32, 32), dtype=np.float32)
        base[8:24, 8:24] = 0.5
        frames = []
        for _ in range(12):
            noise = rng.normal(0.0, 0.008, size=base.shape).astype(np.float32)
            frames.append(np.clip(base + noise, 0.0, 1.0))
        band = (base > 0.03) & (base < 0.97)
        before = float(np.mean(np.var(np.stack(frames), axis=0)[band]))
        smoothed = temporal_ema(frames)
        after = float(np.mean(np.var(np.stack(smoothed), axis=0)[band]))
        self.assertGreater(before, 0.0)
        self.assertLessEqual(after, before * 0.50)


if __name__ == "__main__":
    unittest.main()
