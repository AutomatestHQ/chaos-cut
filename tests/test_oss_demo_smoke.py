#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Real ffmpeg/ffprobe smoke test for `chaos-cut demo` (#23)."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import oss_onboarding  # noqa: E402


class TestOssDemoSmoke(unittest.TestCase):
    def test_chaos_cut_demo_renders_valid_1080x1920_30fps_mp4(self) -> None:
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("ffmpeg/ffprobe not installed")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "demo-short.mp4"
            rep = oss_onboarding.run_demo(out, duration_sec=2.0, repo_root=REPO_ROOT)
            self.assertTrue(rep["ok"], rep)
            self.assertTrue(out.is_file())
            self.assertEqual((rep["width"], rep["height"]), (1080, 1920))
            self.assertEqual(rep["video_codec"], "h264")
            self.assertEqual(rep["audio_codec"], "aac")


if __name__ == "__main__":
    unittest.main()
