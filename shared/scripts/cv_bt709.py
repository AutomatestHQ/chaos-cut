#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shared pure-OpenCV/NumPy BT.709 color-space, Immerkaer noise, and O(N) guided filter helpers."""
from __future__ import annotations

import math

import cv2
import numpy as np


def yuv444p_to_ycrcb_f32(planes_3chw: np.ndarray) -> np.ndarray:
    """Convert raw FFmpeg planar YCbCr (3, H, W) to interleaved float32 (H, W, 3) [Y, Cr, Cb]."""
    return np.stack([planes_3chw[0], planes_3chw[2], planes_3chw[1]], axis=-1).astype(np.float32)


def ycrcb_to_yuv444p_u8(ycrcb: np.ndarray) -> np.ndarray:
    """Convert interleaved float32 (H, W, 3) [Y, Cr, Cb] back to FFmpeg planar (3, H, W) [Y, Cb, Cr] uint8."""
    arr = np.clip(ycrcb + 0.5, 0.0, 255.0).astype(np.uint8)
    return np.stack([arr[..., 0], arr[..., 2], arr[..., 1]], axis=0)


def bgr_to_ycrcb_bt709(bgr: np.ndarray) -> np.ndarray:
    """Convert BGR (0..255) to TV-range Rec.709 [Y, Cr, Cb] float32 (exact BT.709 matrix, never BT.601)."""
    arr = bgr.astype(np.float32)
    b, g, r = arr[..., 0] / 255.0, arr[..., 1] / 255.0, arr[..., 2] / 255.0
    y_01 = 0.2126 * r + 0.7152 * g + 0.0722 * b
    cr_s = (r - y_01) / 1.5748
    cb_s = (b - y_01) / 1.8556
    return np.stack([16.0 + 219.0 * y_01, 128.0 + 224.0 * cr_s, 128.0 + 224.0 * cb_s], axis=-1).astype(np.float32)


def ycrcb_to_bgr_bt709(ycrcb: np.ndarray) -> np.ndarray:
    """Convert TV-range Rec.709 [Y, Cr, Cb] to BGR uint8 using exact BT.709 coefficients (never BT.601)."""
    y_01 = (ycrcb[..., 0].astype(np.float32) - 16.0) / 219.0
    cr_s = (ycrcb[..., 1].astype(np.float32) - 128.0) / 224.0
    cb_s = (ycrcb[..., 2].astype(np.float32) - 128.0) / 224.0
    r = (y_01 + 1.5748 * cr_s) * 255.0
    g = (y_01 - 0.187324 * cb_s - 0.468124 * cr_s) * 255.0
    b = (y_01 + 1.8556 * cb_s) * 255.0
    return np.clip(np.stack([b, g, r], axis=-1) + 0.5, 0.0, 255.0).astype(np.uint8)


def guided_filter_gray(guide: np.ndarray, src: np.ndarray, radius: int, eps: float) -> np.ndarray:
    """He et al. fast edge-preserving O(N) guided filter implemented purely via cv2.boxFilter + NumPy."""
    g = np.asarray(guide, dtype=np.float32)
    p = np.asarray(src, dtype=np.float32)
    k = 2 * max(1, int(radius)) + 1
    ksize = (k, k)
    mean_i = cv2.boxFilter(g, cv2.CV_32F, ksize, borderType=cv2.BORDER_REFLECT_101)
    mean_p = cv2.boxFilter(p, cv2.CV_32F, ksize, borderType=cv2.BORDER_REFLECT_101)
    corr_ip = cv2.boxFilter(g * p, cv2.CV_32F, ksize, borderType=cv2.BORDER_REFLECT_101)
    corr_ii = cv2.boxFilter(g * g, cv2.CV_32F, ksize, borderType=cv2.BORDER_REFLECT_101)
    cov_ip = corr_ip - mean_i * mean_p
    var_i = np.maximum(0.0, corr_ii - mean_i * mean_i)
    a = cov_ip / (var_i + float(eps))
    b = mean_p - a * mean_i
    mean_a = cv2.boxFilter(a, cv2.CV_32F, ksize, borderType=cv2.BORDER_REFLECT_101)
    mean_b = cv2.boxFilter(b, cv2.CV_32F, ksize, borderType=cv2.BORDER_REFLECT_101)
    return mean_a * g + mean_b


def immerkaer_sigma(y_f32: np.ndarray) -> float:
    """Fast 2D Laplacian Immerkaer noise standard deviation estimate (8-bit luma units)."""
    img = np.asarray(y_f32, dtype=np.float32)
    h, w = img.shape[:2]
    if h < 4 or w < 4:
        return 0.0
    kernel = np.array([[1.0, -2.0, 1.0], [-2.0, 4.0, -2.0], [1.0, -2.0, 1.0]], dtype=np.float32)
    resp = np.abs(cv2.filter2D(img, cv2.CV_32F, kernel))[1:-1, 1:-1]
    return float(resp.sum() * math.sqrt(0.5 * math.pi) / (6.0 * (w - 2) * (h - 2)))
