#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""PyAV-free FFmpeg PCM decoder for Whisper and offline audio analysis.

Decodes any local media file via FFmpeg to a writable, contiguous 1D float32
numpy array at 16 kHz mono (by default). Never imports PyAV (`av`).
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from ffmpeg_safe import FFmpegGuardError, check_input_safety as _check_input_safety


class AudioDecodeError(RuntimeError):
    """Raised when FFmpeg PCM decoding fails or violates safety/integrity checks."""


def _stderr_snippet(stderr: bytes | str | None, limit: int = 400) -> str:
    if not stderr:
        return ""
    text = stderr.decode("utf-8", errors="replace") if isinstance(stderr, (bytes, bytearray)) else str(stderr)
    compact = " ".join(text.strip().split())
    return compact[:limit]


def decode_audio_16k_mono_f32(
    path: str | Path,
    *,
    sample_rate: int = 16000,
    threads: int | None = 7,
    timeout: float = 900,
    use_nice: bool = True,
    allow_empty: bool = False,
):
    """Decode local audio/media file to contiguous writable 1D float32 PCM via FFmpeg."""
    import numpy as np

    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
        raise AudioDecodeError(f"sample_rate must be a positive int, got {sample_rate!r}")
    if isinstance(timeout, bool) or not math.isfinite(float(timeout)) or float(timeout) <= 0.0:
        raise AudioDecodeError(f"timeout must be a positive finite number, got {timeout!r}")
    if threads is not None and (isinstance(threads, bool) or not isinstance(threads, int) or threads <= 0):
        raise AudioDecodeError(f"threads must be a positive int or None, got {threads!r}")

    raw_path = str(path).strip() if path is not None else ""
    if not raw_path:
        raise AudioDecodeError("audio path is empty")

    try:
        _check_input_safety([raw_path])
    except FFmpegGuardError as exc:
        raise AudioDecodeError(f"unsafe audio input {raw_path!r}: {exc}") from exc

    p = Path(raw_path)
    if not p.is_file():
        raise AudioDecodeError(f"audio file not found or not a regular file: {p}")

    cmd: list[str] = []
    if use_nice and os.name == "posix" and shutil.which("nice"):
        cmd.extend(["nice", "-n", "10"])
    cmd.extend(["ffmpeg", "-nostdin", "-v", "error"])
    if threads is not None:
        cmd.extend(["-threads", str(threads)])
    cmd.extend([
        "-protocol_whitelist", "file",
        "-i", str(p),
        "-f", "f32le",
        "-acodec", "pcm_f32le",
        "-ac", "1",
        "-ar", str(sample_rate),
        "-",
    ])

    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=float(timeout),
        )
    except subprocess.TimeoutExpired as exc:
        raise AudioDecodeError(f"ffmpeg PCM decode timed out after {float(timeout):.1f}s for {p}") from exc
    except OSError as exc:
        raise AudioDecodeError(f"failed to execute ffmpeg for {p}: {exc}") from exc

    if proc.returncode != 0:
        detail = _stderr_snippet(proc.stderr)
        suffix = f": {detail}" if detail else ""
        raise AudioDecodeError(f"ffmpeg PCM decode failed (rc={proc.returncode}) for {p}{suffix}")

    raw = proc.stdout or b""
    if len(raw) % 4 != 0:
        raise AudioDecodeError(f"ffmpeg returned non-4-byte-aligned f32le PCM ({len(raw)} bytes) for {p}")
    if not raw:
        if allow_empty:
            return np.zeros(0, dtype=np.float32)
        raise AudioDecodeError(f"ffmpeg decoded empty PCM (0 bytes) for {p}")

    pcm = np.frombuffer(raw, dtype="<f4").astype(np.float32, copy=True)
    if not np.all(np.isfinite(pcm)):
        raise AudioDecodeError(f"ffmpeg decoded non-finite (NaN/Inf) PCM samples for {p}")
    return pcm
