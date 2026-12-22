#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Single-pass fused presenter matte post-processor (ChaosCut v4.2).

Consolidates 3 separate multi-minute video decode/encode passes into ONE streaming pass:
  1. Interior hole fill (closes interior matte cavities `<= max_hole_area` while preserving true
     background openings such as arm-to-torso gaps).
  2. Motion-adaptive temporal EMA (`ema_base`: strong temporal smoothing on static hair/shoulder rims,
     instant release when local alpha or RGB luma moves across frames so hand gestures never ghost).
  3. 7px C++ `cv2.distanceTransformWithLabels` eroded-core RGB foreground decontamination + dark-hair
     room-spill clamp (strips bright wall bleed on semi-transparent curls).
  4. Sub-pixel Euclidean SDF inward choke (`choke_px`, default `house_standards` `matte.edge.choke_px`).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
if str(REPO_ROOT / "shared/scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import ffmpeg_safe  # noqa: E402
import house_standards  # noqa: E402


def fill_interior_matte_holes(alpha_u8: np.ndarray, solid_thr: int = 210, max_hole_area: int = 6400) -> np.ndarray:
    """Fill small interior holes (`area <= max_hole_area`) enclosed by opaque subject silhouette."""
    h, w = alpha_u8.shape[:2]
    fg_bin = (alpha_u8 >= solid_thr).astype(np.uint8)
    inv = (1 - fg_bin).astype(np.uint8)
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
    if num_labels <= 1:
        return alpha_u8
    out = alpha_u8.copy()
    for lbl in range(1, num_labels):
        x0 = int(stats[lbl, cv2.CC_STAT_LEFT])
        y0 = int(stats[lbl, cv2.CC_STAT_TOP])
        bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        # Exterior background touches the frame border; true arm-gaps exceed max_hole_area
        touches_border = (x0 <= 0) or (y0 <= 0) or (x0 + bw >= w) or (y0 + bh >= h)
        if not touches_border and 0 < area <= max_hole_area:
            out[labels == lbl] = 255
    return out


def _active_bbox(mask: np.ndarray, pad: int, h: int, w: int) -> tuple[int, int, int, int] | None:
    ys, xs = np.where(mask)
    if ys.size == 0 or xs.size == 0:
        return None
    return (
        max(0, int(ys.min()) - pad),
        min(h, int(ys.max()) + pad + 1),
        max(0, int(xs.min()) - pad),
        min(w, int(xs.max()) + pad + 1),
    )


def decontaminate_edge_rgb_7px(
    rgb_u8: np.ndarray,
    alpha_u8: np.ndarray,
    erode_px: int = 7,
) -> np.ndarray:
    """Re-estimate transition-band (`0 < alpha < 245`) RGB from `erode_px`-eroded opaque interior core (cropped to active alpha bbox)."""
    is_u16 = rgb_u8.dtype == np.uint16
    scale_to_8 = (1.0 / 257.0) if is_u16 else 1.0
    h, w = alpha_u8.shape[:2]
    trans_full = (alpha_u8 > 0) & (alpha_u8 < 245)
    if not np.any(trans_full):
        return rgb_u8

    core_full = (alpha_u8 >= 245).astype(np.uint8)
    if not np.any(core_full):
        return rgb_u8

    pad = max(14, int(erode_px) + 8)
    bbox = _active_bbox(alpha_u8 > 0, pad, h, w)
    if bbox is None:
        return rgb_u8
    y0, y1, x0, x1 = bbox

    a_roi = alpha_u8[y0:y1, x0:x1]
    a_f = a_roi.astype(np.float32) * (1.0 / 255.0)
    trans = trans_full[y0:y1, x0:x1]
    core = core_full[y0:y1, x0:x1]

    k = max(3, 2 * int(erode_px) + 1)
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    eroded = cv2.erode(core, kern, iterations=1)
    seed_mask = (eroded > 0) if np.any(eroded) else (core > 0)

    non_seed = (~seed_mask).astype(np.uint8)
    dist, labels = cv2.distanceTransformWithLabels(non_seed, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    seed_ys, seed_xs = np.where(seed_mask)
    if seed_ys.size == 0:
        return rgb_u8

    rgb_roi_f = rgb_u8[y0:y1, x0:x1].astype(np.float32) * scale_to_8
    idx = np.clip(labels.astype(np.int32) - 1, 0, seed_ys.size - 1)
    nearest_rgb = rgb_roi_f[seed_ys[idx], seed_xs[idx]]

    # Blend weight increases toward outer edge where background contamination is strongest
    w_decon = (trans.astype(np.float32) * (1.0 - np.power(np.clip(a_f, 0.0, 1.0), 1.35)))[..., None]
    out_f = rgb_roi_f * (1.0 - w_decon) + nearest_rgb * w_decon

    # Extra clamp for dark hair/hoodie rims (`core_luma < 45`) bleeding bright wall color
    core_luma = 0.2126 * nearest_rgb[..., 0] + 0.7152 * nearest_rgb[..., 1] + 0.0722 * nearest_rgb[..., 2]
    out_luma = 0.2126 * out_f[..., 0] + 0.7152 * out_f[..., 1] + 0.0722 * out_f[..., 2]
    dark_bleed = trans & (core_luma < 45.0) & (out_luma > core_luma * 1.15)
    if np.any(dark_bleed):
        scale = np.clip((core_luma * 1.12) / np.maximum(out_luma, 1e-3), 0.0, 1.0)[..., None]
        out_f = np.where(dark_bleed[..., None], out_f * scale, out_f)

    # Pad 6px outward into alpha==0 so downstream 4:2:0 chroma subsampling never bleeds black/green edges
    zero_pad = (a_roi == 0) & (dist <= 6.0)
    if np.any(zero_pad):
        out_f = np.where(zero_pad[..., None], nearest_rgb, out_f)

    out_full = rgb_u8.copy()
    if is_u16:
        out_full[y0:y1, x0:x1] = np.clip(out_f * 257.0 + 0.5, 0.0, 65535.0).astype("<u2")
    else:
        out_full[y0:y1, x0:x1] = np.clip(out_f + 0.5, 0.0, 255.0).astype(np.uint8)
    return out_full


def choke_alpha_sdf(alpha_u8: np.ndarray, choke_px: float = 1.0) -> np.ndarray:
    """Sub-pixel Euclidean SDF inward choke cropped to active alpha bbox."""
    if choke_px <= 1e-4:
        return alpha_u8
    h, w = alpha_u8.shape[:2]
    pad = max(8, int(np.ceil(float(choke_px))) + 6)
    bbox = _active_bbox(alpha_u8 > 0, pad, h, w)
    if bbox is None:
        return alpha_u8
    y0, y1, x0, x1 = bbox
    a_roi = alpha_u8[y0:y1, x0:x1]
    a_f = a_roi.astype(np.float32) * (1.0 / 255.0)
    inside = (a_f >= 0.5).astype(np.uint8)
    if not np.any(inside) or np.all(inside):
        return alpha_u8
    outside = (1 - inside).astype(np.uint8)
    sdf = cv2.distanceTransform(inside, cv2.DIST_L2, cv2.DIST_MASK_PRECISE) - cv2.distanceTransform(
        outside, cv2.DIST_L2, cv2.DIST_MASK_PRECISE
    )
    sdf_a = np.clip((sdf - float(choke_px)) / 0.90 + 0.5, 0.0, 1.0)
    choked = np.minimum(a_f, sdf_a)
    choked = np.where(choked < 0.015, 0.0, choked)
    out = alpha_u8.copy()
    out[y0:y1, x0:x1] = np.clip(choked * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    return out


class FusedMattePostState:
    """Stateful streaming fused post-processor (hole fill + motion-adaptive EMA + 7px RGB decontam + 1px SDF choke)."""

    def __init__(
        self,
        *,
        ema_static_keep: float = 0.62,
        motion_thr_luma: float = 18.0,
        choke_px: float | None = None,
        erode_decontam_px: int = 7,
        max_hole_area: int = 6400,
        device: str = "auto",
        allow_cpu_fallback: bool = False,
    ) -> None:
        edge_cfg = house_standards.get("matte.edge")
        self.ema_static_keep = float(np.clip(ema_static_keep, 0.0, 0.90))
        self.motion_thr_luma = max(4.0, float(motion_thr_luma))
        self.choke_px = float(edge_cfg["choke_px"] if choke_px is None else choke_px)
        self.erode_decontam_px = int(erode_decontam_px)
        self.max_hole_area = int(max_hole_area)
        self.gpu_device: str | None = None
        if device != "cpu":
            try:
                import torch
                if torch.cuda.is_available():
                    self.gpu_device = device if device.startswith("cuda") else "cuda:0"
            except ImportError:
                self.gpu_device = None
            if self.gpu_device is None and not allow_cpu_fallback and house_standards.is_strict_gpu_mode():
                raise RuntimeError(
                    "CUDA GPU unavailable for fused_matte_post; refusing silent CPU fallback in production "
                    "(pass --device cpu, --allow-cpu-fallback, or set CHAOSCUT_ALLOW_CPU_TESTS=1)."
                )
        self._prev_alpha_f: Any = None
        self._prev_luma_f: Any = None

    def step(self, alpha_u8: np.ndarray, rgb_u8: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray | None]:
        """Process one frame; returns `(clean_alpha_u8, decontaminated_rgb_u8_or_None)`."""
        filled = fill_interior_matte_holes(alpha_u8, max_hole_area=self.max_hole_area)
        if self.gpu_device is not None:
            import torch
            with torch.no_grad():
                dev = torch.device(self.gpu_device)
                filled_w = np.ascontiguousarray(filled).copy() if not filled.flags.writeable else filled
                cur_a_t = torch.from_numpy(filled_w).to(device=dev, dtype=torch.float32)
                if rgb_u8 is not None:
                    rgb_f_np = rgb_u8.astype(np.float32) * ((1.0 / 257.0) if rgb_u8.dtype == np.uint16 else 1.0)
                    rgb_t = torch.from_numpy(np.ascontiguousarray(rgb_f_np)).to(device=dev, dtype=torch.float32)
                    cur_l_t = 0.2126 * rgb_t[..., 0] + 0.7152 * rgb_t[..., 1] + 0.0722 * rgb_t[..., 2]
                else:
                    cur_l_t = cur_a_t
                if self._prev_alpha_f is not None and self._prev_luma_f is not None and self.ema_static_keep > 0.0:
                    da = torch.abs(cur_a_t - self._prev_alpha_f) * (1.0 / 255.0)
                    dl = torch.abs(cur_l_t - self._prev_luma_f) / self.motion_thr_luma
                    motion = torch.maximum(da * 2.4, dl).clamp(0.0, 1.0)
                    keep = self.ema_static_keep * (1.0 - motion)
                    sm_t = keep * self._prev_alpha_f + (1.0 - keep) * cur_a_t
                else:
                    sm_t = cur_a_t
                self._prev_alpha_f = sm_t
                self._prev_luma_f = cur_l_t
                a_u8 = (sm_t.clamp(0.0, 255.0) + 0.5).to(torch.uint8).cpu().numpy()
        else:
            cur_a = filled.astype(np.float32)
            if rgb_u8 is not None:
                rgb_s = rgb_u8.astype(np.float32) * ((1.0 / 257.0) if rgb_u8.dtype == np.uint16 else 1.0)
                cur_luma = (0.2126 * rgb_s[..., 0] + 0.7152 * rgb_s[..., 1] + 0.0722 * rgb_s[..., 2]).astype(np.float32)
            else:
                cur_luma = cur_a
            if self._prev_alpha_f is not None and self._prev_luma_f is not None and self.ema_static_keep > 0.0:
                da = np.abs(cur_a - self._prev_alpha_f) * (1.0 / 255.0)
                dl = np.abs(cur_luma - self._prev_luma_f) / self.motion_thr_luma
                motion = np.clip(np.maximum(da * 2.4, dl), 0.0, 1.0)
                keep = self.ema_static_keep * (1.0 - motion)
                smoothed_a = keep * self._prev_alpha_f + (1.0 - keep) * cur_a
            else:
                smoothed_a = cur_a
            self._prev_alpha_f = smoothed_a
            self._prev_luma_f = cur_luma
            a_u8 = np.clip(smoothed_a + 0.5, 0.0, 255.0).astype(np.uint8)
        choked_u8 = choke_alpha_sdf(a_u8, choke_px=self.choke_px)
        clean_rgb = (
            decontaminate_edge_rgb_7px(rgb_u8, choked_u8, erode_px=self.erode_decontam_px)
            if rgb_u8 is not None
            else None
        )
        return choked_u8, clean_rgb


def _probe_video(path: Path) -> tuple[int, int, str, str]:
    return ffmpeg_safe.probe_video_stream(path, default_pix_fmt="unknown")


def process_fused_matte_videos(
    alpha_in: Path,
    alpha_out: Path,
    *,
    fg_in: Path | None = None,
    fg_out: Path | None = None,
    choke_px: float | None = None,
    ema_static_keep: float = 0.62,
    device: str = "auto",
    allow_cpu_fallback: bool = False,
) -> dict[str, Any]:
    """Stream `alpha_in` (and optional `fg_in`) through `FusedMattePostState` in a single FFV1 pass."""
    t0 = time.monotonic()
    w, h, fps_s, _ = _probe_video(alpha_in)
    fg_10bit = False
    if fg_in is not None:
        _, _, _, fg_pf = _probe_video(fg_in)
        fg_10bit = any(tok in fg_pf for tok in ("10", "12", "16", "48"))
    fg_raw_pix = "rgb48le" if fg_10bit else "rgb24"
    fg_out_pix = "yuv444p10le" if fg_10bit else "rgb24"
    state = FusedMattePostState(
        ema_static_keep=ema_static_keep,
        choke_px=choke_px,
        device=device,
        allow_cpu_fallback=allow_cpu_fallback,
    )

    alpha_out.parent.mkdir(parents=True, exist_ok=True)
    # Concurrent ffmpeg thread budget across readers + writers (incl. filter_threads) stays <= 7.
    _nice = ["nice", "-n", "10"] if shutil.which("nice") else []
    rd_a = subprocess.Popen(
        [*_nice, "ffmpeg", "-nostdin", "-v", "error", "-threads", "1",
         "-i", str(alpha_in), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        stdout=subprocess.PIPE,
    )
    rd_fg = (
        subprocess.Popen(
            [*_nice, "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "1", "-threads", "1",
             "-sws_dither", "none", "-i", str(fg_in), "-vf", f"scale={w}:{h}:sws_dither=none", "-f", "rawvideo", "-pix_fmt", fg_raw_pix, "-"],
            stdout=subprocess.PIPE,
        )
        if fg_in is not None
        else None
    )
    wr_a = subprocess.Popen(
        [
            *_nice, "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "1",
            "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", fps_s,
            "-i", "-", "-c:v", "ffv1", "-level", "3", "-pix_fmt", "gray", "-an", str(alpha_out),
        ],
        stdin=subprocess.PIPE,
    )
    wr_fg = None
    if fg_in is not None and fg_out is not None:
        fg_out.parent.mkdir(parents=True, exist_ok=True)
        wr_fg_cmd = [
            *_nice, "ffmpeg", "-nostdin", "-v", "error", "-y", "-filter_threads", "1", "-threads", "2",
            "-sws_dither", "none",
            "-f", "rawvideo", "-pix_fmt", fg_raw_pix, "-s", f"{w}x{h}", "-r", fps_s,
            "-i", "-", "-c:v", "ffv1", "-level", "3",
        ]
        if fg_10bit:
            wr_fg_cmd += [
                "-vf", "scale=in_color_matrix=bt709:out_color_matrix=bt709:in_range=full:out_range=tv:sws_dither=none",
                "-pix_fmt", fg_out_pix, "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            ]
        wr_fg_cmd += ["-an", str(fg_out)]
        wr_fg = subprocess.Popen(wr_fg_cmd, stdin=subprocess.PIPE)

    frames = 0
    na = w * h
    nrgb = w * h * 3 * (2 if fg_10bit else 1)
    rd_a_rc = 0
    rd_fg_rc = 0
    try:
        assert rd_a.stdout is not None and wr_a.stdin is not None
        while True:
            abuf = rd_a.stdout.read(na)
            if len(abuf) < na:
                break
            a_arr = np.frombuffer(abuf, dtype=np.uint8).reshape(h, w)
            rgb_arr: np.ndarray | None = None
            if rd_fg is not None and rd_fg.stdout is not None:
                fbuf = rd_fg.stdout.read(nrgb)
                if len(fbuf) < nrgb:
                    break
                rgb_arr = np.frombuffer(fbuf, dtype=("<u2" if fg_10bit else np.uint8)).reshape(h, w, 3)

            clean_a, clean_rgb = state.step(a_arr, rgb_arr)
            wr_a.stdin.write(clean_a.tobytes())
            if wr_fg is not None and wr_fg.stdin is not None and clean_rgb is not None:
                wr_fg.stdin.write(clean_rgb.tobytes())
            frames += 1
    finally:
        if rd_a.stdout:
            rd_a.stdout.close()
        rd_a_rc = rd_a.wait()
        if rd_fg is not None:
            if rd_fg.stdout:
                rd_fg.stdout.close()
            rd_fg_rc = rd_fg.wait()
        if wr_a.stdin:
            wr_a.stdin.close()
        rc_a = wr_a.wait()
        rc_fg = 0
        if wr_fg is not None:
            if wr_fg.stdin:
                wr_fg.stdin.close()
            rc_fg = wr_fg.wait()

    if rd_a_rc != 0 or rd_fg_rc != 0:
        raise RuntimeError(f"fused_matte_post decode exited with rd_a_rc={rd_a_rc}, rd_fg_rc={rd_fg_rc}")
    if rc_a != 0 or rc_fg != 0:
        raise RuntimeError(f"fused_matte_post writer exited with alpha_rc={rc_a}, fg_rc={rc_fg}")

    return {
        "ok": True,
        "frames": frames,
        "width": w,
        "height": h,
        "chokePx": state.choke_px,
        "emaStaticKeep": state.ema_static_keep,
        "alphaOut": str(alpha_out),
        "fgOut": str(fg_out) if fg_out else None,
        "durationSec": round(time.monotonic() - t0, 3),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Single-pass fused matte hole-fill + EMA + 7px RGB decontam + SDF choke.")
    ap.add_argument("--alpha-in", type=Path, required=True)
    ap.add_argument("--alpha-out", type=Path, required=True)
    ap.add_argument("--fg-in", type=Path, default=None)
    ap.add_argument("--fg-out", type=Path, default=None)
    ap.add_argument("--choke-px", type=float, default=None)
    ap.add_argument("--ema", type=float, default=0.62)
    ap.add_argument("--device", default="auto", help="auto (CUDA GPU required) | cuda:0 | cpu")
    ap.add_argument("--allow-cpu-fallback", action="store_true", help="Allow CPU fallback when CUDA is unavailable (tests only)")
    args = ap.parse_args(argv)
    try:
        rep = process_fused_matte_videos(
            args.alpha_in,
            args.alpha_out,
            fg_in=args.fg_in,
            fg_out=args.fg_out,
            choke_px=args.choke_px,
            ema_static_keep=args.ema,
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
