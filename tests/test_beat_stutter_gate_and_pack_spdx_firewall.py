#!/usr/bin/env python3
"""2-frame stutter detector and episode pack SPDX redistribution firewall."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/video-qa-gate/scripts"))
sys.path.insert(0, str(ROOT / "skills/asset-licences-log/scripts"))
import beat_stutter_gate as gate  # noqa: E402
import pack_spdx_firewall as fw  # noqa: E402


class TestStutterAndSpdx(unittest.TestCase):
    def test_duplicate_jump_is_caught_and_holds_can_be_allowed(self) -> None:
        frames = []
        for i in range(12):
            frames.append(np.full((90, 160), 20 + i * 8, dtype=np.uint8))
        frames[6] = frames[5].copy()
        frames[7] = np.full((90, 160), 220, dtype=np.uint8)
        flags = gate.stutter_flags(frames)
        self.assertTrue(flags)
        hold = [np.full((90, 160), 40, dtype=np.uint8) for _ in range(8)]
        self.assertEqual(gate.stutter_flags(hold, allow_holds=True), [])

    def test_injected_duplicate_jumps_are_all_caught(self) -> None:
        def bar(i: int) -> np.ndarray:
            img = np.zeros((90, 160), dtype=np.uint8)
            x = (i * 5) % 140
            img[:, x:x + 18] = 220
            return img
        frames = [bar(i) for i in range(24)]
        frames[6] = frames[5].copy()
        frames[7] = bar(20)
        frames[14] = frames[13].copy()
        frames[15] = bar(2)
        flags = gate.stutter_flags(frames)
        self.assertEqual(flags, [6, 14])

    def test_twelve_fps_sprite_holds_are_not_stutters(self) -> None:
        frames = []
        for pose in range(8):
            tile = np.full((90, 160), 30 + pose * 18, dtype=np.uint8)
            frames.extend([tile, tile.copy()])
        self.assertEqual(gate.stutter_flags(frames), [])
        frames3 = []
        for pose in range(6):
            tile = np.full((90, 160), 40 + pose * 16, dtype=np.uint8)
            frames3.extend([tile, tile.copy(), tile.copy()])
        self.assertEqual(gate.stutter_flags(frames3), [])

    def test_video_freeze_and_pts_audit(self) -> None:
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as td:
            frozen = Path(td) / "freeze.mp4"
            moving = Path(td) / "move.mp4"
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=160x90:r=30:d=0.4",
                 "-pix_fmt", "yuv420p", "-c:v", "libx264", "-bf", "0", "-g", "30", "-fps_mode", "cfr", str(frozen)],
                check=True, timeout=30,
            )
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x90:r=30:d=0.4",
                 "-pix_fmt", "yuv420p", "-c:v", "libx264", "-bf", "0", "-g", "30", "-fps_mode", "cfr", str(moving)],
                check=True, timeout=30,
            )
            frozen_rep = gate.audit(frozen, fps=30.0)
            moving_rep = gate.audit(moving, fps=30.0)
            hold_rep = gate.audit(frozen, fps=30.0, intentional_hold=True)
            self.assertFalse(frozen_rep["ok"], frozen_rep)
            self.assertTrue(any("freeze" in f or "stutter" in f for f in frozen_rep["fails"]), frozen_rep)
            self.assertTrue(moving_rep["ok"], moving_rep)
            self.assertTrue(hold_rep["ok"], hold_rep)

            long_move = Path(td) / "long.mp4"
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x90:r=30:d=9",
                 "-pix_fmt", "yuv420p", "-c:v", "libx264", "-bf", "0", "-g", "30", "-fps_mode", "cfr", str(long_move)],
                check=True, timeout=30,
            )
            long_rep = gate.audit(long_move, fps=30.0)
            self.assertGreater(long_rep["frames"], 240, long_rep)
            self.assertFalse(any(str(f).startswith("frame_count") for f in long_rep["fails"]), long_rep)

    def test_firewall_blocks_arphic_pack_rows(self) -> None:
        fails = fw.audit([
            {"id": "strokes", "licence": "Arphic Public License", "redistribute_raw": True},
            {"id": "ok", "licence": "MIT", "redistribute_raw": True},
        ])
        self.assertTrue(any("strokes" in f for f in fails))
        self.assertFalse(any(f.startswith("ok:") for f in fails))

    def test_firewall_blocks_mixkit_and_unattributed_cc_by(self) -> None:
        fails = fw.audit([
            {"id": "sfx1", "licence": "Mixkit Sound Effects Free License", "redistribute_raw": True},
            {"id": "sfx2", "licence": "CC-BY-4.0", "redistribute_raw": True},
            {"id": "sfx3", "licence": "CC0-1.0", "redistribute_raw": True},
            {"id": "sfx4", "licence": "CC-BY-4.0", "attribution": "Artist", "redistribute_raw": True},
            {"id": "fan", "licence": "Clawd fan asset", "redistribute_raw": True},
        ])
        self.assertTrue(any("sfx1" in f for f in fails))
        self.assertTrue(any("sfx2" in f for f in fails))
        self.assertFalse(any("sfx3" in f for f in fails))
        self.assertFalse(any("sfx4" in f for f in fails))
        self.assertTrue(any("fan" in f for f in fails))


if __name__ == "__main__":
    unittest.main()
