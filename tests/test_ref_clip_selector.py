#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for bounded 5-pass reference-clip clarity selector (issue #192)."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "skills/tts-voice-clone-ab-tuning/scripts/ref_clip_selector.py"
SKILL_MD = REPO_ROOT / "skills/tts-voice-clone-ab-tuning/SKILL.md"


def _load_module():
    spec = importlib.util.spec_from_file_location("ref_clip_selector", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _speech_like_bursts(sr: int, duration_s: float, *, amp: float = 0.28, noise_std: float = 0.0005, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(round(sr * duration_s))
    t = np.arange(n, dtype=np.float32) / float(sr)
    # 0.7 s voiced syllables separated by 0.3 s pauses (70% active speech ratio)
    gate = ((np.floor(t * 1.0) >= 0) & ((t % 1.0) < 0.7)).astype(np.float32)
    carrier = (
        0.55 * np.sin(2.0 * np.pi * 160.0 * t)
        + 0.30 * np.sin(2.0 * np.pi * 320.0 * t)
        + 0.15 * np.sin(2.0 * np.pi * 480.0 * t)
    ).astype(np.float32)
    noise = rng.normal(0.0, noise_std, size=n).astype(np.float32)
    return amp * gate * carrier + noise


class TestRefClipSelector(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_module()

    def test_max_five_passes_enforced_on_300s_audio(self) -> None:
        sr = 16000
        rng = np.random.default_rng(42)
        audio = rng.normal(0.0, 0.08, size=sr * 300).astype(np.float32)
        # Put a super clean passage AFTER 75 s to prove scanning stays bounded to 75.0 s.
        audio[sr * 120 : sr * 135] = _speech_like_bursts(sr, 15.0, amp=0.30, noise_std=0.0001, seed=7)

        calls: list[tuple[float, float]] = []

        def fake_asr(seg: np.ndarray, rate: int, start_s: float, end_s: float) -> float:
            self.assertEqual(rate, sr)
            calls.append((start_s, end_s))
            return 0.75

        res = self.mod.select_reference_clip(audio, sr, asr_confidence_fn=fake_asr)
        self.assertEqual(self.mod.MAX_PASSES, 5)
        self.assertEqual(self.mod.MAX_SCAN_SECONDS, 75.0)
        self.assertLessEqual(res["passes_used"], 5)
        self.assertEqual(res["passes_used"], 5)
        self.assertEqual(len(calls), 5)
        self.assertLessEqual(res["scanned_seconds"], 75.0)
        self.assertLessEqual(res["selected"]["end_s"], 75.0)

        with self.assertRaises(ValueError):
            self.mod.select_reference_clip(audio[: sr * 20], sr, max_passes=6)

    def test_deterministic_selection_prefers_clean_over_noisy_and_clipped(self) -> None:
        sr = 16000
        # 0-15 s: heavy white noise
        w0 = _speech_like_bursts(sr, 15.0, amp=0.25, noise_std=0.14, seed=1)
        # 15-30 s: hard-clipped signal
        w1 = np.clip(_speech_like_bursts(sr, 15.0, amp=2.0, noise_std=0.0005, seed=2), -1.0, 1.0)
        # 30-45 s: clean high-SNR speech-like bursts
        w2 = _speech_like_bursts(sr, 15.0, amp=0.30, noise_std=0.0003, seed=3)
        # 45-60 s: silence
        w3 = np.zeros(sr * 15, dtype=np.float32)
        # 60-75 s: moderate noise
        w4 = _speech_like_bursts(sr, 15.0, amp=0.25, noise_std=0.06, seed=4)
        audio = np.concatenate([w0, w1, w2, w3, w4]).astype(np.float32)

        r1 = self.mod.select_reference_clip(audio, sr, engine_id="chatterbox-nano")
        r2 = self.mod.select_reference_clip(audio, sr, engine_id="chatterbox-nano")
        self.assertEqual(r1, r2)
        self.assertEqual(r1["selected"]["start_s"], 30.0)
        self.assertEqual(r1["selected"]["end_s"], 45.0)
        self.assertEqual(r1["selected"]["clipped_samples"], 0)
        self.assertGreater(r1["selected"]["snr_db"], 30.0)
        self.assertGreater(r1["selected"]["active_speech_ratio"], 0.5)
        self.assertGreater(r1["selected"]["score"], r1["candidates"][0]["score"])
        self.assertGreater(r1["selected"]["score"], r1["candidates"][1]["score"])
        self.assertGreater(r1["selected"]["score"], r1["candidates"][3]["score"])

    def test_asr_confidence_callback_breaks_tie_deterministically(self) -> None:
        sr = 16000
        clean = _speech_like_bursts(sr, 15.0, amp=0.30, noise_std=0.0003, seed=9)
        audio = np.concatenate([clean, clean, clean]).astype(np.float32)
        scores = {0.0: 0.40, 15.0: 0.95, 30.0: 0.60}

        res = self.mod.select_reference_clip(
            audio,
            sr,
            asr_confidence_fn=lambda _seg, _sr, start_s, _end_s: scores[start_s],
        )
        self.assertEqual(res["selected"]["start_s"], 15.0)
        self.assertEqual(res["selected"]["asr_confidence"], 0.95)

        with self.assertRaises(ValueError):
            self.mod.select_reference_clip(audio, sr, asr_confidence_fn=lambda *_: 1.5)

    def test_tail_window_sliding_and_short_clip(self) -> None:
        sr = 16000
        # 50 s clip: [0,15], [15,30], [30,45], [35,50] (4 passes <= 5)
        short50 = _speech_like_bursts(sr, 50.0, amp=0.3, noise_std=0.0005, seed=5)
        res50 = self.mod.select_reference_clip(short50, sr)
        self.assertEqual(res50["passes_used"], 4)
        self.assertEqual(res50["candidates"][-1]["start_s"], 35.0)
        self.assertEqual(res50["candidates"][-1]["end_s"], 50.0)

        # 8 s clip: single pass covering [0, 8]
        short8 = _speech_like_bursts(sr, 8.0, amp=0.3, noise_std=0.0005, seed=6)
        res8 = self.mod.select_reference_clip(short8, sr)
        self.assertEqual(res8["passes_used"], 1)
        self.assertEqual(res8["selected"]["start_s"], 0.0)
        self.assertEqual(res8["selected"]["end_s"], 8.0)

    def test_engine_ref_metadata_and_unknown_validation(self) -> None:
        for eng in ("chatterbox-nano", "qwen3-tts-1.7b", "english-clone"):
            meta = self.mod.get_engine_ref_metadata(eng)
            self.assertEqual(set(meta.keys()), {"engine_id", "max_ref_seconds", "ref_strategy"})
            self.assertEqual(meta["engine_id"], eng)
            self.assertIsInstance(meta["max_ref_seconds"], float)
            self.assertGreater(meta["max_ref_seconds"], 0.0)
            self.assertIsInstance(meta["ref_strategy"], str)
            self.assertTrue(meta["ref_strategy"])

        self.assertEqual(self.mod.get_engine_ref_metadata("  ChatterBox-Nano ")["engine_id"], "chatterbox-nano")
        self.assertGreater(
            self.mod.get_engine_ref_metadata("english-clone")["max_ref_seconds"],
            self.mod.get_engine_ref_metadata("chatterbox-nano")["max_ref_seconds"],
        )

        with self.assertRaises(ValueError):
            self.mod.get_engine_ref_metadata("unknown-engine")
        with self.assertRaises(ValueError):
            self.mod.get_engine_ref_metadata("")

    def test_cli_wav_roundtrip(self) -> None:
        sr = 16000
        noisy = _speech_like_bursts(sr, 15.0, amp=0.25, noise_std=0.12, seed=10)
        clean = _speech_like_bursts(sr, 15.0, amp=0.30, noise_std=0.0003, seed=11)
        audio = np.concatenate([noisy, clean]).astype(np.float32)
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "src.wav"
            out_json = Path(td) / "sel.json"
            sf.write(str(wav), audio, sr)
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), str(wav), "--engine", "qwen3-tts-1.7b", "--out", str(out_json)],
                check=True,
                capture_output=True,
                text=True,
            )
            parsed = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(parsed, json.loads(proc.stdout))
            self.assertEqual(parsed["selected"]["start_s"], 15.0)
            self.assertEqual(parsed["engine_metadata"]["engine_id"], "qwen3-tts-1.7b")

    def test_zero_em_dashes_in_owned_files(self) -> None:
        for path in (SCRIPT_PATH, SKILL_MD, Path(__file__).resolve()):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", text, f"U+2014 em-dash found in {path}")


if __name__ == "__main__":
    unittest.main()
