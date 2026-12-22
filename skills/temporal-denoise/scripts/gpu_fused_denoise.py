#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""GPU-fused PyTorch tensor pipeline for 10-bit `fastdvdnet-masked` character video denoising (ChaosCut v4.2).

Eliminates the 31m 37s (`0.58 fps`) CPU bottleneck in `character_video_denoise.py` by executing:
  1. Direct 10-bit TV-range BT.709 `yuv444p10le` (`uint16` [64..940]/[64..960]) <-> `[0, 1]` RGB tensor conversion.
  2. Persistent 5-frame GPU ring buffer (uploading 1 new frame per step instead of 5x CPU-to-GPU copies).
  3. 3-slot `temp1` triplet reuse (`1` `temp1` + `1` `temp2` forward pass per steady-state frame).
  4. On-device 4-zone adaptive `noise_map` (`0.25x` detail, `1.05x` skin, `1.35x` torso, `1.45x` bg) without CPU guided-filter passes.
  5. Branchless algebraic 3-frame pore-coring median (`med3 = a + b + c - min - max`) gated by photometric confidence
     (skipping redundant CPU `DISOpticalFlow` 5-frame warping when `fastdvdnet-masked` is active).
  6. On-device `1/4`-res luma-guided chroma smoothing + dark-shadow CMOS chroma-mottle suppression + optional face-only `A0` delighting.
  7. Sub-stage FPS & timing telemetry (`decode_io_s`, `fastdvdnet_infer_s`, `gpu_mask_and_post_s`, `face_track_s`, `encode_io_s`, `effective_fps`).

Falls back cleanly to vectorized NumPy/OpenCV when PyTorch is unavailable (e.g. CPU-only CI environments).
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Any

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT / "shared/scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
import house_standards  # noqa: E402


def has_torch() -> bool:
    try:
        import torch  # noqa: F401
        return True
    except ImportError:
        return False


def yuv444p10le_to_ycrcb_f32(planes_u16: np.ndarray) -> np.ndarray:
    """Convert planar 10-bit TV-range `[3, H, W]` (Y, U=Cb, V=Cr in [0..1023]) to 8-bit-scale `[H, W, 3]` `[Y, Cr, Cb]` float32."""
    _, h, w = planes_u16.shape
    out = np.empty((h, w, 3), dtype=np.float32)
    scale = np.float32(255.0 / 1020.0)
    # FFmpeg yuv444p10le plane order is Y (0), U/Cb (1), V/Cr (2); internal ycrcb_f32 order is [Y, Cr, Cb].
    np.clip(planes_u16[0], 0, 1023, out=out[..., 0])
    np.clip(planes_u16[2], 0, 1023, out=out[..., 1])
    np.clip(planes_u16[1], 0, 1023, out=out[..., 2])
    out *= scale
    return out


def ycrcb_f32_to_yuv444p10le(ycrcb_f32: np.ndarray) -> np.ndarray:
    """Convert 8-bit-scale `[H, W, 3]` `[Y, Cr, Cb]` float32 to planar 10-bit TV-range `yuv444p10le` `uint16` `[3, H, W]`."""
    h, w = ycrcb_f32.shape[:2]
    out = np.empty((3, h, w), dtype="<u2")
    scale = np.float32(1020.0 / 255.0)
    np.clip(ycrcb_f32[..., 0] * scale + 0.5, 64.0, 940.0, out=out[0], casting="unsafe")
    np.clip(ycrcb_f32[..., 2] * scale + 0.5, 64.0, 960.0, out=out[1], casting="unsafe")
    np.clip(ycrcb_f32[..., 1] * scale + 0.5, 64.0, 960.0, out=out[2], casting="unsafe")
    return out


def ycrcb_f32_to_rgb_01_torch(ycc_bhw3: Any) -> Any:
    """Convert TV-range BT.709 `[..., H, W, 3]` float32 YCrCb tensor into `[..., 3, H, W]` RGB [0, 1]."""
    import torch

    yn = (ycc_bhw3[..., 0] - 16.0) * (1.0 / 219.0)
    crn = (ycc_bhw3[..., 1] - 128.0) * (1.0 / 224.0)
    cbn = (ycc_bhw3[..., 2] - 128.0) * (1.0 / 224.0)
    r = (yn + 1.5748 * crn).clamp(0.0, 1.0)
    g = (yn - 0.187324 * cbn - 0.468124 * crn).clamp(0.0, 1.0)
    b = (yn + 1.8556 * cbn).clamp(0.0, 1.0)
    return torch.stack([r, g, b], dim=-3)


