#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Selfie-Cam Speaker Video Restoration, Character Denoise, A0 Delight & Safe Upscale.

Implements the reconciled commercial-safe pipeline (MIT / Apache-2.0 / BSD-3-Clause / FFmpeg CLI)
governed by shared/house-standards.json (single source of truth for house limits and encode presets):
  - Raw-Input Lock: refuses pipeline_rendered=true sources (rc=2); never mutates camera originals.
  - SPDX Firewall: blocks NC/GPL/proprietary models and keeps neural denoisers/upscalers off unless --experimental-ab.
  - Stage 0: Probe, VFR->CFR lossless FFV1 conform (house picture.conform_vf) + conditional HLG/PQ tonemap.
  - Stage 1: Plane-decoupled YCbCr fftdnoiz (chroma annihilation + light luma flow stabilization).
  - Stage 2: Optional BiRefNet+ViTMatte matting via shared/scripts/stream_matte.py + CPU 4-zone partition
             (W_detail + W_skin + W_torso + W_bg == 1.0) using YuNet / optional MediaPipe landmarks + Sobel beard mask.
  - Stage 3: Streaming 5-frame DISOpticalFlow INTER_CUBIC temporal denoise + occlusion gate
             + pure-OpenCV boxFilter guided spatial filter (zero blur in W_detail) + 3-frame median pore-coring lock,
             operating natively in yuv444p (zero BT.601 color matrix drift).
  - Stage 4: A0 low-frequency overhead-shadow delighting (post_light.qa enforced) + 4-node skin grade
             + optional foreground edge decontamination and neutral luma-only wrap composite.
  - Stage 5: Identity-locked Lanczos resize (camera.effective_upscale_max enforced) + region-weighted CAS strictly LAST.
  - Stage 6 & 7: DeepFilterNet3 + voice clarity + two-pass linear loudness master -> single H.264 encode.
