#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Apache-2.0 CPU MediaPipe Face Landmarker drop-in replacement for InsightFace (Ditto & LivePortrait).

Includes:
- MediaPipeFaceAnalysisDIY (478 -> 106/5 landmark projection, 0 MB GPU VRAM)
- SO(2) rotation+scale 2.2x similarity face crop (zero shear distortion)
- Feathered jaw/ellipse inverse paste-back
- 38% DC-preserving zero-mean high-pass mouth/lower-face pore residual blend
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
from pathlib import Path
from typing import Any, Callable, List, Optional, Sequence, Tuple, Union
import urllib.request

import numpy as np

try:
    import cv2  # type: ignore
except ImportError:  # pragma: no cover
    cv2 = None

OFFICIAL_FACE_LANDMARKER_URL = (
    "https://storage.googleapis.com/mediapipe-models/"
    "face_landmarker/face_landmarker/float16/1/face_landmarker.task"
)
DEFAULT_FACE_LANDMARKER_PATH = (
    Path.home() / ".local" / "share" / "mediapipe" / "models" / "face_landmarker.task"
)
MP478_TO_ARCFACE5_INDICES: Tuple[int, int, int, int, int] = (468, 473, 1, 61, 291)
MP478_TO_INSIGHT106_INDICES: Tuple[int, ...] = (
    54, 21, 162, 127, 234, 93, 132, 58, 172, 136, 138, 150, 149, 176, 148, 171, 152,
    396, 377, 400, 378, 379, 367, 365, 397, 288, 361, 323, 454, 356, 389, 251, 284,
    163, 144, 33, 160, 159, 468, 133, 158, 145, 153,
    70, 63, 105, 66, 107, 46, 53, 52, 65,
    61, 146, 40, 78, 87, 84, 81, 14, 13, 291, 37, 0, 267, 270, 375, 314, 17, 308, 311, 317,
    168, 6, 197, 195, 196, 419, 49, 279, 129, 358, 98, 327, 97, 326, 1,
    380, 473, 362, 385, 386, 387, 263, 390, 373, 374,
    336, 296, 334, 293, 300, 276, 283, 282, 295,
)


@dataclass
class Face:
    bbox: np.ndarray
    kps: np.ndarray
    landmark_2d_106: np.ndarray
    det_score: float = 1.0
    landmark_3d_478: Optional[np.ndarray] = field(default=None, repr=False)

    def __getitem__(self, key: str) -> Any:
        if hasattr(self, key):
            return getattr(self, key)
        raise KeyError(key)


def map_mediapipe_478_to_5(pts478: np.ndarray) -> np.ndarray:
    arr = np.asarray(pts478, dtype=np.float32)
    if arr.shape[0] < 478:
        raise ValueError(f"Expected >= 478 MediaPipe landmarks, got {arr.shape[0]}")
    return arr[:, :2][list(MP478_TO_ARCFACE5_INDICES)].copy()


def map_mediapipe_478_to_106(pts478: np.ndarray) -> np.ndarray:
    arr = np.asarray(pts478, dtype=np.float32)
    if arr.shape[0] < 478:
        raise ValueError(f"Expected >= 478 MediaPipe landmarks, got {arr.shape[0]}")
    return arr[:, :2][list(MP478_TO_INSIGHT106_INDICES)].copy()


def compute_face_bbox_from_478(pts478: np.ndarray, det_score: float = 1.0) -> np.ndarray:
    pts2d = np.asarray(pts478, dtype=np.float32)[:, :2]
    crown = pts2d[10] + 0.12 * (pts2d[10] - pts2d[152])
    all_pts = np.vstack([pts2d, crown[None, :]])
    x1, y1 = np.min(all_pts, axis=0)
    x2, y2 = np.max(all_pts, axis=0)
    px, py = 0.03 * max(float(x2 - x1), 1.0), 0.03 * max(float(y2 - y1), 1.0)
    return np.asarray([x1 - px, y1 - py, x2 + px, y2 + py, float(det_score)], dtype=np.float32)


