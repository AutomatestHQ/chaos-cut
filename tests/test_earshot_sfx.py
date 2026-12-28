#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for skills/earshot-sfx: WAV checks (synthetic files), licence rows, the pinned install and the skill wiring.
No earshot install and no network are needed (CI has neither); the real-render proof is the GPU workstation smoke test."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/earshot-sfx"
SCRIPT = SKILL / "scripts/earshot_sfx.py"
spec = importlib.util.spec_from_file_location("earshot_sfx", SCRIPT)
es = importlib.util.module_from_spec(spec)
spec.loader.exec_module(es)

SR = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))["qa_thresholds"]["audio_sample_rate_hz"]
STATE = ROOT / ".chaos-engine-state" / "test-earshot"
STATE.mkdir(parents=True, exist_ok=True)


def tone(path: Path, seconds: float = 0.3, amp: float = 0.5, sr: int = SR) -> None:
    t = np.arange(int(seconds * sr)) / sr
    x = (amp * np.sin(2 * np.pi * 880 * t)).astype(np.float32)
    sf.write(str(path), np.stack([x, x], axis=1), sr, subtype="PCM_24")


def rules(path: Path, **kw) -> set[str]:
    return {f["check"] for f in es.check_wav(path, **kw)}


class TestCheck(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(dir=STATE))

    def test_valid_tone_passes(self) -> None:
        p = self.d / "ok.wav"
        tone(p)
        self.assertEqual(rules(p), set())

    def test_silence_is_flagged(self) -> None:
        p = self.d / "silent.wav"
        sf.write(str(p), np.zeros((SR // 2, 2), np.float32), SR, subtype="PCM_24")
        r = rules(p)
        self.assertIn("SILENT", r)
        self.assertIn("FLAT", r)

    def test_clipped_is_flagged(self) -> None:
        p = self.d / "clip.wav"
        tone(p, amp=1.0)
        self.assertIn("CLIPPED", rules(p))

    def test_wrong_sample_rate_is_flagged(self) -> None:
        p = self.d / "sr.wav"
        tone(p, sr=22050)
        self.assertIn("SAMPLE_RATE", rules(p))

    def test_too_long_and_too_short(self) -> None:
        p = self.d / "long.wav"
        tone(p, seconds=7.0)
        self.assertIn("TOO_LONG", rules(p))
        self.assertEqual(rules(p, max_dur_s=8.0), set())
        q = self.d / "short.wav"
        tone(q, seconds=0.01)
        self.assertIn("TOO_SHORT", rules(q))

    def test_unreadable(self) -> None:
        p = self.d / "bad.wav"
        p.write_bytes(b"not audio")
        self.assertEqual(rules(p), {"UNREADABLE"})

    def test_cli_exit_codes(self) -> None:
        ok, bad = self.d / "ok.wav", self.d / "silent.wav"
        tone(ok)
        sf.write(str(bad), np.zeros((SR // 2, 2), np.float32), SR, subtype="PCM_24")
        a = subprocess.run([sys.executable, str(SCRIPT), "check", str(ok), "--astats"], capture_output=True, text=True)
        self.assertEqual(a.returncode, 0, a.stdout + a.stderr)
        self.assertEqual(a.stdout.strip().splitlines()[-1], "PASS")
        b = subprocess.run([sys.executable, str(SCRIPT), "check", str(bad)], capture_output=True, text=True)
        self.assertEqual(b.returncode, 1)
        self.assertEqual(b.stdout.strip().splitlines()[-1], "FAIL")

    def test_where_without_install_is_clean_error(self) -> None:
        env = dict(os.environ, EARSHOT_HOME=str(self.d / "nowhere"), PATH="/usr/bin:/bin")
        env.pop("EARSHOT_BIN", None)
        r = subprocess.run([sys.executable, str(SCRIPT), "where"], capture_output=True, text=True, env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("install_earshot.sh", r.stderr + r.stdout)


class TestLicenceRow(unittest.TestCase):
    def test_row_shape(self) -> None:
        row = es.licence_row("whoosh1", "public/sfx/whoosh1.wav", "abc", {"id": "whoosh/fast", "seed": 0, "onset_s": 0.01, "peak_s": 0.2, "dur_s": 0.35, "peak_dbfs": -1.1}, "whoosh", "whoosh/fast", "earshot 1.0.0")
        self.assertEqual(row["source"], "earshot")
        self.assertEqual(row["tool_commit"], es.PIN_COMMIT)
        self.assertEqual(row["credit"], "")
        self.assertFalse(row["credit_required"])
        self.assertIn("MIT", row["licence"])
        self.assertEqual(row["role"], "whoosh")


class TestWiring(unittest.TestCase):
    def test_pin_is_the_same_everywhere(self) -> None:
        deps = json.loads((ROOT / "docs/setup/dependencies.json").read_text(encoding="utf-8"))
        item = [i for i in deps["items"] if i["id"] == "earshot"][0]
        self.assertIn(es.PIN_COMMIT, item["version"])
        self.assertEqual(item["licence"], "MIT")
        self.assertIn("earshot", deps["venvs"])
        for f in ("scripts/install_earshot.sh", "SKILL.md", "ROLLBACK.md"):
            self.assertIn(es.PIN_COMMIT, (SKILL / f).read_text(encoding="utf-8"), f)
        self.assertRegex(es.PIN_COMMIT, r"^[0-9a-f]{40}$")

    def test_skill_files_and_docs(self) -> None:
        for f in ("SKILL.md", "qa.yaml", "THIRD_PARTY.md", "ROLLBACK.md", "scripts/install_earshot.sh", "scripts/smoke_test.sh", "scripts/earshot_sfx.py"):
            self.assertTrue((SKILL / f).is_file(), f)
        skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        for needle in ("retro-sfx-synth", "retro-bgm-sfx", "install_earshot.sh", "house loudness target", "loudness.integrated_lufs", "sfx.json", "motion-sfx-transitions"):
            self.assertIn(needle, skill, needle)
        self.assertIn("install_earshot.sh", (ROOT / "docs/setup/INSTALL.md").read_text(encoding="utf-8"))
        self.assertIn("skills/earshot-sfx", (ROOT / "references/house/router.md").read_text(encoding="utf-8"))
        self.assertIn("earshot-sfx/", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_base_install_has_no_torch(self) -> None:
        s = (SKILL / "scripts/install_earshot.sh").read_text(encoding="utf-8")
        self.assertNotIn("[listen", s)
        self.assertNotIn("torch", s.replace("no torch", ""))
        self.assertIn("--no-cache", s)

    def test_qa_declaration(self) -> None:
        q = (SKILL / "qa.yaml").read_text(encoding="utf-8")
        self.assertIn("skill: earshot-sfx", q)
        self.assertIn("skill:earshot-sfx/scripts/earshot_sfx.py", q)


if __name__ == "__main__":
    unittest.main()
