"""Issue 266: opt-in MIT checkpoint gate and Hann overlap-add. Locked DSP stays unchanged."""
from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chaos_cut.audio.vocal_dereverb import (
    UnverifiedAudioCheckpointError,
    VRAM_CAP_MIB,
    assert_commercial_mit_audio_checkpoint,
    assert_vram_budget,
    hann_overlap_add,
    hann_window,
    process_identity_ola,
)

LOCKED = ROOT / "shared/scripts/podcast_voice_isolator.py"


class VocalDereverbTests(unittest.TestCase):
    def test_pickle_and_non_mit_checkpoints_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ckpt = Path(td) / "room.ckpt"
            ckpt.write_bytes(b"not-a-real-weight")
            digest = hashlib.sha256(ckpt.read_bytes()).hexdigest()
            with self.assertRaises(UnverifiedAudioCheckpointError):
                assert_commercial_mit_audio_checkpoint(ckpt, digest, model_id="silero-vad-onnx")
            onnx = Path(td) / "room.onnx"
            onnx.write_bytes(b"onnx-bytes")
            good = hashlib.sha256(onnx.read_bytes()).hexdigest()
            assert_commercial_mit_audio_checkpoint(onnx, good, licence="MIT", model_id="silero-vad-onnx")
            with self.assertRaises(UnverifiedAudioCheckpointError):
                assert_commercial_mit_audio_checkpoint(onnx, good, licence="GPL-3.0", model_id="silero-vad-onnx")
            with self.assertRaises(UnverifiedAudioCheckpointError):
                assert_commercial_mit_audio_checkpoint(onnx, "0" * 64, model_id="silero-vad-onnx")
            for ext in (".pt", ".pth", ".pkl", ".joblib"):
                bad = Path(td) / f"room{ext}"
                bad.write_bytes(b"pickle")
                with self.assertRaises(UnverifiedAudioCheckpointError):
                    assert_commercial_mit_audio_checkpoint(bad, hashlib.sha256(bad.read_bytes()).hexdigest(), model_id="silero-vad-onnx")
            link = Path(td) / "link.onnx"
            link.symlink_to(onnx)
            with self.assertRaises(UnverifiedAudioCheckpointError):
                assert_commercial_mit_audio_checkpoint(link, good, licence="MIT", model_id="silero-vad-onnx")
            with self.assertRaises(UnverifiedAudioCheckpointError):
                assert_commercial_mit_audio_checkpoint(onnx, good, licence="MIT", model_id="unlisted-model")
            assert_vram_budget(VRAM_CAP_MIB)
            with self.assertRaises(UnverifiedAudioCheckpointError):
                assert_vram_budget(VRAM_CAP_MIB + 1)

    def test_hann_overlap_add_reconstructs_unity_gain(self) -> None:
        n = 1024
        window = hann_window(n)
        hop = n // 2
        # Two 50% overlapped Hann windows sum to 1 in the interior for this window.
        acc = window[:hop] + window[hop:]
        self.assertTrue(np.allclose(acc, 1.0, atol=1e-5))
        pcm = np.sin(np.linspace(0, 12, 4096, dtype=np.float32))
        rebuilt = process_identity_ola(pcm, chunk=n)
        self.assertEqual(len(rebuilt), len(pcm))
        interior = slice(n, len(pcm) - n)
        self.assertTrue(np.allclose(rebuilt[interior], pcm[interior], atol=2e-3))

    def test_overlap_add_has_no_click_at_chunk_seam(self) -> None:
        chunks = [np.ones(8, dtype=np.float32), np.ones(8, dtype=np.float32)]
        out = hann_overlap_add(chunks, hop=4)
        seam = out[4:8]
        self.assertTrue(np.all(np.isfinite(seam)))
        self.assertLess(float(np.max(np.abs(np.diff(seam)))), 0.35)

    def test_locked_isolator_early_delay_stays_three(self) -> None:
        text = LOCKED.read_text(encoding="utf-8")
        self.assertIn("early_delay = 3", text)


if __name__ == "__main__":
    unittest.main()
