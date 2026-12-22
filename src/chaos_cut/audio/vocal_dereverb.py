"""Opt-in MIT-allowlisted Hann overlap-add de-reverb. Locked studio DSP defaults stay unchanged."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

import numpy as np

VRAM_CAP_MIB = 3200
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
ALLOWED_SUFFIXES = frozenset({".onnx"})
REFUSED_WEIGHT_SUFFIXES = frozenset({".ckpt", ".pth", ".pt", ".ptl", ".pkl", ".pickle", ".joblib", ".dill", ".bin"})
ALLOWED_AUDIO: dict[str, dict[str, str]] = {
    "silero-vad-onnx": {"licence": "MIT"},
}


class UnverifiedAudioCheckpointError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise UnverifiedAudioCheckpointError(f"refused audio checkpoint path: {exc}") from exc
    with os.fdopen(fd, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def assert_vram_budget(estimated_mib: int | float) -> None:
    if estimated_mib > VRAM_CAP_MIB:
        raise UnverifiedAudioCheckpointError(
            f"vocal_dereverb VRAM estimate {estimated_mib} MiB exceeds cap {VRAM_CAP_MIB} MiB"
        )


def assert_commercial_mit_audio_checkpoint(
    path: Path,
    expected_sha256: str,
    *,
    licence: str = "MIT",
    model_id: str,
) -> None:
    if licence != "MIT":
        raise UnverifiedAudioCheckpointError("only MIT audio checkpoints are allowed")
    entry = ALLOWED_AUDIO.get(model_id)
    if not entry or entry.get("licence") != "MIT":
        raise UnverifiedAudioCheckpointError(f"audio model_id {model_id!r} is not in MIT allowlist")
    if path.is_symlink() or not path.is_file() or path.resolve() != path.absolute():
        raise UnverifiedAudioCheckpointError("audio checkpoint must be a regular non-symlink file")
    suf = path.suffix.lower()
    if suf in REFUSED_WEIGHT_SUFFIXES or suf not in ALLOWED_SUFFIXES:
        raise UnverifiedAudioCheckpointError(f"unverified checkpoint format {suf!r} refused (allowlisted: .onnx)")
    if not expected_sha256 or not HEX64_RE.fullmatch(expected_sha256):
        raise UnverifiedAudioCheckpointError("checkpoint sha256 must be a valid 64-hex digest")
    digest = sha256_file(path)
    if digest != expected_sha256.lower():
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
