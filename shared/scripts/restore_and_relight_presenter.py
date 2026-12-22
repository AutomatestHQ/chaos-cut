#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Commercial-safe 12-Stage ffmpeg/OpenCV + Open-Source AI Presenter Restoration Planner."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import struct
import sys
from typing import Any
import zlib

import numpy as np

from rog_digital_twin_runner import HARD_PEAK_VRAM_CEILING_GB, audit_model_list


# Clean-room, trademark-free spectral print-look presets (0 MiB GPU VRAM; CPU NumPy only).
# Presenter A-roll keeps picture.grain = none and avoids HaldCLUT darkening per house-standards.json.
SPECTRAL_STOCK_PRESETS: dict[str, dict[str, Any]] = {
    "neutral_print_v1": {
        "description": "Exact identity neutral baseline (zero lift, zero crosstalk).",
        "matrix_3x3": (
            (1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0),
            (0.0, 0.0, 1.0),
        ),
        "channel_gamma": (1.0, 1.0, 1.0),
        "shadow_floor": 0.0,
        "reinhard_strength": 0.0,
        "contrast": 1.0,
        "saturation": 1.0,
        "highlight_rolloff": 0.0,
    },
    "warm_tungsten_v1": {
        "description": "Balanced warm tungsten print emulation with gentle shadow floor.",
        "matrix_3x3": (
            (0.97, 0.03, 0.00),
            (0.01, 0.98, 0.01),
            (0.00, 0.03, 0.97),
        ),
        "channel_gamma": (0.94, 0.99, 1.06),
        "shadow_floor": 0.012,
        "reinhard_strength": 0.08,
        "contrast": 1.06,
        "saturation": 1.04,
        "highlight_rolloff": 0.06,
    },
    "cool_daylight_v1": {
        "description": "Balanced cool daylight print emulation with gentle shadow floor.",
        "matrix_3x3": (
            (0.96, 0.02, 0.02),
            (0.01, 0.98, 0.01),
            (0.00, 0.02, 0.98),
        ),
        "channel_gamma": (1.05, 1.00, 0.93),
        "shadow_floor": 0.010,
        "reinhard_strength": 0.05,
        "contrast": 1.04,
        "saturation": 0.98,
        "highlight_rolloff": 0.04,
    },
}


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def write_identity_hald_png(out_path: Path, level: int = 8) -> dict[str, int | str]:
    if level < 2 or level > 16:
        raise ValueError("Hald level must be between 2 and 16")
    cube = level * level
    dim = level * cube
    max_v = cube - 1
    raw_rows = bytearray()
    pixel_index = 0
    for _y in range(dim):
        raw_rows.append(0)
        for _x in range(dim):
            r_i = pixel_index % cube
            g_i = (pixel_index // cube) % cube
            b_i = (pixel_index // (cube * cube)) % cube
            raw_rows.append(round(r_i * 255 / max_v))
            raw_rows.append(round(g_i * 255 / max_v))
            raw_rows.append(round(b_i * 255 / max_v))
            pixel_index += 1
    ihdr = struct.pack(">IIBBBBB", dim, dim, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    png_bytes = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(png_bytes)
    return {"path": str(out_path), "level": level, "width": dim, "height": dim, "colors": cube**3}


def _write_rgb_png(out_path: Path, rgb_u8: np.ndarray) -> None:
    arr = np.asarray(rgb_u8, dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError("rgb_u8 must have shape (height, width, 3)")
    height, width, _ = arr.shape
    filter_col = np.zeros((height, 1), dtype=np.uint8)
    raw_rows = np.concatenate((filter_col, arr.reshape(height, width * 3)), axis=1).tobytes()
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(raw_rows, level=6)
    png_bytes = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(png_bytes)


def apply_reinhard_sqrt_shadow_floor(
    values: np.ndarray | float | list[float],
    floor: float = 0.015,
    reinhard_strength: float = 0.15,
) -> np.ndarray:
    """Smooth hyperbolic sqrt shadow floor + optional Reinhard toe lift preserving [floor, 1.0]."""
    if not (math.isfinite(floor) and 0.0 <= floor < 0.25):
        raise ValueError("floor must be finite and in [0.0, 0.25)")
    if not (math.isfinite(reinhard_strength) and 0.0 <= reinhard_strength <= 1.0):
        raise ValueError("reinhard_strength must be finite and in [0.0, 1.0]")
    arr = np.asarray(values, dtype=np.float64)
    if not np.all(np.isfinite(arr)):
        raise ValueError("Input values must be finite")
    x = np.clip(arr, 0.0, 1.0)
    if floor == 0.0 and reinhard_strength == 0.0:
        return x.copy()
    f2 = float(floor) * float(floor)
    u = np.sqrt(f2 + (1.0 - f2) * (x * x))
    if reinhard_strength > 0.0:
        r = (2.0 * u) / (1.0 + u)
        u = (1.0 - reinhard_strength) * u + reinhard_strength * r
    return np.clip(u, 0.0, 1.0)


def _get_spectral_preset(preset_name: str) -> dict[str, Any]:
    if preset_name not in SPECTRAL_STOCK_PRESETS:
        known = ", ".join(sorted(SPECTRAL_STOCK_PRESETS))
        raise ValueError(f"Unknown spectral preset {preset_name!r}; expected one of: {known}")
    return SPECTRAL_STOCK_PRESETS[preset_name]


def evaluate_spectral_preset(rgb: np.ndarray, preset_name: str = "neutral_print_v1") -> np.ndarray:
    """Evaluate a trademark-free spectral print preset on normalized RGB samples in [0, 1]."""
    preset = _get_spectral_preset(preset_name)
    arr = np.asarray(rgb, dtype=np.float64)
    if arr.ndim < 1 or arr.shape[-1] != 3:
        raise ValueError("rgb must have trailing dimension 3")
    if not np.all(np.isfinite(arr)):
        raise ValueError("rgb values must be finite")
    x = np.clip(arr, 0.0, 1.0)
    if preset_name == "neutral_print_v1":
        return x.copy()

    contrast = float(preset["contrast"])
    if contrast != 1.0:
        lo = 0.5 * np.power(np.clip(2.0 * x, 0.0, 1.0), contrast)
        hi = 1.0 - 0.5 * np.power(np.clip(2.0 * (1.0 - x), 0.0, 1.0), contrast)
        x = np.where(x <= 0.5, lo, hi)

    gamma = np.asarray(preset["channel_gamma"], dtype=np.float64)
    x = np.power(np.clip(x, 0.0, 1.0), gamma)

    mat = np.asarray(preset["matrix_3x3"], dtype=np.float64)
    x = np.clip(x @ mat.T, 0.0, 1.0)

    sat = float(preset["saturation"])
    if sat != 1.0:
        luma = (0.2126 * x[..., 0] + 0.7152 * x[..., 1] + 0.0722 * x[..., 2])[..., None]
        x = np.clip(luma + sat * (x - luma), 0.0, 1.0)

    x = apply_reinhard_sqrt_shadow_floor(
        x,
        floor=float(preset["shadow_floor"]),
        reinhard_strength=float(preset["reinhard_strength"]),
    )

    rolloff = float(preset["highlight_rolloff"])
    if rolloff > 0.0:
        if rolloff >= 1.0:
            raise ValueError("highlight_rolloff must be in [0.0, 1.0)")
        x = (x * (1.0 + rolloff)) / (1.0 + rolloff * x * x)
    return np.clip(x, 0.0, 1.0)


def bake_spectral_cube(
    out_path: Path,
    preset_name: str = "neutral_print_v1",
    size: int = 33,
    title: str | None = None,
) -> dict[str, Any]:
    """Emit a deterministic 3D .cube LUT (R fastest, then G, then B; 0 MiB VRAM)."""
    _get_spectral_preset(preset_name)
    if size < 2 or size > 65:
        raise ValueError("LUT 3D size must be between 2 and 65")
    lut_title = (title or preset_name).replace('"', "'")
    axis = np.linspace(0.0, 1.0, size, dtype=np.float64)
    bb, gg, rr = np.meshgrid(axis, axis, axis, indexing="ij")
    grid = np.stack((rr.ravel(), gg.ravel(), bb.ravel()), axis=-1)
    mapped = evaluate_spectral_preset(grid, preset_name=preset_name)

    lines = [
        "# Generated by ChaosCut spectral LUT baker (clean-room, trademark-free)",
        f'TITLE "{lut_title}"',
        f"LUT_3D_SIZE {size}",
        "DOMAIN_MIN 0.0 0.0 0.0",
        "DOMAIN_MAX 1.0 1.0 1.0",
    ]
    lines.extend(f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in mapped)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "path": str(out_path),
        "preset": preset_name,
        "title": lut_title,
        "size": size,
        "entries": size**3,
        "vram_mib": 0,
    }


def bake_spectral_hald_png(
    out_path: Path,
    preset_name: str = "neutral_print_v1",
    level: int = 8,
) -> dict[str, Any]:
    """Emit a deterministic HaldCLUT PNG for a spectral preset (default level 8 = 512x512; 0 MiB VRAM)."""
    _get_spectral_preset(preset_name)
    if level < 2 or level > 16:
        raise ValueError("Hald level must be between 2 and 16")
    cube = level * level
    dim = level * cube
    max_v = float(cube - 1)
    idx = np.arange(dim * dim, dtype=np.int64)
    r_i = idx % cube
    g_i = (idx // cube) % cube
    b_i = idx // (cube * cube)
    grid = np.stack((r_i / max_v, g_i / max_v, b_i / max_v), axis=-1)
    mapped = evaluate_spectral_preset(grid, preset_name=preset_name)
    rgb_u8 = np.rint(mapped * 255.0).astype(np.uint8).reshape(dim, dim, 3)
    _write_rgb_png(out_path, rgb_u8)
    return {
        "path": str(out_path),
        "preset": preset_name,
        "level": level,
        "width": dim,
        "height": dim,
        "colors": cube**3,
        "vram_mib": 0,
    }


def _upsample_bilinear_rgb(src: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    in_h, in_w, _ = src.shape
    ys = np.linspace(0.0, max(in_h - 1, 0), out_h, dtype=np.float64)
    xs = np.linspace(0.0, max(in_w - 1, 0), out_w, dtype=np.float64)
    y0 = np.floor(ys).astype(np.int64)
    x0 = np.floor(xs).astype(np.int64)
    y1 = np.minimum(y0 + 1, in_h - 1)
    x1 = np.minimum(x0 + 1, in_w - 1)
    wy = (ys - y0)[:, None, None]
    wx = (xs - x0)[None, :, None]
    top = src[y0][:, x0] * (1.0 - wx) + src[y0][:, x1] * wx
    bot = src[y1][:, x0] * (1.0 - wx) + src[y1][:, x1] * wx
    return top * (1.0 - wy) + bot * wy


def generate_nps_dye_grain(
    height: int,
    width: int,
    seed: int = 0,
    amount: float = 0.015,
    coarse_weight: float = 0.65,
    fine_weight: float = 0.35,
    luma: np.ndarray | None = None,
) -> np.ndarray:
    """Opt-in 2-component (coarse + fine) zero-mean dye grain helper (CPU-only, deterministic).

    Presenter A-roll keeps picture.grain = none by default per shared/house-standards.json.
    """
    if height <= 0 or width <= 0:
        raise ValueError("height and width must be positive integers")
    if not (math.isfinite(amount) and amount >= 0.0):
        raise ValueError("amount must be finite and non-negative")
    if not (math.isfinite(coarse_weight) and math.isfinite(fine_weight) and coarse_weight >= 0.0 and fine_weight >= 0.0):
        raise ValueError("coarse_weight and fine_weight must be finite and non-negative")
    w_sum = coarse_weight + fine_weight
    if w_sum <= 0.0:
        raise ValueError("coarse_weight + fine_weight must be positive")
    if amount == 0.0:
        return np.zeros((height, width, 3), dtype=np.float64)

    rng = np.random.default_rng(seed)
    coarse_h = max(1, (height + 1) // 2)
    coarse_w = max(1, (width + 1) // 2)
    coarse_low = rng.standard_normal((coarse_h, coarse_w, 3))
    coarse = _upsample_bilinear_rgb(coarse_low, height, width)
    fine = rng.standard_normal((height, width, 3))
    combined = (coarse_weight * coarse + fine_weight * fine) / w_sum

    if luma is not None:
        y = np.asarray(luma, dtype=np.float64)
        if y.shape != (height, width):
            raise ValueError(f"luma must have shape ({height}, {width})")
        if not np.all(np.isfinite(y)):
            raise ValueError("luma values must be finite")
        yc = np.clip(y, 0.0, 1.0)
        mask = (4.0 * yc * (1.0 - yc))[..., None]
        combined = combined * mask

    combined = combined - combined.mean(axis=(0, 1), keepdims=True)
    return combined * float(amount)


def build_12stage_restoration_plan(
    input_video: Path,
    output_video: Path,
    accent_hex: str = "#0060A8",
    width: int = 1080,
    height: int = 1920,
) -> dict[str, Any]:
    stages = [
        {"stage": 1, "id": "chroma_444_upscale", "tool": "libplacebo-cas", "estVramGb": 0.35, "detail": f"Spline36 + KrigBilateral 4:4:4 chroma reconstruction to {width}x{height}"},
        {"stage": 2, "id": "linear_denoise", "tool": "oidn", "estVramGb": 1.10, "detail": "Feature-guided linear float denoise (OIDN; the house video denoiser is ffmpeg fftdnoiz, see the denoise card)"},
        {"stage": 3, "id": "pore_frequency_recovery", "tool": "opencv", "estVramGb": 0.0, "detail": "Identity-locked Lanczos + 3-frame coherent pore-coring lock (character_video_denoise.py; Real-ESRGAN banned on real faces)"},
        {"stage": 4, "id": "hair_strand_alpha", "tool": "ben2-base + vitmatte-small", "estVramGb": 3.40, "detail": "BEN2/BiRefNet + ViTMatte Small 10px trimap + 0.82/0.18 optical-flow EMA"},
        {"stage": 5, "id": "rgb_decontamination_7px", "tool": "opencv", "estVramGb": 0.25, "detail": "7px interior foreground RGB erosion (alpha > 0.92) outward into hair curls"},
        {"stage": 6, "id": "overhead_shadow_delight", "tool": "opencv", "estVramGb": 0.30, "detail": "Log-luma guided filter (r=36, eps=0.015) neutralizing 40% of top-down ceiling shadows"},
        {"stage": 7, "id": "surface_normals_and_mesh", "tool": "marigold-normals-lcm + mediapipe-face-landmarker", "estVramGb": 3.80, "detail": "2.5D Marigold normals + 0 MB VRAM CPU MediaPipe 478-landmark mesh"},
        {"stage": 8, "id": "studio_3pt_relight_glasses_knee", "tool": "ffmpeg", "estVramGb": 0.10, "detail": f"A0 shadow-only delight + 0.0 coloured rim (owner rule 2026-12-11; accent {accent_hex} is not applied at the cutout edge) + 0.78 glasses knee"},
        {"stage": 9, "id": "quotient_harmonization", "tool": "ffmpeg", "estVramGb": 0.0, "detail": "A0 BT.709 lock (relight models unused; zero identity drift)"},
        {"stage": 10, "id": "oklch_haldclut_grade", "tool": "ffmpeg", "estVramGb": 0.10, "detail": "ffmpeg balance grade (eq/curves/colorbalance, see the colour-grading card); no HaldCLUT on the presenter"},
        {"stage": 11, "id": "linear_scopes_verification", "tool": "ffmpeg", "estVramGb": 0.05, "detail": "ffmpeg signalstats/vectorscope: 60-68 IRE facial key, 3-5 IRE blacks, ~123 deg skin-tone line"},
        {"stage": 12, "id": "lightwrap_cas_grain_voice", "tool": "libplacebo-cas + deepfilternet3", "estVramGb": 0.45, "detail": "neutral light-wrap sampled from the new background (house matte.light_wrap, under 10%) + CAS 0.15 (REVAMP) + no added grain (house picture.grain)"},
    ]
    peak = max(float(s["estVramGb"]) for s in stages)
    assert peak <= HARD_PEAK_VRAM_CEILING_GB
    return {
        "inputVideo": str(input_video),
        "outputVideo": str(output_video),
        "width": width,
        "height": height,
        "accentHex": accent_hex,
        "glassesSpecularKneeLuma": 0.78,
        "stageCount": len(stages),
        "estimatedPeakStageVramGb": peak,
        "hardPeakVramCeilingGb": HARD_PEAK_VRAM_CEILING_GB,
        "stages": stages,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Commercial-safe 12-Stage ffmpeg + AI presenter restoration planner.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("audit-licenses")
    pa.add_argument("models", nargs="*")

    ph = sub.add_parser("generate-hald")
    ph.add_argument("--level", type=int, default=8)
    ph.add_argument("-o", "--out", type=Path, required=True)

    pbc = sub.add_parser("bake-cube")
    pbc.add_argument("--preset", choices=sorted(SPECTRAL_STOCK_PRESETS), default="neutral_print_v1")
    pbc.add_argument("--size", type=int, default=33)
    pbc.add_argument("--title", default=None)
    pbc.add_argument("-o", "--out", type=Path, required=True)

    pbh = sub.add_parser("bake-hald")
    pbh.add_argument("--preset", choices=sorted(SPECTRAL_STOCK_PRESETS), default="neutral_print_v1")
    pbh.add_argument("--level", type=int, default=8)
    pbh.add_argument("-o", "--out", type=Path, required=True)

    pp = sub.add_parser("plan-12stage", aliases=["plan-pipeline"])
    pp.add_argument("--input", type=Path, required=True)
    pp.add_argument("--output", type=Path, required=True)
    pp.add_argument("--accent", default="#0060A8")
    pp.add_argument("--width", type=int, default=1080)
    pp.add_argument("--height", type=int, default=1920)

    args = parser.parse_args(argv)
    if args.cmd == "audit-licenses":
        code, rep = audit_model_list(args.models)
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return code
    if args.cmd == "generate-hald":
        print(json.dumps(write_identity_hald_png(args.out, args.level), indent=2))
        return 0
    if args.cmd == "bake-cube":
        print(json.dumps(bake_spectral_cube(args.out, args.preset, args.size, args.title), indent=2))
        return 0
    if args.cmd == "bake-hald":
        print(json.dumps(bake_spectral_hald_png(args.out, args.preset, args.level), indent=2))
        return 0
    if args.cmd in ("plan-12stage", "plan-pipeline"):
        plan = build_12stage_restoration_plan(args.input, args.output, args.accent, args.width, args.height)
        print(json.dumps(plan, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
