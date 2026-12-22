"""Orchestrator round-9 re-review P1-4: the presenter alpha must line up geometrically with the presenter in the final."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "skills/video-qa-gate/scripts"
FIX = ROOT / "tests/fixtures/headroom"
sys.path.insert(0, str(ROOT / "shared/scripts"))
import house_standards as hs  # noqa: E402

TOOLS = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_tools = unittest.skipUnless(TOOLS or os.environ.get("REQUIRE_TOOLS") == "1", "ffmpeg required")


def shift(src: Path, dst: Path, vf: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf", vf, "-c:v", "ffv1", str(dst)], check=True)


class AlphaAlignment(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="align_"))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_check(self, alpha: Path):
        r = subprocess.run([sys.executable, str(QA / "alpha_check.py"), str(alpha), str(FIX / "good_video.mkv")], capture_output=True, text=True)
        return r.returncode, json.loads(r.stdout.strip().splitlines()[-1])

    @needs_tools
    def test_aligned_alpha_passes(self):
        rc, rep = self.run_check(FIX / "good_alpha.mkv")
        self.assertEqual(rc, 0, rep)
        self.assertIs(rep["alignment"]["aligned"], True, rep)

    @needs_tools
    def test_sideways_shift_fails(self):
        for dx in (300, -300):
            out = self.d / f"dx{dx}.mkv"
            if dx > 0:
                vf = f"crop=iw-{dx}:ih:0:0,pad=iw+{dx}:ih:{dx}:0:black"
            else:
                vf = f"crop=iw-{abs(dx)}:ih:{abs(dx)}:0,pad=iw+{abs(dx)}:ih:0:0:black"
            shift(FIX / "good_alpha.mkv", out, vf)
            rc, rep = self.run_check(out)
            self.assertEqual(rc, 1, rep)
            self.assertIs(rep["alignment"]["aligned"], False, rep)

    @needs_tools
    def test_vertical_shift_fails(self):
        out = self.d / "dy.mkv"
        shift(FIX / "good_alpha.mkv", out, "crop=iw:ih-120:0:0,pad=iw:ih+120:0:120:black")
        rc, rep = self.run_check(out)
        self.assertEqual(rc, 1, rep)
        self.assertIs(rep["alignment"]["aligned"], False, rep)

    def test_house_key(self):
        q = hs.get("qa_thresholds.alpha_align")
        self.assertLess(q["face_box_coverage_min"], 0.98)
        lo, hi = q["top_to_face_bottom_over_face_h_range"]
        self.assertLess(lo, hi)


if __name__ == "__main__":
    unittest.main()