"""
from __future__ import annotations

import argparse
import collections
import importlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
import time  # noqa: E402
import house_standards  # noqa: E402
import lossy_generation  # noqa: E402
import pipeline_telemetry  # noqa: E402
sys.path.insert(0, str(REPO_ROOT / "skills/temporal-denoise/scripts"))
import character_video_denoise as cvd_mod  # noqa: E402
import gpu_fused_denoise  # noqa: E402
from cv_bt709 import (  # noqa: E402
    guided_filter_gray,
    immerkaer_sigma,
    ycrcb_to_bgr_bt709,
    ycrcb_to_yuv444p_u8,
    yuv444p_to_ycrcb_f32,
)

YUNET_DEFAULT = REPO_ROOT / "shared/face_models/face_detection_yunet_2023mar.onnx"
STAGE_DONE = REPO_ROOT / "shared/scripts/stage_done.sh"
DFN_DENOISE = REPO_ROOT / "skills/voice-cleanup-loudness/scripts/dfn_denoise.py"
MASTER_LINEAR = REPO_ROOT / "skills/loudness-mastering/scripts/master_linear.sh"
LIGHT_WRAP = REPO_ROOT / "skills/matte-temporal-smoothing/scripts/light_wrap.py"

FORBIDDEN_TOOLS = frozenset({
    "rvrt",
    "rvrt-tiled",
    "jingyunliang/rvrt",
    "gfpgan",
    "codeformer",
    "restoreformer",
    "realesrgan",
    "real-esrgan",
    "realesrgan-anime",
    "insightface",
    "buffalo_l",
    "rvm",
    "robustvideomatting",
    "matanyone",
    "rmbg",
    "rmbg-1.4",
    "rmbg-2.0",
    "yolo",
    "ultralytics",
    "facebook-denoiser",
    "denoiser",
    "temporal-grain",
    "colored-rim",
    "single-pass-loudnorm",
})

EXPERIMENTAL_AB_TOOLS = frozenset({
    "fsrcnnx",
    "span-x2",
    "libplacebo",
})

PERMITTED_TOOLS = frozenset({
    "ffmpeg",
    "ffprobe",
    "opencv",
    "opencv-python",
    "yunet",
    "mediapipe",
    "birefnet",
    "ben2-base",
    "vitmatte-small",
    "deepfilternet",
    "deepfilternet3",
    "fastdvdnet",
    "fastdvdnet-masked",
    "dis-wiener",
})


class RestorationRefusal(SystemExit):
    """Raised when SPDX firewall, upscale guard, or Raw-Input Lock refuses execution (exit code 2)."""

    def __init__(self, message: str) -> None:
        super().__init__(2)
        self.message = message


def check_spdx_firewall(requested_tools: list[str] | tuple[str, ...], experimental_ab: bool = False) -> None:
    """Enforce commercial-safe SPDX stack and reject forbidden/unapproved tools (rc=2)."""
    for raw in requested_tools:
        key = raw.strip().lower()
        if not key:
            continue
        if key in FORBIDDEN_TOOLS:
            raise RestorationRefusal(f"SPDX/Policy firewall refused forbidden tool: {raw!r}")
        if key in EXPERIMENTAL_AB_TOOLS and not experimental_ab:
            raise RestorationRefusal(
                f"Experimental A/B tool {raw!r} is disabled by house default; pass --experimental-ab for isolated A/B only."
            )
        if key not in PERMITTED_TOOLS and key not in EXPERIMENTAL_AB_TOOLS:
            raise RestorationRefusal(f"Unverified tool {raw!r} not in SPDX commercial-safe allowlist.")


def probe_media(path: Path) -> dict[str, Any]:
    """Return parsed ffprobe JSON for format + streams."""
    cmd = [
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration,bit_rate:format_tags:stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,pix_fmt,color_transfer,color_space,color_primaries,sample_rate,nb_read_frames",
        "-show_entries", "stream_tags",
        "-of", "json", str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {path}: {proc.stderr.strip()}")
    return json.loads(proc.stdout or "{}")


def check_raw_input_lock(input_path: Path, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """Refuse pipeline_rendered=true or already-at-cap lossy generations (exit 2)."""
    if not input_path.is_file():
        raise RestorationRefusal(f"Input file not found: {input_path}")
    info = probe_media(input_path)
    fmt_tags = {k.lower(): str(v).lower() for k, v in ((info.get("format") or {}).get("tags") or {}).items()}
    comment_tag = fmt_tags.get("comment", "")
    meta_rendered = False
    if metadata is not None:
        raw_val = metadata.get("pipeline_rendered")
        meta_rendered = raw_val is True or str(raw_val).strip().lower() == "true"
    if meta_rendered or fmt_tags.get("pipeline_rendered") == "true" or "pipeline_rendered=true" in comment_tag:
        raise RestorationRefusal(f"Raw-Input Lock refused {input_path}: pipeline_rendered=true")
    sidecar = input_path.with_suffix(input_path.suffix + ".meta.json")
    if sidecar.is_file():
        sc = json.loads(sidecar.read_text(encoding="utf-8"))
        if sc.get("pipeline_rendered") is True or str(sc.get("pipeline_rendered", "")).lower() == "true":
            raise RestorationRefusal(f"Raw-Input Lock refused {input_path}: sidecar marks pipeline_rendered=true")
    codec, gen_tag = lossy_generation.probe(str(input_path))
    max_gens = int(house_standards.get("qa_thresholds.max_lossy_generations"))
    if str(gen_tag).strip().isdigit() and int(str(gen_tag).strip()) >= max_gens:
        raise RestorationRefusal(f"Raw-Input Lock refused {input_path}: retro_lossy_generations={gen_tag} >= {max_gens}")
    return {"codec": codec, "lossy_tag": gen_tag, "probe": info}


def run_atomic_stage(final_path: Path, cmd: list[str], no_audio: bool = True) -> None:
    """Execute command writing to NAME.part.EXT, verify with ffprobe via stage_done.sh, rename, and write .done."""
    final_path = Path(final_path)
    final_path.parent.mkdir(parents=True, exist_ok=True)
    if (final_path.parent / f"{final_path.name}.done").is_file() and final_path.is_file():
        return
    wrapped = ["bash", str(STAGE_DONE), "run", str(final_path)]
    if no_audio:
        wrapped.append("--no-audio")
    wrapped.append("--")
    wrapped.extend(cmd)
    proc = subprocess.run(wrapped, check=False, timeout=1800)
    if proc.returncode != 0:
        raise RuntimeError(f"Atomic stage failed ({proc.returncode}) for {final_path}")


def _optional_mediapipe_landmarks(frame_bgr: np.ndarray) -> np.ndarray | None:
    """Attempt CPU MediaPipe FaceMesh landmarks if mediapipe is installed; return None cleanly when absent."""
    try:
        mp = importlib.import_module("mediapipe")
    except ImportError:
        return None
    if not hasattr(mp, "solutions") or not hasattr(mp.solutions, "face_mesh"):
        return None
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    with mp.solutions.face_mesh.FaceMesh(static_image_mode=True, max_num_faces=1, refine_landmarks=True) as fm:
        res = fm.process(rgb)
    if not res.multi_face_landmarks:
        return None
    h, w = frame_bgr.shape[:2]
    pts = res.multi_face_landmarks[0].landmark
    return np.array([[p.x * w, p.y * h] for p in pts], dtype=np.float32)


def _raw_yunet_to_dict(vec14: np.ndarray) -> dict[str, Any]:
    return {
        "bbox": (float(vec14[0]), float(vec14[1]), float(vec14[2]), float(vec14[3])),
        "right_eye": (float(vec14[4]), float(vec14[5])),
        "left_eye": (float(vec14[6]), float(vec14[7])),
        "nose": (float(vec14[8]), float(vec14[9])),
        "right_mouth": (float(vec14[10]), float(vec14[11])),
        "left_mouth": (float(vec14[12]), float(vec14[13])),
    }


def track_yunet_faces(
    frames_bgr: list[np.ndarray],
    model_path: Path = YUNET_DEFAULT,
    score_thr: float = 0.5,
) -> list[dict[str, Any] | None]:
    """Detect and 5-frame-median smooth YuNet face bbox + 5 keypoints across a list/window of BGR frames."""
    if not frames_bgr:
        return []
    h, w = frames_bgr[0].shape[:2]
    if not model_path.is_file():
        return [None] * len(frames_bgr)
    det = cv2.FaceDetectorYN.create(str(model_path), "", (w, h), float(score_thr))
    raw: list[np.ndarray | None] = []
    prev_det: np.ndarray | None = None
    for frm in frames_bgr:
        _, faces = det.detect(frm)
        cand = cvd_mod.filter_plausible_yunet_detection(faces, h, prev_det=prev_det)
        if cand is not None:
            prev_det = cand
        raw.append(cand)
    idx = [i for i, r in enumerate(raw) if r is not None]
    if not idx:
        return [None] * len(frames_bgr)
    arr = np.zeros((len(frames_bgr), 14), dtype=np.float32)
    idx_np = np.array(idx, dtype=np.float32)
    vals = np.stack([raw[i] for i in idx], axis=0)
    xs = np.arange(len(frames_bgr), dtype=np.float32)
    for col in range(14):
        arr[:, col] = np.interp(xs, idx_np, vals[:, col])
    tracks: list[dict[str, Any] | None] = []
    for i in range(len(frames_bgr)):
        med = np.median(arr[max(0, i - 2):min(len(frames_bgr), i + 3)], axis=0)
        tracks.append(_raw_yunet_to_dict(med))
    return tracks


def _blur_mask(mask_f32: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0.0:
        return np.clip(mask_f32, 0.0, 1.0)
    return np.clip(cv2.GaussianBlur(mask_f32.astype(np.float32), (0, 0), sigma), 0.0, 1.0)


def build_four_zone_masks(
    frame_bgr: np.ndarray,
    alpha_f32: np.ndarray | None = None,
    face_track: dict[str, Any] | None = None,
    y_temp: np.ndarray | None = None,
    sigma_residual: float | None = None,
    landmarks: np.ndarray | None = None,
    use_mediapipe: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Partition each frame cleanly into soft unity weights (W_detail + W_skin + W_torso + W_bg == 1.0)."""
    h, w = frame_bgr.shape[:2]
    alpha = np.ones((h, w), dtype=np.float32) if alpha_f32 is None else np.clip(alpha_f32.astype(np.float32), 0.0, 1.0)
    if y_temp is not None:
        gray = y_temp.astype(np.float32)
    else:
        bf = frame_bgr.astype(np.float32)
        gray = 0.0722 * bf[..., 0] + 0.7152 * bf[..., 1] + 0.2126 * bf[..., 2]
    sigma_res = immerkaer_sigma(gray) if sigma_residual is None else float(sigma_residual)

    if use_mediapipe and landmarks is None:
        landmarks = _optional_mediapipe_landmarks(frame_bgr)

    if face_track is None:
        ys_fg, xs_fg = np.where(alpha > 0.5)
        if ys_fg.size and xs_fg.size:
            fy0 = int(ys_fg.min() + 0.06 * (ys_fg.max() - ys_fg.min()))
            fh = max(16, int(0.32 * (ys_fg.max() - ys_fg.min())))
            fw = max(16, int(0.45 * (xs_fg.max() - xs_fg.min())))
            fx0 = int(0.5 * (xs_fg.min() + xs_fg.max()) - 0.5 * fw)
        else:
            fx0, fy0, fw, fh = int(0.32 * w), int(0.18 * h), int(0.36 * w), int(0.28 * h)
        face_track = {
            "bbox": (float(fx0), float(fy0), float(fw), float(fh)),
            "right_eye": (fx0 + 0.32 * fw, fy0 + 0.36 * fh),
            "left_eye": (fx0 + 0.68 * fw, fy0 + 0.36 * fh),
            "nose": (fx0 + 0.50 * fw, fy0 + 0.55 * fh),
            "right_mouth": (fx0 + 0.36 * fw, fy0 + 0.76 * fh),
            "left_mouth": (fx0 + 0.64 * fw, fy0 + 0.76 * fh),
        }

    fx, fy, fw, fh = face_track["bbox"]
    detail_bin = np.zeros((h, w), dtype=np.float32)

    if landmarks is not None and len(landmarks) >= 468:
        hull_pts = cv2.convexHull(landmarks.astype(np.int32))
        skin_base = np.zeros((h, w), dtype=np.float32)
        cv2.fillConvexPoly(skin_base, hull_pts, 1.0)
        for idxs in (
            [33, 160, 158, 133, 153, 144],
            [362, 385, 387, 263, 373, 380],
            [70, 63, 105, 66, 107],
            [336, 296, 334, 293, 300],
            [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 409, 270, 269, 267, 0, 37, 39, 40, 185],
        ):
            cv2.fillPoly(detail_bin, [landmarks[idxs].astype(np.int32)], 1.0)
    else:
        skin_base = np.zeros((h, w), dtype=np.float32)
        cx, cy = int(round(fx + 0.5 * fw)), int(round(fy + 0.52 * fh))
        cv2.ellipse(skin_base, (cx, cy), (max(4, int(round(0.46 * fw))), max(4, int(round(0.54 * fh)))), 0, 0, 360, 1.0, -1)
        cv2.rectangle(
            skin_base,
            (max(0, int(round(fx + 0.24 * fw))), max(0, int(round(fy + 0.85 * fh)))),
            (min(w - 1, int(round(fx + 0.76 * fw))), min(h - 1, int(round(fy + 1.32 * fh)))),
            1.0,
            -1,
        )

    rx, ry = face_track["right_eye"]
    lx, ly = face_track["left_eye"]
    nx, ny = face_track["nose"]
    rmx, rmy = face_track["right_mouth"]
    lmx, lmy = face_track["left_mouth"]
    ipd = max(8.0, math.hypot(lx - rx, ly - ry))
    eye_rx, eye_ry = max(3, int(round(0.28 * ipd))), max(2, int(round(0.18 * ipd)))
    for ex, ey in ((rx, ry), (lx, ly)):
        cv2.ellipse(detail_bin, (int(round(ex)), int(round(ey))), (eye_rx, eye_ry), 0, 0, 360, 1.0, -1)
        cv2.ellipse(detail_bin, (int(round(ex)), int(round(ey - 0.22 * ipd))), (int(round(0.32 * ipd)), max(2, int(round(0.10 * ipd)))), 0, 0, 360, 1.0, -1)
    cv2.line(detail_bin, (int(round(rx)), int(round(ry))), (int(round(lx)), int(round(ly))), 1.0, max(2, int(round(0.10 * ipd))))
    cv2.ellipse(detail_bin, (int(round(nx)), int(round(ny + 0.04 * ipd))), (max(2, int(round(0.15 * ipd))), max(2, int(round(0.08 * ipd)))), 0, 0, 360, 1.0, -1)
    mcx, mcy = int(round(0.5 * (rmx + lmx))), int(round(0.5 * (rmy + lmy)))
    cv2.ellipse(detail_bin, (mcx, mcy), (max(4, int(round(0.34 * ipd))), max(3, int(round(0.15 * ipd)))), 0, 0, 360, 1.0, -1)

    crown_y0 = max(0, int(round(fy - 0.38 * fh)))
    crown_y1 = max(crown_y0 + 2, int(round(min(ry, ly) - 0.20 * fh)))
    crown_x0 = max(0, int(round(fx - 0.10 * fw)))
    crown_x1 = min(w, int(round(fx + 1.10 * fw)))
    if crown_y1 > crown_y0 and crown_x1 > crown_x0:
        detail_bin[crown_y0:crown_y1, crown_x0:crown_x1] = np.maximum(
            detail_bin[crown_y0:crown_y1, crown_x0:crown_x1],
            (alpha[crown_y0:crown_y1, crown_x0:crown_x1] > 0.45).astype(np.float32),
        )

    # Post-temporal Sobel gradient density over lower-face beard/mustache zone (y >= fy + 0.64*fh)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad_mag = cv2.boxFilter(np.sqrt(gx * gx + gy * gy), cv2.CV_32F, (5, 5), borderType=cv2.BORDER_REFLECT_101)
    grad_thr = float(np.clip(3.2 * sigma_res, 12.0, 14.0))
    yy_grid = np.arange(h, dtype=np.float32)[:, None]
    xx_grid = np.arange(w, dtype=np.float32)[None, :]
    lower_face = (
        (yy_grid >= (fy + 0.64 * fh))
        & (yy_grid <= (fy + 1.05 * fh))
        & (xx_grid >= (fx + 0.12 * fw))
        & (xx_grid <= (fx + 0.88 * fw))
    )
    beard_mask = ((grad_mag > grad_thr) & lower_face).astype(np.float32)
    detail_bin = np.maximum(detail_bin, beard_mask)

    w_detail = np.clip(_blur_mask(detail_bin, 2.0) * alpha, 0.0, alpha)

    skin_feathered = np.clip(guided_filter_gray(gray / 255.0, skin_base, radius=5, eps=1e-3), 0.0, 1.0)
    w_skin = np.clip(skin_feathered * (1.0 - w_detail) * alpha, 0.0, alpha)

    w_torso = np.clip(alpha - w_detail - w_skin, 0.0, 1.0)
    fg_sum = w_detail + w_skin + w_torso
    over = fg_sum > 1e-6
    scale = np.where(over, alpha / np.maximum(fg_sum, 1e-6), 0.0)
    w_detail = np.where(over, w_detail * scale, 0.0).astype(np.float32)
    w_skin = np.where(over, w_skin * scale, 0.0).astype(np.float32)
    w_torso = np.clip(alpha - w_detail - w_skin, 0.0, 1.0).astype(np.float32)
    w_bg = np.clip(1.0 - alpha, 0.0, 1.0).astype(np.float32)

    residual = float(np.max(np.abs((w_detail + w_skin + w_torso + w_bg) - 1.0)))
    assert residual < 1e-4, f"4-zone partition-of-unity violated: max error {residual}"
    return w_detail, w_skin, w_torso, w_bg