def sort_by_direction(
    faces: Sequence[Face],
    direction: str = "large-small",
    face_center: Optional[Sequence[float]] = None,
) -> List[Face]:
    items = list(faces)
    if not items:
        return items
    if direction == "large-small":
        return sorted(items, key=lambda f: float((f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1])), reverse=True)
    if direction == "left-right":
        return sorted(items, key=lambda f: float(0.5 * (f.bbox[0] + f.bbox[2])))
    if direction == "closest-center" and face_center is not None:
        cx, cy = float(face_center[0]), float(face_center[1])
        return sorted(items, key=lambda f: (0.5 * (f.bbox[0] + f.bbox[2]) - cx) ** 2 + (0.5 * (f.bbox[1] + f.bbox[3]) - cy) ** 2)
    return items


def estimate_so2_similarity_crop(
    pts478_or_5: np.ndarray,
    crop_size: int = 512,
    expansion: float = 2.2,
) -> dict[str, Any]:
    """Compute a strict SO(2) similarity transform (rotation + uniform scale + translation, zero shear)."""
    pts = np.asarray(pts478_or_5, dtype=np.float64)
    if pts.shape[0] >= 478:
        kps5 = map_mediapipe_478_to_5(pts.astype(np.float32)).astype(np.float64)
        pts2d = pts[:, :2]
        face_span = float(max(np.ptp(pts2d[:, 0]), np.ptp(pts2d[:, 1]), 1.0))
        center = 0.5 * (np.min(pts2d, axis=0) + np.max(pts2d, axis=0))
    elif pts.shape[0] == 5:
        kps5 = pts[:, :2]
        eye_mid = 0.5 * (kps5[0] + kps5[1])
        mouth_mid = 0.5 * (kps5[3] + kps5[4])
        face_span = float(max(np.linalg.norm(eye_mid - mouth_mid) * 2.5, np.linalg.norm(kps5[1] - kps5[0]) * 2.6, 1.0))
        center = 0.5 * (eye_mid + mouth_mid)
    else:
        raise ValueError("Expected either 478-point mesh or 5-point ArcFace keypoints")

    left_eye, right_eye = kps5[0], kps5[1]
    dx = float(right_eye[0] - left_eye[0])
    dy = float(right_eye[1] - left_eye[1])
    theta = math.atan2(dy, dx)
    box_dim = face_span * float(expansion)
    scale = float(crop_size) / max(box_dim, 1e-6)

    cos_t = math.cos(-theta)
    sin_t = math.sin(-theta)
    rot_so2 = np.array([[cos_t, -sin_t], [sin_t, cos_t]], dtype=np.float64)
    lin = scale * rot_so2
    dst_center = np.array([0.5 * crop_size, 0.5 * crop_size], dtype=np.float64)
    trans = dst_center - lin @ center

    m_fwd = np.zeros((2, 3), dtype=np.float64)
    m_fwd[:, :2] = lin
    m_fwd[:, 2] = trans

    lin_inv = (1.0 / max(scale, 1e-12)) * rot_so2.T
    m_inv = np.zeros((2, 3), dtype=np.float64)
    m_inv[:, :2] = lin_inv
    m_inv[:, 2] = center - lin_inv @ dst_center

    return {
        "M_src_to_crop": m_fwd,
        "M_crop_to_src": m_inv,
        "rotationRad": theta,
        "scale": scale,
        "expansion": float(expansion),
        "cropSize": int(crop_size),
        "detSO2": float(np.linalg.det(rot_so2)),
    }


