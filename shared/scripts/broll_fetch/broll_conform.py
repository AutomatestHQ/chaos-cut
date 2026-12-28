#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Conform fetched B-roll media to 1920x1080, 60 fps CFR by frame duplication,
muted, brand-graded, max 3.0 s (#58). Always passes -nostdin / DEVNULL (#79).

Supports opt-in commercial-safe Linux retro 4:3 B-roll pre-clean & upscale (#175):
  --upscale-retro off|auto|pixel|3d|neural-cc0
Default remains strictly 'off' (fail-closed >= 720p floor). Uses LGPL-2.1+ filters only
and enforces a YuNet presenter-face firewall so real human faces are never upscaled.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import house_standards  # noqa: E402
from ffmpeg_safe import (  # noqa: E402
    FFmpegDurationError,
    FFmpegGuardError,
    FFmpegTimeoutError,
    probe_duration,
    probe_video_stream,
    run_ffmpeg_safe,
)

MAX_CLIP_S = float(house_standards.get("broll.max_clip_s"))
WIDTH = 1920
HEIGHT = 1080
FPS = 60
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
SHADERS_DIR = Path(__file__).resolve().parents[2] / "shaders" / "retro"
YUNET_PATH = Path(__file__).resolve().parents[2] / "face_models" / "face_detection_yunet_2023mar.onnx"
MODELS_LOCK_PATH = Path(__file__).resolve().parents[3] / "docs" / "setup" / "models.lock.json"
PBRIFY_MODEL_ID = "pbrify-upscaler-dat2-v1"
PBRIFY_FILENAME = "4x-PBRify_UpscalerDAT2_V1.pth"
PBRIFY_EXPECTED_SHA256 = "ff133c35707986e253a9e84aae16ef0295847de41239f1eda53fbbeb0e2243b7"
NEURAL_VRAM_CAP_MIB = 4500
MAX_CPU_THREADS = 7
BT709_TAGS = (
    "-color_primaries", "bt709",
    "-color_trc", "bt709",
    "-colorspace", "bt709",
    "-color_range", "tv",
)


def _retro_cfg() -> dict[str, Any]:
    return dict(house_standards.get("broll.retro_upscale"))


def _allowed_retro_modes() -> tuple[str, ...]:
    cfg = _retro_cfg()
    return tuple(str(m) for m in cfg.get("allowed_modes", ("off", "auto", "pixel", "3d", "neural-cc0")))


def _validate_retro_mode(mode: str) -> str:
    cfg = _retro_cfg()
    allowed = _allowed_retro_modes()
    norm = str(mode or cfg.get("default_mode", "off")).strip().lower()
    if norm not in allowed:
        raise ValueError(f"Unsupported retro_upscale mode {mode!r}; expected one of {allowed}")
    return norm


def _nice_prefix() -> list[str]:
    return ["nice", "-n", "10"] if shutil.which("nice") else []


def _cpu_fallback_allowed(allow_cpu_fallback: bool) -> bool:
    """Owner Directive #3: Vulkan/GPU stays mandatory unless explicitly opted in or in CPU test mode."""
    if allow_cpu_fallback:
        return True
    return house_standards.is_cpu_test_mode() and not house_standards.is_strict_gpu_mode()


def _escape_ffmpeg_filter_value(value: str | Path) -> str:
    """Escape special FFmpeg filtergraph characters inside a filter option value."""
    s = str(value)
    for ch in ("\\", ":", "'", ",", ";", "[", "]"):
        s = s.replace(ch, f"\\{ch}")
    return s


def _chmod_readable(path: Path) -> None:
    """Apply umask-respecting readable permissions without mutating process-global umask."""
    umask = 0o022
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("Umask:"):
                umask = int(line.split(":", 1)[1].strip(), 8)
                break
    except (OSError, ValueError):
        pass
    try:
        os.chmod(path, 0o666 & ~umask)
    except OSError:
        pass


def _validate_broll_source_geometry(src_w: int, src_h: int) -> None:
    broll_cfg = house_standards.get("broll")
    allow_crop = bool(broll_cfg.get("allow_cropping", False))
    min_h = int(broll_cfg.get("min_height_px", 720))
    min_w_16_9 = int(broll_cfg.get("min_width_16_9_px", 1280))
    min_w_4_3 = int(broll_cfg.get("min_width_4_3_px", 960))
    if src_h < min_h:
        raise ValueError(f"B-roll source height {src_h}px < house minimum {min_h}px (720p floor)")
    ar = src_w / float(max(1, src_h))
    if not allow_crop and ar < 1.28:
        raise ValueError(f"B-roll source {src_w}x{src_h} (aspect {ar:.2f}) appears cropped/non-standard (< 4:3)")
    if ar >= 1.6 and src_w < min_w_16_9:
        raise ValueError(f"16:9 B-roll source {src_w}x{src_h} below minimum {min_w_16_9}x{min_h}")
    if ar < 1.6 and src_w < min_w_4_3:
        raise ValueError(f"4:3 B-roll source {src_w}x{src_h} below minimum {min_w_4_3}x{min_h}")


def _validate_retro_source_geometry(src_w: int, src_h: int) -> None:
    cfg = _retro_cfg()
    min_h = int(cfg.get("min_src_height_px", 200))
    if src_h < min_h:
        raise ValueError(f"Retro B-roll source height {src_h}px < broll.retro_upscale.min_src_height_px ({min_h}px)")
    if src_w < min_h:
        raise ValueError(f"Retro B-roll source width {src_w}px < minimum {min_h}px")


def _fit_even_box(act_w: int, act_h: int, max_w: int, max_h: int, *, sar_num: int = 1, sar_den: int = 1) -> tuple[int, int]:
    """Fit active region into (max_w, max_h) preserving display aspect ratio with even dimensions."""
    sn = max(1, int(sar_num))
    sd = max(1, int(sar_den))
    dar = (max(1, int(act_w)) * sn) / float(max(1, int(act_h)) * sd)
    if dar >= max_w / float(max_h):
        fit_w = max_w
        fit_h = max(2, int(round(max_w / dar)))
    else:
        fit_h = max_h
        fit_w = max(2, int(round(max_h * dar)))
    fit_w -= fit_w % 2
    fit_h -= fit_h % 2
    return max(2, fit_w), max(2, fit_h)


def detect_symmetric_pillarbox(
    frame_bgr: Any,
    *,
    luma_max: int | None = None,
    sym_tol_px: int | None = None,
    active_ar_range: tuple[float, float] | None = None,
) -> tuple[int, int, int, int] | None:
    """Return (x, 0, w, h) stripping ONLY symmetric black pillarbox bars yielding 4:3 active AR.

    Returns None on asymmetric dark scenes (e.g. horror tunnels) or all-black frames so zero game pixels are cropped.
    """
    import numpy as np

    cfg = _retro_cfg()
    l_max = int(cfg["pillarbox_luma_max_8bit"] if luma_max is None else luma_max)
    tol = int(cfg["pillarbox_sym_tol_px"] if sym_tol_px is None else sym_tol_px)
    ar_lo, ar_hi = tuple(cfg["active_ar_range"] if active_ar_range is None else active_ar_range)

    arr = np.asarray(frame_bgr)
    if arr.dtype != np.uint8:
        raise ValueError(f"detect_symmetric_pillarbox expects uint8 frame, got {arr.dtype}")
    if arr.ndim == 3 and arr.shape[2] >= 3:
        y = 0.0722 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.2126 * arr[:, :, 2]
    elif arr.ndim == 2:
        y = arr.astype(np.float64)
    else:
        raise ValueError(f"detect_symmetric_pillarbox expects 2D or 3D BGR frame, got shape {arr.shape}")

    h, w = y.shape
    col_p98 = np.percentile(y, 98, axis=0)
    is_black = col_p98 <= float(l_max)
    if bool(np.all(is_black)):
        return None
    left = int(np.argmax(~is_black))
    right = int(np.argmax(~is_black[::-1]))
    if left < 4 or right < 4:
        return None
    if abs(left - right) > tol:
        return None
    inset = min(left, right)
    inset -= inset % 2
    act_w = w - 2 * inset
    act_h = h
    act_w -= act_w % 2
    act_h -= act_h % 2
    if act_w <= 0 or act_h <= 0:
        return None
    ar = act_w / float(act_h)
    if not (ar_lo <= ar <= ar_hi):
        return None
    return (inset, 0, act_w, act_h)


def _consensus_pillarbox(frames: list[Any]) -> tuple[int, int, int, int] | None:
    """Require strict consensus across all sampled frames before stripping pillarboxes."""
    if not frames:
        return None
    crops = [detect_symmetric_pillarbox(fr) for fr in frames]
    if any(c is None for c in crops):
        return None
    assert all(c is not None for c in crops)
    valid = [c for c in crops if c is not None]
    fh, fw = frames[0].shape[:2]
    inset = min(c[0] for c in valid)
    inset -= inset % 2
    act_w = (fw - 2 * inset) - ((fw - 2 * inset) % 2)
    act_h = fh - (fh % 2)
    if act_w <= 0 or act_h <= 0:
        return None
    ar_lo, ar_hi = tuple(_retro_cfg()["active_ar_range"])
    ar = act_w / float(act_h)
    if not (ar_lo <= ar <= ar_hi):
        return None
    return (inset, 0, act_w, act_h)


def _crop_frame(frame_bgr: Any, crop: tuple[int, int, int, int] | None) -> Any:
    if not crop:
        return frame_bgr
    cx, cy, cw, ch = crop
    return frame_bgr[cy:cy + ch, cx:cx + cw]


def classify_retro_regime(
    frame_bgr: Any,
    active_h: int,
    *,
    pixel_max_h: int | None = None,
    pixel_max_colors: int | None = None,
) -> str:
    """Classify archival retro frame as 'pixel' (2D sprite/tile art) or '3d' (early-3D/FMV)."""
    import numpy as np

    cfg = _retro_cfg()
    max_h = int(cfg["pixel_max_src_h_px"] if pixel_max_h is None else pixel_max_h)
    max_c = int(cfg["pixel_max_colors_6bit"] if pixel_max_colors is None else pixel_max_colors)
    if active_h > max_h:
        return "3d"
    arr = np.asarray(frame_bgr, dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[2] < 3:
        return "3d"
    sh = max(1, arr.shape[0] // 120)
    sw = max(1, arr.shape[1] // 160)
    q = (arr[::sh, ::sw, :3] >> 2).astype(np.uint32)
    packed = (q[:, :, 0] << 12) | (q[:, :, 1] << 6) | q[:, :, 2]
    n_colors = int(np.unique(packed).size)
    return "pixel" if n_colors <= max_c else "3d"


def estimate_blockiness(gray_u8: Any) -> float:
    """Return 8x8 macroblock boundary-to-interior horizontal/vertical gradient ratio."""
    import numpy as np

    g = np.asarray(gray_u8, dtype=np.float64)
    if g.ndim != 2 or g.shape[0] < 16 or g.shape[1] < 16:
        return 1.0
    dx = np.abs(np.diff(g, axis=1))
    dy = np.abs(np.diff(g, axis=0))
    bx = dx[:, 7::8]
    by = dy[7::8, :]
    b_mean = float(0.5 * (bx.mean() + by.mean())) if (bx.size and by.size) else 0.0
    ix_mask = np.ones(dx.shape[1], dtype=bool)
    ix_mask[7::8] = False
    iy_mask = np.ones(dy.shape[0], dtype=bool)
    iy_mask[7::8] = False
    i_mean = float(0.5 * (dx[:, ix_mask].mean() + dy[iy_mask, :].mean()))
    if i_mean <= 1e-6:
        return b_mean if b_mean > 1e-6 else 1.0
    return b_mean / i_mean


def _sample_frames_bgr(
    src: Path,
    *,
    max_frames: int = 5,
    src_in: float = 0.0,
    duration_s: float | None = None,
) -> list[Any]:
    """Sample frames strictly inside [src_in, src_in + duration_s] when duration/fps are available."""
    import cv2

    cap = cv2.VideoCapture(str(src))
    frames: list[Any] = []
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if fps > 0.0 and total > 0:
            start_idx = max(0, min(total - 1, int(math.floor(max(0.0, src_in) * fps))))
            if duration_s is not None and duration_s > 0.0:
                end_idx = max(start_idx, min(total - 1, int(math.floor((max(0.0, src_in) + duration_s) * fps)) - 1))
            else:
                end_idx = total - 1
            span = max(0, end_idx - start_idx)
            idxs = sorted({start_idx + int(round(i * span / max(1, max_frames - 1))) for i in range(max_frames)})
            for idx in idxs:
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ok, fr = cap.read()
                if ok and fr is not None:
                    frames.append(fr)
        elif total > 0:
            idxs = sorted({min(total - 1, int(i * (total - 1) / max(1, max_frames - 1))) for i in range(max_frames)})
            for idx in idxs:
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ok, fr = cap.read()
                if ok and fr is not None:
                    frames.append(fr)
        else:
            if src_in > 0.0:
                cap.set(cv2.CAP_PROP_POS_MSEC, src_in * 1000.0)
            for _ in range(max_frames):
                ok, fr = cap.read()
                if not ok or fr is None:
                    break
                frames.append(fr)
    finally:
        cap.release()
    return frames


def check_presenter_face_firewall(
    src: str | Path | list[Any],
    *,
    conf_min: float | None = None,
    min_h_frac: float | None = None,
    allow_game_character_faces: bool = False,
    yunet_model: Path | None = None,
    src_in: float = 0.0,
    duration_s: float | None = None,
) -> dict[str, Any]:
    """Fail closed if YuNet detects a human presenter face in a clip routed to --upscale-retro."""
    if allow_game_character_faces:
        print(
            "broll_conform: WARNING presenter-face firewall bypassed via --allow-game-character-faces "
            "(ensure clip contains stylized game characters only, never real presenter footage)",
            file=sys.stderr,
        )
        return {"checked": False, "reason": "allow_game_character_faces=True", "faces_detected": 0}
    cfg = _retro_cfg()
    c_min = float(cfg["face_firewall_conf_min"] if conf_min is None else conf_min)
    h_min = float(cfg["face_firewall_min_h_frac"] if min_h_frac is None else min_h_frac)
    model_path = Path(yunet_model or os.environ.get("YUNET_MODEL") or YUNET_PATH)
    if not model_path.is_file():
        raise RuntimeError(
            f"Presenter-face firewall requires YuNet model at {model_path} "
            "(cards/aspects/upscaling-resize.md)."
        )
    import cv2

    frames = list(src) if isinstance(src, list) else _sample_frames_bgr(
        Path(src), max_frames=5, src_in=src_in, duration_s=duration_s,
    )
    if not frames:
        raise ValueError(f"Presenter-face firewall could not decode any frame from {src}")
    if not hasattr(cv2, "FaceDetectorYN"):
        raise RuntimeError("OpenCV FaceDetectorYN unavailable for presenter-face firewall")

    max_conf = 0.0
    hits = 0
    fh0, fw0 = frames[0].shape[:2]
    det = cv2.FaceDetectorYN.create(str(model_path), "", (fw0, fh0), score_threshold=c_min)
    cur_size = (fw0, fh0)
    for fr in frames:
        fh, fw = fr.shape[:2]
        if (fw, fh) != cur_size:
            if hasattr(det, "setInputSize"):
                det.setInputSize((fw, fh))
            else:
                det = cv2.FaceDetectorYN.create(str(model_path), "", (fw, fh), score_threshold=c_min)
            cur_size = (fw, fh)
        _, faces = det.detect(fr)
        if faces is None:
            continue
        for row in faces:
            score = float(row[14]) if len(row) > 14 else 0.0
            face_h_frac = float(row[3]) / float(max(1, fh))
            if score >= c_min and face_h_frac >= h_min:
                hits += 1
                max_conf = max(max_conf, score)
    if hits > 0:
        raise ValueError(
            f"Presenter-face firewall rejected --upscale-retro input: detected {hits} human face hit(s) "
            f"(max conf={max_conf:.2f} >= {c_min:.2f}, height >= {h_min:.0%}). "
            "Never upscale human presenter footage; see cards/aspects/upscaling-resize.md."
        )
    return {"checked": True, "frames": len(frames), "faces_detected": 0}


def _probe_video_dimensions(src: Path) -> tuple[int, int]:
    w, h, _, _ = probe_video_stream(src, timeout=30.0)
    return w, h


def _probe_video_meta(src: Path) -> tuple[int, int, int, int, bool]:
    """Return (width, height, sar_num, sar_den, interlaced) via ffprobe JSON."""
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,sample_aspect_ratio,field_order", "-of", "json", str(src)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, timeout=30,
    )
    if proc.returncode != 0:
        raise FFmpegGuardError(f"ffprobe failed on {src} (rc={proc.returncode}): {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    if not streams:
        raise FFmpegGuardError(f"No video stream found in {src}")
    st = streams[0]
    w = int(st.get("width") or 0)
    h = int(st.get("height") or 0)
    sar_raw = str(st.get("sample_aspect_ratio") or "1:1")
    sar_num, sar_den = 1, 1
    if ":" in sar_raw:
        a, b = sar_raw.split(":", 1)
        try:
            sn, sd = int(a), int(b)
            if sn > 0 and sd > 0:
                sar_num, sar_den = sn, sd
        except ValueError:
            pass
    fo = str(st.get("field_order") or "").lower()
    return w, h, sar_num, sar_den, fo in ("tt", "bb", "tb", "bt")


def build_split_conform_cmd(
    src: str | Path,
    out: str | Path,
    *,
    src_w: int,
    src_h: int,
    panel_w: int | None = None,
    panel_h: int | None = None,
    split_bottom_px: int | None = None,
    crop_zoom: float = 1.0,
    center_x: float = 0.5,
    center_y: float = 0.40,
    duration_s: float = MAX_CLIP_S,
    src_in: float = 0.0,
    allow_cpu_fallback: bool = False,
) -> list[str]:
    """Build FFmpeg command preserving full uncropped >= 720p B-roll frames (zero destructive crop-zoom)."""
    del panel_w, panel_h, split_bottom_px, center_x, center_y
    allow_crop = bool(house_standards.get("broll.allow_cropping"))
    dur = float(duration_s)
    if dur <= 0 or dur > MAX_CLIP_S + 1e-6:
        raise ValueError(f"B-roll clip duration {dur:.3f}s must be in (0, {MAX_CLIP_S}]")
    if not allow_crop and crop_zoom > 1.0 + 1e-6:
        raise ValueError(f"B-roll cropping is disabled (broll.allow_cropping=false); got crop_zoom={crop_zoom:.2f}x")
    _validate_broll_source_geometry(src_w, src_h)

    enc_args = house_standards.resolve_final_encode_args(30, allow_cpu_fallback=allow_cpu_fallback)
    hwaccel_args = house_standards.hwaccel_decode_args(allow_cpu_fallback=allow_cpu_fallback)
    vf = (
        "setsar=1,"
        "fps=30,"
        "scale=out_color_matrix=bt709:out_range=tv:sws_dither=none,format=yuv420p"
    )
    # Budget concurrent thread caps across filter_threads + input + output so sum <= 7.
    cmd = [*_nice_prefix(), "ffmpeg", "-nostdin", "-v", "error", "-y",
           "-threads", "2", "-filter_threads", "2", *hwaccel_args]
    if src_in > 0:
        cmd += ["-ss", f"{src_in:.3f}"]
    cmd += [
        "-i", str(src), "-t", f"{dur:.3f}",
        "-an", "-threads", "2", "-vf", vf,
        *BT709_TAGS,
        *enc_args, str(out),
    ]
    return cmd


def conform_split_broll_clip(
    src: str | Path,
    out: str | Path,
    *,
    panel_w: int | None = None,
    panel_h: int | None = None,
    split_bottom_px: int | None = None,
    crop_zoom: float = 1.0,
    center_x: float = 0.5,
    center_y: float = 0.40,
    duration_s: float = MAX_CLIP_S,
    src_in: float = 0.0,
) -> Path:
    src_w, src_h, _, _ = probe_video_stream(src, timeout=30.0)
    out_p = Path(out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_p.with_name(f".{out_p.name}.{os.getpid()}.tmp.mp4")
    cmd = build_split_conform_cmd(
        src, tmp,
        src_w=src_w, src_h=src_h,
        panel_w=panel_w, panel_h=panel_h, split_bottom_px=split_bottom_px,
        crop_zoom=crop_zoom, center_x=center_x, center_y=center_y,
        duration_s=duration_s, src_in=src_in,
    )
    try:
        try:
            run_ffmpeg_safe(cmd, output_path=tmp, expected_duration_s=duration_s, max_duration_ratio=2.0, timeout=120.0)
        except FFmpegGuardError as exc:
            raise RuntimeError(f"ffmpeg split conform failed: {exc}") from exc
        os.replace(tmp, out_p)
    finally:
        tmp.unlink(missing_ok=True)
    return out_p


def build_retro_conform_cmd(
    src: str | Path,
    out: str | Path,
    *,
    mode: str,
    src_w: int,
    src_h: int,
    sar_num: int = 1,
    sar_den: int = 1,
    pillarbox_crop: tuple[int, int, int, int] | None = None,
    interlaced: bool = False,
    blockiness: float = 1.0,
    duration_s: float = MAX_CLIP_S,
    src_in: float = 0.0,
    allow_cpu_fallback: bool = False,
    vulkan_hw_spec: str = "vulkan=vk:0",
    ffv1_master: bool = False,
    ffv1_master_out: str | Path | None = None,
    fps: int = FPS,
) -> list[str]:
    """Build single-pass LGPL-2.1+ FFmpeg conform command for opt-in retro gameplay B-roll.

    Preserves display aspect ratio inside `broll.retro_upscale.target_4_3_px` (never stretches 16:9 or
    anamorphic clips). When `ffv1_master_out` is provided, emits BOTH the lossless FFV1 MKV master
    and final deliverable MP4 in ONE FFmpeg invocation via `split=2`.
    """
    cfg = _retro_cfg()
    dur = float(duration_s)
    if dur <= 0 or dur > MAX_CLIP_S + 1e-6:
        raise ValueError(f"B-roll clip duration {dur:.3f}s must be in (0, {MAX_CLIP_S}]")
    if src_in < 0:
        raise ValueError(f"src_in must be >= 0 (got {src_in})")
    if int(fps) <= 0:
        raise ValueError(f"fps must be > 0 (got {fps})")
    if mode not in ("pixel", "3d"):
        raise ValueError(f"build_retro_conform_cmd expects resolved regime 'pixel' or '3d', got {mode!r}")

    box_w, box_h = (int(x) for x in cfg["target_4_3_px"])
    b_thr = float(cfg["blockiness_strong_thr"])
    fsr_max = float(cfg["fsr_max_scale"])
    _validate_retro_source_geometry(src_w, src_h)

    act_w, act_h = (pillarbox_crop[2], pillarbox_crop[3]) if pillarbox_crop else (src_w, src_h)
    fit_w, fit_h = _fit_even_box(act_w, act_h, box_w, box_h, sar_num=sar_num, sar_den=sar_den)
    cpu_mode = _cpu_fallback_allowed(allow_cpu_fallback)
    stages: list[str] = []
    if pillarbox_crop:
        cx, cy, cw, ch = pillarbox_crop
        stages.append(f"crop={cw}:{ch}:{cx}:{cy}")
    if interlaced:
        stages.append("bwdif=mode=0:parity=-1:deint=1")

    use_vulkan = not cpu_mode
    if mode == "pixel":
        if use_vulkan:
            stages.append(
                f"libplacebo=w={fit_w}:h={fit_h}:upscaler=oversample"
                ":format=yuv444p10le:colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
            )
        else:
            k = max(1, math.ceil(fit_w / float(max(1, act_w))), math.ceil(fit_h / float(max(1, act_h))))
            stages.append(f"scale=iw*{k}:ih*{k}:flags=neighbor:sws_dither=none")
            stages.append(f"scale={fit_w}:{fit_h}:flags=area:out_color_matrix=bt709:out_range=tv:sws_dither=none")
    else:
        blk = 8 if blockiness >= b_thr else 4
        stages.append(f"deblock=filter=weak:block={blk}")
        stages.append("fftdnoiz=sigma=2:prev=1:next=1")
        scale_ratio = max(fit_w / float(max(1, act_w)), fit_h / float(max(1, act_h)))
        if use_vulkan:
            shader_name = "FSR.glsl" if (scale_ratio <= fsr_max and blockiness < b_thr) else "krig_nis_combined.glsl"
            shader_path = SHADERS_DIR / shader_name
            if not shader_path.is_file():
                raise FileNotFoundError(f"Missing vendored retro shader: {shader_path}")
            esc_shader = _escape_ffmpeg_filter_value(shader_path)
            stages.append(
                f"libplacebo=w={fit_w}:h={fit_h}:upscaler=ewa_lanczossharp:deband=true"
                f":custom_shader_path={esc_shader}"
                ":format=yuv444p10le:colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
            )
        else:
            stages.append(
                f"scale={fit_w}:{fit_h}:flags=lanczos+accurate_rnd+full_chroma_int:out_color_matrix=bt709:out_range=tv:sws_dither=none"
            )

    # Budget concurrent thread caps across filter + input + output(s) so sum <= 7.
    if ffv1_master_out is not None:
        in_thr, ft_thr, fc_thr, out_thr = "1", "1", "1", "2"
    else:
        in_thr, ft_thr, fc_thr, out_thr = "2", "2", "1", "2"
    cmd = [*_nice_prefix(), "ffmpeg", "-nostdin", "-v", "error", "-y",
           "-threads", in_thr, "-filter_threads", ft_thr,
           "-filter_complex_threads", fc_thr]
    if use_vulkan:
        cmd += ["-init_hw_device", vulkan_hw_spec, "-filter_hw_device", "vk"]
    if src_in > 0:
        cmd += ["-ss", f"{src_in:.3f}"]
    # Place -t BEFORE -i so input demux duration caps BOTH outputs in split=2 mode.
    cmd += ["-t", f"{dur:.3f}", "-i", str(src)]

    deliver_tail = [
        f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease:sws_dither=none",
        f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=black",
        "setsar=1",
        f"fps={int(fps)}",
        "scale=out_color_matrix=bt709:out_range=tv:sws_dither=none",
        "format=yuv420p",
    ]
    ffv1_enc = ["-c:v", "ffv1", "-level", "3", "-g", "1", "-pix_fmt", "yuv444p10le", "-f", "matroska"]
    mp4_enc = [*house_standards.resolve_final_encode_args(int(fps), allow_cpu_fallback=allow_cpu_fallback), "-r", str(int(fps))]

    if ffv1_master_out is not None:
        fc = (
            f"[0:v]{','.join(stages)},split=2[m_in][d_in];"
            "[m_in]setsar=1,format=yuv444p10le[m_out];"
            f"[d_in]{','.join(deliver_tail)}[d_out]"
        )
        cmd += [
            "-filter_complex", fc,
            "-map", "[m_out]", "-an", "-threads", out_thr, *BT709_TAGS, *ffv1_enc, str(ffv1_master_out),
            "-map", "[d_out]", "-an", "-threads", out_thr, *BT709_TAGS, *mp4_enc, str(out),
        ]
        return cmd

    if ffv1_master:
        stages.extend(["setsar=1", "format=yuv444p10le"])
        enc_args = ffv1_enc
    else:
        stages.extend(deliver_tail)
        enc_args = mp4_enc

    cmd += [
        "-an", "-threads", out_thr,
        "-vf", ",".join(stages),
        *BT709_TAGS,
        *enc_args,
        str(out),
    ]
    return cmd


def build_conform_cmd(
    src: str | Path,
    out: str | Path,
    *,
    duration_s: float = MAX_CLIP_S,
    src_in: float = 0.0,
    allow_cpu_fallback: bool = False,
    src_w: int | None = None,
    src_h: int | None = None,
    retro_upscale: str = "off",
    fps: int = FPS,
) -> list[str]:
    mode = _validate_retro_mode(retro_upscale)
    dur = float(duration_s)
    if dur <= 0 or dur > MAX_CLIP_S + 1e-6:
        raise ValueError(f"B-roll clip duration {dur:.3f}s must be in (0, {MAX_CLIP_S}]")
    if src_in < 0:
        raise ValueError(f"src_in must be >= 0 (got {src_in})")
    if int(fps) <= 0:
        raise ValueError(f"fps must be > 0 (got {fps})")

    src_p = Path(src)
    is_img = src_p.suffix.lower() in IMAGE_EXTS
    min_h = int(house_standards.get("broll.min_height_px"))
    if mode != "off" and is_img:
        raise ValueError(f"retro_upscale={mode!r} is only supported on video inputs, not still image {src_p.name}")
    if not is_img:
        if (src_w is None or src_h is None) and src_p.is_file():
            try:
                src_w, src_h = _probe_video_dimensions(src_p)
            except Exception as exc:
                raise ValueError(f"Unreadable video dimensions for {src_p}: {exc}") from exc
        if mode == "off":
            if src_w is not None and src_h is not None:
                _validate_broll_source_geometry(int(src_w), int(src_h))
            elif src_h is not None and int(src_h) < min_h:
                raise ValueError(f"B-roll source height {src_h}px < {min_h}p minimum height")
        else:
            if mode in ("auto", "neural-cc0"):
                raise ValueError(
                    f"build_conform_cmd does not resolve retro_upscale={mode!r}; "
                    "use conform_broll_clip() (or pass resolved 'pixel'/'3d')."
                )
            if src_w is None or src_h is None:
                raise ValueError(f"Retro upscale ({mode}) requires readable video dimensions")
            return build_retro_conform_cmd(
                src_p, out, mode=mode, src_w=int(src_w), src_h=int(src_h),
                duration_s=dur, src_in=src_in, allow_cpu_fallback=allow_cpu_fallback, fps=int(fps),
            )

    # Frame duplication only (fps=N); NEVER frame-interpolated and NEVER cropped (contain + letterbox pad).
    # Uses LGPL-2.1+ lutyuv (replaces GPL-only eq filter) after normalizing to TV-range BT.709 YUV.
    out_fps = int(fps)
    vf = (
        f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease:sws_dither=none,"
        f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=black,"
        "setsar=1,"
        f"fps={out_fps},"
        "scale=out_color_matrix=bt709:out_range=tv:sws_dither=none,"
        "format=yuv420p,"
        "lutyuv=y='clip((val-126)*1.04+126,16,235)':u='clip((val-128)*0.95+128,16,240)':v='clip((val-128)*0.95+128,16,240)'"
    )
    # Budget concurrent thread caps across filter_threads + input + output so sum <= 7.
    cmd = [*_nice_prefix(), "ffmpeg", "-nostdin", "-v", "error", "-y",
           "-threads", "2", "-filter_threads", "2"]
    if is_img:
        cmd += ["-loop", "1", "-t", f"{dur:.3f}", "-i", str(src_p)]
    else:
        cmd += house_standards.hwaccel_decode_args(allow_cpu_fallback=allow_cpu_fallback)
        if src_in > 0:
            cmd += ["-ss", f"{src_in:.3f}"]
        cmd += ["-t", f"{dur:.3f}", "-i", str(src_p)]
    enc_args = house_standards.resolve_final_encode_args(out_fps, allow_cpu_fallback=allow_cpu_fallback)
    cmd += [
        "-an", "-threads", "2", "-sws_dither", "none",
        "-vf", vf,
        *BT709_TAGS,
        *enc_args,
        "-r", str(out_fps),
        str(out),
    ]
    return cmd


def _expected_pbrify_sha256() -> str:
    """Resolve locked SHA-256 digest for pbrify-upscaler-dat2-v1 from docs/setup/models.lock.json."""
    if MODELS_LOCK_PATH.is_file():
        try:
            lock = json.loads(MODELS_LOCK_PATH.read_text(encoding="utf-8"))
            for entry in lock.get("models") or []:
                if entry.get("id") == PBRIFY_MODEL_ID:
                    for f in entry.get("files") or []:
                        sha = str(f.get("sha256") or "").strip().lower()
                        if len(sha) == 64:
                            return sha
        except (OSError, ValueError):
            pass
    return PBRIFY_EXPECTED_SHA256


def _verify_file_sha256(path: Path, expected_sha256: str) -> str:
    """Compute streaming SHA-256 and fail closed on digest mismatch."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    got = h.hexdigest().lower()
    exp = expected_sha256.strip().lower()
    if got != exp:
        raise ValueError(
            f"SHA-256 mismatch for {path.name}: got {got}, expected {exp} ({PBRIFY_MODEL_ID}). "
            "Refusing to load unverified model weights."
        )
    return got


def _tiled_inference_fp16(
    model: Any,
    frame_rgb_u8: Any,
    *,
    device: str,
    use_fp16: bool,
    tile_size: int = 256,
    tile_overlap: int = 16,
    vram_cap_mib: int = NEURAL_VRAM_CAP_MIB,
    torch_mod: Any | None = None,
) -> Any:
    """Run tiled FP16 (CUDA) or FP32 (explicit CPU test mode) super-resolution inference with seam-free overlap."""
    import numpy as np

    if torch_mod is None:
        import torch as torch_mod  # type: ignore[no-redef]

    if tile_size < 32:
        raise ValueError(f"tile_size must be >= 32 (got {tile_size})")
    if tile_overlap < 0 or tile_overlap >= tile_size // 2:
        raise ValueError(f"tile_overlap must be in [0, tile_size // 2) (got {tile_overlap} for tile_size={tile_size})")

    arr = np.asarray(frame_rgb_u8)
    if arr.ndim != 3 or arr.shape[2] != 3 or arr.dtype != np.uint8:
        raise ValueError(f"Expected uint8 HxWx3 RGB frame, got shape={arr.shape}, dtype={arr.dtype}")

    h, w = arr.shape[:2]
    scale = int(getattr(model, "scale", 4) or 4)
    out_canvas: np.ndarray | None = None
    dtype = torch_mod.float16 if (use_fp16 and device != "cpu") else torch_mod.float32
    ctx = torch_mod.inference_mode() if hasattr(torch_mod, "inference_mode") else torch_mod.no_grad()

    with ctx:
        for y0 in range(0, h, tile_size):
            for x0 in range(0, w, tile_size):
                y1 = min(h, y0 + tile_size)
                x1 = min(w, x0 + tile_size)
                py0 = max(0, y0 - tile_overlap)
                px0 = max(0, x0 - tile_overlap)
                py1 = min(h, y1 + tile_overlap)
                px1 = min(w, x1 + tile_overlap)

                tile = arr[py0:py1, px0:px1].astype(np.float32) / 255.0
                inp = torch_mod.from_numpy(np.ascontiguousarray(tile.transpose(2, 0, 1))).unsqueeze(0)
                inp = inp.to(device=device, dtype=dtype)
                pred = model(inp)
                if device == "cuda" and hasattr(torch_mod.cuda, "max_memory_allocated"):
                    peak_mib = float(torch_mod.cuda.max_memory_allocated()) / (1024.0 * 1024.0)
                    if peak_mib > float(vram_cap_mib):
                        raise RuntimeError(
                            f"neural-cc0 peak VRAM {peak_mib:.1f} MiB exceeded cap {vram_cap_mib} MiB "
                            f"(house guard {house_standards.vram_limits()['guard_mib']} MiB)"
                        )
                pred_np = pred.squeeze(0).detach().to(device="cpu", dtype=torch_mod.float32).numpy()
                pred_hwc = np.clip(pred_np.transpose(1, 2, 0), 0.0, 1.0)
                if out_canvas is None:
                    th_in = py1 - py0
                    if th_in > 0:
                        scale = max(1, int(round(pred_hwc.shape[0] / float(th_in))))
                    out_canvas = np.zeros((h * scale, w * scale, 3), dtype=np.uint8)
                cy0 = (y0 - py0) * scale
                cx0 = (x0 - px0) * scale
                cy1 = cy0 + (y1 - y0) * scale
                cx1 = cx0 + (x1 - x0) * scale
                crop = np.rint(pred_hwc[cy0:cy1, cx0:cx1] * 255.0).clip(0, 255).astype(np.uint8)
                out_canvas[y0 * scale:y1 * scale, x0 * scale:x1 * scale] = crop

    assert out_canvas is not None
    return out_canvas


def _run_neural_cc0_prepass(
    src: Path,
    tmp_dir: Path,
    *,
    duration_s: float,
    src_in: float = 0.0,
    allow_cpu_fallback: bool = False,
    allow_game_character_faces: bool = False,
    yunet_model: Path | None = None,
    weights_path: Path | None = None,
    pillarbox_crop: tuple[int, int, int, int] | None = None,
    tile_size: int = 256,
    tile_overlap: int = 16,
    vram_cap_mib: int = NEURAL_VRAM_CAP_MIB,
    fps: int | None = None,
    _face_firewall_checked: bool = False,
) -> Path:
    """SHA-256-verified tiled FP16 spandrel runner for optional CC0-1.0 PBRify DAT2 V1 retro B-roll pre-pass."""
    dur = float(duration_s)
    if dur <= 0.0 or dur > MAX_CLIP_S + 1e-6:
        raise ValueError(f"neural-cc0 duration_s {dur:.3f}s must be in (0, {MAX_CLIP_S}]")
    if src_in < 0.0:
        raise ValueError(f"neural-cc0 src_in must be >= 0 (got {src_in})")

    models_root = os.environ.get("VP_MODELS_DIR") or os.path.expanduser("~/.local/share/video-producer/models")
    weights = Path(weights_path) if weights_path is not None else (Path(models_root) / "pbrify-dat2" / PBRIFY_FILENAME)
    if not weights.is_file():
        raise FileNotFoundError(
            f"neural-cc0 requires extras-profile weights {PBRIFY_MODEL_ID} "
            f"(not found at {weights}). Fetch explicitly via: "
            f"`python3 scripts/setup/fetch_models.py --only {PBRIFY_MODEL_ID}`."
        )
    _verify_file_sha256(weights, _expected_pbrify_sha256())

    cpu_ok = _cpu_fallback_allowed(allow_cpu_fallback)
    workstation_job = _SCRIPTS_DIR / "workstation_gpu_job.sh"
    if not cpu_ok and not workstation_job.is_file():
        raise RuntimeError(f"neural-cc0 requires {workstation_job} VRAM-guarded runner")

    if not _face_firewall_checked:
        check_presenter_face_firewall(
            src,
            allow_game_character_faces=allow_game_character_faces,
            yunet_model=yunet_model,
            src_in=src_in,
            duration_s=dur,
        )

    try:
        import spandrel  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "neural-cc0 requires spandrel (MIT) installed in the GPU venv "
            "(refusing silent CPU fallback; use --upscale-retro auto|pixel|3d for zero-weight Vulkan shader execution)."
        ) from exc

    try:
        import torch  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "neural-cc0 requires PyTorch installed in the GPU venv (refusing silent CPU fallback)."
        ) from exc

    cuda_ok = bool(torch.cuda.is_available())
    if not cuda_ok and not cpu_ok:
        raise RuntimeError(
            "CUDA GPU unavailable for neural-cc0 spandrel inference; refusing silent CPU fallback in production "
            "(pass --allow-cpu-fallback or set CHAOSCUT_ALLOW_CPU_TESTS=1 for CPU-only tests)."
        )
    device = "cuda" if cuda_ok else "cpu"
    use_fp16 = device == "cuda"
    guard_mib = int(house_standards.vram_limits()["guard_mib"])
    eff_cap_mib = min(int(vram_cap_mib), guard_mib, NEURAL_VRAM_CAP_MIB)
    if eff_cap_mib <= 0:
        raise ValueError(f"vram_cap_mib must be > 0 (got {vram_cap_mib})")

    if device == "cuda" and hasattr(torch.cuda, "reset_peak_memory_stats"):
        torch.cuda.reset_peak_memory_stats()

    loader = spandrel.ModelLoader()
    descriptor = loader.load_from_file(str(weights))
    desc_cls = getattr(spandrel, "ImageModelDescriptor", None)
    if desc_cls is not None and isinstance(desc_cls, type) and not isinstance(descriptor, desc_cls):
        raise RuntimeError(
            f"neural-cc0 expected ImageModelDescriptor from {weights.name}, got {type(descriptor).__name__}"
        )

    model_obj = descriptor.to(device)
    use_fp16 = use_fp16 and bool(getattr(descriptor, "supports_half", True)) and hasattr(model_obj, "half")
    if use_fp16:
        model_obj = model_obj.half()
    if hasattr(model_obj, "eval"):
        model_obj.eval()

    import cv2
    import numpy as np

    tmp_dir.mkdir(parents=True, exist_ok=True)
    out_mkv = tmp_dir / "neural_cc0_prepass.mkv"
    cap = cv2.VideoCapture(str(src))
    proc: subprocess.Popen[bytes] | None = None
    try:
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        eff_fps = float(fps) if (fps is not None and fps > 0) else (src_fps if src_fps > 0.0 else float(FPS))
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if src_in > 0.0:
            if src_fps > 0.0 and total > 0:
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, min(total - 1, int(math.floor(src_in * src_fps)))))
            else:
                cap.set(cv2.CAP_PROP_POS_MSEC, src_in * 1000.0)
        max_frames = max(1, int(math.ceil(dur * (src_fps if src_fps > 0.0 else eff_fps))))

        if device == "cuda" and hasattr(torch.cuda, "max_memory_allocated"):
            peak_mib = float(torch.cuda.max_memory_allocated()) / (1024.0 * 1024.0)
            if peak_mib > float(eff_cap_mib):
                raise RuntimeError(
                    f"neural-cc0 model load VRAM {peak_mib:.1f} MiB exceeded cap {eff_cap_mib} MiB "
                    f"(house guard {guard_mib} MiB)"
                )
        if device == "cuda" and hasattr(torch.cuda, "mem_get_info"):
            free_b, total_b = torch.cuda.mem_get_info()
            used_mib = float(total_b - free_b) / (1024.0 * 1024.0)
            if used_mib > float(guard_mib):
                raise RuntimeError(
                    f"neural-cc0 total GPU VRAM {used_mib:.1f} MiB exceeded house guard {guard_mib} MiB"
                )

        written = 0
        for _ in range(max_frames):
            ok, fr_bgr = cap.read()
            if not ok or fr_bgr is None:
                break
            if pillarbox_crop is not None:
                fr_bgr = _crop_frame(fr_bgr, pillarbox_crop)
            fr_rgb = np.ascontiguousarray(fr_bgr[:, :, ::-1])
            up_rgb = _tiled_inference_fp16(
                model_obj,
                fr_rgb,
                device=device,
                use_fp16=use_fp16,
                tile_size=tile_size,
                tile_overlap=tile_overlap,
                vram_cap_mib=eff_cap_mib,
                torch_mod=torch,
            )
            if proc is None:
                oh, ow = up_rgb.shape[:2]
                ff_cmd = [
                    *_nice_prefix(), "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-threads", "2", "-filter_threads", "2",
                    "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", f"{ow}x{oh}", "-r", f"{eff_fps:.6f}",
                    "-i", "-", "-an",
                    "-vf", "scale=out_color_matrix=bt709:out_range=tv:sws_dither=none",
                    "-threads", "2",
                    "-c:v", "ffv1", "-level", "3", "-g", "1", "-pix_fmt", "yuv444p10le",
                    *BT709_TAGS, str(out_mkv),
                ]
                proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
            assert proc.stdin is not None
            proc.stdin.write(up_rgb.tobytes())
            written += 1

        if written == 0 or proc is None:
            raise ValueError(f"neural-cc0 decoded zero frames from {src} in [{src_in:.2f}s, +{dur:.2f}s]")
        assert proc.stdin is not None
        proc.stdin.close()
        stderr_data = b""
        if proc.stderr is not None:
            stderr_data = proc.stderr.read()
            proc.stderr.close()
        try:
            rc = proc.wait(timeout=120)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            proc.wait(timeout=5)
            raise FFmpegTimeoutError("neural-cc0 FFV1 intermediate encode timed out after 120s") from exc
        if rc != 0:
            raise FFmpegGuardError(
                f"neural-cc0 FFV1 intermediate encode failed (rc={rc}): {stderr_data.decode('utf-8', 'replace').strip()[-400:]}"
            )
        if not out_mkv.is_file() or out_mkv.stat().st_size == 0:
            raise FFmpegGuardError(f"neural-cc0 produced missing or empty intermediate: {out_mkv}")
        return out_mkv
    except Exception:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        out_mkv.unlink(missing_ok=True)
        raise
    finally:
        cap.release()
        if device == "cuda" and hasattr(torch.cuda, "empty_cache"):
            torch.cuda.empty_cache()


def _is_vulkan_init_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("vk_error_initialization_failed", "multiplane", "hw_device", "hwdevice", "init_hw_device"))


def conform_broll_clip(
    src: str | Path,
    out: str | Path,
    *,
    duration_s: float = MAX_CLIP_S,
    src_in: float = 0.0,
    allow_cpu_fallback: bool = False,
    retro_upscale: str = "off",
    save_ffv1_master: str | Path | None = None,
    allow_game_character_faces: bool = False,
    fps: int = FPS,
) -> Path:
    mode = _validate_retro_mode(retro_upscale)
    src_p = Path(src)
    out_p = Path(out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    is_img = src_p.suffix.lower() in IMAGE_EXTS

    if is_img and (mode != "off" or save_ffv1_master):
        raise ValueError(
            f"retro_upscale={mode!r} / save_ffv1_master is only supported on video inputs, not still image {src_p.name}"
        )
    if save_ffv1_master and mode == "off":
        raise ValueError("save_ffv1_master requires --upscale-retro != 'off' (auto|pixel|3d)")

    if mode != "off":
        m_p: Path | None = None
        if save_ffv1_master:
            m_p = Path(save_ffv1_master)
            if m_p.resolve() == out_p.resolve():
                raise ValueError(f"save_ffv1_master ({m_p}) must differ from output path ({out_p})")
            m_p.parent.mkdir(parents=True, exist_ok=True)

        src_w, src_h, sar_num, sar_den, interlaced = _probe_video_meta(src_p)
        _validate_retro_source_geometry(src_w, src_h)
        import cv2
        import numpy as np

        frames = _sample_frames_bgr(src_p, max_frames=5, src_in=src_in, duration_s=duration_s)
        if not frames:
            raise ValueError(f"Could not decode any frames from {src_p} in [{src_in:.2f}s, +{duration_s:.2f}s]")
        check_presenter_face_firewall(frames, allow_game_character_faces=allow_game_character_faces)
        pillar = _consensus_pillarbox(frames)
        cropped = [_crop_frame(fr, pillar) for fr in frames]
        act_h = pillar[3] if pillar else src_h
        neural_td: tempfile.TemporaryDirectory[str] | None = None
        eff_src = src_p
        eff_w, eff_h = src_w, src_h
        eff_sar_n, eff_sar_d = sar_num, sar_den
        eff_pillar = pillar
        eff_interlaced = interlaced
        eff_src_in = src_in
        try:
            if mode == "neural-cc0":
                neural_td = tempfile.TemporaryDirectory(dir=str(out_p.parent))
                eff_src = _run_neural_cc0_prepass(
                    src_p,
                    Path(neural_td.name),
                    duration_s=duration_s,
                    src_in=src_in,
                    allow_cpu_fallback=allow_cpu_fallback,
                    allow_game_character_faces=allow_game_character_faces,
                    pillarbox_crop=pillar,
                    fps=fps,
                    _face_firewall_checked=True,
                )
                eff_w, eff_h, eff_sar_n, eff_sar_d, eff_interlaced = _probe_video_meta(eff_src)
                eff_pillar = None
                eff_src_in = 0.0
                resolved = "3d"
            elif mode == "auto":
                votes = [classify_retro_regime(fr, act_h) for fr in cropped]
                resolved = "pixel" if votes.count("pixel") > votes.count("3d") else "3d"
            else:
                resolved = mode
            blk_scores = [estimate_blockiness(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)) for fr in cropped]
            blk = float(np.median(blk_scores)) if blk_scores else 1.0

            fd_out, tmp_out_name = tempfile.mkstemp(dir=str(out_p.parent), prefix=f".{out_p.stem}.", suffix=out_p.suffix or ".mp4")
            os.close(fd_out)
            tmp_out = Path(tmp_out_name)
            tmp_master: Path | None = None
            if m_p is not None:
                fd_m, tmp_m_name = tempfile.mkstemp(dir=str(m_p.parent), prefix=f".{m_p.stem}.", suffix=m_p.suffix or ".mkv")
                os.close(fd_m)
                tmp_master = Path(tmp_m_name)
            try:
                hw_specs = ("vulkan=vk:0",) if _cpu_fallback_allowed(allow_cpu_fallback) else ("vulkan=vk:0", "vulkan=vk:0,disable_multiplane=1")
                errors: list[str] = []
                for idx, hw_spec in enumerate(hw_specs):
                    cmd = build_retro_conform_cmd(
                        eff_src, tmp_out, mode=resolved, src_w=eff_w, src_h=eff_h,
                        sar_num=eff_sar_n, sar_den=eff_sar_d,
                        pillarbox_crop=eff_pillar, interlaced=eff_interlaced, blockiness=blk,
                        duration_s=duration_s, src_in=eff_src_in,
                        allow_cpu_fallback=allow_cpu_fallback, vulkan_hw_spec=hw_spec,
                        ffv1_master_out=tmp_master, fps=fps,
                    )
                    try:
                        run_ffmpeg_safe(cmd, output_path=tmp_out, expected_duration_s=duration_s, max_duration_ratio=2.0, timeout=180.0)
                        if tmp_master is not None:
                            if not tmp_master.is_file() or tmp_master.stat().st_size == 0:
                                raise FFmpegGuardError(f"FFV1 master missing or empty: {tmp_master}")
                            m_dur = probe_duration(tmp_master)
                            if m_dur > duration_s * 2.0 + 0.05:
                                raise FFmpegDurationError(f"FFV1 master duration {m_dur:.3f}s exceeds 2x expected {duration_s:.3f}s")
                            _chmod_readable(tmp_master)
                            # Commit deliverable + master (best-effort pair; POSIX cannot atomically rename two paths).
                            os.replace(tmp_master, m_p)  # type: ignore[arg-type]
                        _chmod_readable(tmp_out)
                        os.replace(tmp_out, out_p)
                        return out_p
                    except FFmpegGuardError as exc:
                        errors.append(f"{hw_spec}: {exc}")
                        if isinstance(exc, (FFmpegTimeoutError, FFmpegDurationError)):
                            break
                        if idx == 0 and len(hw_specs) > 1 and not _is_vulkan_init_error(exc):
                            break
                raise RuntimeError(f"ffmpeg retro conform failed ({'; '.join(errors)})")
            finally:
                tmp_out.unlink(missing_ok=True)
                if tmp_master is not None:
                    tmp_master.unlink(missing_ok=True)
        finally:
            if neural_td is not None:
                neural_td.cleanup()

    src_w_opt: int | None = None
    src_h_opt: int | None = None
    if not is_img and src_p.is_file():
        src_w_opt, src_h_opt = _probe_video_dimensions(src_p)
    fd, tmp_name = tempfile.mkstemp(dir=str(out_p.parent), prefix=f".{out_p.stem}.", suffix=out_p.suffix or ".mp4")
    os.close(fd)
    tmp = Path(tmp_name)
    cmd = build_conform_cmd(
        src, tmp, duration_s=duration_s, src_in=src_in,
        allow_cpu_fallback=allow_cpu_fallback, src_w=src_w_opt, src_h=src_h_opt, retro_upscale="off", fps=int(fps),
    )
    try:
        try:
            run_ffmpeg_safe(
                cmd,
                output_path=tmp,
                expected_duration_s=duration_s,
                max_duration_ratio=2.0,
                timeout=120.0,
            )
        except FFmpegGuardError as exc:
            raise RuntimeError(f"ffmpeg conform failed: {exc}") from exc
        _chmod_readable(tmp)
        os.replace(tmp, out_p)
    finally:
        tmp.unlink(missing_ok=True)
    return out_p


def main(argv: list[str] | None = None) -> int:
    allowed = list(_allowed_retro_modes())
    ap = argparse.ArgumentParser(description="Conform B-roll clip (with optional --upscale-retro for archival 4:3 gameplay).")
    ap.add_argument("src", help="Input video or image path.")
    ap.add_argument("out", help="Output MP4 path.")
    ap.add_argument("--duration", type=float, default=MAX_CLIP_S)
    ap.add_argument("--src-in", type=float, default=0.0)
    ap.add_argument("--fps", type=int, default=FPS)
    ap.add_argument("--upscale-retro", type=str.lower, default="off", choices=allowed)
    ap.add_argument("--save-ffv1-master", default=None)
    ap.add_argument("--allow-game-character-faces", action="store_true")
    ap.add_argument("--allow-cpu-fallback", action="store_true")
    a = ap.parse_args(argv)
    conform_broll_clip(
        a.src, a.out,
        duration_s=a.duration, src_in=a.src_in, fps=a.fps,
        allow_cpu_fallback=a.allow_cpu_fallback,
        retro_upscale=a.upscale_retro,
        save_ffv1_master=a.save_ffv1_master,
        allow_game_character_faces=a.allow_game_character_faces,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
