#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""OPTIONAL real-model smoke test (not run in CI): VP_ASR_SMOKE=1 python3 -m unittest tests.test_transcription_smoke -v

Needs faster-whisper + ffmpeg and a model: it uses the 'small' model (about 0.5 GB, CPU, explicit --device cpu: this proves the wiring, not the
house GPU profile) and downloads it the first time unless a locked copy is under VP_ASR_MODELS (python3 skills/transcription/scripts/fetch_asr_models.py whisper-small).
Tone mode (default): a synthetic 2 s tone; the test only checks the wiring (the run record, hashes, the explicit --allow-unpinned trial override; zero words is fine).
Real-clip mode: VP_ASR_SMOKE_AUDIO=/path/to/a/short/speech/clip.wav (a local file, optionally VP_ASR_SMOKE_LANG=en): the test asserts NONZERO words, then runs normalise + asr_qa.py
(source stage, with the audio) and asserts the QA gate passes (exit 0; warn is allowed). A weak model or a bad clip can fail that: that is the test telling you so. Set VP_ASR_SMOKE_GPU=1 on a GPU machine to also run the gated GPU path."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S = ROOT / "skills/transcription/scripts"
RUN = os.environ.get("VP_ASR_SMOKE") == "1"


@unittest.skipUnless(RUN, "optional real-model smoke test: set VP_ASR_SMOKE=1")
class RealModelSmoke(unittest.TestCase):
    def audio(self, t: str) -> tuple[str, bool]:
        p = os.environ.get("VP_ASR_SMOKE_AUDIO")
        if p:
            return p, True
        import numpy as np
        import soundfile as sf
        y = 0.2 * np.sin(2 * np.pi * 220 * np.arange(32000) / 16000).astype("float32")
        out = str(Path(t) / "tone.wav"); sf.write(out, y, 16000)
        return out, False

    def run_cli(self, *args):
        return subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, timeout=1800)

    def test_cpu_small_end_to_end(self):
        with tempfile.TemporaryDirectory() as t:
            wav, real = self.audio(t)
            raw = Path(t) / "words.raw.json"
            r = self.run_cli(S / "transcribe.py", wav, raw, "--device", "cpu", "--model", "small", "--allow-unpinned",
                            "--lang", os.environ.get("VP_ASR_SMOKE_LANG", "ar"))
            self.assertEqual(r.returncode, 0, r.stderr[-800:])
            env = json.loads(raw.read_text(encoding="utf-8"))
            self.assertEqual(env["run"]["device"], "cpu"); self.assertIn("faster-whisper small float32 (cpu)", env["model"])
            self.assertTrue(env["run"]["audio_sha256"])
            if real:
                self.assertGreater(len(env["words"]), 0)
                src = Path(t) / "words.source.json"
                self.assertEqual(self.run_cli(S / "normalize_words.py", raw, src).returncode, 0)
                q = self.run_cli(S / "asr_qa.py", src, "--stage", "source", "--audio", wav)
                self.assertEqual(q.returncode, 0, q.stdout[-1200:])      # real clip: the QA gate must PASS (a warn is fine); a fail means the clip or the model is not good enough for this check
                self.assertEqual(json.loads(raw.read_text(encoding="utf-8"))["run"]["allow_unpinned"], True)

    @unittest.skipUnless(os.environ.get("VP_ASR_SMOKE_GPU") == "1", "set VP_ASR_SMOKE_GPU=1 on a GPU machine")
    def test_gated_gpu_path(self):
        with tempfile.TemporaryDirectory() as t:
            wav, _ = self.audio(t)
            r = self.run_cli(S / "transcribe.py", wav, Path(t) / "o.json", "--wait", "120")
            self.assertIn(r.returncode, (0, 75, 3), r.stderr[-500:])   # run, hold (watcher busy/hot), or no GPU: never a silent CPU run
            if r.returncode == 0:
                self.assertEqual(json.loads((Path(t) / "o.json").read_text(encoding="utf-8"))["run"]["device"], "cuda")


if __name__ == "__main__":
    unittest.main()
