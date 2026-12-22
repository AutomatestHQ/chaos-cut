#!/usr/bin/env python3
"""Stage-0 pause/filler pre-conform, packed takes, timeline view, and 30 ms fades."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import wave
from unittest import mock
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))
import stage0_preconform as s0  # noqa: E402


def _write_wav(path: Path, samples: np.ndarray, sr: int = 16000) -> None:
    pcm = np.clip(np.rint(samples * 32767.0), -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestStage0(unittest.TestCase):
    def test_denoise_and_transcribe_fail_closed_when_tools_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "in.wav"
            _write_wav(wav, np.zeros(1600, dtype=np.float32))
            with mock.patch("shutil.which", return_value=None):
                with self.assertRaises(FileNotFoundError):
                    s0.denoise_speech(wav, Path(td) / "out.wav")
            with mock.patch.dict("sys.modules", {"faster_whisper": None}):
                with self.assertRaises(RuntimeError):
                    s0.transcribe_words(wav)

    def test_fade_and_packed_limit_and_timeline(self) -> None:
        sr = 16000
        t = np.arange(sr, dtype=np.float32) / sr
        samples = 0.2 * np.sin(2 * np.pi * 220 * t).astype(np.float32)
        faded = s0.cosine_fade(samples, sr, fade_ms=30)
        self.assertLess(abs(float(faded[0])), 1e-4)
        self.assertLess(abs(float(faded[-1])), 1e-4)
        words = [
            {"word": "hello", "start": 0.0, "end": 0.2},
            {"word": "umm", "start": 0.25, "end": 0.35},
            {"word": "world", "start": 0.7, "end": 0.95},
        ]
        packed = s0.pack_takes(words)
        self.assertLessEqual(len(packed.encode()), 16 * 1024)
        kept = s0.drop_fillers_and_long_pauses(words, max_pause_ms=450)
        self.assertEqual([w["word"] for w in kept], ["hello", "world"])
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            wav = d / "in.wav"
            _write_wav(wav, samples, sr)
            out = d / "out.wav"
            info = s0.conform_wav(wav, words, out)
            self.assertEqual(info["fade_ms"], 30)
            png = d / "timeline.png"
            s0.timeline_view(samples, sr, kept, png)
            self.assertTrue(png.is_file())
            self.assertLessEqual(__import__("PIL").Image.open(png).size[0], 1568)

    def test_locked_dsp_defaults_are_untouched(self) -> None:
        house = json.loads((ROOT / "shared" / "house-standards.json").read_text(encoding="utf-8"))
        self.assertIn("encode", house)
        src = (ROOT / "shared" / "scripts" / "stage0_preconform.py").read_text(encoding="utf-8")
        self.assertNotIn("v1_locked_nowpe", src)


if __name__ == "__main__":
    unittest.main()
