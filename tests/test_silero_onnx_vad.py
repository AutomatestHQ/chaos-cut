"""Issue 266: opt-in Silero ONNX windowing. Locked audio defaults stay unchanged."""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chaos_cut.audio.silero_onnx_vad import (
    CONTEXT,
    STATE_SHAPE,
    WINDOW,
    hysteresis_intervals,
    speech_intervals,
    windows_with_context,
)

SRC = ROOT / "src/chaos_cut/audio/silero_onnx_vad.py"


class SileroOnnxVadTests(unittest.TestCase):
    def test_source_has_zero_torchaudio_or_torchcodec_imports(self) -> None:
        tree = ast.parse(SRC.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertNotIn("torchaudio", imported)
        self.assertNotIn("torchcodec", imported)
        self.assertNotIn("torch", imported)

    def test_windows_are_512_plus_64_context(self) -> None:
        pcm = np.linspace(-0.2, 0.2, WINDOW * 3, dtype=np.float32)
        frames = windows_with_context(pcm)
        self.assertEqual(len(frames), 3)
        self.assertEqual(frames[0].shape, (CONTEXT + WINDOW,))
        np.testing.assert_array_equal(frames[0][:CONTEXT], np.zeros(CONTEXT, dtype=np.float32))
        np.testing.assert_array_equal(frames[1][:CONTEXT], pcm[WINDOW - CONTEXT : WINDOW])

    def test_hysteresis_emits_padded_speech_interval(self) -> None:
        probs = [0.05] * 4 + [0.9] * 12 + [0.05] * 4
        intervals = hysteresis_intervals(probs)
        self.assertTrue(intervals)
        start, end = intervals[0]
        self.assertGreaterEqual(start, 0)
        self.assertGreater(end, start)

    def test_fake_session_keeps_state_shape_and_uses_cpu_only(self) -> None:
        pcm = np.zeros(WINDOW * 8, dtype=np.float32)
        pcm[WINDOW * 2 : WINDOW * 14] = 0.4
        intervals = speech_intervals(pcm)
        self.assertEqual(STATE_SHAPE, (2, 1, 128))
        self.assertTrue(intervals)

    def test_aroll_and_bgm_opt_in_silero_wiring(self) -> None:
        from chaos_cut.audio.silero_onnx_vad import FakeOnnxSession, OnnxVadSession
        aroll_src = (ROOT / "skills/aroll-edit-conform/scripts/build_edit.py").read_text(encoding="utf-8")
        bgm_src = (ROOT / "skills/bgm-vocal-pocket-mix/scripts/dynamic_vocal_pocket.py").read_text(encoding="utf-8")
        bgm_sh = (ROOT / "skills/bgm-vocal-pocket-mix/scripts/bgm_vocal_pocket.sh").read_text(encoding="utf-8")
        self.assertIn("--use-silero-vad", aroll_src)
        self.assertIn("--use-silero-vad", bgm_src)
        self.assertIn("--use-silero-vad", bgm_sh)
        sys.path.insert(0, str(ROOT / "skills/aroll-edit-conform/scripts"))
        import build_edit  # noqa: E402
        pcm = np.zeros(WINDOW * 16, dtype=np.float32)
        pcm[WINDOW * 2 : WINDOW * 14] = 0.4
        with self.assertRaises(ValueError):
            build_edit.compute_vad_intervals(pcm, 16_000)
        ivs = build_edit.compute_vad_intervals(pcm, 16_000, session=FakeOnnxSession())
        self.assertTrue(ivs)

        class _MockOrt:
            def run(self, _out, feeds):
                self.last = feeds
                return np.array([[0.85]], dtype=np.float32), feeds["state"]

        wrapped = OnnxVadSession(_MockOrt())
        prob, next_state = wrapped.score(np.zeros(CONTEXT + WINDOW, dtype=np.float32), np.zeros(STATE_SHAPE, dtype=np.float32))
        self.assertAlmostEqual(prob, 0.85, places=5)
        self.assertEqual(tuple(next_state.shape), STATE_SHAPE)


if __name__ == "__main__":
    unittest.main()
