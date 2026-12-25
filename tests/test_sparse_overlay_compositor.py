#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit and frame-exact SSIM parity tests for shared/scripts/sparse_overlay_compositor.py (#FFM-CUT-E1)."""
from __future__ import annotations

import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
import sparse_overlay_compositor as soc  # noqa: E402


def _write_rgba_png(path: Path, width: int, height: int, rgba: tuple[int, int, int, int]) -> None:
    """Write a minimal valid RGBA PNG without Pillow dependency."""
    r, g, b, a = rgba
    row = b"\x00" + bytes([r, g, b, a]) * width
    raw = row * height

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 1)) + _chunk(b"IEND", b"")
    path.write_bytes(png)


class TestSparseOverlayCompositor(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sparse-overlay-test-"))

    def tearDown(self) -> None:
        if self.tmp.exists():
            shutil.rmtree(self.tmp)

    def test_coalesce_and_threshold_fallback(self) -> None:
        events = [
            {"id": "e1", "kind": "caption", "start_frame": 10, "end_frame": 14},
            {"id": "e2", "kind": "hud", "start_frame": 18, "end_frame": 22},
            {"id": "e3", "kind": "callout", "start_frame": 60, "end_frame": 64},
        ]
        # With pad=2: [8,16) and [16,24) merge (gap<=6) -> [8,24); [58,66) stays separate.
        plan = soc.plan_sparse_windows(events, total_frames=100, pad_frames=2, merge_gap=6)
        self.assertEqual(plan["mode"], "sparse")
        self.assertEqual(plan["windows"], [{"start_frame": 8, "end_frame": 24}, {"start_frame": 58, "end_frame": 66}])
        self.assertEqual(plan["sparse_stats"]["active_frames"], 24)
        self.assertAlmostEqual(plan["sparse_stats"]["saved_ratio"], 0.76)

        # >= 75% coverage automatically falls back to full-span mode.
        dense = [{"id": "d1", "kind": "caption", "start_frame": 0, "end_frame": 80}]
        dense_plan = soc.plan_sparse_windows(dense, total_frames=100, pad_frames=0)
        self.assertEqual(dense_plan["mode"], "full")
        self.assertEqual(dense_plan["windows"], [{"start_frame": 0, "end_frame": 100}])
        self.assertEqual(dense_plan["sparse_stats"]["saved_ratio"], 0.0)

        with self.assertRaises(ValueError):
            soc.coalesce_active_spans(events, total_frames=True)  # type: ignore[arg-type]
        with self.assertRaises(soc.ffmpeg_safe.FFmpegGuardError):
            soc._parse_positive_fps_fraction("0/0")

    def test_sparse_matches_full_frame_exact_ssim_1(self) -> None:
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("ffmpeg/ffprobe unavailable")

        src = self.tmp / "source.mkv"
        # Tiny 128x192 12-frame lossless FFV1 synthetic source plate
        gen = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=128x192:rate=30:duration=0.4",
                "-frames:v",
                "12",
                "-c:v",
                "ffv1",
                "-level",
                "3",
                "-pix_fmt",
                "yuv420p",
                str(src),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(gen.returncode, 0, gen.stderr)

        events = [{"id": "cap1", "kind": "caption", "start_frame": 3, "end_frame": 5}]

        def _render_span(start_f: int, end_f: int, out_dir: Path, w: int, h: int) -> None:
            for idx, frame_no in enumerate(range(start_f, end_f)):
                rgba = (240, 180, 20, 200) if 3 <= frame_no < 5 else (0, 0, 0, 0)
                _write_rgba_png(out_dir / f"frame_{idx:06d}.png", w, h, rgba)

        kept_dir = self.tmp / "kept_graphics"
        sparse_out = self.tmp / "sparse.mkv"
        full_out = self.tmp / "full.mkv"

        res_sparse = soc.composite_sparse_overlays(
            src,
            events,
            sparse_out,
            render_span_fn=_render_span,
            pad_frames=1,
            keep_graphics_dir=kept_dir,
            codec="ffv1",
        )
        self.assertEqual(res_sparse["mode"], "sparse")
        self.assertEqual(res_sparse["sparse_stats"]["total_frames"], 12)
        self.assertEqual(res_sparse["sparse_stats"]["active_frames"], 4)
        self.assertEqual(len(res_sparse["kept_graphics"]), 1)
        self.assertTrue(Path(res_sparse["kept_graphics"][0]).is_file())

        res_full = soc.composite_sparse_overlays(
            src,
            events,
            full_out,
            render_span_fn=_render_span,
            pad_frames=1,
            codec="ffv1",
            force_full=True,
        )
        self.assertEqual(res_full["mode"], "full")

        ssim = soc.measure_video_ssim(sparse_out, full_out)
        self.assertAlmostEqual(ssim, 1.0, places=4)


if __name__ == "__main__":
    unittest.main()
