"""Zero-torchaudio Silero-VAD v5+ ONNX windowing and hysteresis. Opt-in; locked DSP stays unchanged."""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16_000
WINDOW = 512
CONTEXT = 64
STATE_SHAPE = (2, 1, 128)
THRESHOLD = 0.50
NEG_THRESHOLD = 0.35
MIN_SPEECH_MS = 220
MIN_SILENCE_MS = 120
SPEECH_PAD_MS = 35


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def windows_with_context(pcm: np.ndarray) -> list[np.ndarray]:
    audio = np.asarray(pcm, dtype=np.float32).reshape(-1)
    frames = []
    prev = np.zeros(CONTEXT, dtype=np.float32)
    for start in range(0, len(audio), WINDOW):
        chunk = audio[start : start + WINDOW]
        if len(chunk) < WINDOW:
            chunk = np.pad(chunk, (0, WINDOW - len(chunk)))
        frames.append(np.concatenate([prev, chunk]))
        prev = chunk[-CONTEXT:]
    return frames


def hysteresis_intervals(
    probs: list[float],
    *,
    threshold: float = THRESHOLD,
    neg_threshold: float = NEG_THRESHOLD,
    min_speech_ms: int = MIN_SPEECH_MS,
    min_silence_ms: int = MIN_SILENCE_MS,
    speech_pad_ms: int = SPEECH_PAD_MS,
    sample_rate: int = SAMPLE_RATE,
) -> list[tuple[int, int]]:
    speaking = False
    start = 0
    raw: list[tuple[int, int]] = []
    for i, p in enumerate(probs):
        if not speaking and p >= threshold:
            speaking = True
            start = i
        elif speaking and p < neg_threshold:
            speaking = False
            raw.append((start, i))
    if speaking:
        raw.append((start, len(probs)))
    min_speech = int(min_speech_ms * sample_rate / 1000 / WINDOW)
    min_silence = int(min_silence_ms * sample_rate / 1000 / WINDOW)
    merged: list[tuple[int, int]] = []
    for s, e in raw:
        if e - s < max(1, min_speech):
            continue
        if merged and s - merged[-1][1] < max(1, min_silence):
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    pad = int(speech_pad_ms * sample_rate / 1000)
    out = []
    n = len(probs) * WINDOW
    for s, e in merged:
        a = max(0, s * WINDOW - pad)
        b = min(n, e * WINDOW + pad)
        out.append((a, b))
    return out


class FakeOnnxSession:
    """Deterministic CPU scorer for tests. Does not import torchaudio."""

    def __init__(self, speech_windows: set[int] | None = None) -> None:
        self.speech_windows = speech_windows or set()
        self.calls = 0

    def score(self, frame: np.ndarray, state: np.ndarray) -> tuple[float, np.ndarray]:
        self.calls += 1
        energy = float(np.mean(np.abs(frame[-WINDOW:])))
        prob = 0.9 if energy > 0.05 else 0.05
        return prob, state


class OnnxVadSession:
    """Adapter exposing .score(frame, state) over onnxruntime.InferenceSession."""

    def __init__(self, session) -> None:
        self._session = session

    def score(self, frame: np.ndarray, state: np.ndarray) -> tuple[float, np.ndarray]:
        inp = np.asarray(frame, dtype=np.float32).reshape(1, CONTEXT + WINDOW)
        st = np.asarray(state, dtype=np.float32)
        sr = np.array(SAMPLE_RATE, dtype=np.int64)
        out, next_state = self._session.run(None, {"input": inp, "state": st, "sr": sr})
        return float(np.asarray(out).reshape(-1)[0]), np.asarray(next_state, dtype=np.float32)


def speech_intervals(pcm: np.ndarray, session=None) -> list[tuple[int, int]]:
    sess = session or FakeOnnxSession()
    state = np.zeros(STATE_SHAPE, dtype=np.float32)
    probs = []
    for frame in windows_with_context(pcm):
        prob, state = sess.score(frame, state)
        if tuple(state.shape) != STATE_SHAPE:
            raise ValueError("VAD recurrent state must stay float32[2, 1, 128]")
        probs.append(float(prob))
    return hysteresis_intervals(probs)


def load_onnx_session(model_path: Path, expected_sha256: str) -> OnnxVadSession:
    digest = sha256_file(model_path)
    if digest != expected_sha256.lower():
        raise ValueError("silero onnx sha256 mismatch")
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    raw = ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])
    return OnnxVadSession(raw)
