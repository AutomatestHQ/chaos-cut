"""REVAMP: run the real audio scripts on a synthetic clip (not only grep their text)."""
from __future__ import annotations

import json
import os

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LOUD = REPO_ROOT / "skills/loudness-mastering/scripts"
GATE = REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"
HS = REPO_ROOT / "shared/scripts/house_standards.py"


@unittest.skipUnless((shutil.which("ffmpeg") and shutil.which("ffprobe")) or os.environ.get("REQUIRE_TOOLS") == "1", "ffmpeg not available")
class TestAudioScriptsRun(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="vp-audio-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.src = self.dir / "src.mp4"
        # 4 s, 1080x1920 @30, a loud speech-like tone burst pattern at about -6 dBFS peaks.
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=1080x1920:r=30:d=4",
                        "-f", "lavfi", "-i", "sine=f=220:d=4,volume=0.5,apulsator=hz=3",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-c:a", "aac", "-ar", "48000",
                        "-shortest", str(self.src)], check=True)

    def _plan(self, cold: float) -> Path:
        p = self.dir / f"plan_{cold}.json"
        p.write_text(json.dumps({"cold_open_s": cold, "duration_s": 4, "broll": [{"src": "a.mp4"}], "mascot": [{"t0": 1, "t1": 2}]}), encoding="utf-8")
        return p

    def test_master_linear_then_gate_pass_house_numbers(self) -> None:
        out, rep = self.dir / "final.mp4", self.dir / "rep.txt"
        subprocess.run(["bash", str(LOUD / "master_linear.sh"), str(self.src), str(out), str(rep)], check=True,
                       capture_output=True, text=True)
        gate = subprocess.run(["bash", str(GATE), str(out)], capture_output=True, text=True,
                              env={"PATH": "/usr/bin:/bin:/usr/local/bin", "QA_PROFILE": "generic", "PLAN_JSON": str(self._plan(3.2))})
        self.assertIn("PASS loudness", gate.stdout, gate.stdout + gate.stderr)
        self.assertIn("PASS true_peak", gate.stdout, gate.stdout)
        self.assertIn("PASS colour", gate.stdout, gate.stdout)
        self.assertIn("PASS cold_open", gate.stdout, gate.stdout)

    def test_gate_fails_short_cold_open_and_caption_outside_safe_zone(self) -> None:
        caps = self.dir / "caps.json"
        caps.write_text('[{"x": 100, "y": 1700, "w": 800, "h": 120}]', encoding="utf-8")
        gate = subprocess.run(["bash", str(GATE), str(self.src)], capture_output=True, text=True,
                              env={"PATH": "/usr/bin:/bin:/usr/local/bin", "QA_PROFILE": "generic", "PLAN_JSON": str(self._plan(1.5)), "CAPTIONS_JSON": str(caps)})
        self.assertIn("FAIL cold_open", gate.stdout)
        self.assertIn("FAIL safe_zones", gate.stdout)
        self.assertNotEqual(gate.returncode, 0)

    def test_house_standards_cli(self) -> None:
        r = subprocess.run(["python3", str(HS), "get", "loudness.true_peak_max_dbtp"], capture_output=True, text=True, check=True)
        self.assertEqual(r.stdout.strip(), "-1.5")
        r = subprocess.run(["python3", str(HS), "get", "loudness.limiter_dbfs"], capture_output=True, text=True, check=True)
        self.assertEqual(r.stdout.strip(), "-2.0")


if __name__ == "__main__":
    unittest.main()
