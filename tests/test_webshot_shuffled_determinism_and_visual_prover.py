# SPDX-License-Identifier: Apache-2.0
"""Unit tests for webshot_shuffled_determinism_and_visual_prover (OPF-CUT-E1)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import webshot_shuffled_determinism_and_visual_prover as prover  # noqa: E402


def _good_probe(idx: int, _pass: int) -> prover.FrameProbe:
    return prover.FrameProbe(
        frame_index=idx,
        digest=prover.frame_digest(f"frame-{idx}"),
        media_ready=True,
        fg_rgb=(255, 255, 255),
        bg_rgb=(15, 23, 42),
        clause_visible_frames=14,
        bbox=(120.0, 400.0, 960.0, 1500.0),
        companion_x_max=720.0,
        webgl_black_frame=False,
        cut_text=False,
    )


class TestWebShotShuffledDeterminismAndVisualProver(unittest.TestCase):
    def test_two_pass_determinism_passes_for_pure_render(self) -> None:
        res = prover.verify_two_pass_determinism([0, 10, 20, 30], _good_probe)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mismatches"], [])

    def test_two_pass_determinism_flags_unready_media_and_drift(self) -> None:
        def flaky(idx: int, pass_no: int) -> prover.FrameProbe:
            p = _good_probe(idx, pass_no)
            if idx == 10 and pass_no == 2:
                return prover.FrameProbe(**{**p.__dict__, "digest": "deadbeef"})
            if idx == 20 and pass_no == 1:
                return prover.FrameProbe(**{**p.__dict__, "media_ready": False})
            return p

        res = prover.verify_two_pass_determinism([0, 10, 20], flaky)
        self.assertFalse(res["ok"])
        self.assertEqual(res["mismatches"], [10])
        self.assertEqual(res["unready_media_frames"], [20])

    def test_wcag_contrast_gate_catches_low_contrast(self) -> None:
        bad = prover.FrameProbe(**{**_good_probe(1, 1).__dict__, "fg_rgb": (100, 100, 100), "bg_rgb": (120, 120, 120)})
        res = prover.evaluate_visual_qa_gates([bad], 30)
        self.assertFalse(res["ok"])
        self.assertTrue(any(f.startswith("wcag_contrast:") for f in res["failures"]))

    def test_safe_zone_and_companion_overlap_gates(self) -> None:
        bad = prover.FrameProbe(**{**_good_probe(2, 1).__dict__, "bbox": (50.0, 400.0, 960.0, 1500.0), "companion_x_max": 810.0})
        res = prover.evaluate_visual_qa_gates([bad], 30)
        self.assertFalse(res["ok"])
        self.assertIn("safe_zone:2", res["failures"])
        self.assertTrue(any(f.startswith("companion_overlap:2") for f in res["failures"]))

    def test_non_finite_bbox_and_companion_fail_closed(self) -> None:
        bad = prover.FrameProbe(**{**_good_probe(5, 1).__dict__, "bbox": (float("nan"), 400.0, 960.0, 1500.0), "companion_x_max": float("nan")})
        res = prover.evaluate_visual_qa_gates([bad], 30)
        self.assertFalse(res["ok"])
        self.assertIn("safe_zone:5", res["failures"])
        self.assertTrue(any(f.startswith("companion_overlap:5") for f in res["failures"]))
        with self.assertRaises(ValueError):
            prover.evaluate_visual_qa_gates([_good_probe(1, 1)], 0)

    def test_hold_duration_and_webgl_black_frame_and_cut_text(self) -> None:
        p1 = prover.FrameProbe(**{**_good_probe(3, 1).__dict__, "clause_visible_frames": 8, "webgl_black_frame": True, "cut_text": True})
        p2 = prover.FrameProbe(**{**_good_probe(4, 1).__dict__, "cut_text": True})
        res = prover.evaluate_visual_qa_gates([p1, p2], 30)
        self.assertFalse(res["ok"])
        self.assertTrue(any(f.startswith("webgl_black_frame:3") for f in res["failures"]))
        self.assertTrue(any(f.startswith("short_clause_hold:3") for f in res["failures"]))
        self.assertTrue(any(f.startswith("persistent_cut_text:4") for f in res["failures"]))


if __name__ == "__main__":
    unittest.main()