def _bilinear_warp_affine(img: np.ndarray, m_dst_to_src: np.ndarray, out_w: int, out_h: int) -> np.ndarray:
    """Pure-NumPy bilinear affine sampler mapping output coords (x, y) -> source via m_dst_to_src."""
    src = np.asarray(img, dtype=np.float32)
    sh, sw = src.shape[:2]
    ys, xs = np.meshgrid(np.arange(out_h, dtype=np.float64), np.arange(out_w, dtype=np.float64), indexing="ij")
    src_x = m_dst_to_src[0, 0] * xs + m_dst_to_src[0, 1] * ys + m_dst_to_src[0, 2]
    src_y = m_dst_to_src[1, 0] * xs + m_dst_to_src[1, 1] * ys + m_dst_to_src[1, 2]

    x0 = np.floor(src_x).astype(np.int32)
    y0 = np.floor(src_y).astype(np.int32)
    x1 = x0 + 1
    y1 = y0 + 1

    wx = (src_x - x0).astype(np.float32)
    wy = (src_y - y0).astype(np.float32)

    x0c = np.clip(x0, 0, sw - 1)
    x1c = np.clip(x1, 0, sw - 1)
    y0c = np.clip(y0, 0, sh - 1)
    y1c = np.clip(y1, 0, sh - 1)

    if src.ndim == 2:
        Ia = src[y0c, x0c]
        Ib = src[y0c, x1c]
        Ic = src[y1c, x0c]
        Id = src[y1c, x1c]
        return (Ia * (1 - wx) * (1 - wy) + Ib * wx * (1 - wy) + Ic * (1 - wx) * wy + Id * wx * wy).astype(np.float32)

    wx3 = wx[:, :, None]
    wy3 = wy[:, :, None]
    Ia = src[y0c, x0c]
    Ib = src[y0c, x1c]
    Ic = src[y1c, x0c]
    Id = src[y1c, x1c]
    return (Ia * (1 - wx3) * (1 - wy3) + Ib * wx3 * (1 - wy3) + Ic * (1 - wx3) * wy3 + Id * wx3 * wy3).astype(np.float32)


