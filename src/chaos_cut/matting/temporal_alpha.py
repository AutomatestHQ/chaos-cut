"""Motion-gated temporal alpha EMA for static hair edges."""
from __future__ import annotations

import numpy as np


def temporal_ema(frames: list[np.ndarray], *, beta_static: float = 0.35) -> list[np.ndarray]:
    if not frames:
        return []
    out = [frames[0].astype(np.float32)]
    prev = out[0]
    prev_raw = out[0]
    for cur in frames[1:]:
        cur_f = cur.astype(np.float32)
        motion = np.abs(cur_f - prev_raw)
        edge = (cur_f > 0.03) & (cur_f < 0.97)
        beta = np.where(edge & (motion < 0.02), beta_static, 1.0).astype(np.float32)
        blended = beta * cur_f + (1.0 - beta) * prev
        out.append(blended)
        prev = blended
        prev_raw = cur_f
    return out


def temporal_variance(frames: list[np.ndarray]) -> float:
    stack = np.stack([f.astype(np.float32) for f in frames], axis=0)
    return float(np.mean(np.var(stack, axis=0)))