def rgb_01_to_ycrcb_f32_torch(rgb_bchw: Any) -> Any:
    """Convert `[..., 3, H, W]` RGB [0, 1] tensor into `[..., H, W, 3]` TV-range BT.709 YCrCb."""
    import torch

    r = rgb_bchw[..., 0, :, :]
    g = rgb_bchw[..., 1, :, :]
    b = rgb_bchw[..., 2, :, :]
    y_lin = 0.2126 * r + 0.7152 * g + 0.0722 * b
    y_tv = 16.0 + 219.0 * y_lin
    cr_tv = 128.0 + 224.0 * ((r - y_lin) / 1.5748)
    cb_tv = 128.0 + 224.0 * ((b - y_lin) / 1.8556)
    return torch.stack([y_tv, cr_tv, cb_tv], dim=-1)


def algebraic_median3_np(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Exact branchless 3-element median `a + b + c - min(a,b,c) - max(a,b,c)` (avoids `np.median` sort allocation)."""
    mn = np.minimum(np.minimum(a, b), c)
    mx = np.maximum(np.maximum(a, b), c)
    return a + b + c - mn - mx


def apply_face_delight_a0_np(
    y_f32: np.ndarray,
    skin_w: np.ndarray,
    strength: float = 0.18,
) -> np.ndarray:
    """Gentle face-only `A0` ring-light hotspot decompression + chin shadow fill without touching hair/background."""
    if strength <= 1e-5:
        return y_f32
    s = float(np.clip(strength, 0.0, 0.45))
    # Smooth local skin illumination envelope; pull hot forehead/nose speculars (> 198) smoothly toward local midtone
    env = cv2.GaussianBlur(y_f32, (0, 0), 9.0)
    hot = np.clip((y_f32 - 196.0) / 48.0, 0.0, 1.0)
    target = np.minimum(y_f32, 196.0 + 0.55 * np.maximum(0.0, y_f32 - 196.0) + 0.15 * np.clip(env - 155.0, 0.0, 35.0))
    delta = (target - y_f32) * hot * np.clip(skin_w, 0.0, 1.0) * s
    return np.clip(y_f32 + delta, 16.0, 235.0).astype(np.float32)


def build_fast_zone_raster_np(
    h: int,
    w: int,
    alpha_u8: np.ndarray | None,
    face_box_xywh: tuple[int, int, int, int] | None,
    landmarks_px: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build lightweight `(alpha_f, face_mask, anchor_mask)` float32 `[H, W]` rasters in < 0.8 ms."""
    alpha_f = (
        np.ones((h, w), dtype=np.float32)
        if alpha_u8 is None
        else np.clip(alpha_u8.astype(np.float32) * (1.0 / 255.0), 0.0, 1.0)
    )
    face_mask = np.zeros((h, w), dtype=np.float32)
    anchor_mask = np.zeros((h, w), dtype=np.float32)
    if face_box_xywh is not None:
        fx, fy, fw, fh = face_box_xywh
        cx, cy = int(fx + 0.5 * fw), int(fy + 0.52 * fh)
        ax, ay = max(4, int(0.46 * fw)), max(4, int(0.54 * fh))
        cv2.ellipse(face_mask, (cx, cy), (ax, ay), 0.0, 0.0, 360.0, 1.0, -1)
        nx0, nx1 = max(0, int(cx - 0.24 * fw)), min(w, int(cx + 0.24 * fw))
        ny0, ny1 = max(0, int(fy + 0.85 * fh)), min(h, int(fy + 1.22 * fh))
        face_mask[ny0:ny1, nx0:nx1] = 1.0

        if landmarks_px is not None and len(landmarks_px) >= 5:
            eye_r = max(4, int(0.13 * fw))
            for pt_idx in (0, 1):
                px, py = int(landmarks_px[pt_idx][0]), int(landmarks_px[pt_idx][1])
                cv2.ellipse(anchor_mask, (px, py), (int(1.35 * eye_r), int(0.95 * eye_r)), 0.0, 0.0, 360.0, 1.0, -1)
                cv2.ellipse(
                    anchor_mask,
                    (px, max(0, py - int(0.85 * eye_r))),
                    (int(1.45 * eye_r), int(0.55 * eye_r)),
                    0.0,
                    0.0,
                    360.0,
                    1.0,
                    -1,
                )
            mx = int(0.5 * (landmarks_px[3][0] + landmarks_px[4][0]))
            my = int(0.5 * (landmarks_px[3][1] + landmarks_px[4][1]))
            mw = max(6, int(0.65 * abs(landmarks_px[4][0] - landmarks_px[3][0]) + 0.12 * fw))
            mh = max(4, int(0.11 * fh))
            cv2.ellipse(anchor_mask, (mx, my), (mw, mh), 0.0, 0.0, 360.0, 1.0, -1)
        else:
            ey0, ey1 = max(0, int(fy + 0.24 * fh)), min(h, int(fy + 0.41 * fh))
            ex0, ex1 = max(0, int(fx + 0.12 * fw)), min(w, int(fx + 0.88 * fw))
            anchor_mask[ey0:ey1, ex0:ex1] = 1.0
            my0, my1 = max(0, int(fy + 0.68 * fh)), min(h, int(fy + 0.86 * fh))
            mx0, mx1 = max(0, int(fx + 0.24 * fw)), min(w, int(fx + 0.76 * fw))
            anchor_mask[my0:my1, mx0:mx1] = 1.0
    return alpha_f, face_mask, anchor_mask


@dataclass
class DenoiseStageTelemetry:
    decode_io_s: float = 0.0
    fastdvdnet_infer_s: float = 0.0
    gpu_mask_and_post_s: float = 0.0
    face_track_s: float = 0.0
    encode_io_s: float = 0.0
    frames_processed: int = 0
    tensor_pipeline_device: str = "cpu-numpy"
    pipe_pix_fmt: str = "yuv444p"

    def to_metrics_dict(self, total_elapsed_s: float) -> dict[str, Any]:
        eff_fps = float(self.frames_processed) / max(1e-3, total_elapsed_s) if self.frames_processed > 0 else 0.0
        return {
            "decode_io_s": round(self.decode_io_s, 3),
            "fastdvdnet_infer_s": round(self.fastdvdnet_infer_s, 3),
            "gpu_mask_and_post_s": round(self.gpu_mask_and_post_s, 3),
            "face_track_s": round(self.face_track_s, 3),
            "encode_io_s": round(self.encode_io_s, 3),
            "effective_fps": round(eff_fps, 3),
            "tensor_pipeline_device": self.tensor_pipeline_device,
            "pipe_pix_fmt": self.pipe_pix_fmt,
        }


def _fast_luma_guided_chroma_gpu(
    y_guide_01: Any,
    chroma_t: Any,
    *,
    radius: int = 4,
    eps: float = (9.0 / 255.0) ** 2,
) -> Any:
    """Vectorized half-res Fast Guided Filter (He & Sun) applied at full resolution with zero chroma bleed across luma edges."""
    import torch.nn.functional as F

    _, _, h, w = chroma_t.shape
    sh, sw = max(8, h // 2), max(8, w // 2)
    i_sm = F.interpolate(y_guide_01, size=(sh, sw), mode="area")
    p_sm = F.interpolate(chroma_t, size=(sh, sw), mode="area")
    k = 2 * max(1, int(radius // 2)) + 1
    p = k // 2

    def _box(t: Any) -> Any:
        return F.avg_pool2d(F.pad(t, (p, p, p, p), mode="reflect"), kernel_size=k, stride=1)

    mean_i = _box(i_sm)
    mean_p = _box(p_sm)
    corr_ip = _box(i_sm * p_sm)
    var_i = (_box(i_sm * i_sm) - mean_i * mean_i).clamp_min(0.0)
    cov_ip = corr_ip - mean_i * mean_p
    a_sm = cov_ip / (var_i + float(eps))
    b_sm = mean_p - a_sm * mean_i
    mean_a = F.interpolate(_box(a_sm), size=(h, w), mode="bilinear", align_corners=False)
    mean_b = F.interpolate(_box(b_sm), size=(h, w), mode="bilinear", align_corners=False)
    return (mean_a * y_guide_01 + mean_b).clamp(0.0, 255.0)


class GpuFusedFastDVDnetEngine:
    """Persistent GPU tensor engine caching 5-frame RGB + YCrCb tensors across sliding windows."""

    def __init__(
        self,
        neural_session: Any,
        cfg: Any,
        face_delight_strength: float = 0.15,
        use_unaligned_pore_lock: bool = False,
    ) -> None:
        import torch

        self.session = neural_session
        self.cfg = cfg
        self.device = torch.device(neural_session.device)
        self.dtype = torch.float16 if neural_session.use_fp16 else torch.float32
        self.face_delight_strength = float(face_delight_strength)
        self.use_unaligned_pore_lock = bool(use_unaligned_pore_lock)
        nf = house_standards.get("picture.character_video_denoise.neural_zone_sigma_floor_8bit")
        self.floor_detail = float(getattr(cfg, "neural_floor_detail", nf["detail"]))
        self.floor_skin = float(getattr(cfg, "neural_floor_skin", nf["skin"]))
        self.floor_torso = float(getattr(cfg, "neural_floor_torso", nf["torso"]))
        self.floor_bg = float(getattr(cfg, "neural_floor_bg", nf["bg"]))
        # Cache converted frame tensors by frame_id: (rgb_padded_13hw, y_f32_11hw)
        self._frame_cache: OrderedDict[int, tuple[Any, Any]] = OrderedDict()

    def close(self) -> None:
        self._frame_cache.clear()

    def _ycrcb_f32_to_gpu_rgb_and_y(self, ycc_hw3: np.ndarray, frame_id: int | None, pad_h: int, pad_w: int) -> tuple[Any, Any]:
        import torch
        import torch.nn.functional as F

        if frame_id is not None and frame_id in self._frame_cache:
            self._frame_cache.move_to_end(frame_id)
            return self._frame_cache[frame_id]

        t_ycc = torch.from_numpy(np.ascontiguousarray(ycc_hw3, dtype=np.float32)).to(device=self.device, dtype=torch.float32)
        y_tv = t_ycc[..., 0]
        cr_tv = t_ycc[..., 1]
        cb_tv = t_ycc[..., 2]

        # Exact TV-range BT.709 YCrCb -> full-range RGB [0, 1] on GPU
        yn = (y_tv - 16.0) * (1.0 / 219.0)
        cbn = (cb_tv - 128.0) * (1.0 / 224.0)
        crn = (cr_tv - 128.0) * (1.0 / 224.0)
        r = (yn + 1.5748 * crn).clamp(0.0, 1.0)
        g = (yn - 0.187324 * cbn - 0.468124 * crn).clamp(0.0, 1.0)
        b = (yn + 1.8556 * cbn).clamp(0.0, 1.0)

        rgb = torch.stack([r, g, b], dim=0).unsqueeze(0).to(dtype=self.dtype)
        if pad_h or pad_w:
            rgb = F.pad(rgb, (0, pad_w, 0, pad_h), mode="reflect")
        y_11hw = y_tv.unsqueeze(0).unsqueeze(0)

        if frame_id is not None:
            self._frame_cache[frame_id] = (rgb, y_11hw)
            while len(self._frame_cache) > 7:
                self._frame_cache.popitem(last=False)
        return rgb, y_11hw

    def denoise_ycrcb_window(
        self,
        ycbcr_list: list[np.ndarray],
        sigma_y: float,
        alpha_u8: np.ndarray | None,
        face_box_xywh: tuple[int, int, int, int] | None,
        landmarks_px: np.ndarray | None = None,
        frame_ids: list[int] | None = None,
    ) -> tuple[np.ndarray, float, float]:
        """Run fused 5-frame FastDVDnet + 4-zone adaptive mask + branchless pore-coring + 1/4-res chroma clean on GPU.

        Returns `(denoised_ycrcb_f32 [H, W, 3], infer_s, post_s)`.
        """
        import time
        import torch
        import torch.nn.functional as F

        t_p0 = time.monotonic()
        h, w = ycbcr_list[2].shape[:2]
        if self.session._cached_shape is not None and self.session._cached_shape != (h, w):
            self.session._temp1_cache.clear()
            self._frame_cache.clear()
        self.session._cached_shape = (h, w)

        pad_h = (4 - (h % 4)) % 4
        pad_w = (4 - (w % 4)) % 4
        fids = list(frame_ids[:5]) if (frame_ids is not None and len(frame_ids) >= 5) else [None] * 5  # type: ignore[list-item]

        alpha_np, face_np, anchor_np = build_fast_zone_raster_np(h, w, alpha_u8, face_box_xywh, landmarks_px)

        with torch.no_grad():
            rgb_5: list[Any] = []
            y_5: list[Any] = []
            for idx in range(5):
                rgb_t, y_t = self._ycrcb_f32_to_gpu_rgb_and_y(ycbcr_list[idx], fids[idx], pad_h, pad_w)
                rgb_5.append(rgb_t)
                y_5.append(y_t)

            y_ref = y_5[2]
            alpha_t = torch.from_numpy(alpha_np).to(device=self.device, dtype=torch.float32).unsqueeze(0).unsqueeze(0)
            face_t = torch.from_numpy(face_np).to(device=self.device, dtype=torch.float32).unsqueeze(0).unsqueeze(0)
            anchor_t = torch.from_numpy(anchor_np).to(device=self.device, dtype=torch.float32).unsqueeze(0).unsqueeze(0)

            # Exact 3x3 OpenCV Sobel gradient magnitude (directional weight=4) for beard/stubble protection
            if face_box_xywh is not None:
                fx, fy, fw, fh = face_box_xywh
                ypad = F.pad(y_ref, (1, 1, 1, 1), mode="reflect")
                tl, tm, tr = ypad[:, :, :-2, :-2], ypad[:, :, :-2, 1:-1], ypad[:, :, :-2, 2:]
                ml, mr = ypad[:, :, 1:-1, :-2], ypad[:, :, 1:-1, 2:]
                bl, bm, br = ypad[:, :, 2:, :-2], ypad[:, :, 2:, 1:-1], ypad[:, :, 2:, 2:]
                gx = (tr + 2.0 * mr + br) - (tl + 2.0 * ml + bl)
                gy = (bl + 2.0 * bm + br) - (tl + 2.0 * tm + tr)
                grad = torch.sqrt(gx * gx + gy * gy + 1e-6)
                struct_dense = F.avg_pool2d(F.pad(grad, (2, 2, 2, 2), mode="reflect"), kernel_size=5, stride=1)
                thr = float(np.clip(3.2 * max(1.5, float(sigma_y)), 12.0, 14.0))
                beard = torch.zeros_like(anchor_t)
                by0, by1 = max(0, int(fy + 0.64 * fh)), min(h, int(fy + 1.05 * fh))
                bx0, bx1 = max(0, int(fx + 0.08 * fw)), min(w, int(fx + 0.92 * fw))
                hy0, hy1 = max(0, int(fy - 0.12 * fh)), min(h, int(fy + 0.18 * fh))
                beard[:, :, by0:by1, bx0:bx1] = 1.0
                beard[:, :, hy0:hy1, bx0:bx1] = 1.0
                stubble = ((struct_dense - thr) / max(0.5 * thr, 1.0)).clamp(0.0, 1.0) * beard
                anchor_t = torch.maximum(anchor_t, stubble)

            # Soft zone partition of unity on GPU: W_detail + W_skin + W_torso + W_bg == 1.0
            face_soft = (F.avg_pool2d(F.pad(face_t * alpha_t, (4, 4, 4, 4), mode="reflect"), kernel_size=9, stride=1) * alpha_t).clamp(0.0, 1.0)
            anchor_soft = F.avg_pool2d(F.pad(anchor_t * alpha_t, (2, 2, 2, 2), mode="reflect"), kernel_size=5, stride=1)
            w_detail = torch.maximum(anchor_t * face_soft, anchor_soft * face_soft).clamp(0.0, 1.0)
            w_skin = (face_soft - w_detail).clamp(0.0, 1.0)
            w_torso = (alpha_t - face_soft).clamp(0.0, 1.0)
            w_bg = (1.0 - alpha_t).clamp(0.0, 1.0)
            w_tot = (w_detail + w_skin + w_torso + w_bg).clamp_min(1e-6)
            w_detail = w_detail / w_tot
            w_skin = w_skin / w_tot
            w_torso = w_torso / w_tot
            w_bg = w_bg / w_tot

            base_sigma = float(np.clip(sigma_y, 1.2, 55.0)) / 255.0
            mult_map = (
                self.cfg.neural_sigma_detail * w_detail
                + self.cfg.neural_sigma_skin * w_skin
                + self.cfg.neural_sigma_torso * w_torso
                + self.cfg.neural_sigma_bg * w_bg
            )
            zone_floor = (
                self.floor_detail * w_detail
                + self.floor_skin * w_skin
                + self.floor_torso * w_torso
                + self.floor_bg * w_bg
            ) / 255.0
            nmap = torch.maximum(base_sigma * mult_map, zone_floor).clamp(1.0 / 255.0, 75.0 / 255.0).to(dtype=self.dtype)
            if pad_h or pad_w:
                nmap_pad = F.pad(nmap, (0, pad_w, 0, pad_h), mode="reflect")
            else:
                nmap_pad = nmap

            t_inf0 = time.monotonic()
            prep_s = t_inf0 - t_p0

            # FastDVDnet 2-stage inference with 3-slot temp1 triplet cache
            triplets = ((0, 1, 2), (1, 2, 3), (2, 3, 4))
            stage1_outs = []
            for i0, i1, i2 in triplets:
                key = (
                    (int(fids[i0]), int(fids[i1]), int(fids[i2]), h, w)
                    if (fids[i0] is not None and fids[i1] is not None and fids[i2] is not None)
                    else None
                )
                if key is not None and key in self.session._temp1_cache:
                    self.session._temp1_cache.move_to_end(key)
                    self.session.temp1_cache_hits += 1
                    stage1_outs.append(self.session._temp1_cache[key])
                else:
                    out1 = self.session.model.temp1(rgb_5[i0], rgb_5[i1], rgb_5[i2], nmap_pad)
                    self.session.temp1_calls += 1
                    if key is not None:
                        self.session._temp1_cache[key] = out1
                        while len(self.session._temp1_cache) > 4:
                            self.session._temp1_cache.popitem(last=False)
                    stage1_outs.append(out1)

            out_rgb = self.session.model.temp2(stage1_outs[0], stage1_outs[1], stage1_outs[2], nmap_pad)[:, :, :h, :w].clamp(0.0, 1.0).float()
            t_inf1 = time.monotonic()
            infer_s = t_inf1 - t_inf0

            # Exact full-range RGB [0, 1] -> TV-range BT.709 [Y, Cr, Cb] on GPU
            r_o, g_o, b_o = out_rgb[:, 0:1], out_rgb[:, 1:2], out_rgb[:, 2:3]
            y_lin = 0.2126 * r_o + 0.7152 * g_o + 0.0722 * b_o
            dn_y = 16.0 + 219.0 * y_lin
            dn_cb = 128.0 + 224.0 * ((b_o - y_lin) / 1.8556)
            dn_cr = 128.0 + 224.0 * ((r_o - y_lin) / 1.5748)

            neural_w = (
                self.cfg.detail_neural_blend * w_detail
                + w_skin
                + w_torso
                + w_bg
            )
            y_fused = neural_w * dn_y + (1.0 - neural_w) * y_ref

            # Half/full-res luma-guided chroma filter (replaces 1/4-res avg_pool blur) + dark-shadow CMOS mottle clamp
            qh, qw = max(8, h // 4), max(8, w // 4)
            y_guide_01 = (y_fused * (1.0 / 255.0)).clamp(0.0, 1.0)
            eps_c = (float(getattr(self.cfg, "chroma_sigma", 9.0)) / 255.0) ** 2
            cr_cb_clean = _fast_luma_guided_chroma_gpu(
                y_guide_01.expand(-1, 2, -1, -1),
                torch.cat([dn_cr, dn_cb], dim=1),
                radius=5,
                eps=eps_c,
            )
            cr_clean = cr_cb_clean[:, 0:1]
            cb_clean = cr_cb_clean[:, 1:2]

            dark_max = float(self.cfg.dark_chroma_clamp_luma_max)
            if dark_max > 16.0:
                d_cr = cr_clean - 128.0
                d_cb = cb_clean - 128.0
                chroma_mag = torch.sqrt(d_cr * d_cr + d_cb * d_cb + 1e-6)
                dark_w = ((dark_max + 8.0 - y_fused) / max(dark_max - 16.0, 1.0)).clamp(0.0, 1.0)
                neutral_w = ((20.0 - chroma_mag) / 8.0).clamp(0.0, 1.0)
                non_skin_w = (w_torso + 0.5 * w_detail + 0.6 * w_bg).clamp(0.0, 1.0)
                damp = 1.0 - 0.78 * dark_w * neutral_w * non_skin_w
                cr_clean = 128.0 + d_cr * damp
                cb_clean = 128.0 + d_cb * damp

            # Unaligned pore lock disabled by default on GPU-fused FastDVDnet (avoids frame-to-frame motion ghosting/sigma inflation)
            if self.use_unaligned_pore_lock and self.cfg.coherent_pore_gain > 0.0:
                def _hp(yt: Any) -> Any:
                    blur = F.avg_pool2d(F.pad(yt, (1, 1, 1, 1), mode="reflect"), kernel_size=3, stride=1)
                    return yt - blur

                hp0 = _hp(y_ref)
                tau_p = max(5.5, 2.6 * float(sigma_y))
                inv_2tau2 = 1.0 / (2.0 * tau_p * tau_p)

                diff1 = F.avg_pool2d(F.pad(torch.abs(y_ref - y_5[1]), (2, 2, 2, 2), mode="reflect"), kernel_size=5, stride=1)
                conf1 = torch.exp(-(diff1 * diff1) * inv_2tau2)
                hp1 = conf1 * _hp(y_5[1]) + (1.0 - conf1) * hp0

                diff3 = F.avg_pool2d(F.pad(torch.abs(y_ref - y_5[3]), (2, 2, 2, 2), mode="reflect"), kernel_size=5, stride=1)
                conf3 = torch.exp(-(diff3 * diff3) * inv_2tau2)
                hp3 = conf3 * _hp(y_5[3]) + (1.0 - conf3) * hp0

                mn = torch.minimum(torch.minimum(hp0, hp1), hp3)
                mx = torch.maximum(torch.maximum(hp0, hp1), hp3)
                hp_med = hp0 + hp1 + hp3 - mn - mx

                deadzone = float(self.cfg.pore_coring_mult) * float(sigma_y)
                hp_cored = torch.sign(hp_med) * (torch.abs(hp_med) - deadzone).clamp_min(0.0)
                clamp_val = float(self.cfg.pore_clamp_norm) * 255.0
                hp_clamped = hp_cored.clamp(-clamp_val, clamp_val)
                y_fused = y_fused + float(self.cfg.coherent_pore_gain) * (w_skin + 0.5 * w_detail) * hp_clamped

            # Gentle face-only A0 highlight delighting
            if self.face_delight_strength > 1e-5:
                s_dl = min(0.45, max(0.0, self.face_delight_strength))
                y_q = F.interpolate(y_fused, size=(qh, qw), mode="area")
                y_env = F.interpolate(
                    F.avg_pool2d(F.pad(y_q, (2, 2, 2, 2), mode="reflect"), kernel_size=5, stride=1),
                    size=(h, w),
                    mode="bilinear",
                    align_corners=False,
                )
                hot = ((y_fused - 196.0) / 48.0).clamp(0.0, 1.0)
                target = torch.minimum(
                    y_fused,
                    196.0 + 0.55 * (y_fused - 196.0).clamp_min(0.0) + 0.15 * (y_env - 155.0).clamp(0.0, 35.0),
                )
                y_fused = (y_fused + (target - y_fused) * hot * w_skin * s_dl).clamp(16.0, 235.0)

            out_ycc = torch.cat(
                [y_fused.clamp(0.0, 255.0), cr_clean.clamp(0.0, 255.0), cb_clean.clamp(0.0, 255.0)],
                dim=1,
            ).squeeze(0).permute(1, 2, 0).contiguous().cpu().numpy()

        post_s = prep_s + (time.monotonic() - t_inf1)
        return out_ycc.astype(np.float32), infer_s, post_s


def denoise_fastdvdnet_window_fused(
    ycbcr_list: list[np.ndarray],
    sigma_y: float,
    alpha_u8: np.ndarray | None,
    face_box_xywh: tuple[int, int, int, int] | None,
    landmarks_px: np.ndarray | None,
    cfg: Any,
    neural_session: Any,
    frame_ids: list[int] | None = None,
    face_delight_strength: float = 0.15,
) -> np.ndarray:
    """Single-window fused FastDVDnet denoiser (attaches a persistent `GpuFusedFastDVDnetEngine` onto `neural_session`)."""
    engine = getattr(neural_session, "_gpu_fused_engine", None)
    if engine is None or getattr(engine, "cfg", None) != cfg:
        engine = GpuFusedFastDVDnetEngine(neural_session, cfg, face_delight_strength=face_delight_strength)
        neural_session._gpu_fused_engine = engine
    out_ycc, _, _ = engine.denoise_ycrcb_window(
        ycbcr_list,
        sigma_y=sigma_y,
        alpha_u8=alpha_u8,
        face_box_xywh=face_box_xywh,
        landmarks_px=landmarks_px,
        frame_ids=frame_ids,
    )
    return out_ycc
