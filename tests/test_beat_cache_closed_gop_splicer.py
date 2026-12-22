#!/usr/bin/env python3
"""Closed-GOP beat splice keeps untouched packet hashes and monotonic PTS."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))
import beat_cache_splicer as bcs  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _clip(path: Path, color: tuple[int, int, int], frames: int = 8) -> None:
    w = h = 64
    raw = b"".join(bytes(color) * (w * h) for _ in range(frames))
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{w}x{h}", "-r", "30", "-i", "-", "-an", str(path)],
        input=raw, check=True, timeout=30,
    )


@unittest.skipUnless(HAVE_FF, "ffmpeg required")
class TestBeatSplice(unittest.TestCase):
    def test_mutate_one_beat_keeps_other_packet_hashes(self) -> None:
        os.environ["CHAOSCUT_ALLOW_CPU_TESTS"] = "1"
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            srcs = []
            chunks = []
            for i, color in enumerate(((20, 40, 80), (80, 20, 40), (40, 80, 20))):
                src = d / f"src{i}.mkv"
                _clip(src, color)
                enc = d / f"beat{i}.ts"
                bcs.encode_closed_gop(src, enc, fps=30)
                srcs.append(src)
                chunks.append(enc)
            before_files = [p.read_bytes() for p in chunks]
            before = [bcs.packet_hashes(p) for p in chunks]
            mutated = d / "src1b.mkv"
            _clip(mutated, (200, 10, 10))
            bcs.encode_closed_gop(mutated, chunks[1], fps=30)
            after = [bcs.packet_hashes(p) for p in chunks]
            self.assertEqual(before_files[0], chunks[0].read_bytes())
            self.assertEqual(before_files[2], chunks[2].read_bytes())
            self.assertEqual(before[0], after[0])
            self.assertEqual(before[2], after[2])
            self.assertNotEqual(before[1], after[1])
            out = d / "spliced.ts"
            bcs.splice_copy(chunks, out)
            pts = []
            proc = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(out)],
                check=True, capture_output=True, text=True, timeout=30,
            )
            for line in proc.stdout.splitlines():
                if line.strip():
                    pts.append(float(line.strip().split(",")[0]))
            self.assertTrue(all(b + 1e-6 >= a for a, b in zip(pts, pts[1:])))
            digest = bcs.beat_sha256({"k": 1}, "plate", "cap", "font")
            self.assertEqual(len(digest), 64)

    def test_broll_frame_cache_feeds_storyboard_stills(self) -> None:
        import importlib.util
        import json
        spec = importlib.util.spec_from_file_location(
            "prepare_broll_frames",
            ROOT / "skills/remotion-vertical-short/scripts/prepare_broll_frames.py",
        )
        prep = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(prep)
        with tempfile.TemporaryDirectory() as td:
            remotion = Path(td)
            (remotion / "public/data").mkdir(parents=True)
            (remotion / "public/brand").mkdir(parents=True)
            (remotion / "public/broll").mkdir(parents=True)
            clip = remotion / "public/broll/clip01.mp4"
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x90:r=30:d=1",
                 "-pix_fmt", "yuv420p", "-c:v", "libx264", "-bf", "0", "-g", "30", "-fps_mode", "cfr", str(clip)],
                check=True, timeout=30,
            )
            (remotion / "public/brand/brand-kit.json").write_text(json.dumps({"video": {"fps": 30}}), encoding="utf-8")
            (remotion / "public/data/storyboard.json").write_text(json.dumps({
                "shots": [{"from": 0.0, "to": 0.5, "layout": "broll", "broll": "broll/clip01.mp4"}],
            }), encoding="utf-8")
            self.assertEqual(prep.prepare(remotion), 1)
            shot = json.loads((remotion / "public/data/storyboard.json").read_text(encoding="utf-8"))["shots"][0]
            frames = sorted((remotion / "public" / shot["brollFrames"]).glob("f_*.png"))
            self.assertEqual(len(frames), 15)
            short = (ROOT / "skills/remotion-vertical-short/templates/Short.tsx").read_text(encoding="utf-8")
            self.assertIn("brollFrames", short)
            self.assertIn("<Img ", short)

    def test_master_spliced_hits_house_loudness(self) -> None:
        os.environ["CHAOSCUT_ALLOW_CPU_TESTS"] = "1"
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            src = d / "mix.mp4"
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-y",
                 "-f", "lavfi", "-i", "testsrc=s=160x90:r=30:d=3",
                 "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
                 "-c:v", "libx264", "-bf", "0", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(src)],
                check=True, timeout=30,
            )
            out = d / "master.mp4"
            report = d / "master.txt"
            measured = bcs.master_spliced(src, out, report)
            target = float(subprocess.run(
                [sys.executable, str(ROOT / "shared" / "scripts" / "house_standards.py"), "get", "loudness.integrated_lufs"],
                check=True, capture_output=True, text=True, timeout=30,
            ).stdout.strip())
            peak_max = float(subprocess.run(
                [sys.executable, str(ROOT / "shared" / "scripts" / "house_standards.py"), "get", "loudness.true_peak_max_dbtp"],
                check=True, capture_output=True, text=True, timeout=30,
            ).stdout.strip())
            self.assertIsNotNone(measured["integrated_lufs"])
            self.assertLessEqual(abs(measured["integrated_lufs"] - target), 0.2)
            self.assertLessEqual(measured["true_peak_dbtp"], peak_max)


if __name__ == "__main__":
    unittest.main()
