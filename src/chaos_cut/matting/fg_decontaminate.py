"""Two-pass blur-fusion foreground color decontamination."""
from __future__ import annotations

import numpy as np


def _box_blur_1d(vec: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return vec.astype(np.float32)
    k = 2 * radius + 1
    padded = np.pad(vec.astype(np.float32), (radius, radius), mode="edge")
    csum = np.cumsum(padded, dtype=np.float64)
    window = csum[k - 1 :] - np.concatenate(([0.0], csum[:-k]))
    return (window / float(k)).astype(np.float32)


def _box_blur(img: np.ndarray, radius: int) -> np.ndarray:
    src = img.astype(np.float32)
    if radius <= 0:
        return src
    tmp = np.apply_along_axis(lambda m: _box_blur_1d(m, radius), 1, src)
    return np.apply_along_axis(lambda m: _box_blur_1d(m, radius), 0, tmp)


def _blur_pair(img: np.ndarray, alpha: np.ndarray, radius: int) -> tuple[np.ndarray, np.ndarray]:
    a = alpha.astype(np.float32)
    if a.ndim == 2:
        a3 = a[..., None]
    else:
        a3 = a
    fg = img.astype(np.float32) * a3
    bg = img.astype(np.float32) * (1.0 - a3)
    est_fg = _box_blur(fg, radius) / (_box_blur(a3, radius) + 1e-5)
    est_bg = _box_blur(bg, radius) / (_box_blur(1.0 - a3, radius) + 1e-5)
    return est_fg, est_bg


def decontaminate_foreground(img: np.ndarray, alpha: np.ndarray, *, r1: int = 90, r2: int = 6) -> np.ndarray:
    src = img.astype(np.float32)
    if src.max() > 1.5:
        src = src / 255.0
    a = alpha.astype(np.float32)
    if a.max() > 1.5:
        a = a / 255.0
    a3 = a[..., None] if a.ndim == 2 else a
    height = int(src.shape[0])
    scale = max(height / 1920.0, 1.0 / 1920.0)
    radii = (max(1, int(round(r1 * scale))), max(1, int(round(r2 * scale))))
    clean = src
    est_fg = src
    for radius in radii:
        est_fg, est_bg = _blur_pair(clean, a, radius)
        clean = np.clip(est_fg + a3 * (src - a3 * est_fg - (1.0 - a3) * est_bg), 0.0, 1.0)
    unknown = (a > 0.05) & (a < 0.95)
    if np.any(unknown):
        clean[unknown] = est_fg[unknown]
    return np.clip(clean, 0.0, 1.0)


def halo_spill_score(img: np.ndarray, alpha: np.ndarray, spill_rgb: tuple[float, float, float]) -> float:
    src = img.astype(np.float32)
    if src.max() > 1.5:
        src = src / 255.0
    a = alpha.astype(np.float32)
    if a.max() > 1.5:
        a = a / 255.0
    band = (a > 0.05) & (a < 0.95)
    if not np.any(band):
        return 0.0
    spill = np.array(spill_rgb, dtype=np.float32)
    dominant = int(np.argmax(spill))
    others = [i for i in range(3) if i != dominant]
    excess = src[band][:, dominant] - src[band][:, others].mean(axis=1)
    return float(np.mean(np.clip(excess, 0.0, None)))
