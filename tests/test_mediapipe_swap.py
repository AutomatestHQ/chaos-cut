#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for Apache-2.0 CPU MediaPipe drop-in swap, SO(2) 2.2x crop, feathered jaw paste-back & 38% residual."""

from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import mediapipe_insightface_swap as mp_swap  # noqa: E402


def _synthetic_478_face(cx: float = 540.0, cy: float = 620.0, radius: float = 110.0, tilt_deg: float = 7.5) -> np.ndarray:
    rng = np.random.default_rng(42)
    angles = np.linspace(0.0, 2.0 * math.pi, 478, endpoint=False)
    radii = radius * (0.55 + 0.45 * rng.random(478))
    pts = np.zeros((478, 3), dtype=np.float32)
    pts[:, 0] = cx + radii * np.cos(angles)
    pts[:, 1] = cy + radii * np.sin(angles)
    pts[:, 2] = 0.0

    rad = math.radians(tilt_deg)
    c, s = math.cos(rad), math.sin(rad)

    def _rot(dx: float, dy: float) -> tuple[float, float]:
        return cx + c * dx - s * dy, cy + s * dx + c * dy

    pts[10, :2] = _rot(0.0, -radius)
    pts[152, :2] = _rot(0.0, radius)
    pts[468, :2] = _rot(-0.38 * radius, -0.22 * radius)
    pts[473, :2] = _rot(0.38 * radius, -0.22 * radius)
    pts[1, :2] = _rot(0.0, 0.05 * radius)
    pts[61, :2] = _rot(-0.30 * radius, 0.42 * radius)
    pts[291, :2] = _rot(0.30 * radius, 0.42 * radius)
    return pts


class TestMediaPipeSwap(unittest.TestCase):
    def test_478_to_5_and_106_projection_and_drop_in_face_analysis(self) -> None:
        pts478 = _synthetic_478_face()
        dummy_img = np.zeros((1280, 1080, 3), dtype=np.uint8)
        app = mp_swap.MediaPipeFaceAnalysisDIY(landmark_provider=lambda _img: [pts478])
        app.prepare(ctx_id=0)
        self.assertEqual(app.ctx_id, -1, "MediaPipe must remain pinned to CPU (0 MB GPU VRAM)")

        faces = app.get(dummy_img)
        self.assertEqual(len(faces), 1)
        face = faces[0]
        self.assertEqual(face.kps.shape, (5, 2))
        self.assertEqual(face.landmark_2d_106.shape, (106, 2))
        self.assertEqual(face["bbox"].shape, (5,))
        self.assertLess(face.bbox[1], pts478[10, 1])

    def test_so2_similarity_2_2x_crop_and_feathered_jaw_pasteback_roundtrip(self) -> None:
        pts478 = _synthetic_478_face(cx=320.0, cy=300.0, radius=85.0, tilt_deg=9.0)
        info = mp_swap.estimate_so2_similarity_crop(pts478, crop_size=256, expansion=2.2)
        self.assertAlmostEqual(info["detSO2"], 1.0, places=6)
        self.assertAlmostEqual(info["expansion"], 2.2, places=6)

        m_fwd = np.vstack([info["M_src_to_crop"], [0.0, 0.0, 1.0]])
        m_inv = np.vstack([info["M_crop_to_src"], [0.0, 0.0, 1.0]])
        np.testing.assert_allclose(m_fwd @ m_inv, np.eye(3), atol=1e-6)

        ys, xs = np.meshgrid(np.linspace(0.1, 0.9, 600, dtype=np.float32), np.linspace(0.1, 0.9, 640, dtype=np.float32), indexing="ij")
        frame = np.stack([xs, ys, 0.5 * (xs + ys)], axis=-1)
        crop = mp_swap.warp_face_crop_so2(frame, info)
        self.assertEqual(crop.shape, (256, 256, 3))
        restored = mp_swap.feathered_jaw_pasteback(frame, crop, info)
        self.assertEqual(restored.shape, frame.shape)
        self.assertLess(float(np.max(np.abs(restored - frame))), 0.015)

    def test_38_percent_dc_preserving_highpass_mouth_residual_protects_eyes_and_dc(self) -> None:
        rng = np.random.default_rng(7)
        base = np.full((256, 256, 3), 0.45, dtype=np.float32)
        fine_detail = 0.05 * rng.standard_normal((256, 256, 3)).astype(np.float32)
        sr = np.clip(base + 0.18 + fine_detail, 0.0, 1.0)

        out = mp_swap.apply_dc_preserving_highpass_mouth_residual(base, sr, blend_weight=0.38, sigma_px=1.6, clamp_abs=0.06)
        self.assertEqual(out.shape, base.shape)

        np.testing.assert_allclose(out[:110, :, :], base[:110, :, :], atol=1e-7)

        mouth_patch_out = out[155:210, 95:160, :]
        mouth_patch_base = base[155:210, 95:160, :]
        self.assertGreater(float(np.std(mouth_patch_out - mouth_patch_base)), 0.002)
        self.assertLess(abs(float(np.mean(mouth_patch_out) - np.mean(mouth_patch_base))), 1e-3)


if __name__ == "__main__":
    unittest.main()
