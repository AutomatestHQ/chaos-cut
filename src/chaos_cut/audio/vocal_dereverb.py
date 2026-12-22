"""Opt-in MIT-allowlisted Hann overlap-add de-reverb. Locked studio DSP defaults stay unchanged."""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

VRAM_CAP_MIB = 3200
ALLOWED_AUDIO = {
    "silero-vad-onnx": {"licence": "MIT"},
}


class UnverifiedAudioCheckpointError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def assert_commercial_mit_audio_checkpoint(path: Path, expected_sha256: str, *, licence: str = "MIT") -> None:
    if licence != "MIT":
        raise UnverifiedAudioCheckpointError("only MIT audio checkpoints are allowed")
    if path.suffix.lower() in {".ckpt", ".pth", ".pt"}:
        raise UnverifiedAudioCheckpointError("unverified community pickle checkpoints are refused")
    digest = sha256_file(path)
    if digest != expected_sha256:
        raise UnverifiedAudioCheckpointError("checkpoint sha256 mismatch")


def hann_window(n: int) -> np.ndarray:
    if n <= 1:
        return np.ones(n, dtype=np.float32)
    idx = np.arange(n, dtype=np.float32)
    return np.sin(np.pi * idx / n) ** 2


def hann_overlap_add(chunks: list[np.ndarray], hop: int) -> np.ndarray:
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    n = len(chunks[0])
    total = hop * (len(chunks) - 1) + n
    acc = np.zeros(total, dtype=np.float32)
    weight = np.zeros(total, dtype=np.float32)
    window = hann_window(n)
    for i, chunk in enumerate(chunks):
        start = i * hop
        acc[start : start + n] += chunk.astype(np.float32) * window
        weight[start : start + n] += window
    weight = np.maximum(weight, 1e-8)
    return acc / weight


def process_identity_ola(pcm: np.ndarray, *, chunk: int = 1024) -> np.ndarray:
    """50% overlap identity reconstruction used to prove unity-gain seams."""
    hop = chunk // 2
    audio = np.asarray(pcm, dtype=np.float32).reshape(-1)
    chunks = []
    for start in range(0, max(1, len(audio) - chunk + 1), hop):
        piece = audio[start : start + chunk]
        if len(piece) < chunk:
            piece = np.pad(piece, (0, chunk - len(piece)))
        chunks.append(piece)
    rebuilt = hann_overlap_add(chunks, hop)
    return rebuilt[: len(audio)]