def warp_face_crop_so2(frame: np.ndarray, crop_info: dict[str, Any]) -> np.ndarray:
    crop_size = int(crop_info["cropSize"])
    is_u8 = frame.dtype == np.uint8
    if cv2 is not None:
        return cv2.warpAffine(
            frame,
            np.asarray(crop_info["M_src_to_crop"], dtype=np.float32),
            (crop_size, crop_size),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
    out = _bilinear_warp_affine(frame, np.asarray(crop_info["M_crop_to_src"], dtype=np.float64), crop_size, crop_size)
    return np.clip(np.rint(out), 0, 255).astype(np.uint8) if is_u8 else out


def build_feathered_jaw_mask(crop_size: int = 512, feather_sigma: float = 18.0) -> np.ndarray:
    """Smooth feathered lower-face & jaw paste-back mask (protects outer hair/background edges)."""
    ys, xs = np.meshgrid(
        np.linspace(-1.0, 1.0, crop_size, dtype=np.float32),
        np.linspace(-1.0, 1.0, crop_size, dtype=np.float32),
        indexing="ij",
    )
    ell = np.sqrt((xs / 0.62) ** 2 + ((ys - 0.08) / 0.68) ** 2)
    scale_w = max(feather_sigma / max(crop_size * 0.5, 1.0) * 2.2, 0.08)
    mask = np.clip((1.0 - ell) / scale_w, 0.0, 1.0)
    return (0.5 - 0.5 * np.cos(mask * np.pi)).astype(np.float32)


def feathered_jaw_pasteback(
    base_frame: np.ndarray,
    synced_crop: np.ndarray,
    crop_info: dict[str, Any],
    crop_mask: Optional[np.ndarray] = None,
) -> np.ndarray:
    h, w = base_frame.shape[:2]
    crop_size = int(crop_info["cropSize"])
    mask_local = crop_mask if crop_mask is not None else build_feathered_jaw_mask(crop_size)
    is_u8 = base_frame.dtype == np.uint8
    base_f = base_frame.astype(np.float32)
    crop_f = synced_crop.astype(np.float32)

    if cv2 is not None:
        warped_crop = cv2.warpAffine(
            crop_f,
            np.asarray(crop_info["M_crop_to_src"], dtype=np.float32),
            (w, h),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        warped_mask = cv2.warpAffine(
            mask_local.astype(np.float32),
            np.asarray(crop_info["M_crop_to_src"], dtype=np.float32),
            (w, h),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0.0,
        )
    else:
        m_fwd = np.asarray(crop_info["M_src_to_crop"], dtype=np.float64)
        warped_crop = _bilinear_warp_affine(crop_f, m_fwd, w, h)
        ys, xs = np.meshgrid(np.arange(h, dtype=np.float64), np.arange(w, dtype=np.float64), indexing="ij")
        cx = m_fwd[0, 0] * xs + m_fwd[0, 1] * ys + m_fwd[0, 2]
        cy = m_fwd[1, 0] * xs + m_fwd[1, 1] * ys + m_fwd[1, 2]
        inside = ((cx >= 0.0) & (cx <= crop_size - 1.0) & (cy >= 0.0) & (cy <= crop_size - 1.0)).astype(np.float32)
        warped_mask = _bilinear_warp_affine(mask_local, m_fwd, w, h) * inside

    alpha = np.clip(warped_mask, 0.0, 1.0)
    if base_f.ndim == 3:
        alpha = alpha[:, :, None]
    blended = base_f * (1.0 - alpha) + warped_crop * alpha
    return np.clip(np.rint(blended), 0, 255).astype(np.uint8) if is_u8 else blended


def _gaussian_blur_separable(arr: np.ndarray, sigma: float = 1.6) -> np.ndarray:
    if cv2 is not None:
        return cv2.GaussianBlur(arr.astype(np.float32), (0, 0), sigmaX=sigma, sigmaY=sigma)
    radius = max(1, int(math.ceil(3.0 * sigma)))
    offsets = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (offsets / float(sigma)) ** 2)
    kernel /= np.sum(kernel)

    pad_x = np.pad(arr.astype(np.float32), ((0, 0), (radius, radius)) + (() if arr.ndim == 2 else ((0, 0),)), mode="edge")
    acc_x = np.zeros_like(arr, dtype=np.float32)
    for idx, weight in enumerate(kernel):
        acc_x += weight * pad_x[:, idx : idx + arr.shape[1]]

    pad_y = np.pad(acc_x, ((radius, radius), (0, 0)) + (() if arr.ndim == 2 else ((0, 0),)), mode="edge")
    acc_y = np.zeros_like(arr, dtype=np.float32)
    for idx, weight in enumerate(kernel):
        acc_y += weight * pad_y[idx : idx + arr.shape[0], :]
    return acc_y


def apply_dc_preserving_highpass_mouth_residual(
    base_crop_linear: np.ndarray,
    sr_crop_linear: np.ndarray,
    blend_weight: float = 0.38,
    sigma_px: float = 1.6,
    clamp_abs: float = 0.06,
) -> np.ndarray:
    """Blend a zero-mean high-pass residual from sr_crop_linear over elliptical lower-face/mouth ROI (real faces use Lanczos + character_video_denoise.py, not Real-ESRGAN).

    Guarantees:
    - Residual clamped to [-0.06, +0.06] in linear [0, 1] space
    - Weighted DC mean subtracted inside lower-face ellipse (0% skin luminance shift)
    - Upper-face eyes/eyeglasses ROI (y < 0.46 * H) remains 100% untouched
    """
    base = np.asarray(base_crop_linear, dtype=np.float32)
    sr = np.asarray(sr_crop_linear, dtype=np.float32)
    if base.shape != sr.shape:
        raise ValueError(f"Shape mismatch: {base.shape} vs {sr.shape}")

    h, w = base.shape[:2]
    lowpass = _gaussian_blur_separable(sr, sigma=sigma_px)
    highpass = np.clip(sr - lowpass, -float(clamp_abs), float(clamp_abs))

    ys, xs = np.meshgrid(
        np.linspace(0.0, 1.0, h, dtype=np.float32),
        np.linspace(0.0, 1.0, w, dtype=np.float32),
        indexing="ij",
    )
    ell = np.sqrt(((xs - 0.50) / 0.28) ** 2 + ((ys - 0.70) / 0.20) ** 2)
    roi = np.clip((1.0 - ell) / 0.30, 0.0, 1.0)
    roi = (0.5 - 0.5 * np.cos(roi * np.pi)).astype(np.float32)
    roi = np.where(ys < 0.46, 0.0, roi).astype(np.float32)

    roi_sum = float(np.sum(roi))
    if roi_sum > 1e-6:
        if highpass.ndim == 3:
            dc = np.sum(highpass * roi[:, :, None], axis=(0, 1), keepdims=True) / roi_sum
        else:
            dc = np.sum(highpass * roi) / roi_sum
        highpass_zero_dc = highpass - dc
    else:
        highpass_zero_dc = highpass

    weight_map = (float(blend_weight) * roi)[:, :, None] if base.ndim == 3 else (float(blend_weight) * roi)
    return np.clip(base + weight_map * highpass_zero_dc, 0.0, 1.0).astype(np.float32)


class MediaPipeFaceAnalysisDIY:
    def __init__(
        self,
        model_path: Optional[Union[str, Path]] = None,
        landmark_provider: Optional[Callable[[np.ndarray], Any]] = None,
        **kwargs: Any,
    ) -> None:
        del kwargs
        self.model_path = Path(
            model_path or os.environ.get("MEDIAPIPE_FACE_LANDMARKER_PATH", "") or DEFAULT_FACE_LANDMARKER_PATH
        ).expanduser()
        self.landmark_provider = landmark_provider
        self.ctx_id = -1
        self.det_thresh = 0.5
        self._landmarker: Any = None
        self._mp: Any = None

    def prepare(
        self,
        ctx_id: int = 0,
        det_size: Tuple[int, int] = (512, 512),
        det_thresh: float = 0.5,
        **kwargs: Any,
    ) -> "MediaPipeFaceAnalysisDIY":
        del ctx_id, det_size, kwargs
        self.det_thresh = float(det_thresh)
        if self.landmark_provider is None:
            if not self.model_path.is_file():
                self.model_path.parent.mkdir(parents=True, exist_ok=True)
                req = urllib.request.Request(
                    OFFICIAL_FACE_LANDMARKER_URL,
                    headers={"User-Agent": "Mozilla/5.0 (compatible; ChaosCut/4.0; +https://www.automatest.org/; Apache-2.0)"},
                )
                with urllib.request.urlopen(req, timeout=60) as resp, open(self.model_path, "wb") as out_f:
                    out_f.write(resp.read())
            import mediapipe as mp  # type: ignore
            from mediapipe.tasks import python as mp_python  # type: ignore
            from mediapipe.tasks.python import vision as mp_vision  # type: ignore

            opts = mp_vision.FaceLandmarkerOptions(
                base_options=mp_python.BaseOptions(
                    model_asset_path=str(self.model_path),
                    delegate=mp_python.BaseOptions.Delegate.CPU,
                ),
                running_mode=mp_vision.RunningMode.IMAGE,
                num_faces=4,
                min_face_detection_confidence=self.det_thresh,
            )
            self._landmarker = mp_vision.FaceLandmarker.create_from_options(opts)
            self._mp = mp
        return self

    def warmup(self) -> None:
        return None

    def get(self, img_bgr: np.ndarray, max_face_num: int = 0, **kwargs: Any) -> List[Face]:
        del kwargs
        h, w = img_bgr.shape[:2]
        if self.landmark_provider is not None:
            raw = [np.asarray(p, dtype=np.float32) for p in self.landmark_provider(img_bgr)]
        else:
            if self._landmarker is None:
                self.prepare()
            rgb = np.ascontiguousarray(img_bgr[:, :, :3][:, :, ::-1])
            res = self._landmarker.detect(self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb))
            raw = [
                np.array([[lm.x * w, lm.y * h, lm.z * w] for lm in f], dtype=np.float32)
                for f in (res.face_landmarks or [])
            ]
        faces = sort_by_direction([
            Face(
                compute_face_bbox_from_478(p),
                map_mediapipe_478_to_5(p),
                map_mediapipe_478_to_106(p),
                0.99,
                p,
            )
            for p in raw
        ])
        return faces[:max_face_num] if max_face_num > 0 else faces


FaceAnalysisDIY = MediaPipeFaceAnalysisDIY
FaceAnalysis = MediaPipeFaceAnalysisDIY
