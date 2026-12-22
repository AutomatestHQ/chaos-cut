#!/usr/bin/env python3
"""
retro Formula v8.1 — Shared Episode Media Packager & Closed-Hole / Glow-Unmixing Chroma-Key Guardrails
Codifies 4 battle-tested production laws:
  1. `chroma_key_strict_ff00ff`: Clears pure #FF00FF globally (including enclosed interior cutouts like
     rotary phone cords, cage bars, tape reels, and under-arm gaps), unmixes warm-crimson ('warm') or
     astral-cyan ('cyan') outer light halos blended over #FF00FF into proportional semi-transparent RGB,
     and neutralizes 3px anti-aliased magenta spill on dark outlines while preserving interior purples.
  2. `snap_16bit_plate_png`: Eliminates 8x8 JPEG DCT micro-noise on pixel-art plates via half-resolution
     palette quantization (`Dither.NONE`) + 2x integer `NEAREST` upscale (~75% smaller PNGs).
  3. `extract_audio_only_bgm_m4a`: Enforces `-vn` + `ffprobe` zero-video assertion on 48 kHz `.m4a` stems.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
import numpy as np
from PIL import Image
from scipy import ndimage
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent)); import house_standards  # house numbers, no literals


def chroma_key_strict_ff00ff(img_rgba: Image.Image, unmix_glow: str = "none") -> Image.Image:
    arr = np.array(img_rgba.convert("RGBA"), dtype=np.float32)
    r, g, b, a = arr[..., 0], arr[..., 1], arr[..., 2], arr[..., 3]

    rb_diff = np.abs(r - b)
    mag_dom = np.minimum(r, b) - g
    is_bg = (r > 196.0) & (b > 196.0) & (g < 82.0) & (rb_diff < 48.0) & (mag_dom > 125.0)
    a[is_bg] = 0.0

    if unmix_glow == "warm":
        cand = (~is_bg) & (r > 165.0) & (b > g * 0.85 + 22.0) & ((r - g) > 70.0)
        glow_zone = ndimage.binary_propagation(ndimage.binary_dilation(is_bg, iterations=2) & cand, mask=cand)
        b_true = g * 0.70
        k = np.clip((b - b_true) / np.maximum(1.0, 255.0 - b_true), 0.0, 1.0)
        use = glow_zone & (k > 0.08)
        alpha_g = np.clip((1.0 - k) ** 1.15, 0.0, 1.0)
        safe_a = np.maximum(alpha_g, 0.05)
        r = np.where(use, np.clip((r - 255.0 * k) / safe_a, 200.0, 255.0), r)
        g = np.where(use, np.clip(g / safe_a, 0.0, 255.0), g)
        b = np.where(use, np.clip((b - 255.0 * k) / safe_a, 0.0, 90.0), b)
        a = np.where(use, alpha_g * 255.0, a)
    elif unmix_glow == "cyan":
        cand = (~is_bg) & (b > 140.0) & (r > 95.0) & (r > g * 0.52)
        glow_zone = ndimage.binary_dilation(is_bg, iterations=14) & cand
        k = np.clip((r - g * 0.30) / np.maximum(1.0, 255.0 - g * 0.30), 0.0, 1.0)
        use = glow_zone & (k > 0.08)
        alpha_g = np.clip(1.0 - 0.72 * k, 0.15, 1.0)
        r = np.where(use, np.minimum(r * 0.32, 56.0), r)
        g = np.where(use, np.maximum(g, 189.0 * (1.0 - 0.3 * k)), g)
        b = np.where(use, 248.0, b)
        a = np.where(use, alpha_g * a, a)

    is_trans = a < 10.0
    b1 = ndimage.binary_dilation(is_trans, iterations=1) & (~is_trans)
    b3 = ndimage.binary_dilation(is_trans, iterations=3) & (~is_trans)
    a[b3 & (rb_diff < 54.0) & (mag_dom > 82.0)] *= 0.15
    a[b1 & (rb_diff < 56.0) & (mag_dom > 48.0)] *= 0.35

    mag_excess = np.minimum(r, b) - g
    spill = b3 & (a > 0.0) & (rb_diff < 58.0) & (mag_excess > 14.0)
    neutral_cap = g + np.maximum(0.0, (r - b) * 0.5) + 6.0
    r = np.where(spill, np.minimum(r, neutral_cap), r)
    b = np.where(spill, np.minimum(b, g + 8.0), b)

    out = np.stack([np.clip(r, 0, 255), np.clip(g, 0, 255), np.clip(b, 0, 255), np.clip(a, 0, 255)], axis=-1).astype(np.uint8)
    return Image.fromarray(out, mode="RGBA")


def snap_16bit_plate_png(src_path: Path, dst_path: Path, half_size: tuple[int, int], full_size: tuple[int, int], colors: int = 144) -> Path:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.open(src_path).convert("RGB").resize(half_size, Image.Resampling.BILINEAR)
    quant = im.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    snapped = quant.resize(full_size, Image.Resampling.NEAREST)
    snapped.save(dst_path, format="PNG", optimize=True, compress_level=9)
    return dst_path


def extract_audio_only_bgm_m4a(src_media: Path, dst_m4a: Path, duration_sec: float = 55.0) -> Path:
    dst_m4a.parent.mkdir(parents=True, exist_ok=True)
    fade_out_start = max(0.5, duration_sec - 1.8)
    subprocess.run(
        [
            "nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-threads", "7",
            "-ss", "0", "-t", f"{duration_sec:.2f}", "-i", str(src_media),
            "-vn", "-threads", "7",
            "-af", f"afade=t=in:st=0:d=0.08,afade=t=out:st={fade_out_start:.2f}:d=1.8",  # REVAMP: no single-pass loudnorm; master_linear.sh sets the house loudness on the mix
            "-c:a", "aac", "-b:a", "256k", "-ar", str(int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))), str(dst_m4a),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=index", "-of", "csv=p=0", str(dst_m4a)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if probe.stdout.strip():
        raise RuntimeError(f"Video stream leaked into audio stem {dst_m4a}!")
    return dst_m4a
