#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Studio Camera Polish: background-locked stabilization, eyeglass specular soft-knee & neutral luma wrap (ChaosCut v4.2).

Remedies three real-world smartphone presenter artifacts without amplifying detector jitter on tripod-locked takes (#150):
  1. Background-motion stabilization: estimates rigid camera `(dx, dy)` strictly from masked static background features
     (excluding presenter alpha / foreground box). On tripod-locked takes (`bg_step_rms_ref_px <= tripod_threshold_px`),
     bypasses geometric warp completely (`dx=dy=0`, zero resampling blur). When handheld motion is detected, applies a
     wide Gaussian low-pass (`sigma >= 12.0`, default `14.0` frames) with uniform clip-level gain scaling (no harmonic
     clipping) and co-warps RGB + Alpha identically via bicubic interpolation.
  2. Upper-face eyeglass ROI (`y in [fy + 0.14*fh, fy + 0.50*fh]`) `0.76..0.96` C1 Hermite soft-knee specular roll-off
     (tames harsh ring-light glare on glasses without greying skin or shirt highlights).
  3. Optional `2.0 px` luminance-only (`0.0` Cr/Cb chroma delta, `< 0.10` house cap) studio light-wrap.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
if str(REPO_ROOT / "shared/scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import ffmpeg_safe  # noqa: E402
import house_standards  # noqa: E402


def _jitter_gate_defaults() -> dict[str, float]:
    cfg = house_standards.get("qa_thresholds.presenter_jitter_gate")
    return {
        "tripod_bg_hp_rms_px_max": float(cfg["tripod_bg_hp_rms_px_max"]),
        "default_sigma_frames": float(cfg["default_sigma_frames"]),
        "default_soft_cap_px": float(cfg["default_soft_cap_px"]),
    }


def _build_bg_mask(
    h: int,
    w: int,
    alpha_gray: np.ndarray | None,
    face_box_norm: list[float] | tuple[float, float, float, float] | None,
) -> np.ndarray:
    """Return uint8 0/255 mask of static background pixels excluding the presenter silhouette."""
    if alpha_gray is not None:
        bg = (alpha_gray < 16).astype(np.uint8) * 255
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
        return cv2.erode(bg, k, iterations=1)
    mask = np.full((h, w), 255, dtype=np.uint8)
    if face_box_norm is not None and len(face_box_norm) >= 4:
        fx, fy, fw, fh = (float(face_box_norm[0]), float(face_box_norm[1]), float(face_box_norm[2]), float(face_box_norm[3]))
        x0 = max(0, int(np.floor((fx - 0.9 * fw) * w)))
        x1 = min(w, int(np.ceil((fx + 1.9 * fw) * w)))
        y0 = max(0, int(np.floor((fy - 0.6 * fh) * h)))
        mask[y0:h, x0:x1] = 0
    else:
        x0, x1 = int(round(0.22 * w)), int(round(0.78 * w))
        mask[int(round(0.10 * h)):h, x0:x1] = 0
    return mask


def _close_proc(proc: subprocess.Popen[bytes] | None, *, pipe: str = "stdout", timeout: float = 10.0) -> int:
    if proc is None:
        return 0
    stream = getattr(proc, pipe, None)
    if stream is not None:
        try:
            stream.close()
        except OSError:
            pass
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        return proc.wait()


def _alpha_read_vf(alpha_in: Path, target_w: int, target_h: int, *, flags: str = "flags=area") -> str:
    _, _, _, apix = _probe_video(alpha_in)
    has_alpha_plane = apix.startswith(("yuva", "rgba", "bgra", "ya", "gbrap", "abgr", "argb"))
    scale_part = f"scale={target_w}:{target_h}:{flags}"
    return f"alphaextract,{scale_part}" if has_alpha_plane else scale_part


def _ref_scale(w: int, h: int) -> float:
    ref_w = 1080.0 if h >= w else 1920.0
    return ref_w / float(max(1, w))


def estimate_background_trajectory(
    fg_in: Path,
    w: int,
    h: int,
    face_boxes_norm: list[list[float] | tuple[float, float, float, float] | None],
    *,
    alpha_in: Path | None = None,
    est_width: int = 270,
    min_features: int = 12,
) -> tuple[list[tuple[float, float]], int]:
    """Estimate cumulative background camera trajectory `(cam_x, cam_y)` in full-frame px via center-referenced RANSAC LK flow."""
    ew = max(64, min(w, int(est_width)))
    eh = max(64, int(round(h * (ew / float(max(1, w))))))
    sx = float(w) / float(ew)
    sy = float(h) / float(eh)
    center_pt = np.array([ew * 0.5, eh * 0.5, 1.0], dtype=np.float64)

    rd_fg: subprocess.Popen[bytes] | None = None
    rd_a: subprocess.Popen[bytes] | None = None
    nbytes = ew * eh
    traj: list[tuple[float, float]] = []
    valid_pairs = 0
    prev_gray: np.ndarray | None = None
    prev_mask: np.ndarray | None = None
    cam_x = 0.0
    cam_y = 0.0
    idx = 0
    rd_fg_rc = 0
    rd_a_rc = 0
    _nice = ["nice", "-n", "10"] if shutil.which("nice") else []
    try:
        rd_fg = subprocess.Popen(
            [
                *_nice, "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "3", "-i", str(fg_in),
                "-vf", f"scale={ew}:{eh}:flags=area",
                "-f", "rawvideo", "-pix_fmt", "gray", "-",
            ],
            stdout=subprocess.PIPE,
        )
        if alpha_in is not None:
            a_vf = _alpha_read_vf(alpha_in, ew, eh, flags="flags=area")
            rd_a = subprocess.Popen(
                [
                    *_nice, "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "3", "-i", str(alpha_in),
                    "-vf", a_vf,
                    "-f", "rawvideo", "-pix_fmt", "gray", "-",
                ],
                stdout=subprocess.PIPE,
            )
        assert rd_fg.stdout is not None
        while True:
            buf = rd_fg.stdout.read(nbytes)
            if len(buf) < nbytes:
                break
            gray = np.frombuffer(buf, dtype=np.uint8).reshape(eh, ew)
            alp = None
            if rd_a is not None and rd_a.stdout is not None:
                abuf = rd_a.stdout.read(nbytes)
                if len(abuf) < nbytes:
                    raise RuntimeError(f"studio_camera_polish alpha_in ended early at frame {idx} (RGB/Alpha parity mismatch)")
                alp = np.frombuffer(abuf, dtype=np.uint8).reshape(eh, ew)
            box = face_boxes_norm[idx] if idx < len(face_boxes_norm) else None
            cur_mask = _build_bg_mask(eh, ew, alp, box)
            if prev_gray is None:
                traj.append((0.0, 0.0))
            else:
                step_dx, step_dy = 0.0, 0.0
                comb_mask = cv2.bitwise_and(prev_mask, cur_mask) if prev_mask is not None else cur_mask
                if int(np.count_nonzero(comb_mask)) >= ew * 8:
                    pts = cv2.goodFeaturesToTrack(
                        prev_gray,
                        maxCorners=160,
                        qualityLevel=0.01,
                        minDistance=8,
                        mask=comb_mask,
                    )
                    if pts is not None and len(pts) >= min_features:
                        nxt, st, _ = cv2.calcOpticalFlowPyrLK(
                            prev_gray,
                            gray,
                            pts,
                            None,
                            winSize=(15, 15),
                            maxLevel=2,
                        )
                        if nxt is not None and st is not None:
                            ok = st.reshape(-1) == 1
                            p0 = pts.reshape(-1, 2)[ok]
                            p1 = nxt.reshape(-1, 2)[ok]
                            if len(p0) >= min_features:
                                M, inliers = cv2.estimateAffinePartial2D(
                                    p0, p1, method=cv2.RANSAC, ransacReprojThreshold=1.5
                                )
                                if M is not None and inliers is not None and int(inliers.sum()) >= min_features:
                                    # Measure displacement at frame center so pure rotation/scale adds zero lever-arm bias
                                    mapped_center = M @ center_pt
                                    tx = float(mapped_center[0] - center_pt[0]) * sx
                                    ty = float(mapped_center[1] - center_pt[1]) * sy
                                    if abs(tx) <= 0.12 * w and abs(ty) <= 0.12 * h:
                                        step_dx, step_dy = tx, ty
                                        valid_pairs += 1
                cam_x += step_dx
                cam_y += step_dy
                traj.append((cam_x, cam_y))
            prev_gray = gray
            prev_mask = cur_mask
            idx += 1
    finally:
        rd_fg_rc = _close_proc(rd_fg, pipe="stdout")
        rd_a_rc = _close_proc(rd_a, pipe="stdout")
    if rd_fg_rc != 0 or rd_a_rc != 0:
        raise RuntimeError(f"studio_camera_polish background estimation decode failed (rd_fg_rc={rd_fg_rc}, rd_a_rc={rd_a_rc})")
    return traj, valid_pairs


def compute_stabilized_shifts_with_meta(
    face_boxes_norm: list[list[float] | tuple[float, float, float, float] | None],
    width: int,
    height: int,
    *,
    bg_trajectory_px: list[tuple[float, float]] | None = None,
    valid_bg_pairs: int | None = None,
    sigma_frames: float | None = None,
    max_shift_px: float | None = None,
    tripod_threshold_px: float | None = None,
    stabilize_mode: str = "auto",
) -> tuple[list[tuple[float, float]], dict[str, Any]]:
    """Compute stabilization shifts from background camera trajectory (bypassing completely on tripod-locked takes).

    Uses non-accumulating inter-frame step RMS in normalized 1080/1920 ref px for tripod detection (no random-walk drift)
    and uniform clip-level gain scaling instead of instantaneous tanh clipping (no 5-15 Hz harmonic distortion).
    """
    defaults = _jitter_gate_defaults()
    sigma = defaults["default_sigma_frames"] if sigma_frames is None else float(sigma_frames)
    if not math.isfinite(sigma) or sigma < 12.0:
        raise ValueError(f"sigma_frames={sigma} must be finite and >= 12.0 to avoid 5-15 Hz shake amplification (#150)")
    scale_ref = _ref_scale(width, height)
    raw_cap = defaults["default_soft_cap_px"] if max_shift_px is None else float(max_shift_px)
    if not math.isfinite(raw_cap) or raw_cap < 0.0:
        raise ValueError(f"max_shift_px={raw_cap} must be finite and >= 0.0")
    cap_ref = raw_cap
    cap_px = cap_ref / scale_ref
    raw_thr = defaults["tripod_bg_hp_rms_px_max"] if tripod_threshold_px is None else float(tripod_threshold_px)
    if not math.isfinite(raw_thr) or raw_thr < 0.0:
        raise ValueError(f"tripod_threshold_px={raw_thr} must be finite and >= 0.0")
    tripod_thr_ref = raw_thr
    n = len(bg_trajectory_px) if bg_trajectory_px is not None else len(face_boxes_norm)

    if stabilize_mode == "off":
        return [(0.0, 0.0)] * n, {
            "stabilizationMode": "off",
            "tripodLocked": False,
            "bgHpRmsPx": 0.0,
            "bgStepRmsRefPx": 0.0,
            "tripodThresholdPx": round(tripod_thr_ref, 4),
            "sigmaFrames": round(sigma, 3),
            "softTaperCapPx": round(cap_px, 4),
            "softTaperCapRefPx": round(cap_ref, 4),
            "gainScaled": False,
            "softScaleFactor": 1.0,
            "maxRawShiftPx": 0.0,
            "maxAppliedShiftPx": 0.0,
            "clampSaturatedFrames": 0,
            "shiftClampSaturationPct": 0.0,
        }

    if n <= 1 or cap_px <= 0.0 or bg_trajectory_px is None or len(bg_trajectory_px) <= 1:
        return [(0.0, 0.0)] * n, {
            "stabilizationMode": "tripod_bypass",
            "tripodLocked": True,
            "bgHpRmsPx": 0.0,
            "bgStepRmsRefPx": 0.0,
            "tripodThresholdPx": round(tripod_thr_ref, 4),
            "sigmaFrames": round(sigma, 3),
            "softTaperCapPx": round(cap_px, 4),
            "softTaperCapRefPx": round(cap_ref, 4),
            "gainScaled": False,
            "softScaleFactor": 1.0,
            "maxRawShiftPx": 0.0,
            "maxAppliedShiftPx": 0.0,
            "clampSaturatedFrames": 0,
            "shiftClampSaturationPct": 0.0,
        }

    min_pairs = max(5, int(0.5 * (n - 1)))
    if valid_bg_pairs is not None and valid_bg_pairs < min_pairs:
        return [(0.0, 0.0)] * n, {
            "stabilizationMode": "insufficient_bg_texture",
            "tripodLocked": False,
            "bgHpRmsPx": 0.0,
            "bgStepRmsRefPx": 0.0,
            "tripodThresholdPx": round(tripod_thr_ref, 4),
            "sigmaFrames": round(sigma, 3),
            "softTaperCapPx": round(cap_px, 4),
            "softTaperCapRefPx": round(cap_ref, 4),
            "gainScaled": False,
            "softScaleFactor": 1.0,
            "maxRawShiftPx": 0.0,
            "maxAppliedShiftPx": 0.0,
            "clampSaturatedFrames": 0,
            "shiftClampSaturationPct": 0.0,
        }

    cam_x = np.array([float(p[0]) for p in bg_trajectory_px], dtype=np.float64)
    cam_y = np.array([float(p[1]) for p in bg_trajectory_px], dtype=np.float64)
    # Non-accumulating inter-frame step RMS in normalized 1080/1920 ref px avoids random-walk drift false positives
    step_dx = np.diff(cam_x) * scale_ref
    step_dy = np.diff(cam_y) * scale_ref
    bg_step_rms_ref = float(np.sqrt(np.mean(step_dx * step_dx + step_dy * step_dy)))

    smooth_x = gaussian_filter1d(cam_x, sigma=sigma, mode="nearest")
    smooth_y = gaussian_filter1d(cam_y, sigma=sigma, mode="nearest")
    raw_dx = smooth_x - cam_x
    raw_dy = smooth_y - cam_y
    bg_hp_rms = float(np.sqrt(np.mean(raw_dx * raw_dx + raw_dy * raw_dy))) * scale_ref
    max_raw = float(np.max(np.maximum(np.abs(raw_dx), np.abs(raw_dy))))

    if bg_step_rms_ref <= tripod_thr_ref:
        return [(0.0, 0.0)] * n, {
            "stabilizationMode": "tripod_bypass",
            "tripodLocked": True,
            "bgHpRmsPx": round(bg_hp_rms, 4),
            "bgStepRmsRefPx": round(bg_step_rms_ref, 4),
            "tripodThresholdPx": round(tripod_thr_ref, 4),
            "sigmaFrames": round(sigma, 3),
            "softTaperCapPx": round(cap_px, 4),
            "softTaperCapRefPx": round(cap_ref, 4),
            "gainScaled": False,
            "softScaleFactor": 1.0,
            "maxRawShiftPx": round(max_raw, 4),
            "maxAppliedShiftPx": 0.0,
            "clampSaturatedFrames": 0,
            "shiftClampSaturationPct": 0.0,
        }

    # Uniform clip-level gain scaling preserves spectral linearity (zero per-frame harmonic clipping)
    gain = min(1.0, cap_px / max(max_raw, 1e-9))
    dx = raw_dx * gain
    dy = raw_dy * gain
    max_applied = float(np.max(np.maximum(np.abs(dx), np.abs(dy))))
    return [(float(dx[i]), float(dy[i])) for i in range(n)], {
        "stabilizationMode": "background_handheld_uniform_scale",
        "tripodLocked": False,
        "bgHpRmsPx": round(bg_hp_rms, 4),
        "bgStepRmsRefPx": round(bg_step_rms_ref, 4),
        "tripodThresholdPx": round(tripod_thr_ref, 4),
        "sigmaFrames": round(sigma, 3),
        "softTaperCapPx": round(cap_px, 4),
        "softTaperCapRefPx": round(cap_ref, 4),
        "gainScaled": bool(gain < 1.0),
        "softScaleFactor": round(gain, 4),
        "maxRawShiftPx": round(max_raw, 4),
        "maxAppliedShiftPx": round(max_applied, 4),
        "clampSaturatedFrames": 0,
        "shiftClampSaturationPct": 0.0,
    }


def compute_stabilized_shifts(
    face_boxes_norm: list[list[float] | tuple[float, float, float, float] | None],
    width: int,
    height: int,
    *,
    bg_trajectory_px: list[tuple[float, float]] | None = None,
    sigma_frames: float | None = None,
    max_shift_px: float | None = None,
    tripod_threshold_px: float | None = None,
    stabilize_mode: str = "auto",
) -> list[tuple[float, float]]:
    """Compute per-frame sub-pixel `(dx, dy)` stabilization offsets from background trajectory (zeros on tripod takes)."""
    shifts, _ = compute_stabilized_shifts_with_meta(
        face_boxes_norm,
        width,
        height,
        bg_trajectory_px=bg_trajectory_px,
        sigma_frames=sigma_frames,
        max_shift_px=max_shift_px,
        tripod_threshold_px=tripod_threshold_px,
        stabilize_mode=stabilize_mode,
    )
    return shifts


def cowarp_rgb_and_alpha(
    rgb_u8: np.ndarray,
    alpha_u8: np.ndarray | None,
    dx: float,
    dy: float,
) -> tuple[np.ndarray, np.ndarray | None]:
    """Co-warp RGB (`INTER_CUBIC`, `BORDER_REFLECT_101`) and Alpha (`BORDER_CONSTANT=0`) by identical `(dx, dy)`."""
    if abs(dx) < 0.05 and abs(dy) < 0.05:
        return rgb_u8, alpha_u8
    h, w = rgb_u8.shape[:2]
    M = np.array([[1.0, 0.0, float(dx)], [0.0, 1.0, float(dy)]], dtype=np.float32)
    warped_rgb = cv2.warpAffine(
        rgb_u8,
        M,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REFLECT_101,
    )
    warped_alpha = None
    if alpha_u8 is not None:
        warped_alpha = cv2.warpAffine(
            alpha_u8,
            M,
            (w, h),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
    return warped_rgb, warped_alpha


def hermite_soft_knee_01(x: np.ndarray, knee_start: float = 0.76, knee_ceil: float = 0.96) -> np.ndarray:
    """C1-continuous cubic Hermite soft-knee highlight roll-off mapping `[knee_start, 1.0] -> [knee_start, knee_ceil]`."""
    k0 = float(knee_start)
    k1 = float(knee_ceil)
    if k1 <= k0 or k0 >= 1.0:
        return np.clip(x, 0.0, 1.0)
    span = max(1e-5, 1.0 - k0)
    t = np.clip((x - k0) / span, 0.0, 1.0)
    # Cubic Hermite with f(0)=k0, f'(0)=span (unit slope continuity at k0), f(1)=k1, f'(1)=0
    h10 = t * (1.0 - t) * (1.0 - t)
    h01 = t * t * (3.0 - 2.0 * t)
    rolled = k0 + span * h10 + (k1 - k0) * h01
    return np.where(x > k0, rolled, x).astype(np.float32)


def rolloff_eyeglass_specular_roi(
    rgb_u8: np.ndarray,
    face_box_xywh: tuple[int, int, int, int] | None,
    *,
    knee_start: float = 0.76,
    knee_ceil: float = 0.96,
) -> np.ndarray:
    """Apply `0.76..0.96` Hermite soft-knee specular roll-off strictly inside the upper-face eyeglass ROI."""
    if face_box_xywh is None:
        return rgb_u8
    h, w = rgb_u8.shape[:2]
    fx, fy, fw, fh = face_box_xywh
    x0 = max(0, int(round(fx + 0.08 * fw)))
    x1 = min(w, int(round(fx + 0.92 * fw)))
    y0 = max(0, int(round(fy + 0.14 * fh)))
    y1 = min(h, int(round(fy + 0.50 * fh)))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return rgb_u8

    roi = rgb_u8[y0:y1, x0:x1].astype(np.float32) * (1.0 / (65535.0 if rgb_u8.dtype == np.uint16 else 255.0))
    luma = 0.2126 * roi[..., 0] + 0.7152 * roi[..., 1] + 0.0722 * roi[..., 2]
    if not np.any(luma > knee_start):
        return rgb_u8

    rh, rw = luma.shape
    wy = np.sin(np.linspace(0.0, np.pi, rh, dtype=np.float32))[:, None]
    wx = np.sin(np.linspace(0.0, np.pi, rw, dtype=np.float32))[None, :]
    feather = np.clip(wy * wx * 1.25, 0.0, 1.0)

    target_luma = hermite_soft_knee_01(luma, knee_start=knee_start, knee_ceil=knee_ceil)
    eff_luma = luma * (1.0 - feather) + target_luma * feather
    ratio = np.where(luma > knee_start, eff_luma / np.maximum(luma, 1e-4), 1.0)[..., None]

    out = rgb_u8.copy()
    max_v = 65535.0 if rgb_u8.dtype == np.uint16 else 255.0
    out[y0:y1, x0:x1] = np.clip(roi * ratio * max_v + 0.5, 0.0, max_v).astype(rgb_u8.dtype)
    return out


def apply_luma_only_light_wrap(
    fg_rgb_u8: np.ndarray,
    alpha_u8: np.ndarray,
    bg_rgb_u8: np.ndarray,
    *,
    width_px: float = 2.0,
    strength: float = 0.045,
) -> np.ndarray:
    """Composite with strictly luminance-only (`0.0` Cr/Cb chroma delta) 2px light-wrap under house cap (`< 0.10`)."""
    wrap_cfg = house_standards.get("matte.light_wrap")
    if strength >= float(wrap_cfg["strength_below"]):
        raise ValueError(f"strength {strength} must stay below {wrap_cfg['strength_below']}")

    a = (alpha_u8.astype(np.float32) * (1.0 / 255.0))[..., None]
    fg = fg_rgb_u8.astype(np.float32)
    bg = bg_rgb_u8.astype(np.float32)
    comp = fg * a + bg * (1.0 - a)
    if strength <= 0.0:
        return np.clip(comp + 0.5, 0.0, 255.0).astype(np.uint8)

    inner = cv2.GaussianBlur(1.0 - a[..., 0], (0, 0), float(width_px))[..., None]
    edge = np.clip(inner * a, 0.0, 1.0)
    bg_luma = (0.2126 * bg[..., 0] + 0.7152 * bg[..., 1] + 0.0722 * bg[..., 2]).astype(np.float32)
    bg_luma_blur = cv2.GaussianBlur(bg_luma, (0, 0), float(width_px) * 2.0)[..., None]
    comp_luma = (0.2126 * comp[..., 0] + 0.7152 * comp[..., 1] + 0.0722 * comp[..., 2])[..., None]

    # Add scalar luminance delta equally across R, G, B -> 0.0 chroma shift guaranteed!
    delta_y = float(strength) * edge * (bg_luma_blur - comp_luma)
    out = comp + delta_y
    return np.clip(out + 0.5, 0.0, 255.0).astype(np.uint8)


def _probe_video(path: Path) -> tuple[int, int, str, str]:
    return ffmpeg_safe.probe_video_stream(path, default_pix_fmt="yuv420p")


def resolve_gpu_first_device(device: str = "auto", *, allow_cpu_fallback: bool = False) -> str:
    """Enforce CUDA GPU (`cuda:0`); refuse silent CPU fallback in strict GPU production mode."""
    if device == "cpu":
        return "cpu"
    try:
        import torch
        if torch.cuda.is_available():
            return device if device.startswith("cuda") else "cuda:0"
    except ImportError:
        pass
    if allow_cpu_fallback or not house_standards.is_strict_gpu_mode():
        return "cpu"
    raise RuntimeError(
        "CUDA GPU unavailable for studio_camera_polish; refusing silent CPU fallback in production "
        "(pass --device cpu, --allow-cpu-fallback, or set CHAOSCUT_ALLOW_CPU_TESTS=1)."
    )


def cowarp_rgb_and_alpha_torch(
    rgb_u8: np.ndarray,
    alpha_u8: np.ndarray | None,
    dx: float,
    dy: float,
    device: str,
) -> tuple[np.ndarray, np.ndarray | None]:
    """GPU PyTorch `F.grid_sample` (`bicubic`) sub-pixel co-warp for RGB (`reflection`) and Alpha (`zeros`)."""
    if abs(dx) < 0.05 and abs(dy) < 0.05:
        return rgb_u8, alpha_u8
    import torch
    import torch.nn.functional as F

    h, w = rgb_u8.shape[:2]
    dev = torch.device(device)
    with torch.no_grad():
        # Inverse affine mapping matching cv2.warpAffine([1, 0, dx; 0, 1, dy]): src = dst - (dx, dy)
        tx_norm = -2.0 * float(dx) / max(1.0, float(w - 1))
        ty_norm = -2.0 * float(dy) / max(1.0, float(h - 1))
        theta = torch.tensor([[[1.0, 0.0, tx_norm], [0.0, 1.0, ty_norm]]], device=dev, dtype=torch.float32)
        grid = F.affine_grid(theta, size=[1, 3, h, w], align_corners=True)
        rgb_arr = np.ascontiguousarray(rgb_u8).copy() if not rgb_u8.flags.writeable else rgb_u8
        is_u16 = rgb_u8.dtype == np.uint16
        max_v = 65535.0 if is_u16 else 255.0
        rgb_t = torch.from_numpy(rgb_arr.astype(np.float32) if is_u16 else rgb_arr).to(device=dev, dtype=torch.float32).permute(2, 0, 1).unsqueeze(0)
        w_rgb_t = F.grid_sample(rgb_t, grid, mode="bicubic", padding_mode="reflection", align_corners=True)
        out_np = (w_rgb_t.squeeze(0).permute(1, 2, 0).clamp(0.0, max_v) + 0.5).cpu().numpy()
        out_rgb = out_np.astype("<u2" if is_u16 else np.uint8)
        out_alp = None
        if alpha_u8 is not None:
            alp_arr = np.ascontiguousarray(alpha_u8).copy() if not alpha_u8.flags.writeable else alpha_u8
            alp_t = torch.from_numpy(alp_arr).to(device=dev, dtype=torch.float32).unsqueeze(0).unsqueeze(0)
            w_alp_t = F.grid_sample(alp_t, grid, mode="bicubic", padding_mode="zeros", align_corners=True)
            out_alp = (w_alp_t.squeeze(0).squeeze(0).clamp(0.0, 255.0) + 0.5).to(torch.uint8).cpu().numpy()
    return out_rgb, out_alp


def polish_studio_video(
    fg_in: Path,
    fg_out: Path,
    *,
    face_boxes_json: Path,
    alpha_in: Path | None = None,
    alpha_out: Path | None = None,
    sigma_frames: float | None = None,
    max_shift_px: float | None = None,
    tripod_threshold_px: float | None = None,
    stabilize_mode: str = "auto",
    knee_start: float = 0.76,
    knee_ceil: float = 0.96,
    device: str = "auto",
    allow_cpu_fallback: bool = False,
) -> dict[str, Any]:
    """Background-stabilize RGB (+ optional paired Alpha) with tripod bypass, and roll off upper-face eyeglass glare."""
    if (alpha_in is None) != (alpha_out is None):
        raise ValueError("alpha_in and alpha_out must both be set or both omitted to preserve co-warped RGB/Alpha parity")
    if stabilize_mode not in ("auto", "off"):
        raise ValueError(f"Unsupported stabilize_mode={stabilize_mode!r} (expected 'auto' or 'off')")
    t0 = time.monotonic()
    w, h, fps_s, in_pix = _probe_video(fg_in)
    fg_10bit = any(k in in_pix for k in ("10le", "12le", "16le", "rgb48"))
    fg_raw_pix = "rgb48le" if fg_10bit else "rgb24"
    raw_boxes = json.loads(face_boxes_json.read_text(encoding="utf-8"))
    active_dev = resolve_gpu_first_device(device, allow_cpu_fallback=allow_cpu_fallback)

    bg_traj: list[tuple[float, float]] | None = None
    valid_bg_pairs = 0
    if stabilize_mode == "auto":
        bg_traj, valid_bg_pairs = estimate_background_trajectory(
            fg_in, w, h, raw_boxes, alpha_in=alpha_in
        )
    shifts, stab_meta = compute_stabilized_shifts_with_meta(
        raw_boxes,
        w,
        h,
        bg_trajectory_px=bg_traj,
        valid_bg_pairs=valid_bg_pairs if stabilize_mode == "auto" else None,
        sigma_frames=sigma_frames,
        max_shift_px=max_shift_px,
        tripod_threshold_px=tripod_threshold_px,
        stabilize_mode=stabilize_mode,
    )

    _nice = ["nice", "-n", "10"] if shutil.which("nice") else []
    fg_out.parent.mkdir(parents=True, exist_ok=True)
    rd_cmd = [*_nice, "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "1", "-threads", "1", "-sws_dither", "none", "-i", str(fg_in)]
    if fg_10bit:
        rd_cmd += ["-vf", "scale=in_color_matrix=bt709:out_color_matrix=bt709:in_range=tv:out_range=full:sws_dither=none"]
    rd_cmd += ["-f", "rawvideo", "-pix_fmt", fg_raw_pix, "-"]
    wr_cmd = [
        *_nice, "ffmpeg", "-nostdin", "-v", "error", "-y", "-filter_threads", "1", "-sws_dither", "none",
        "-f", "rawvideo", "-pix_fmt", fg_raw_pix, "-s", f"{w}x{h}", "-r", fps_s,
        "-i", "-", "-threads", "3", "-c:v", "ffv1", "-level", "3",
    ]
    if fg_10bit:
        wr_cmd += [
            "-vf", "scale=in_color_matrix=bt709:out_color_matrix=bt709:in_range=full:out_range=tv:sws_dither=none",
            "-pix_fmt", "yuv444p10le", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        ]
    wr_cmd += ["-an", str(fg_out)]

    rd_fg: subprocess.Popen[bytes] | None = None
    wr_fg: subprocess.Popen[bytes] | None = None
    rd_a: subprocess.Popen[bytes] | None = None
    wr_a: subprocess.Popen[bytes] | None = None
    frames = 0
    max_applied = 0.0
    nrgb = w * h * 3 * (2 if fg_10bit else 1)
    na = w * h
    rd_fg_rc = 0
    rd_a_rc = 0
    rc_fg = 0
    rc_a = 0
    try:
        rd_fg = subprocess.Popen(rd_cmd, stdout=subprocess.PIPE)
        wr_fg = subprocess.Popen(wr_cmd, stdin=subprocess.PIPE)
        if alpha_in is not None and alpha_out is not None:
            a_vf = _alpha_read_vf(alpha_in, w, h, flags="sws_dither=none")
            rd_a = subprocess.Popen(
                [*_nice, "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "1", "-threads", "1", "-sws_dither", "none", "-i", str(alpha_in), "-vf", a_vf, "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                stdout=subprocess.PIPE,
            )
            alpha_out.parent.mkdir(parents=True, exist_ok=True)
            wr_a = subprocess.Popen(
                [
                    *_nice, "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", fps_s,
                    "-i", "-", "-threads", "2", "-c:v", "ffv1", "-level", "3", "-pix_fmt", "gray", "-an", str(alpha_out),
                ],
                stdin=subprocess.PIPE,
            )
        assert rd_fg.stdout is not None and wr_fg.stdin is not None
        while True:
            fbuf = rd_fg.stdout.read(nrgb)
            if len(fbuf) < nrgb:
                break
            rgb = np.frombuffer(fbuf, dtype=("<u2" if fg_10bit else np.uint8)).reshape(h, w, 3)
            alp = None
            if rd_a is not None and rd_a.stdout is not None:
                abuf = rd_a.stdout.read(na)
                if len(abuf) < na:
                    raise RuntimeError(f"studio_camera_polish alpha_in ended early at frame {frames} (RGB/Alpha parity mismatch)")
                alp = np.frombuffer(abuf, dtype=np.uint8).reshape(h, w)

            b_norm = raw_boxes[frames] if frames < len(raw_boxes) else None
            box_px = (
                (int(b_norm[0] * w), int(b_norm[1] * h), int(b_norm[2] * w), int(b_norm[3] * h))
                if b_norm is not None
                else None
            )
            rgb = rolloff_eyeglass_specular_roi(rgb, box_px, knee_start=knee_start, knee_ceil=knee_ceil)
            dx, dy = shifts[frames] if frames < len(shifts) else (0.0, 0.0)
            if abs(dx) >= 0.05 or abs(dy) >= 0.05:
                max_applied = max(max_applied, abs(dx), abs(dy))
            if active_dev.startswith("cuda"):
                w_rgb, w_alp = cowarp_rgb_and_alpha_torch(rgb, alp, dx, dy, active_dev)
            else:
                w_rgb, w_alp = cowarp_rgb_and_alpha(rgb, alp, dx, dy)
            wr_fg.stdin.write(w_rgb.tobytes())
            if wr_a is not None and wr_a.stdin is not None and w_alp is not None:
                wr_a.stdin.write(w_alp.tobytes())
            frames += 1
    finally:
        rd_fg_rc = _close_proc(rd_fg, pipe="stdout")
        rd_a_rc = _close_proc(rd_a, pipe="stdout")
        rc_fg = _close_proc(wr_fg, pipe="stdin")
        rc_a = _close_proc(wr_a, pipe="stdin")

    if rd_fg_rc != 0 or rd_a_rc != 0:
        raise RuntimeError(f"studio_camera_polish decode failed (rd_fg_rc={rd_fg_rc}, rd_a_rc={rd_a_rc})")
    if rc_fg != 0 or rc_a != 0:
        raise RuntimeError(f"studio_camera_polish FFV1 writer failed (fg_rc={rc_fg}, alpha_rc={rc_a})")

    rep = {
        "ok": True,
        "frames": frames,
        "stabilizationMode": stab_meta["stabilizationMode"],
        "tripodLocked": stab_meta["tripodLocked"],
        "bgHpRmsPx": stab_meta["bgHpRmsPx"],
        "bgStepRmsRefPx": stab_meta["bgStepRmsRefPx"],
        "tripodThresholdPx": stab_meta["tripodThresholdPx"],
        "validBgPairs": valid_bg_pairs,
        "sigmaFrames": stab_meta["sigmaFrames"],
        "maxShiftCapPx": stab_meta["softTaperCapPx"],
        "maxShiftCapRefPx": stab_meta["softTaperCapRefPx"],
        "softTaperCapPx": stab_meta["softTaperCapPx"],
        "softTaperCapRefPx": stab_meta["softTaperCapRefPx"],
        "gainScaled": stab_meta["gainScaled"],
        "softScaleFactor": stab_meta["softScaleFactor"],
        "maxRawShiftPx": stab_meta["maxRawShiftPx"],
        "clampSaturatedFrames": stab_meta["clampSaturatedFrames"],
        "shiftClampSaturationPct": stab_meta["shiftClampSaturationPct"],
        "interpMode": "bicubic",
        "skipThresholdPx": 0.05,
        "cowarpedAlpha": bool(alpha_out is not None),
        "device": active_dev,
        "maxAppliedShiftPx": round(max_applied, 4),
        "maxAppliedShiftRefPx": round(max_applied * _ref_scale(w, h), 4),
        "fgOut": str(fg_out),
        "alphaOut": str(alpha_out) if alpha_out else None,
        "durationSec": round(time.monotonic() - t0, 3),
    }
    manifest_path = fg_out.with_suffix(".polish_manifest.json")
    manifest_path.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    rep["manifestPath"] = str(manifest_path)
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Background-locked stabilization with tripod bypass & eyeglass specular roll-off.")
    ap.add_argument("--fg-in", type=Path, required=True)
    ap.add_argument("--fg-out", type=Path, required=True)
    ap.add_argument("--face-boxes", type=Path, required=True)
    ap.add_argument("--alpha-in", type=Path, default=None)
    ap.add_argument("--alpha-out", type=Path, default=None)
    ap.add_argument("--sigma-frames", type=float, default=None, help="Gaussian low-pass sigma >= 12 (default: house qa_thresholds.presenter_jitter_gate.default_sigma_frames)")
    ap.add_argument("--max-shift-px", type=float, default=None, help="Uniform-scale shift ceiling in 1080/1920 ref px (default: house qa_thresholds.presenter_jitter_gate.default_soft_cap_px)")
    ap.add_argument("--tripod-threshold-px", type=float, default=None, help="Bypass warp when background step RMS in 1080/1920 ref px <= threshold")
    ap.add_argument("--stabilize-mode", choices=("auto", "off"), default="auto", help="auto (background-locked + tripod bypass) | off (specular roll-off only)")
    ap.add_argument("--device", default="auto", help="auto (CUDA GPU required) | cuda:0 | cpu")
    ap.add_argument("--allow-cpu-fallback", action="store_true", help="Allow CPU fallback when CUDA is unavailable (tests only)")
    args = ap.parse_args(argv)
    try:
        rep = polish_studio_video(
            args.fg_in,
            args.fg_out,
            face_boxes_json=args.face_boxes,
            alpha_in=args.alpha_in,
            alpha_out=args.alpha_out,
            sigma_frames=args.sigma_frames,
            max_shift_px=args.max_shift_px,
            tripod_threshold_px=args.tripod_threshold_px,
            stabilize_mode=args.stabilize_mode,
            device=args.device,
            allow_cpu_fallback=args.allow_cpu_fallback,
        )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
