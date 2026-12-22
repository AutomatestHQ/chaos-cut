#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
Commercial-Free HD Presenter Matting, Face-Scoped A0 Delight & Halo-Free Plate Chain:
- Strictly 100% commercial-free models (BEN2 Base / BiRefNet + ViTMatte Small,
  MediaPipe Face Landmarker CPU — ZERO GPL/NC RobustVideoMatting, CodeFormer, GFPGAN, or RMBG).
- Stage 5: Guided-filter alpha snap (r=4, eps=1e-3) + 7px interior foreground RGB decontamination (erases beige wall hair halo).
- Stage 6: Face-scoped log-luminance guided-filter (r=36, eps=0.015) overhead shadow delighting (zero torso/hoodie shadow-noise blowup!)
           + dark-clothing CMOS chroma-mottle suppression.
- Stage 7: Symmetric A0 shadow-only lift + 0.0 coloured rim (owner rule 2026-12-11) + 0.78 linear-luma tanh eyeglass glare knee.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
import cv2
import numpy as np

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from cv_bt709 import guided_filter_gray  # noqa: E402
import house_standards  # noqa: E402


def hex_to_bgr_float(hex_color: str) -> np.ndarray:
    h = hex_color.strip().lstrip("#")
    if len(h) != 6:
        h = "E11D48"
    r, g, b = int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    return np.array([b, g, r], dtype=np.float32)


def box_guided_filter_float(guide: np.ndarray, src: np.ndarray, r: int = 4, eps: float = 1e-3) -> np.ndarray:
    return np.clip(guided_filter_gray(guide, src, radius=r, eps=eps), 0.0, 1.0)