def _dis_flow(
    guide_prev: np.ndarray,
    guide_curr: np.ndarray,
    flow_obj: Any = None,
    flow_scale: float = 0.5,
    flow_cache: collections.OrderedDict | None = None,
    pair_key: tuple[int, int] | None = None,
) -> np.ndarray:
    h, w = guide_curr.shape[:2]
    use_scale = float(flow_scale) if (0.25 <= float(flow_scale) < 0.99 and min(h, w) >= 320) else 1.0
    sh, sw = max(16, int(round(h * use_scale))), max(16, int(round(w * use_scale)))
    if flow_cache is not None and pair_key is not None and pair_key in flow_cache:
        flow_cache.move_to_end(pair_key)
        fl_sm = flow_cache[pair_key]
    else:
        p_sm = cv2.resize(guide_prev, (sw, sh), interpolation=cv2.INTER_AREA) if (sw, sh) != (w, h) else guide_prev
        c_sm = cv2.resize(guide_curr, (sw, sh), interpolation=cv2.INTER_AREA) if (sw, sh) != (w, h) else guide_curr
        if flow_obj is None:
            flow_obj = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
            max_scale = max(0, int(math.log2(max(16, min(sh, sw)))) - 3)
            flow_obj.setFinestScale(min(0, max_scale))
            flow_obj.setPatchSize(min(8, max(4, min(sh, sw) // 4)))
            flow_obj.setPatchStride(3)
        fl_sm = flow_obj.calc(p_sm, c_sm, None).astype(np.float32)
        if flow_cache is not None and pair_key is not None:
            flow_cache[pair_key] = fl_sm
            while len(flow_cache) > 24:
                flow_cache.popitem(last=False)
    if (sw, sh) == (w, h):
        return fl_sm
    fl = cv2.resize(fl_sm, (w, h), interpolation=cv2.INTER_LINEAR)
    fl[..., 0] *= float(w) / float(sw)
    fl[..., 1] *= float(h) / float(sh)
    return fl


def _warp_flow(img: np.ndarray, flow: np.ndarray, interp: int = cv2.INTER_CUBIC) -> np.ndarray:
    """Warp neighbor frame onto current frame using flow u_{curr -> neighbor} with bicubic sampling."""
    h, w = flow.shape[:2]
    grid_x, grid_y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    map_x = grid_x + flow[..., 0]
    map_y = grid_y + flow[..., 1]
    return cv2.remap(img, map_x, map_y, interpolation=interp, borderMode=cv2.BORDER_REFLECT_101)


def temporal_denoise_window(
    frames_ycrcb: list[np.ndarray],
    center_idx: int,
    alpha_f32: np.ndarray | None = None,
    face_track: dict[str, Any] | None = None,
    flow_obj: Any = None,
    landmarks: np.ndarray | None = None,
    use_mediapipe: bool = False,
    neural_session: Any = None,
    frame_ids: list[int] | None = None,
    flow_cache: collections.OrderedDict | None = None,
) -> tuple[np.ndarray, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """5-frame DISOpticalFlow INTER_CUBIC temporal denoiser + occlusion gate + guided spatial + pore-coring lock."""
    ref = frames_ycrcb[center_idx].astype(np.float32)
    h, w = ref.shape[:2]
    y_ref = ref[..., 0]
    sigma_y = max(0.5, immerkaer_sigma(y_ref))
    tau_p = max(5.5, 2.6 * sigma_y)
    tau_fb = 1.75

    guides = [
        np.clip(cv2.GaussianBlur(f[..., 0].astype(np.float32), (0, 0), 1.1), 0.0, 255.0).astype(np.uint8)
        for f in frames_ycrcb
    ]
    g_ref = guides[center_idx]

    ref_bgr_proxy = ycrcb_to_bgr_bt709(ref)
    w_detail_0, w_skin_0, w_torso_0, w_bg_0 = build_four_zone_masks(
        ref_bgr_proxy, alpha_f32, face_track, y_temp=y_ref, sigma_residual=sigma_y,
        landmarks=landmarks, use_mediapipe=use_mediapipe,
    )
    ts = house_standards.get("picture.character_video_denoise.temporal_strength")
    reg_strength = np.clip(
        float(ts["detail"]) * w_detail_0
        + float(ts["skin"]) * w_skin_0
        + float(ts["torso"]) * w_torso_0
        + float(ts["bg"]) * w_bg_0,
        0.0,
        1.0,
    )

    y_acc = y_ref.copy()
    c_acc = ref[..., 1:3].copy()
    wy_sum = np.ones((h, w), dtype=np.float32)
    wc_sum = np.ones((h, w), dtype=np.float32)
    warped_y_by_offset: dict[int, np.ndarray] = {0: y_ref}
    conf_by_offset: dict[int, np.ndarray] = {0: np.ones((h, w), dtype=np.float32)}

    for idx, nbr in enumerate(frames_ycrcb):
        k = idx - center_idx
        if k == 0:
            continue
        nbr_f = nbr.astype(np.float32)
        fk = (frame_ids[center_idx], frame_ids[idx]) if (frame_ids and len(frame_ids) > max(center_idx, idx)) else None
        bk = (frame_ids[idx], frame_ids[center_idx]) if fk is not None else None
        u_fwd = _dis_flow(g_ref, guides[idx], flow_obj=flow_obj, flow_cache=flow_cache, pair_key=fk)
        u_bwd = _dis_flow(guides[idx], g_ref, flow_obj=flow_obj, flow_cache=flow_cache, pair_key=bk)
        warped = _warp_flow(nbr_f, u_fwd, interp=cv2.INTER_CUBIC)
        warped_bwd = _warp_flow(u_bwd, u_fwd, interp=cv2.INTER_LINEAR)

        photo_diff = cv2.boxFilter(np.abs(y_ref - warped[..., 0]), cv2.CV_32F, (5, 5), borderType=cv2.BORDER_REFLECT_101)
        fb_err_sq = (u_fwd[..., 0] + warped_bwd[..., 0]) ** 2 + (u_fwd[..., 1] + warped_bwd[..., 1]) ** 2
        conf = np.exp(-(photo_diff * photo_diff) / (2.0 * tau_p * tau_p)) * np.exp(-fb_err_sq / (2.0 * tau_fb * tau_fb))

        dist_decay = 1.0 / (1.0 + 0.25 * abs(k))
        wy = conf * reg_strength * dist_decay
        wc = np.clip(conf * 0.95 * dist_decay, 0.0, 0.95)
        y_acc += wy * warped[..., 0]
        c_acc += wc[..., None] * warped[..., 1:3]
        wy_sum += wy
        wc_sum += wc
        if abs(k) == 1:
            warped_y_by_offset[k] = warped[..., 0]
            conf_by_offset[k] = conf

    y_temp = y_acc / np.maximum(wy_sum, 1e-6)
    cr_temp = c_acc[..., 0] / np.maximum(wc_sum, 1e-6)
    cb_temp = c_acc[..., 1] / np.maximum(wc_sum, 1e-6)
    if neural_session is not None and len(frames_ycrcb) == 5 and center_idx == 2:
        z_map = {"detail": w_detail_0, "skin": w_skin_0, "torso": w_torso_0, "bg": w_bg_0}
        nmap = cvd_mod.build_neural_zone_noise_map(sigma_y, z_map)
        rgb_win = [cv2.cvtColor(ycrcb_to_bgr_bt709(f), cv2.COLOR_BGR2RGB) for f in frames_ycrcb]
        fids5 = tuple(frame_ids[:5]) if (frame_ids and len(frame_ids) >= 5) else None
        dn_rgb = neural_session.denoise_rgb_window(rgb_win, nmap, frame_ids5=fids5)
        dn_ycc = cvd_mod.bgr_to_ycrcb_bt709(cv2.cvtColor(dn_rgb, cv2.COLOR_RGB2BGR))
        det_blend = float(house_standards.get("picture.character_video_denoise.detail_neural_blend"))
        nw = det_blend * w_detail_0 + w_skin_0 + w_torso_0 + w_bg_0
        y_temp = nw * dn_ycc[..., 0] + (1.0 - nw) * y_temp
        cr_temp = dn_ycc[..., 1]
        cb_temp = dn_ycc[..., 2]

    sigma_post = max(0.3, immerkaer_sigma(y_temp))
    w_detail, w_skin, w_torso, w_bg = build_four_zone_masks(
        ref_bgr_proxy, alpha_f32, face_track, y_temp=y_temp, sigma_residual=sigma_post,
        landmarks=landmarks, use_mediapipe=use_mediapipe,
    )

    guide_norm = y_temp / 255.0
    eps_chroma = (9.0 / 255.0) ** 2
    cr_clean = np.clip(guided_filter_gray(guide_norm, cr_temp, radius=6, eps=eps_chroma), 0.0, 255.0)
    cb_clean = np.clip(guided_filter_gray(guide_norm, cb_temp, radius=6, eps=eps_chroma), 0.0, 255.0)
    cr_clean, cb_clean = cvd_mod.suppress_dark_shadow_chroma_mottle(
        cr_clean, cb_clean, y_temp, {"detail": w_detail, "skin": w_skin, "torso": w_torso, "bg": w_bg},
        dark_luma_max=float(house_standards.get("picture.character_video_denoise.dark_chroma_clamp_luma_max")),
    )

    eps_skin = ((1.75 * sigma_y) / 255.0) ** 2
    y_skin = guided_filter_gray(guide_norm, y_temp, radius=3, eps=eps_skin)
    y_bg = guided_filter_gray(guide_norm, y_temp, radius=5, eps=2.5 * eps_skin)
    y_fused = (
        w_detail * y_temp
        + w_torso * (0.85 * y_temp + 0.15 * y_skin)
        + w_skin * y_skin
        + w_bg * y_bg
    )

    hp_stack = []
    for k in (-1, 0, 1):
        yk = warped_y_by_offset.get(k, y_ref)
        ck = conf_by_offset.get(k, np.zeros((h, w), dtype=np.float32))
        hp_k = yk - cv2.GaussianBlur(yk, (0, 0), 1.1)
        if k != 0:
            hp_0 = y_ref - cv2.GaussianBlur(y_ref, (0, 0), 1.1)
            hp_k = ck * hp_k + (1.0 - ck) * hp_0
        hp_stack.append(hp_k)
    hp_med = np.median(np.stack(hp_stack, axis=0), axis=0)
    hp_cored = np.sign(hp_med) * np.maximum(np.abs(hp_med) - 1.10 * sigma_y, 0.0)
    max_hp = 0.035 * 255.0
    hp_clamped = np.clip(hp_cored, -max_hp, max_hp)
    y_out = np.clip(y_fused + 0.32 * (w_skin + 0.5 * w_detail) * hp_clamped, 0.0, 255.0)

    out_ycrcb = np.stack([y_out, cr_clean, cb_clean], axis=-1).astype(np.float32)
    return out_ycrcb, (w_detail, w_skin, w_torso, w_bg)


def _a0_face_ratio_qa(before_luma_01: np.ndarray, after_luma_01: np.ndarray, active_mask: np.ndarray) -> float:
    """Measure post_light.qa.face_min_ratio: min box-blurred ratio over non-black active face pixels."""
    pl_qa = house_standards.get("post_light.qa")
    k = max(1, int(pl_qa.get("face_ratio_blur_px", 9)))
    b0 = cv2.boxFilter(before_luma_01.astype(np.float32), cv2.CV_32F, (k, k), borderType=cv2.BORDER_REFLECT_101)
    b1 = cv2.boxFilter(after_luma_01.astype(np.float32), cv2.CV_32F, (k, k), borderType=cv2.BORDER_REFLECT_101)
    valid = active_mask & (b0 > 0.01)
    if not np.any(valid):
        return 1.0
    return float(np.min(b1[valid] / b0[valid]))


def apply_a0_delight(
    bgr_f32: np.ndarray,
    face_mask: np.ndarray,
    max_lift: float = 0.06,
    target_shadow_lift: float = 0.06,
) -> tuple[np.ndarray, dict[str, float]]:
    """Low-frequency BT.709 log-luma guided illumination lift inside face_mask (A0 lock: zero darkening/rims)."""
    img = np.clip(bgr_f32.astype(np.float32), 0.0, 255.0)
    m = np.clip(face_mask.astype(np.float32), 0.0, 1.0)
    # Exact BT.709 luminance coefficients
    luma = (0.0722 * img[..., 0] + 0.7152 * img[..., 1] + 0.2126 * img[..., 2]) / 255.0
    log_y = np.log(np.maximum(luma, 1e-4))
    illum_low = guided_filter_gray(luma, log_y, radius=36, eps=0.015)

    active = m > 0.25
    if np.any(active):
        ref_log = float(np.percentile(illum_low[active], 75))
        deficit = np.clip(ref_log - illum_low, 0.0, max_lift)
        raw_gain = np.exp(np.clip(deficit * (target_shadow_lift / max(max_lift, 1e-6)), 0.0, max_lift))
    else:
        raw_gain = np.ones_like(luma, dtype=np.float32)

    gain = 1.0 + m * np.clip(raw_gain - 1.0, 0.0, max_lift)
    out = np.clip(img * gain[..., None], 0.0, 255.0)

    new_luma = (0.0722 * out[..., 0] + 0.7152 * out[..., 1] + 0.2126 * out[..., 2]) / 255.0
    stats = {
        "lightmap_min": float(np.min(gain)),
        "lightmap_max": float(np.max(gain)),
        "face_min_ratio": _a0_face_ratio_qa(luma, new_luma, active),
    }
    return out, stats


def apply_a0_delight_ycrcb(
    ycrcb_f32: np.ndarray,
    face_mask: np.ndarray,
    max_lift: float = 0.06,
    target_shadow_lift: float = 0.06,
) -> tuple[np.ndarray, dict[str, float]]:
    """Native YCrCb TV-range A0 low-frequency illumination lift preserving hue angle atan2(Cr-128, Cb-128)."""
    img = ycrcb_f32.astype(np.float32)
    m = np.clip(face_mask.astype(np.float32), 0.0, 1.0)
    y_tv = np.clip((img[..., 0] - 16.0) / 219.0, 0.0, 1.0)
    log_y = np.log(np.maximum(y_tv, 1e-4))
    illum_low = guided_filter_gray(y_tv, log_y, radius=36, eps=0.015)

    active = m > 0.25
    if np.any(active):
        ref_log = float(np.percentile(illum_low[active], 75))
        deficit = np.clip(ref_log - illum_low, 0.0, max_lift)
        raw_gain = np.exp(np.clip(deficit * (target_shadow_lift / max(max_lift, 1e-6)), 0.0, max_lift))
    else:
        raw_gain = np.ones_like(y_tv, dtype=np.float32)

    gain = 1.0 + m * np.clip(raw_gain - 1.0, 0.0, max_lift)
    y_out = np.clip(16.0 + (img[..., 0] - 16.0) * gain, 16.0, 235.0)
    # Linear RGB gain scales (R-Y, B-Y) chrominance differences proportionally -> exact hue invariance
    cr_out = np.clip(128.0 + (img[..., 1] - 128.0) * gain, 16.0, 240.0)
    cb_out = np.clip(128.0 + (img[..., 2] - 128.0) * gain, 16.0, 240.0)
    out = np.stack([y_out, cr_out, cb_out], axis=-1).astype(np.float32)

    y_after_tv = np.clip((y_out - 16.0) / 219.0, 0.0, 1.0)
    stats = {
        "lightmap_min": float(np.min(gain)),
        "lightmap_max": float(np.max(gain)),
        "face_min_ratio": _a0_face_ratio_qa(y_tv, y_after_tv, active),
    }
    return out, stats


def apply_region_cas(
    y_f32: np.ndarray,
    w_detail: np.ndarray,
    w_skin: np.ndarray,
    w_torso: np.ndarray,
    w_bg: np.ndarray,
    max_strength: float | None = None,
) -> np.ndarray:
    """AMD FidelityFX CAS blended per character zone strictly LAST (capped at house picture.sharpen_max)."""
    cap = float(house_standards.get("picture.sharpen_max")) if max_strength is None else float(max_strength)
    y_norm = np.clip(y_f32.astype(np.float32) / 255.0, 0.0, 1.0)
    k3 = np.ones((3, 3), np.uint8)
    mn = cv2.erode(y_norm, k3, borderType=cv2.BORDER_REFLECT_101)
    mx = cv2.dilate(y_norm, k3, borderType=cv2.BORDER_REFLECT_101)
    amp = np.sqrt(np.clip(np.minimum(mn, 1.0 - mx) / np.maximum(mx, 1e-4), 0.0, 1.0))
    w_lobe = -0.125 * amp

    padded = np.pad(y_norm, 1, mode="reflect")
    nbr_sum = padded[:-2, 1:-1] + padded[2:, 1:-1] + padded[1:-1, :-2] + padded[1:-1, 2:]
    y_cas_full = np.clip((y_norm + w_lobe * nbr_sum) / np.maximum(1.0 + 4.0 * w_lobe, 1e-4), 0.0, 1.0)

    cas_w = house_standards.get("picture.character_video_denoise.region_cas_last")
    s_cas = np.clip(
        float(cas_w["detail"]) * w_detail
        + float(cas_w["torso"]) * w_torso
        + float(cas_w["skin"]) * w_skin
        + float(cas_w["bg"]) * w_bg,
        0.0,
        cap,
    )
    y_out = np.clip(y_norm + s_cas * (y_cas_full - y_norm), 0.0, 1.0) * 255.0
    return y_out.astype(np.float32)


def _ffprobe_dims_fps(path: Path) -> tuple[int, int, str, str]:
    info = probe_media(path)
    vs = next(s for s in info["streams"] if s.get("codec_type") == "video")
    return (
        int(vs["width"]),
        int(vs["height"]),
        str(vs.get("r_frame_rate", "30/1")),
        str(vs.get("color_transfer", "unknown") or "unknown"),
    )


def stage0_conform(input_path: Path, out_mkv: Path, fps: str = "30", threads: int = 7) -> Path:
    """Stage 0: VFR->CFR lossless FFV1 BT.709 conform (+ conditional HLG/PQ tonemap)."""
    check_raw_input_lock(input_path)
    _, _, _, ctrc = _ffprobe_dims_fps(input_path)
    vf = str(house_standards.get("picture.conform_vf"))
    if str(fps) != "30":
        vf = re.sub(r"fps=[^,]+", f"fps={fps}", vf)
    if ctrc in ("arib-std-b67", "smpte2084"):
        tonemap = str(house_standards.get("picture.hdr_tonemap_vf")).replace("format=yuv420p", "format=yuv444p10le")
        vf = f"{vf},{tonemap}"
    cmd = [
        "nice", "-n", "10", "ffmpeg", "-y", "-threads", str(threads), "-i", str(input_path),
        "-vf", vf,
        "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-an",
        "{}",
    ]
    run_atomic_stage(out_mkv, cmd, no_audio=True)
    return out_mkv


def stage1_chroma_denoise(in_mkv: Path, out_mkv: Path, threads: int = 7) -> Path:
    """Stage 1: Plane-decoupled YCbCr 3D fftdnoiz (annihilate Bayer chroma mottle per house key)."""
    vf = str(house_standards.get("picture.character_video_denoise.chroma_preclean_vf"))
    cmd = [
        "nice", "-n", "10", "ffmpeg", "-y", "-threads", str(threads), "-i", str(in_mkv),
        "-vf", vf,
        "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-an",
        "{}",
    ]
    run_atomic_stage(out_mkv, cmd, no_audio=True)
    return out_mkv


def stream_temporal_denoise(
    ycrcb_iter,
    alpha_iter,
    flow_obj: Any = None,
    yunet_model: Path = YUNET_DEFAULT,
    apply_delight: bool = True,
    use_mediapipe: bool = False,
    neural_session: Any = None,
):
    """Stream frames through a 5-frame ring buffer (O(1) RAM), enforcing alpha parity & post_light.qa bounds."""
    ring_ycc: collections.deque[np.ndarray] = collections.deque(maxlen=5)
    ring_alpha: collections.deque[np.ndarray | None] = collections.deque(maxlen=5)
    ring_det: collections.deque[np.ndarray | None] = collections.deque(maxlen=5)
    ring_ids: collections.deque[int] = collections.deque(maxlen=5)
    pending: collections.deque[int] = collections.deque()
    flow_cache: collections.OrderedDict = collections.OrderedDict()
    det_stride = max(1, int(house_standards.get("picture.character_video_denoise.yunet_stride")))
    last_det: np.ndarray | None = None

    det = None
    pl_qa = house_standards.get("post_light.qa")
    min_ratio_req = float(pl_qa["face_min_ratio"])
    lightmap_min_req = float(pl_qa["lightmap_min"])

    def emit(center_pos: int):
        track = None
        valid_dets = [d for d in ring_det if d is not None]
        if valid_dets:
            track = _raw_yunet_to_dict(np.median(np.stack(valid_dets, axis=0), axis=0))
        den_ycc, (wd, ws, wt, wb) = temporal_denoise_window(
            list(ring_ycc), center_pos, ring_alpha[center_pos], track, flow_obj=flow_obj, use_mediapipe=use_mediapipe,
            neural_session=neural_session, frame_ids=list(ring_ids), flow_cache=flow_cache,
        )
        if apply_delight:
            face_oval = np.clip(wd + ws, 0.0, 1.0)
            del_ycc, st = apply_a0_delight_ycrcb(den_ycc, face_oval)
            if st["lightmap_min"] < lightmap_min_req - 1e-4:
                raise RuntimeError(f"A0 lightmap_min violated: {st['lightmap_min']} < {lightmap_min_req}")
            if st["face_min_ratio"] < min_ratio_req - 1e-4:
                raise RuntimeError(f"A0 face_min_ratio violated: {st['face_min_ratio']} < {min_ratio_req}")
        else:
            del_ycc, st = den_ycc, {"lightmap_min": 1.0, "lightmap_max": 1.0, "face_min_ratio": 1.0}
        return den_ycc, del_ycc, (wd, ws, wt, wb), st

    for idx, ycc in enumerate(ycrcb_iter):
        a_frm: np.ndarray | None = None
        if alpha_iter is not None:
            try:
                a_frm = next(alpha_iter)
            except StopIteration:
                raise RuntimeError(f"alpha_mkv ended early at frame {idx} (frame count mismatch)")
        if det is None and yunet_model.is_file():
            h, w = ycc.shape[:2]
            det = cv2.FaceDetectorYN.create(str(yunet_model), "", (w, h), 0.5)
        raw_d = last_det
        if det is not None and (idx % det_stride == 0 or last_det is None):
            _, faces = det.detect(ycrcb_to_bgr_bt709(ycc))
            cand = cvd_mod.filter_plausible_yunet_detection(faces, ycc.shape[0], prev_det=last_det)
            if cand is not None:
                raw_d = cand
                last_det = raw_d

        ring_ycc.append(ycc)
        ring_alpha.append(a_frm)
        ring_det.append(raw_d)
        ring_ids.append(idx)
        pending.append(idx)
        if len(ring_ycc) == 5 or (len(ring_ycc) >= 3 and idx >= 2 and len(pending) > 2):
            yield emit(len(ring_ycc) - len(pending))
            pending.popleft()

    if alpha_iter is not None:
        try:
            next(alpha_iter)
            raise RuntimeError("alpha_mkv has more frames than input video (frame count mismatch)")
        except StopIteration:
            pass

    while pending:
        c_pos = len(ring_ycc) - len(pending)
        yield emit(c_pos)
        pending.popleft()


def stage3_temporal_and_delight_and_cas(
    in_mkv: Path,
    out_denoised_mkv: Path,
    out_delighted_mkv: Path,
    out_zones_npz: Path,
    alpha_mkv: Path | None = None,
    threads: int = 7,
    fps_str: str = "30",
    apply_delight: bool = True,
    use_mediapipe: bool = False,
    allow_cpu_fallback: bool = False,
) -> dict[str, Any]:
    """Streaming Stage 2C + Stage 3 + Stage 4 A0 delight natively in yuv444p (< 150 MB RAM)."""
    cv2.setNumThreads(threads)
    if alpha_mkv is not None and not alpha_mkv.is_file():
        raise FileNotFoundError(f"alpha_mkv not found: {alpha_mkv}")

    neural_sess, fallback_reason = cvd_mod.try_create_fastdvdnet_session()
    actual_backend = "fastdvdnet-masked" if neural_sess is not None else "dis-wiener"
    if neural_sess is None:
        if not allow_cpu_fallback and house_standards.is_strict_gpu_mode():
            raise RestorationRefusal(
                f"CUDA/FastDVDnet unavailable ({fallback_reason or 'no GPU'}); "
                "refusing silent CPU dis-wiener fallback in production (pass --allow-cpu-fallback for CPU tests)."
            )
        if fallback_reason:
            print(f"WARN selfie_cam_restore: falling back to {actual_backend}: {fallback_reason}", file=sys.stderr)

    rd_v: subprocess.Popen[bytes] | None = None
    rd_a: subprocess.Popen[bytes] | None = None
    p_den: subprocess.Popen[bytes] | None = None
    p_del: subprocess.Popen[bytes] | None = None
    delight_stats_list: list[dict[str, float]] = []
    w_detail_q, w_skin_q, w_torso_q = [], [], []
    frame_cnt = 0
    failed = False
    try:
        w, h, _, _ = _ffprobe_dims_fps(in_mkv)
        flow_obj = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        flow_obj.setFinestScale(0)
        flow_obj.setPatchSize(8)
        flow_obj.setPatchStride(3)

        denoised_part = out_denoised_mkv.with_name(out_denoised_mkv.stem + ".part" + out_denoised_mkv.suffix)
        delight_part = out_delighted_mkv.with_name(out_delighted_mkv.stem + ".part" + out_delighted_mkv.suffix)
        out_denoised_mkv.parent.mkdir(parents=True, exist_ok=True)

        rd_v = subprocess.Popen(["ffmpeg", "-v", "error", "-sws_dither", "none", "-i", str(in_mkv), "-f", "rawvideo", "-pix_fmt", "yuv444p10le", "-"], stdout=subprocess.PIPE)
        if alpha_mkv is not None:
            rd_a = subprocess.Popen(["ffmpeg", "-v", "error", "-sws_dither", "none", "-i", str(alpha_mkv), "-vf", f"scale={w}:{h}:sws_dither=none", "-f", "rawvideo", "-pix_fmt", "gray", "-"], stdout=subprocess.PIPE)

        def iter_yuv():
            nbytes = w * h * 3 * 2
            assert rd_v is not None and rd_v.stdout is not None
            while True:
                buf = rd_v.stdout.read(nbytes)
                if len(buf) < nbytes:
                    break
                yield gpu_fused_denoise.yuv444p10le_to_ycrcb_f32(np.frombuffer(buf, dtype="<u2").reshape(3, h, w))

        def iter_alpha():
            if rd_a is None:
                return
            nbytes = w * h
            assert rd_a.stdout is not None
            while True:
                buf = rd_a.stdout.read(nbytes)
                if len(buf) < nbytes:
                    break
                yield np.frombuffer(buf, np.uint8).reshape(h, w).astype(np.float32) / 255.0

        enc_base = [
            "nice", "-n", "10", "ffmpeg", "-y", "-threads", str(threads), "-sws_dither", "none",
            "-f", "rawvideo", "-pix_fmt", "yuv444p10le", "-s", f"{w}x{h}", "-r", fps_str,
            "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-i", "-",
            "-vf", "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709",
            "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
            "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-an",
        ]
        p_den = subprocess.Popen(enc_base + [str(denoised_part)], stdin=subprocess.PIPE)
        p_del = subprocess.Popen(enc_base + [str(delight_part)], stdin=subprocess.PIPE)
        assert p_den.stdin is not None and p_del.stdin is not None
        for den_ycc, del_ycc, (wd, ws, wt, _wb), st in stream_temporal_denoise(
            iter_yuv(), iter_alpha() if rd_a is not None else None,
            flow_obj=flow_obj, apply_delight=apply_delight, use_mediapipe=use_mediapipe,
            neural_session=neural_sess,
        ):
            p_den.stdin.write(gpu_fused_denoise.ycrcb_f32_to_yuv444p10le(den_ycc).tobytes())
            p_del.stdin.write(gpu_fused_denoise.ycrcb_f32_to_yuv444p10le(del_ycc).tobytes())
            delight_stats_list.append(st)
            half_wh = (max(2, w // 2), max(2, h // 2))
            w_detail_q.append((cv2.resize(wd, half_wh, interpolation=cv2.INTER_AREA) * 255.0).astype(np.uint8))
            w_skin_q.append((cv2.resize(ws, half_wh, interpolation=cv2.INTER_AREA) * 255.0).astype(np.uint8))
            w_torso_q.append((cv2.resize(wt, half_wh, interpolation=cv2.INTER_AREA) * 255.0).astype(np.uint8))
            frame_cnt += 1
    except BaseException:
        failed = True
        raise
    finally:
        reader_failed = False
        writer_failed = False
        try:
            for p in (rd_v, rd_a):
                if p is not None:
                    if failed and p.poll() is None:
                        try:
                            p.kill()
                        except OSError:
                            pass
                    if p.stdout:
                        try:
                            p.stdout.close()
                        except OSError:
                            if not failed:
                                reader_failed = True
                    if p.wait() != 0:
                        reader_failed = True
            for proc in (p_den, p_del):
                if proc is not None:
                    if failed and proc.poll() is None:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                    if proc.stdin:
                        try:
                            proc.stdin.close()
                        except OSError:
                            if not failed:
                                writer_failed = True
                    if proc.wait() != 0:
                        writer_failed = True
        finally:
            if neural_sess is not None:
                neural_sess.close()
        if reader_failed and not failed:
            raise RuntimeError("FFmpeg decoder failed in Stage 3")
        if writer_failed and not failed:
            raise RuntimeError("Lossless FFV1 writer failed in Stage 3")

    if frame_cnt == 0:
        raise RuntimeError(f"Zero frames decoded from {in_mkv}")

    for final_p in (out_denoised_mkv, out_delighted_mkv):
        rc = subprocess.run(["bash", str(STAGE_DONE), "finalize", str(final_p), "--no-audio"], check=False, timeout=60).returncode
        if rc != 0:
            raise RuntimeError(f"stage_done finalize failed for {final_p}")

    summary_payload = {
        "frames": len(delight_stats_list),
        "min_face_ratio": min((s["face_min_ratio"] for s in delight_stats_list), default=1.0),
        "min_lightmap": min((s["lightmap_min"] for s in delight_stats_list), default=1.0),
        "max_lightmap": max((s["lightmap_max"] for s in delight_stats_list), default=1.0),
        "temporal_backend": actual_backend,
        "fallback_reason": fallback_reason,
    }
    np.savez_compressed(
        out_zones_npz,
        w_detail=np.stack(w_detail_q, axis=0),
        w_skin=np.stack(w_skin_q, axis=0),
        w_torso=np.stack(w_torso_q, axis=0),
        delight_summary=json.dumps(summary_payload),
    )
    return {
        "backend": actual_backend,
        "fallback_reason": fallback_reason,
        "frames": frame_cnt,
    }


def _balance_16bit_parts(bal_vf: str, luma_gamma: float = 1.0) -> tuple[str, str]:
    """Convert any 8-bit eq=... inside grade_balance_vf into 10-bit hue + 16-bit RGB curves (zero 8-bit truncation)."""
    import re as _re

    sat_val = 1.0
    gam_val = float(luma_gamma)
    con_val = 1.0
    rem: list[str] = []
    for part in (p.strip() for p in bal_vf.split(",") if p.strip()):
        if part.startswith("eq="):
            m_s = _re.search(r"saturation=([0-9.]+)", part)
            m_g = _re.search(r"gamma=([0-9.]+)", part)
            m_c = _re.search(r"contrast=([0-9.]+)", part)
            if m_s:
                sat_val = float(m_s.group(1))
            if m_g:
                gam_val *= float(m_g.group(1))
            if m_c:
                con_val = float(m_c.group(1))
        else:
            rem.append(part)
    yuv_prefix = f"format=yuv444p10le,hue=s={sat_val:.3f}" if abs(sat_val - 1.0) > 1e-4 else "format=yuv444p10le"
    rgb_parts: list[str] = []
    if abs(gam_val - 1.0) > 1e-3 or abs(con_val - 1.0) > 1e-3:
        # Smooth 5-point 16-bit tone curve matching gamma/contrast lift without 8-bit eq truncation
        inv_g = 1.0 / max(0.5, gam_val)
        pts = []
        for x in (0.0, 0.25, 0.5, 0.75, 1.0):
            xg = x ** inv_g if x > 0.0 else 0.0
            yc = max(0.0, min(1.0, (xg - 0.5) * con_val + 0.5))
            pts.append(f"{x:.2f}/{yc:.4f}")
        rgb_parts.append("curves=master='" + " ".join(pts) + "'")
    rgb_parts.extend(rem)
    return yuv_prefix, ",".join(rgb_parts)


def apply_a0_delight_video(
    in_mkv: Path,
    out_mkv: Path,
    face_boxes_json: Path | None = None,
    threads: int = 7,
) -> Path:
    """Apply A0 low-frequency shadow delight across a 10-bit BT.709 plate while retaining yuv444p10le."""
    from pathlib import Path as _P
    sys_gpu = str(REPO_ROOT / "skills/temporal-denoise/scripts")
    if sys_gpu not in sys.path:
        sys.path.insert(0, sys_gpu)
    import gpu_fused_denoise as gfd  # noqa: E402

    w, h, fps_s, _ = _ffprobe_dims_fps(in_mkv)
    num, den = (float(x) for x in fps_s.split("/")) if "/" in fps_s else (float(fps_s), 1.0)
    fps_val = num / max(1.0, den)
    boxes = json.loads(_P(face_boxes_json).read_text(encoding="utf-8")) if (face_boxes_json and _P(face_boxes_json).is_file()) else []

    out_mkv.parent.mkdir(parents=True, exist_ok=True)
    dec = None
    enc = None
    nbytes = w * h * 3 * 2
    idx = 0
    failed = False
    try:
        dec = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-v", "error", "-sws_dither", "none", "-i", str(in_mkv), "-f", "rawvideo", "-pix_fmt", "yuv444p10le", "-"],
            stdout=subprocess.PIPE,
        )
        enc = subprocess.Popen(
            [
                "nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", str(threads),
                "-f", "rawvideo", "-pix_fmt", "yuv444p10le", "-s", f"{w}x{h}", "-r", f"{fps_val:.3f}",
                "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-i", "-",
                "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
                "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-an", str(out_mkv),
            ],
            stdin=subprocess.PIPE,
        )
        assert dec.stdout is not None and enc.stdin is not None
        while True:
            buf = dec.stdout.read(nbytes)
            if len(buf) < nbytes:
                break
            planes = np.frombuffer(buf, "<u2").reshape(3, h, w)
            ycc = gfd.yuv444p10le_to_ycrcb_f32(planes)
            fb = boxes[idx] if idx < len(boxes) else None
            box_px = (int(fb[0] * w), int(fb[1] * h), int(fb[2] * w), int(fb[3] * h)) if fb is not None else None
            zones = cvd_mod.build_character_zone_weights(ycc[..., 0], None, box_px)
            face_oval = np.clip(zones["detail"] + zones["skin"], 0.0, 1.0)
            del_ycc, _ = apply_a0_delight_ycrcb(ycc, face_oval)
            enc.stdin.write(gfd.ycrcb_f32_to_yuv444p10le(del_ycc).tobytes())
            idx += 1
    except BaseException:
        failed = True
        raise
    finally:
        dec_rc = 0
        enc_rc = 0
        if dec is not None:
            if dec.stdout:
                try:
                    dec.stdout.close()
                except OSError:
                    pass
            if (failed or enc is None) and dec.poll() is None:
                dec.kill()
            dec_rc = dec.wait()
        if enc is not None:
            if enc.stdin:
                try:
                    enc.stdin.close()
                except OSError:
                    pass
            if failed and enc.poll() is None:
                enc.kill()
            enc_rc = enc.wait()
    if dec_rc != 0:
        raise RuntimeError(f"A0 delight decode failed on {in_mkv}")
    if enc_rc != 0:
        raise RuntimeError(f"A0 delight encode failed on {out_mkv}")
    return out_mkv


def build_4node_grade_vf(
    luma_gamma: float = 1.0,
    skin_hue_shift_sat: tuple[float, float] = (0.0, 0.0),
    apply_vignette: bool = True,
    include_finish: bool = True,
) -> str:
    """Build house 0/0-anchored 4-node FFmpeg grade in 10/16-bit (hue + gbrp16le curves/look/skin) targeting 118..123 deg skin hue."""
    if abs(luma_gamma - 1.0) > 0.08:
        raise RestorationRefusal(
            f"Uncalibrated raw gamma override {luma_gamma:.3f} refused; use A0 delight + calibrated 0/0 4-node grade."
        )
    bal = str(house_standards.get("picture.grade_balance_vf"))
    look = str(house_standards.get("picture.grade_look_vf"))
    skin = str(house_standards.get("picture.grade_skin_vf"))
    fin = str(house_standards.get("picture.grade_finish_vf"))
    yuv_pre, rgb_bal = _balance_16bit_parts(bal, luma_gamma=luma_gamma)
    r_adj, y_adj = skin_hue_shift_sat
    extra_sel = f",selectivecolor=reds='0 {r_adj:.3f} {y_adj:.3f} 0'" if (abs(r_adj) > 1e-4 or abs(y_adj) > 1e-4) else ""
    rgb_bal_part = f"{rgb_bal}," if rgb_bal else ""
    vf = (
        f"{yuv_pre},"
        f"scale=in_color_matrix=bt709:out_color_matrix=bt709:in_range=tv:out_range=full:sws_dither=none,format=gbrp16le,"
        f"{rgb_bal_part}{look},{skin}{extra_sel},"
        f"scale=in_color_matrix=bt709:out_color_matrix=bt709:in_range=full:out_range=tv:sws_dither=none,format=yuv444p10le"
    )
    if include_finish and apply_vignette:
        vf += f",{fin}"
    return vf


def stage4_grade_and_optional_composite(
    in_mkv: Path,
    out_graded_mkv: Path,
    alpha_mkv: Path | None = None,
    bg_path: Path | None = None,
    luma_gamma: float = 1.0,
    skin_hue_shift_sat: tuple[float, float] = (0.0, 0.0),
    threads: int = 7,
    fps_str: str = "30",
    apply_vignette: bool = True,
) -> Path:
    """Stage 4: 4-node house skin-line grade (+ optional edge-decontaminated neutral wrap composite over bg)."""
    fin = str(house_standards.get("picture.grade_finish_vf"))

    if bg_path is not None and alpha_mkv is not None:
        fg_graded = out_graded_mkv.with_name("04a_fg_graded.mkv")
        vf_fg = build_4node_grade_vf(
            luma_gamma=luma_gamma,
            skin_hue_shift_sat=skin_hue_shift_sat,
            apply_vignette=False,
            include_finish=False,
        )
        run_atomic_stage(fg_graded, [
            "nice", "-n", "10", "ffmpeg", "-y", "-threads", str(threads), "-sws_dither", "none", "-i", str(in_mkv),
            "-vf", vf_fg,
            "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-an",
            "{}",
        ], no_audio=True)

        w, h, _, _ = _ffprobe_dims_fps(fg_graded)
        comp_raw = out_graded_mkv.with_name("04b_composited.mkv")
        wrap_cfg = house_standards.get("matte.light_wrap")
        wrap_strength = min(float(wrap_cfg["strength"][1]), 0.04)
        wrap_width = float(sum(wrap_cfg["width_px"])) / 2.0
        bg_prep = bg_path
        if bg_path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            bg_prep = out_graded_mkv.with_name("04_bg_loop.mkv")
            n_fg = int(subprocess.check_output([
                "ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0",
                "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(fg_graded),
            ], text=True, timeout=180).strip().splitlines()[0].split(",")[0].strip())
            run_atomic_stage(bg_prep, [
                "nice", "-n", "10", "ffmpeg", "-y", "-loop", "1", "-i", str(bg_path),
                "-frames:v", str(n_fg), "-vf", f"scale={w}:{h}:sws_dither=none,fps={fps_str},setsar=1",
                "-c:v", "ffv1", "-level", "3", "-pix_fmt", "bgr24", "-an", "{}",
            ], no_audio=True)
        run_atomic_stage(comp_raw, [
            sys.executable, str(LIGHT_WRAP),
            str(fg_graded), str(alpha_mkv), str(bg_prep), "{}",
            "--width", str(wrap_width), "--strength", str(wrap_strength), "--fps", fps_str, "--protect-dark",
        ], no_audio=True)
        vf_fin = (
            f"scale=in_color_matrix=bt709:out_color_matrix=bt709:in_range=full:out_range=tv:sws_dither=none,format=yuv444p10le,{fin}"
            if apply_vignette
            else "scale=in_color_matrix=bt709:out_color_matrix=bt709:in_range=full:out_range=tv:sws_dither=none,format=yuv444p10le"
        )
        run_atomic_stage(out_graded_mkv, [
            "nice", "-n", "10", "ffmpeg", "-y", "-threads", str(threads), "-sws_dither", "none", "-i", str(comp_raw),
            "-vf", vf_fin,
            "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-an",
            "{}",
        ], no_audio=True)
        return out_graded_mkv

    vf = build_4node_grade_vf(
        luma_gamma=luma_gamma,
        skin_hue_shift_sat=skin_hue_shift_sat,
        apply_vignette=apply_vignette,
        include_finish=True,
    )
    run_atomic_stage(out_graded_mkv, [
        "nice", "-n", "10", "ffmpeg", "-y", "-threads", str(threads), "-sws_dither", "none", "-i", str(in_mkv),
        "-vf", vf,
        "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-an",
        "{}",
    ], no_audio=True)
    return out_graded_mkv


def stage5_upscale_and_region_cas(
    in_mkv: Path,
    zones_npz: Path,
    out_mkv: Path,
    target_wh: tuple[int, int] | None = None,
    fps_str: str = "30",
    threads: int = 7,
    input_limited: bool = False,
) -> Path:
    """Stage 5: Identity-locked Lanczos resize (camera.effective_upscale_max guarded) + region-weighted CAS strictly LAST."""
    w_in, h_in, _, _ = _ffprobe_dims_fps(in_mkv)
    w_out, h_out = target_wh if target_wh else (w_in, h_in)
    max_up = float(house_standards.get("camera.effective_upscale_max"))
    up_factor = max(w_out / max(1, w_in), h_out / max(1, h_in))
    if up_factor > max_up + 1e-6 and not input_limited:
        raise RestorationRefusal(
            f"Upscale factor {up_factor:.3f} exceeds house camera.effective_upscale_max ({max_up}); pass --input-limited for sub-HD sources."
        )

    src_for_cas = in_mkv
    if (w_out, h_out) != (w_in, h_in):
        upscaled = out_mkv.with_name("05a_lanczos.mkv")
        run_atomic_stage(upscaled, [
            "nice", "-n", "10", "ffmpeg", "-y", "-threads", str(threads), "-sws_dither", "none", "-i", str(in_mkv),
            "-vf", f"scale={w_out}:{h_out}:flags=lanczos+accurate_rnd+full_chroma_int:in_color_matrix=bt709:out_color_matrix=bt709:in_range=tv:out_range=tv:sws_dither=none",
            "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-an",
            "{}",
        ], no_audio=True)
        src_for_cas = upscaled

    z = np.load(zones_npz)
    wd_q, ws_q, wt_q = z["w_detail"], z["w_skin"], z["w_torso"]

    part = out_mkv.with_name(out_mkv.stem + ".part" + out_mkv.suffix)
    wr_cmd = [
        "nice", "-n", "10", "ffmpeg", "-y", "-threads", str(threads), "-sws_dither", "none",
        "-f", "rawvideo", "-pix_fmt", "yuv444p10le", "-s", f"{w_out}x{h_out}", "-r", fps_str,
        "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-i", "-",
        "-vf", "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709",
        "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
        "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-an",
        str(part),
    ]
    wr = None
    rd = None
    nbytes = w_out * h_out * 3 * 2
    idx = 0
    failed = False
    try:
        wr = subprocess.Popen(wr_cmd, stdin=subprocess.PIPE)
        rd = subprocess.Popen(["ffmpeg", "-v", "error", "-sws_dither", "none", "-i", str(src_for_cas), "-f", "rawvideo", "-pix_fmt", "yuv444p10le", "-"], stdout=subprocess.PIPE)
        assert rd.stdout is not None and wr.stdin is not None
        while True:
            buf = rd.stdout.read(nbytes)
            if len(buf) < nbytes:
                break
            ycrcb = gpu_fused_denoise.yuv444p10le_to_ycrcb_f32(np.frombuffer(buf, dtype="<u2").reshape(3, h_out, w_out))
            zi = min(idx, len(wd_q) - 1)
            wd = cv2.resize(wd_q[zi].astype(np.float32) / 255.0, (w_out, h_out), interpolation=cv2.INTER_LINEAR)
            ws = cv2.resize(ws_q[zi].astype(np.float32) / 255.0, (w_out, h_out), interpolation=cv2.INTER_LINEAR)
            wt = cv2.resize(wt_q[zi].astype(np.float32) / 255.0, (w_out, h_out), interpolation=cv2.INTER_LINEAR)
            wb = np.clip(1.0 - wd - ws - wt, 0.0, 1.0)
            ycrcb[..., 0] = apply_region_cas(ycrcb[..., 0], wd, ws, wt, wb)
            wr.stdin.write(gpu_fused_denoise.ycrcb_f32_to_yuv444p10le(ycrcb).tobytes())
            idx += 1
    except BaseException:
        failed = True
        raise
    finally:
        rd_rc = 0
        wr_rc = 0
        if rd is not None:
            if rd.stdout:
                try:
                    rd.stdout.close()
                except OSError:
                    pass
            if failed and rd.poll() is None:
                rd.kill()
            rd_rc = rd.wait()
        if wr is not None:
            if wr.stdin:
                try:
                    wr.stdin.close()
                except OSError:
                    pass
            if (failed or rd is None) and wr.poll() is None:
                wr.kill()
            wr_rc = wr.wait()
    if rd_rc != 0:
        raise RuntimeError(f"Stage 5 CAS decoder failed on {src_for_cas}")
    if wr_rc != 0:
        raise RuntimeError("Stage 5 CAS encoder failed")

    rc = subprocess.run(["bash", str(STAGE_DONE), "finalize", str(out_mkv), "--no-audio"], check=False, timeout=60).returncode
    if rc != 0:
        raise RuntimeError(f"stage_done finalize failed for {out_mkv}")
    return out_mkv


def stage6_voice_clarity(
    input_path: Path,
    work_dir: Path,
    out_wav: Path,
    allow_passthrough_audio: bool = False,
) -> Path:
    """Stage 6: Extract audio at house sample rate, run DeepFilterNet3 (house atten limit) + EQ + linear master."""
    work_dir.mkdir(parents=True, exist_ok=True)
    sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    raw_wav = work_dir / "audio_raw.wav"
    dfn_wav = work_dir / "audio_dfn.wav"
    shaped_wav = work_dir / "audio_shaped.wav"
    rep_txt = work_dir / "audio_master_report.txt"

    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(input_path), "-vn", "-ac", "1", "-ar", str(sr), str(raw_wav)], check=True, timeout=180)
    atten = str(int(round(float(house_standards.get("denoise.deepfilternet_atten_lim_db")))))
    dfn_py = Path(os.environ.get("ENDUB_DFN_PYTHON") or os.path.expanduser("~/.local/share/video-producer/venvs/dfn3/bin/python"))
    bin_dir = Path(os.environ.get("VP_BIN_DIR") or os.path.expanduser("~/.local/bin"))
    dfn_cli = shutil.which("deep-filter") or (str(bin_dir / "deep-filter") if (bin_dir / "deep-filter").is_file() else None)
    if dfn_py.is_file():
        subprocess.run([str(dfn_py), str(DFN_DENOISE), str(raw_wav), str(dfn_wav), atten], check=True, timeout=1800)
    elif dfn_cli:
        subprocess.run([dfn_cli, str(raw_wav), "--pf", "--atten-lim-db", atten, "-o", str(work_dir)], check=True, timeout=1800)
        cand = work_dir / raw_wav.name
        if cand.is_file():
            shutil.move(cand, dfn_wav)
        else:
            raise RuntimeError(f"deep-filter did not produce expected output in {work_dir}")
    elif allow_passthrough_audio:
        shutil.copy2(raw_wav, dfn_wav)
    else:
        raise RestorationRefusal("DeepFilterNet3 unavailable; install dfn3 or pass --allow-passthrough-audio.")

    subprocess.run([
        "nice", "-n", "10", "ffmpeg", "-v", "error", "-y", "-i", str(dfn_wav),
        "-af", "highpass=f=80:poles=2,equalizer=f=280:width_type=q:width=1.2:g=-3.0,acompressor=threshold=-18dB:ratio=3:attack=10:release=100:makeup=2dB,equalizer=f=3500:width_type=q:width=1.4:g=2.5,equalizer=f=6500:width_type=q:width=2.0:g=-2.5",
        "-c:a", "pcm_s24le", str(shaped_wav),
    ], check=True, timeout=180)
    part_wav = out_wav.with_name(out_wav.stem + ".part" + out_wav.suffix)
    subprocess.run(["bash", str(MASTER_LINEAR), str(shaped_wav), str(part_wav), str(rep_txt)], check=True, timeout=180)
    os.replace(part_wav, out_wav)
    (out_wav.parent / f"{out_wav.name}.done").write_text('{"mastered":true}\n', encoding="utf-8")
    return out_wav


def stage7_encode_master(
    video_mkv: Path,
    audio_wav: Path | None,
    output_mp4: Path,
    fps: float = 30.0,
    threads: int = 7,
    allow_cpu_fallback: bool = False,
) -> Path:
    """Single lossy delivery encode from lossless FFV1 intermediate using house encode.final."""
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    enc_args = house_standards.resolve_final_encode_args(fps, allow_cpu_fallback=allow_cpu_fallback)
    hwaccel_args = house_standards.hwaccel_decode_args(allow_cpu_fallback=allow_cpu_fallback)
    abit = house_standards.audio_bitrate()
    sr = str(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    cmd = ["nice", "-n", "10", "ffmpeg", "-y", "-threads", str(threads), "-sws_dither", "none", *hwaccel_args, "-i", str(video_mkv)]
    no_audio = True
    if audio_wav is not None and audio_wav.is_file():
        cmd += ["-i", str(audio_wav)]
        no_audio = False
    cmd += ["-vf", "scale=out_color_matrix=bt709:out_range=tv:sws_dither=none,format=yuv420p"]
    cmd += enc_args + ["-metadata", "comment=retro_lossy_generations=1;pipeline_rendered=true"]
    if not no_audio:
        cmd += ["-c:a", "aac", "-b:a", abit, "-ar", sr]
    else:
        cmd += ["-an"]
    cmd += ["{}"]
    run_atomic_stage(output_mp4, cmd, no_audio=no_audio)
    return output_mp4


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Commercial-safe Selfie-Cam Speaker Restoration pipeline.")
    ap.add_argument("--experimental-ab", action="store_true", help="Allow opt-in experimental neural A/B tools only")
    ap.add_argument("--tools", nargs="*", default=["ffmpeg", "opencv", "yunet"], help="Declared SPDX tools for firewall check")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run full restoration pipeline Stages 0..7")
    p_run.add_argument("--input", type=Path, required=True)
    p_run.add_argument("--work-dir", type=Path, required=True)
    p_run.add_argument("--output", type=Path, required=True)
    p_run.add_argument("--alpha", type=Path, default=None, help="Precomputed smoothed/hole-filled alpha MKV")
    p_run.add_argument("--bg", type=Path, default=None, help="Optional replacement studio background video/image")
    p_run.add_argument("--target-size", default=None, help="Optional WxH output target")
    p_run.add_argument("--input-limited", action="store_true", help="Allow sub-HD upscale past house cap with INPUT-LIMITED tag")
    p_run.add_argument("--use-mediapipe", action="store_true", help="Use MediaPipe 478 CPU landmarks when installed")
    p_run.add_argument("--luma-gamma", type=float, default=1.0, help="Calibrated Stage 4 balance gamma adjustment")
    p_run.add_argument("--skin-red-sat", type=float, default=0.0, help="Selectivecolor red-channel magenta/cyan adjustment")
    p_run.add_argument("--skin-red-yel", type=float, default=0.0, help="Selectivecolor red-channel yellow adjustment")
    p_run.add_argument("--skip-audio", action="store_true")
    p_run.add_argument("--allow-passthrough-audio", action="store_true")
    p_run.add_argument("--no-delight", action="store_true")
    p_run.add_argument("--no-vignette", action="store_true")
    p_run.add_argument("--telemetry-report", type=Path, default=None, help="Output path for episode debug_report.json")
    p_run.add_argument("--threads", type=int, default=7)
    p_run.add_argument("--fps", default="30")
    p_run.add_argument("--allow-cpu-fallback", action="store_true", help="Allow CPU dis-wiener/libx264 fallback in CPU-only tests")

    p_delight = sub.add_parser("delight-a0", help="Apply A0 low-frequency shadow delight across a 10-bit BT.709 MKV")
    p_delight.add_argument("--input", type=Path, required=True)
    p_delight.add_argument("--output", type=Path, required=True)
    p_delight.add_argument("--face-boxes", type=Path, default=None)
    p_delight.add_argument("--threads", type=int, default=7)
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = _build_parser()
    a = ap.parse_args(argv)
    try:
        check_spdx_firewall(a.tools, experimental_ab=a.experimental_ab)
        if a.cmd == "delight-a0":
            out = apply_a0_delight_video(a.input, a.output, face_boxes_json=a.face_boxes, threads=a.threads)
            print(json.dumps({"ok": True, "output": str(out)}))
            return 0
        if a.cmd == "run":
            t_all = time.monotonic()
            wdir = a.work_dir
            wdir.mkdir(parents=True, exist_ok=True)
            rep_path = a.telemetry_report or pipeline_telemetry.default_report_path_for_output(a.output)
            telem = pipeline_telemetry.PipelineTelemetryRecorder(
                rep_path,
                final_output=str(a.output),
                run_config={"threads": a.threads, "fps": a.fps, "use_mediapipe": a.use_mediapipe, "no_delight": a.no_delight},
            )
            t0 = time.monotonic()
            s0 = stage0_conform(a.input, wdir / "00_cfr_bt709.mkv", fps=a.fps, threads=a.threads)
            telem.record_stage("stage0_conform", duration_s=time.monotonic() - t0, backend="ffmpeg-ffv1")

            t1 = time.monotonic()
            s1 = stage1_chroma_denoise(s0, wdir / "01_chroma_clean.mkv", threads=a.threads)
            telem.record_stage("stage1_chroma_denoise", duration_s=time.monotonic() - t1, backend="fftdnoiz-chroma")

            t3 = time.monotonic()
            s3_den = wdir / "03_char_denoised.mkv"
            s3_del = wdir / "03_char_delighted.mkv"
            zones_npz = wdir / "03_zones.npz"
            stage3_info: dict[str, Any] | None = None
            if not (s3_del.is_file() and (wdir / f"{s3_del.name}.done").is_file() and zones_npz.is_file()):
                stage3_info = stage3_temporal_and_delight_and_cas(
                    s1, s3_den, s3_del, zones_npz, alpha_mkv=a.alpha,
                    threads=a.threads, fps_str=a.fps, apply_delight=not a.no_delight,
                    use_mediapipe=a.use_mediapipe, allow_cpu_fallback=a.allow_cpu_fallback,
                )
            else:
                try:
                    with np.load(zones_npz) as z:
                        if "delight_summary" in z:
                            ds = json.loads(str(z["delight_summary"]))
                            if isinstance(ds, dict) and ds.get("temporal_backend"):
                                stage3_info = {
                                    "backend": str(ds["temporal_backend"]),
                                    "fallback_reason": str(ds.get("fallback_reason") or ""),
                                    "frames": int(ds["frames"]) if isinstance(ds.get("frames"), int) else None,
                                    "cached": True,
                                }
                except (OSError, ValueError, TypeError):
                    stage3_info = None
            if stage3_info is None:
                stage3_info = {"backend": "unknown (cached)", "fallback_reason": "", "cached": True}
            telem.record_stage(
                "stage3_temporal_denoise_and_delight",
                duration_s=time.monotonic() - t3,
                backend=str(stage3_info.get("backend") or "dis-wiener"),
                frames=stage3_info.get("frames") if isinstance(stage3_info.get("frames"), int) else None,
                fallback_reason=str(stage3_info.get("fallback_reason") or ""),
                note="reused cached stage3 outputs" if stage3_info.get("cached") else "",
            )

            t4 = time.monotonic()
            s4 = stage4_grade_and_optional_composite(
                s3_del, wdir / "04_graded.mkv", alpha_mkv=a.alpha, bg_path=a.bg,
                luma_gamma=a.luma_gamma, skin_hue_shift_sat=(a.skin_red_sat, a.skin_red_yel),
                threads=a.threads, fps_str=a.fps, apply_vignette=not a.no_vignette,
            )
            telem.record_stage("stage4_grade_composite", duration_s=time.monotonic() - t4, backend="ffmpeg-bt709-grade")

            t5 = time.monotonic()
            tgt = None
            if a.target_size:
                tw, th = (int(x) for x in a.target_size.lower().split("x"))
                tgt = (tw, th)
            s5 = stage5_upscale_and_region_cas(
                s4, zones_npz, wdir / "05_upscaled_cas.mkv",
                target_wh=tgt, fps_str=a.fps, threads=a.threads, input_limited=a.input_limited,
            )
            telem.record_stage("stage5_upscale_region_cas", duration_s=time.monotonic() - t5, backend="lanczos-region-cas")

            wav_out: Path | None = None
            if not a.skip_audio:
                info = probe_media(a.input)
                has_audio = any(s.get("codec_type") == "audio" for s in (info.get("streams") or []))
                if has_audio:
                    t6 = time.monotonic()
                    wav_out = stage6_voice_clarity(
                        a.input, wdir / "audio", wdir / "06_voice_master.wav",
                        allow_passthrough_audio=a.allow_passthrough_audio,
                    )
                    telem.record_stage("stage6_voice_clarity", duration_s=time.monotonic() - t6, backend="deepfilternet3-linear")

            t7 = time.monotonic()
            stage7_encode_master(
                s5, wav_out, a.output, fps=float(a.fps), threads=a.threads,
                allow_cpu_fallback=a.allow_cpu_fallback,
            )
            enc_backend = "libx264-single-gen" if (not house_standards.nvenc_available()) else "h264_nvenc-single-gen"
            telem.record_stage("stage7_encode_master", duration_s=time.monotonic() - t7, backend=enc_backend)
            jp, mp = telem.save(explicit_total_s=time.monotonic() - t_all)
            print(json.dumps({"ok": True, "output": str(a.output), "workDir": str(wdir), "debugReportJson": str(jp), "debugReportMd": str(mp)}, indent=2))
            return 0
    except RestorationRefusal as exc:
        print(json.dumps({"ok": False, "refused": True, "error": exc.message}), file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
