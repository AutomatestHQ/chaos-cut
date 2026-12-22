#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded frame decode. Never accumulates a whole clip in RAM."""
from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from pathlib import Path

import numpy as np


def iter_bgr_frames(path: str | Path, *, max_frames: int | None = None) -> Iterator[np.ndarray]:
    import cv2

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise FileNotFoundError(f"cannot open video: {path}")
    n = 0
    try:
        while True:
            if max_frames is not None and n >= max_frames:
                break
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            n += 1
            yield frame
    finally:
        cap.release()


def windowed_frames(path: str | Path, radius: int, *, max_frames: int | None = None) -> Iterator[tuple[int, list[np.ndarray]]]:
    """Yield (index, frames[i-radius:i+radius]) using a ring buffer."""
    if radius < 0:
        raise ValueError("radius must be >= 0")
    buf: deque[np.ndarray] = deque()
    emit = 0
    seen = 0

    def _window(center: int) -> list[np.ndarray]:
        left = max(0, center - radius)
        right = min(seen, center + radius + 1)
        start = seen - len(buf)
        return [buf[i - start] for i in range(left, right)]

    def _drop_unneeded() -> None:
        oldest = max(0, emit - radius)
        while buf and (seen - len(buf)) < oldest:
            buf.popleft()

    for frame in iter_bgr_frames(path, max_frames=max_frames):
        buf.append(frame)
        seen += 1
        while emit + radius < seen:
            yield emit, _window(emit)
            emit += 1
            _drop_unneeded()
    while emit < seen:
        yield emit, _window(emit)
        emit += 1
        _drop_unneeded()