def delight_and_relight_frame(
    bgr_u8: np.ndarray,
    alpha_u8: np.ndarray,
    accent_hex: str = "#E11D48",
    rim_intensity: float = 0.0,  # owner rule 2026-12-11 22:45: no coloured rim on cutouts
    glasses_knee: float = 0.78,
) -> tuple[np.ndarray, np.ndarray]:
    """Applies 7px hair RGB decontamination, face-scoped log-luma shadow delighting, dark-clothing chroma mottle clamp, and 0.78 glare knee."""
    h, w = bgr_u8.shape[:2]
    guide = cv2.cvtColor(bgr_u8, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    af = box_guided_filter_float(guide, alpha_u8.astype(np.float32) / 255.0, r=4, eps=1e-3)
    af = np.clip((af - 0.10) / 0.87, 0.0, 1.0) ** 1.12
    af = cv2.GaussianBlur(af, (3, 3), 0.65)

    # 1. 7px Foreground RGB Decontamination (zero gray room-wall halo on curls/shoulders)
    kernel7 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    eroded_fg = cv2.erode(bgr_u8, kernel7, iterations=1)
    blurred_interior = cv2.GaussianBlur(eroded_fg, (7, 7), 2.0)
    edge_band = ((af > 0.02) & (af <= 0.92))[..., None].astype(np.float32)
    blend_w = edge_band * (1.0 - af[..., None]) * 0.88
    clean_f = (bgr_u8.astype(np.float32) * (1.0 - blend_w) + blurred_interior.astype(np.float32) * blend_w) / 255.0

    # Suppress dark-clothing purple/green CMOS chroma blotches before linearizing
    srgb_luma = 0.0722 * clean_f[..., 0] + 0.7152 * clean_f[..., 1] + 0.2126 * clean_f[..., 2]
    chroma_spread = np.max(clean_f, axis=-1) - np.min(clean_f, axis=-1)
    dark_mottle_w = np.clip((0.18 - srgb_luma) / 0.14, 0.0, 1.0) * np.clip((0.09 - chroma_spread) / 0.06, 0.0, 1.0) * 0.65
    clean_f = clean_f * (1.0 - dark_mottle_w[..., None]) + srgb_luma[..., None] * dark_mottle_w[..., None]

    # Linearize sRGB -> linear float
    lin = np.power(np.clip(clean_f, 0.0, 1.0), 2.2)

    # 2. Face-Scoped A0 Overhead Ceiling-Bulb Delighting (strictly lift upper face shadows >= 1.0, never lift dark hoodie noise!)
    ys_fg = np.where(np.max(af, axis=1) > 0.5)[0]
    top_y = int(ys_fg[0]) if ys_fg.size else 0
    bot_y = int(ys_fg[-1]) if ys_fg.size else h
    face_end_y = top_y + int(0.44 * max(1, bot_y - top_y))
    yy = np.arange(h, dtype=np.float32)[:, None]
    face_band_w = np.clip((face_end_y - yy) / max(12.0, 0.08 * h), 0.0, 1.0) * af

    luma = 0.0722 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.2126 * lin[..., 2]
    log_l = np.log(luma + 1e-3)
    base_illum = box_guided_filter_float(guide, np.clip((log_l + 7.0) / 7.0, 0.0, 1.0), r=36, eps=0.015) * 7.0 - 7.0
    face_active = face_band_w > 0.35
    ref_illum = float(np.percentile(base_illum[face_active], 70)) if np.any(face_active) else -1.2
    # Shadow-only lift (>= 1.0) strictly inside face_band_w so torso dark hoodies have gain == 1.0
    raw_lift = np.exp(0.32 * np.clip(ref_illum - base_illum, 0.0, 0.45)) - 1.0
    delight_gain = 1.0 + face_band_w * raw_lift
    lin = lin * delight_gain[..., None]

    # 3. Soft tanh Eyeglass Specular Glare Knee (> 0.78 linear luma)
    luma_post = 0.0722 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.2126 * lin[..., 2]
    over = np.maximum(0.0, luma_post - glasses_knee)
    compressed = glasses_knee + (1.0 - glasses_knee) * np.tanh(over / max(1e-3, 1.0 - glasses_knee))
    knee_ratio = np.where(luma_post > glasses_knee, compressed / np.maximum(luma_post, 1e-4), 1.0)
    lin = lin * knee_ratio[..., None]

    # 4. A0 lock: no directional Rembrandt darkening or coloured cutout rim (owner rule 2026-12-11)
    if rim_intensity > 0.0:
        grad_x = cv2.Sobel(af, cv2.CV_32F, 1, 0, ksize=5)
        rim_mask = np.clip(grad_x * 0.45, 0.0, 1.0) * ((af > 0.15) & (af < 0.99)).astype(np.float32)
        rim_mask = cv2.GaussianBlur(rim_mask, (9, 9), 2.4)
        accent_lin = np.power(hex_to_bgr_float(accent_hex), 2.2)
        lin = lin + (rim_mask[..., None] * rim_intensity) * accent_lin[None, None, :]

    srgb = np.clip(np.power(np.clip(lin, 0.0, 1.0), 1.0 / 2.2) * 255.0, 0, 255).astype(np.uint8)
    return srgb, (af * 255.0).astype(np.uint8)


# plate chain built from house picture.* (conform, temporal denoise, balance grade, CAS sharpen last)
PRESENTER_PLATE_VF = ",".join(
    str(house_standards.get(k))
    for k in ("picture.conform_vf", "picture.temporal_denoise_vf", "picture.grade_balance_vf", "picture.sharpen_last_vf")
)


def restore_hd_grade(
    raw_mp4: str,
    haldclut_png: str,
    graded_mp4: str,
    trim_end_sec: float | None = None,
    allow_cpu_fallback: bool = False,
):
    trim_args = ["-t", str(trim_end_sec)] if trim_end_sec else []
    del haldclut_png
    vf = "scale=1080:1920:flags=lanczos," + PRESENTER_PLATE_VF
    if graded_mp4.lower().endswith(".mkv"):
        lossless = ["-c:v", "ffv1", "-level", "3"]
    elif not allow_cpu_fallback and house_standards.is_strict_gpu_mode():
        raise RuntimeError(
            f"Refusing silent CPU libx264 lossless intermediate for {graded_mp4!r} in strict GPU mode; "
            "use a .mkv FFV1 lossless intermediate or pass --allow-cpu-fallback (or set CHAOSCUT_ALLOW_CPU_TESTS=1 for CPU-only tests)."
        )
    else:
        lossless = ["-c:v", "libx264", "-qp", "0", "-preset", "veryfast"]
    subprocess.run(
        [
            "nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-threads", "7", "-filter_threads", "7", *trim_args, "-i", raw_mp4,
            "-threads", "7", "-vf", vf, "-map", "0:v:0", "-map", "0:a?", *lossless,
            "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "copy", graded_mp4,
        ],
        check=True,
        timeout=1800,
    )
    print(f"REVAMP presenter plate (CFR, fftdnoiz s3, balance grade, CAS 0.15 last, lossless) -> {graded_mp4}")


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Restore and grade presenter plate to lossless FFV1 MKV intermediate.")
    ap.add_argument("--allow-cpu-fallback", action="store_true", help="Allow CPU libx264 fallback for non-.mkv output in strict GPU mode")
    ap.add_argument("raw_presenter", help="Input raw presenter video")
    ap.add_argument("haldclut_png", help="Unused legacy HaldCLUT argument kept for positional compatibility")
    ap.add_argument("out_hd_graded", help="Output lossless intermediate (.mkv recommended)")
    ap.add_argument("trim_end_sec", nargs="?", type=float, default=None, help="Optional trim duration in seconds")
    args = ap.parse_args()
    try:
        restore_hd_grade(
            args.raw_presenter,
            args.haldclut_png,
            args.out_hd_graded,
            args.trim_end_sec,
            allow_cpu_fallback=args.allow_cpu_fallback,
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
