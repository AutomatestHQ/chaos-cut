#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Frame hygiene check for fetched B-roll clips: rejects visible stock watermarks or corner third-party logos (#58)."""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import house_standards  # noqa: E402

# LGPL-2.1+ luma-lift formula (max(val-16,0) prevents pow(negative, frac) error; never GPL eq=).
LUMA_LIFT_FILTER = "lutyuv=y='clip(pow(max(val-16,0)/219,1/1.18)*219+16,16,235)'"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
DEFAULT_DARK_LUMA_MIN = 32.0
DEFAULT_LUMA_LIFT_WARN = 55.0


def _nice_prefix() -> list[str]:
    return ["nice", "-n", "10"] if shutil.which("nice") else []


def _broll_defaults() -> dict[str, Any]:
    b = house_standards.get("broll")
    d = house_standards.get("delivery")
    return {
        "max_clip_s": float(b.get("max_clip_s", 3.0)),
        "max_freeze_span_s": float(b.get("max_freeze_span_s", 0.35)),
        "max_frozen_pct": float(b.get("max_frozen_pct", 20.0)),
        "freeze_noise_tol": float(b.get("freeze_noise_tol", 0.003)),
        "max_crop_zoom": float(b.get("max_crop_zoom", 1.0)),
        "allow_cropping": bool(b.get("allow_cropping", False)),
        "min_height_px": int(b.get("min_height_px", 720)),
        "preferred_height_px": int(b.get("preferred_height_px", 1080)),
        "min_width_16_9_px": int(b.get("min_width_16_9_px", 1280)),
        "min_width_4_3_px": int(b.get("min_width_4_3_px", 960)),
        "min_fps": float(b.get("min_fps", 24)),
        "split_panel_default_bottom_px": int(b.get("split_panel_default_bottom_px", 1060)),
        "short_width": int(d.get("short_width", 1080)),
        "short_height": int(d.get("short_height", 1920)),
    }


def _sample_rgb_frames(
    path: str | Path,
    max_samples: int = 3,
    *,
    src_in: float = 0.0,
    duration_s: float | None = None,
) -> list[np.ndarray]:
    p = Path(path)
    if p.suffix.lower() in IMAGE_EXTS:
        with Image.open(p) as im:
            return [np.asarray(im.convert("RGB"), dtype=np.uint8)]
    info = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-show_entries", "format=duration",
             "-of", "json", str(p)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=30,
        ).stdout
    )
    st = info["streams"][0]
    w, h = int(st["width"]), int(st["height"])
    total_dur = float((info.get("format") or {}).get("duration") or 0.0)
    win_start = max(0.0, float(src_in))
    eff_dur = float(duration_s) if (duration_s is not None and duration_s > 0.0) else max(0.0, total_dur - win_start)
    # Short 1-3s B-roll clips would yield only 1 frame at fps=1; scale sample fps so temporal checks get >= max_samples.
    fps_expr = f"fps={max(1.0, (max_samples - 0.1) / max(eff_dur, 0.2)):.3f}" if (0 < eff_dur < max_samples) else "fps=1"
    cmd = [*_nice_prefix(), "ffmpeg", "-nostdin", "-v", "error", "-threads", "2", "-filter_threads", "2"]
    if win_start > 0.0:
        cmd += ["-ss", f"{win_start:.3f}"]
    if duration_s is not None and duration_s > 0.0:
        cmd += ["-t", f"{float(duration_s):.3f}"]
    cmd += [
        "-i", str(p), "-vf", fps_expr, "-vframes", str(max_samples),
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    frames: list[np.ndarray] = []
    fb = w * h * 3
    try:
        while len(frames) < max_samples:
            assert proc.stdout is not None
            buf = proc.stdout.read(fb)
            if len(buf) < fb:
                break
            frames.append(np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3).copy())
    finally:
        if proc.stdout:
            proc.stdout.close()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    return frames


def _corner_bug_score(gray: np.ndarray) -> tuple[float, str]:
    """Detect high-contrast compact logo/watermark bugs sitting in any 12% x 18% corner box
    relative to the rest of the frame, plus diagonal repeating stock-watermark stripes."""
    h, w = gray.shape
    ch, cw = max(16, int(h * 0.14)), max(24, int(w * 0.20))
    # Edge magnitude via simple finite differences
    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    edge = np.hypot(gx, gy)
    interior = edge[ch:h - ch, cw:w - cw]
    base_density = float((interior > 28.0).mean()) if interior.size else 0.0

    corners = {
        "top_left": edge[:ch, :cw],
        "top_right": edge[:ch, w - cw:],
        "bottom_left": edge[h - ch:, :cw],
        "bottom_right": edge[h - ch:, w - cw:],
    }
    worst_name = ""
    worst_excess = 0.0
    for name, roi in corners.items():
        dens = float((roi > 28.0).mean())
        excess = dens - base_density
        if excess > worst_excess:
            worst_excess = excess
            worst_name = name
    return worst_excess, worst_name


def _diagonal_watermark_score(gray: np.ndarray) -> float:
    """Detect translucent diagonal grid/text watermarks (high autocorrelation along +45/-45 deg lines
    with bright mid-frame edge bursts)."""
    h, w = gray.shape
    cy0, cy1 = int(h * 0.25), int(h * 0.75)
    cx0, cx1 = int(w * 0.20), int(w * 0.80)
    mid = gray[cy0:cy1, cx0:cx1]
    if mid.size == 0:
        return 0.0
    # Compare pixel against anti-diagonal neighbour: diagonal stripes produce low diff along one diag and high across
    d_pos = np.abs(mid[1:, 1:] - mid[:-1, :-1]).mean()
    d_neg = np.abs(mid[1:, :-1] - mid[:-1, 1:]).mean()
    anisotropy = abs(float(d_pos) - float(d_neg)) / (float(d_pos) + float(d_neg) + 1e-6)
    return anisotropy


def check_frame_clean(
    path: str | Path,
    *,
    corner_edge_excess_max: float = 0.08,
    diagonal_anisotropy_max: float = 0.45,
    extra_logo_templates: list[np.ndarray] | None = None,
    src_in: float = 0.0,
    duration_s: float | None = None,
) -> dict[str, Any]:
    """Return {'ok': True/False, 'reasons': [...], ...}. Fails closed on unreadable inputs or detected marks."""
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "codes": ["missing_media"], "reasons": [f"missing media file: {p}"]}
    try:
        frames = _sample_rgb_frames(p, src_in=src_in, duration_s=duration_s)
    except Exception as e:
        return {"ok": False, "codes": ["unreadable_media"], "reasons": [f"unreadable media: {e}"]}
    if not frames:
        return {"ok": False, "codes": ["unreadable_media"], "reasons": ["no frames decoded"]}

    reasons: list[str] = []
    codes: list[str] = []
    max_corner = 0.0
    worst_corner = ""
    max_diag = 0.0
    for idx, fr in enumerate(frames):
        gray = 0.2126 * fr[..., 0].astype(np.float32) + 0.7152 * fr[..., 1].astype(np.float32) + 0.0722 * fr[..., 2].astype(np.float32)
        c_score, c_name = _corner_bug_score(gray)
        if c_score > max_corner:
            max_corner, worst_corner = c_score, c_name
        d_score = _diagonal_watermark_score(gray)
        if d_score > max_diag:
            max_diag = d_score
        if c_score > corner_edge_excess_max:
            if "watermark_corner" not in codes:
                codes.append("watermark_corner")
            reasons.append(f"frame {idx}: suspected corner watermark/logo in {c_name} (edge excess {c_score:.3f} > {corner_edge_excess_max})")
        if d_score > diagonal_anisotropy_max:
            if "watermark_diagonal" not in codes:
                codes.append("watermark_diagonal")
            reasons.append(f"frame {idx}: suspected diagonal stock watermark (anisotropy {d_score:.3f} > {diagonal_anisotropy_max})")
        if extra_logo_templates:
            import cv2
            g_u8 = gray.astype(np.uint8)
            for t_idx, tpl in enumerate(extra_logo_templates):
                if tpl.shape[0] < g_u8.shape[0] and tpl.shape[1] < g_u8.shape[1]:
                    score = float(cv2.matchTemplate(g_u8, tpl, cv2.TM_CCOEFF_NORMED).max())
                    if score >= 0.8:
                        if "watermark_logo_template" not in codes:
                            codes.append("watermark_logo_template")
                        reasons.append(f"frame {idx}: matched third-party logo template #{t_idx} (score {score:.3f})")

    return {
        "ok": not reasons,
        "frames_checked": len(frames),
        "max_corner_edge_excess": round(max_corner, 4),
        "worst_corner": worst_corner,
        "max_diagonal_anisotropy": round(max_diag, 4),
        "codes": codes,
        "reasons": reasons,
    }


def _parse_pos_pct(broll_pos: str) -> tuple[float, float]:
    parts = str(broll_pos or "50% 35%").replace("%", "").split()
    px = float(parts[0]) / 100.0 if len(parts) >= 1 else 0.5
    py = float(parts[1]) / 100.0 if len(parts) >= 2 else 0.35
    return max(0.0, min(1.0, px)), max(0.0, min(1.0, py))


def vertical_crop_slice(frame: np.ndarray, broll_pos: str = "50% 35%") -> np.ndarray:
    """Return the exact 9:16 objectFit:cover slice of a landscape/portrait frame."""
    h, w = frame.shape[:2]
    px, py = _parse_pos_pct(broll_pos)
    target_ar = 9.0 / 16.0
    cur_ar = w / float(max(1, h))
    if cur_ar > target_ar:
        cw = max(1, min(w, int(round(h * target_ar))))
        x0 = int(round((w - cw) * px))
        return frame[:, x0:x0 + cw]
    ch = max(1, min(h, int(round(w / target_ar))))
    y0 = int(round((h - ch) * py))
    return frame[y0:y0 + ch, :]


def _band_hud_scores(bands: list[np.ndarray]) -> tuple[float, float]:
    """Compute persistent static edge share and horizontal edge row peak across a list of frame bands."""
    edges = []
    for b in bands:
        gy = np.abs(np.diff(b, axis=0, prepend=b[:1, :]))
        gx = np.abs(np.diff(b, axis=1, prepend=b[:, :1]))
        edges.append(np.hypot(gx, gy) > 26.0)
    if len(bands) >= 2:
        static_mask = np.ones_like(bands[0], dtype=bool)
        for b in bands[1:]:
            static_mask &= (np.abs(b - bands[0]) <= 12.0)
        pers_edges = edges[0].copy()
        for e in edges[1:]:
            pers_edges &= e
        pers_edges &= static_mask
    else:
        pers_edges = edges[0]

    gy_pers = np.abs(np.diff(bands[0], axis=0, prepend=bands[0][:1, :])) > 20.0
    if len(bands) >= 2:
        for b in bands[1:]:
            gy_pers &= (np.abs(np.diff(b, axis=0, prepend=b[:1, :])) > 20.0) & (np.abs(b - bands[0]) <= 12.0)

    static_edge_share = float(pers_edges.mean()) if pers_edges.size else 0.0
    row_peak = float(gy_pers.mean(axis=1).max()) if gy_pers.size else 0.0
    return static_edge_share, row_peak


def _score_vertical_crop_hud_frames(
    frames: list[np.ndarray],
    *,
    broll_pos: str = "50% 35%",
    bottom_band_frac: float = 0.28,
    static_edge_max: float = 0.045,
    static_row_peak_max: float = 0.18,
    check_luma_floor: bool = False,
    mean_yavg_min: float = 45.0,
    min_yavg_min: float = 38.0,
    contrast_min: float = 28.0,
    contact_strip_out: str | Path | None = None,
    uncropped: bool = False,
) -> dict[str, Any]:
    crops = list(frames) if uncropped else [vertical_crop_slice(fr, broll_pos=broll_pos) for fr in frames]
    grays = [
        0.2126 * c[..., 0].astype(np.float32) + 0.7152 * c[..., 1].astype(np.float32) + 0.0722 * c[..., 2].astype(np.float32)
        for c in crops
    ]
    ch, cw = grays[0].shape
    y_bot0 = max(0, int(round(ch * (1.0 - bottom_band_frac))))
    y_mid0 = max(0, int(round(ch * 0.48)))
    y_mid1 = max(y_mid0 + 1, int(round(ch * 0.82)))
    bands = [g[y_bot0:, :] for g in grays]
    mid_bands = [g[y_mid0:y_mid1, :] for g in grays]

    static_edge_share, row_peak = _band_hud_scores(bands)
    mid_edge_share, mid_row_peak = _band_hud_scores(mid_bands)

    frame_means = [float(g.mean()) for g in grays]
    mean_yavg = float(np.mean(frame_means))
    min_yavg = float(min(frame_means))
    contrast_p90_p10 = float(min(np.percentile(g, 90) - np.percentile(g, 10) for g in grays))

    if contact_strip_out is not None:
        strip_imgs = [Image.fromarray(c.astype(np.uint8)) for c in crops]
        sh = 480
        sw = max(1, int(round(cw * (sh / float(ch)))))
        resized = [im.resize((sw, sh), Image.Resampling.BILINEAR) for im in strip_imgs]
        canvas = Image.new("RGB", (sw * len(resized), sh))
        for i, im in enumerate(resized):
            canvas.paste(im, (i * sw, 0))
        out_p = Path(contact_strip_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out_p)

    reasons: list[str] = []
    mode_lbl = "uncropped frame" if uncropped else "9:16 crop"
    hint_bot = "pick cleaner span without HUD/subtitle bar" if uncropped else "crop bottom or reframe upper brollPos"
    hint_mid = "pick cleaner span without lower-mid HUD/bar" if uncropped else "pick cleaner B-roll span or crop HUD"
    if static_edge_share > static_edge_max or row_peak > static_row_peak_max:
        reasons.append(
            f"persistent bottom-{int(round(bottom_band_frac * 100))}% HUD/prompt bar detected in {mode_lbl} "
            f"(static_edge={static_edge_share:.3f} > {static_edge_max}, row_peak={row_peak:.3f} > {static_row_peak_max}); "
            f"{hint_bot}"
        )
    if mid_edge_share > static_edge_max or mid_row_peak > static_row_peak_max:
        reasons.append(
            f"persistent lower-mid HUD/bar/counter detected in {'uncropped frame' if uncropped else '9:16 split panel'} "
            f"(mid_edge={mid_edge_share:.3f} > {static_edge_max}, mid_row_peak={mid_row_peak:.3f} > {static_row_peak_max}); "
            f"{hint_mid}"
        )
    if check_luma_floor:
        if mean_yavg < mean_yavg_min:
            reasons.append(f"split-panel luma mean_YAVG={mean_yavg:.1f} < {mean_yavg_min}")
        if min_yavg < min_yavg_min:
            reasons.append(f"split-panel dark frame min_YAVG={min_yavg:.1f} < {min_yavg_min}")
        if contrast_p90_p10 < contrast_min:
            reasons.append(f"split-panel contrast p90-p10={contrast_p90_p10:.1f} < {contrast_min}")
    return {
        "ok": not reasons,
        "frames_checked": len(frames),
        "broll_pos": broll_pos,
        "crop_size": [cw, ch],
        "static_edge_share": round(static_edge_share, 4),
        "row_peak": round(row_peak, 4),
        "mid_static_edge_share": round(mid_edge_share, 4),
        "mid_row_peak": round(mid_row_peak, 4),
        "mean_YAVG": round(mean_yavg, 2),
        "min_YAVG": round(min_yavg, 2),
        "contrast_p90_p10": round(contrast_p90_p10, 2),
        "reasons": reasons,
    }


def check_vertical_crop_hud(
    path: str | Path,
    *,
    broll_pos: str = "50% 35%",
    bottom_band_frac: float = 0.28,
    static_edge_max: float = 0.045,
    static_row_peak_max: float = 0.18,
    check_luma_floor: bool = False,
    mean_yavg_min: float = 45.0,
    min_yavg_min: float = 38.0,
    contrast_min: float = 28.0,
    contact_strip_out: str | Path | None = None,
    uncropped: bool | None = None,
    src_in: float = 0.0,
    duration_s: float | None = None,
) -> dict[str, Any]:
    """Detect persistent high-contrast horizontal HUD/subtitle/prompt bars (uncropped full-frame when allow_cropping=false)."""
    eff_uncropped = (not _broll_defaults()["allow_cropping"]) if uncropped is None else bool(uncropped)
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "reasons": [f"missing media file: {p}"]}
    try:
        frames = _sample_rgb_frames(p, max_samples=3, src_in=src_in, duration_s=duration_s)
    except Exception as e:
        return {"ok": False, "reasons": [f"unreadable media: {e}"]}
    if not frames:
        return {"ok": False, "reasons": ["no frames decoded"]}
    return _score_vertical_crop_hud_frames(
        frames,
        broll_pos=broll_pos,
        bottom_band_frac=bottom_band_frac,
        static_edge_max=static_edge_max,
        static_row_peak_max=static_row_peak_max,
        check_luma_floor=check_luma_floor,
        mean_yavg_min=mean_yavg_min,
        min_yavg_min=min_yavg_min,
        contrast_min=contrast_min,
        contact_strip_out=contact_strip_out,
        uncropped=eff_uncropped,
    )


def find_clean_vertical_crop(
    path: str | Path,
    *,
    offsets: tuple[float, ...] = (0.2, 0.35, 0.5, 0.65, 0.8),
    base_broll_pos: str = "50% 35%",
    bottom_band_frac: float = 0.28,
    static_edge_max: float = 0.045,
    static_row_peak_max: float = 0.18,
    check_luma_floor: bool = False,
    contact_strip_out: str | Path | None = None,
) -> dict[str, Any]:
    """Search 9:16 cover-crop offsets only when broll.allow_cropping=true; refuses center-crop otherwise."""
    if not _broll_defaults()["allow_cropping"]:
        return {
            "ok": False,
            "codes": ["cropped_or_nonstandard_aspect"],
            "reasons": [
                "cropped_or_nonstandard_aspect: B-roll cropping is disabled (broll.allow_cropping=false); "
                "pick a cleaner uncropped span instead of searching 9:16 cover-crop offsets"
            ],
        }
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "reasons": [f"missing media file: {p}"]}
    try:
        frames = _sample_rgb_frames(p, max_samples=3)
    except Exception as e:
        return {"ok": False, "reasons": [f"unreadable media: {e}"]}
    if not frames:
        return {"ok": False, "reasons": ["no frames decoded"]}

    h, w = frames[0].shape[:2]
    base_px, base_py = _parse_pos_pct(base_broll_pos)
    axis = "x" if (w / float(max(1, h))) > (9.0 / 16.0) else "y"
    candidates: list[dict[str, Any]] = []
    for raw_off in offsets:
        off = max(0.0, min(1.0, float(raw_off)))
        pos = (
            f"{int(round(off * 100))}% {int(round(base_py * 100))}%"
            if axis == "x"
            else f"{int(round(base_px * 100))}% {int(round(off * 100))}%"
        )
        res = _score_vertical_crop_hud_frames(
            frames,
            broll_pos=pos,
            bottom_band_frac=bottom_band_frac,
            static_edge_max=static_edge_max,
            static_row_peak_max=static_row_peak_max,
            check_luma_floor=check_luma_floor,
            contact_strip_out=None,
        )
        candidates.append({"offset": round(off, 3), **res})

    best = min(
        candidates,
        key=lambda c: (not c["ok"], c["row_peak"], c["static_edge_share"], abs(c["offset"] - 0.5)),
    )
    if contact_strip_out is not None:
        _score_vertical_crop_hud_frames(
            frames,
            broll_pos=best["broll_pos"],
            bottom_band_frac=bottom_band_frac,
            static_edge_max=static_edge_max,
            static_row_peak_max=static_row_peak_max,
            contact_strip_out=contact_strip_out,
        )
    return {
        "ok": bool(best["ok"]),
        "axis": axis,
        "best_broll_pos": best["broll_pos"],
        "best": best,
        "candidates": candidates,
    }


def _probe_video_stream(path: str | Path) -> tuple[int, int, float, float]:
    p = Path(path)
    if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        with Image.open(p) as im:
            return im.width, im.height, 0.0, 0.0
    info = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,avg_frame_rate,r_frame_rate",
             "-show_entries", "format=duration",
             "-of", "json", str(p)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=30,
        ).stdout
    )
    st = info["streams"][0]
    w, h = int(st["width"]), int(st["height"])
    dur = float((info.get("format") or {}).get("duration") or 0.0)
    fps_raw = st.get("avg_frame_rate") or st.get("r_frame_rate") or "30/1"
    if fps_raw in ("0/0", "0/1", "N/A"):
        fps_raw = st.get("r_frame_rate") or "30/1"
    num, _, den = str(fps_raw).partition("/")
    fps = float(num) / max(1.0, float(den or 1.0))
    return w, h, fps, dur


def _parse_wh(raw: str) -> tuple[int, int]:
    parts = str(raw).lower().strip().split("x")
    if len(parts) != 2:
        raise ValueError(f"Expected WxH dimensions, got {raw!r}")
    w, h = int(parts[0]), int(parts[1])
    if w <= 0 or h <= 0:
        raise ValueError(f"Dimensions must be > 0, got {raw!r}")
    return w, h


def check_broll_freeze(
    path: str | Path,
    *,
    max_freeze_span_s: float | None = None,
    max_frozen_pct: float | None = None,
    noise_tol: float | None = None,
    src_in: float = 0.0,
    duration_s: float | None = None,
) -> dict[str, Any]:
    """Detect frozen/static spans in motion B-roll clips (rejects span > 0.35s or frozen share > 20%)."""
    defs = _broll_defaults()
    span_lim = defs["max_freeze_span_s"] if max_freeze_span_s is None else float(max_freeze_span_s)
    pct_lim = defs["max_frozen_pct"] if max_frozen_pct is None else float(max_frozen_pct)
    tol = defs["freeze_noise_tol"] if noise_tol is None else float(noise_tol)

    p = Path(path)
    if not p.is_file():
        return {"ok": False, "reasons": [f"missing media file: {p}"]}
    try:
        w, h, fps, dur = _probe_video_stream(p)
    except Exception as exc:
        return {"ok": False, "reasons": [f"unreadable media: {exc}"]}
    if fps <= 0.0:
        return {
            "ok": False,
            "frames_checked": 1,
            "max_freeze_span_s": 0.0,
            "frozen_pct": 100.0,
            "freeze_spans": [],
            "reasons": ["motion B-roll check failed: still image has no temporal motion"],
        }

    sw = min(160, w) if w >= 4 else w
    sw = max(2, sw - (sw % 2)) if sw >= 2 else w
    sh = max(2, int(round(h * (sw / float(max(1, w))))))
    sh = sh - (sh % 2) if sh >= 2 else h
    cmd = [*_nice_prefix(), "ffmpeg", "-nostdin", "-v", "error", "-threads", "2", "-filter_threads", "2"]
    if src_in > 0.0:
        cmd += ["-ss", f"{float(src_in):.3f}"]
    if duration_s is not None and duration_s > 0.0:
        cmd += ["-t", f"{float(duration_s):.3f}"]
    cmd += [
        "-i", str(p),
        "-vf", f"scale={sw}:{sh}:flags=area",
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    fb = sw * sh
    frames: list[np.ndarray] = []
    try:
        assert proc.stdout is not None
        while True:
            buf = proc.stdout.read(fb)
            if len(buf) < fb:
                break
            frames.append(np.frombuffer(buf, dtype=np.uint8).reshape(sh, sw).astype(np.float32))
    finally:
        if proc.stdout:
            proc.stdout.close()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

    if len(frames) < 2:
        return {
            "ok": False,
            "frames_checked": len(frames),
            "max_freeze_span_s": round(dur, 3),
            "frozen_pct": 100.0,
            "freeze_spans": [],
            "reasons": [f"motion B-roll has too few decoded frames ({len(frames)})"],
        }

    dt = 1.0 / max(1e-3, fps)
    mads = [float(np.mean(np.abs(frames[i + 1] - frames[i]))) / 255.0 for i in range(len(frames) - 1)]

    freeze_spans: list[dict[str, float]] = []
    run_start: int | None = None
    total_frozen_pairs = 0
    max_run_pairs = 0
    for i, val in enumerate(mads):
        if val <= tol:
            total_frozen_pairs += 1
            if run_start is None:
                run_start = i
        else:
            if run_start is not None:
                k = i - run_start
                max_run_pairs = max(max_run_pairs, k)
                freeze_spans.append({
                    "t0": round(run_start * dt, 3),
                    "t1": round(i * dt, 3),
                    "duration_s": round(k * dt, 3),
                })
                run_start = None
    if run_start is not None:
        k = len(mads) - run_start
        max_run_pairs = max(max_run_pairs, k)
        freeze_spans.append({
            "t0": round(run_start * dt, 3),
            "t1": round(len(mads) * dt, 3),
            "duration_s": round(k * dt, 3),
        })

    max_span_obs = max_run_pairs * dt
    frozen_pct = 100.0 * total_frozen_pairs / float(max(1, len(mads)))
    reasons: list[str] = []
    if max_span_obs > span_lim + 1e-6:
        reasons.append(f"frozen B-roll span {max_span_obs:.3f}s > {span_lim:.3f}s limit")
    if frozen_pct > pct_lim + 1e-6:
        reasons.append(f"frozen B-roll share {frozen_pct:.1f}% > {pct_lim:.1f}% limit")
    return {
        "ok": not reasons,
        "frames_checked": len(frames),
        "fps": round(fps, 3),
        "duration_s": round(dur, 3),
        "max_freeze_span_s": round(max_span_obs, 3),
        "frozen_pct": round(frozen_pct, 2),
        "freeze_spans": freeze_spans,
        "reasons": reasons,
    }


def check_broll_quality(
    path: str | Path,
    *,
    min_height_px: int | None = None,
    min_width_16_9_px: int | None = None,
    min_width_4_3_px: int | None = None,
    min_fps: float | None = None,
    allow_cropping: bool | None = None,
    source_size: tuple[int, int] | None = None,
    crop_size: tuple[int, int] | None = None,
    min_bitrate_bps: int = 200_000,
) -> dict[str, Any]:
    """Enforce >= 720p B-roll quality standard (1080p preferred), >= 24 fps, and uncropped framing."""
    defs = _broll_defaults()
    mh = defs["min_height_px"] if min_height_px is None else int(min_height_px)
    mw16 = defs["min_width_16_9_px"] if min_width_16_9_px is None else int(min_width_16_9_px)
    mw43 = defs["min_width_4_3_px"] if min_width_4_3_px is None else int(min_width_4_3_px)
    mfps = defs["min_fps"] if min_fps is None else float(min_fps)
    can_crop = defs["allow_cropping"] if allow_cropping is None else bool(allow_cropping)

    p = Path(path)
    if not p.is_file():
        return {"ok": False, "reasons": [f"missing media file: {p}"]}
    try:
        info = json.loads(
            subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height,avg_frame_rate,r_frame_rate,bit_rate,codec_name",
                 "-show_entries", "format=duration,bit_rate",
                 "-of", "json", str(p)],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=30,
            ).stdout
        )
        st = (info.get("streams") or [{}])[0]
        w, h = int(st["width"]), int(st["height"])
        dur = float((info.get("format") or {}).get("duration") or 0.0)
        fps_raw = st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1"
        if fps_raw in ("0/0", "0/1", "N/A"):
            fps_raw = st.get("r_frame_rate") or "0/1"
        num, _, den = str(fps_raw).partition("/")
        fps = float(num) / max(1.0, float(den or 1.0)) if num.isdigit() else 0.0
        raw_br = st.get("bit_rate") or (info.get("format") or {}).get("bit_rate")
        bps = int(raw_br) if (raw_br and str(raw_br).isdigit()) else (int(p.stat().st_size * 8 / dur) if dur > 0 else 0)
    except Exception as exc:
        return {"ok": False, "reasons": [f"unreadable media: {exc}"]}

    reasons: list[str] = []
    ar = w / float(max(1, h))
    if h < mh:
        reasons.append(f"B-roll resolution {w}x{h} below 720p minimum height ({h} < {mh})")
    if not can_crop and ar < 1.28:
        reasons.append(f"B-roll {w}x{h} (aspect {ar:.2f}) appears cropped/non-standard (< 4:3); uncropped >= 720p required")
    elif ar >= 1.6 and w < mw16:
        reasons.append(f"16:9 B-roll width {w}px < minimum {mw16}px ({w}x{h})")
    elif 1.28 <= ar < 1.6 and w < mw43:
        reasons.append(f"4:3 B-roll width {w}px < minimum {mw43}px ({w}x{h})")
    if fps > 0 and fps + 0.1 < mfps:
        reasons.append(f"B-roll fps {fps:.2f} < minimum {mfps:.1f}")
    if not can_crop and source_size is not None and crop_size is not None:
        if tuple(crop_size) != tuple(source_size):
            reasons.append(f"B-roll cropping banned (crop_size={crop_size} != source_size={source_size})")
    if dur >= 0.5 and 0 < bps < int(min_bitrate_bps) and st.get("codec_name", "") != "ffv1":
        reasons.append(f"B-roll bitrate {bps} bps < minimum {int(min_bitrate_bps)} bps (over-compressed)")

    return {
        "ok": not reasons,
        "width": w,
        "height": h,
        "fps": round(fps, 3),
        "aspect": round(ar, 3),
        "bitrate_bps": bps,
        "allow_cropping": can_crop,
        "reasons": reasons,
    }


def check_split_panel_geometry(
    path: str | Path,
    *,
    panel_w: int | None = None,
    panel_h: int | None = None,
    split_bottom_px: int | None = None,
    max_crop_zoom: float | None = None,
    source_size: tuple[int, int] | None = None,
    crop_size: tuple[int, int] | None = None,
    bottom_safe_frac: float = 0.22,
    min_upper_activity_share: float = 0.35,
) -> dict[str, Any]:
    """Verify B-roll uncropped >= 720p quality & active framing above bottom UI/caption zone (or legacy split-panel when allow_cropping=True)."""
    defs = _broll_defaults()
    pw = defs["short_width"] if panel_w is None else int(panel_w)
    if panel_h is None:
        sb = defs["split_panel_default_bottom_px"] if split_bottom_px is None else int(split_bottom_px)
        ph = defs["short_height"] - sb
    else:
        ph = int(panel_h)
    zoom_lim = defs["max_crop_zoom"] if max_crop_zoom is None else float(max_crop_zoom)

    p = Path(path)
    if not p.is_file():
        return {"ok": False, "reasons": [f"missing media file: {p}"]}
    try:
        w, h, _, _ = _probe_video_stream(p)
        frames = _sample_rgb_frames(p, max_samples=3)
    except Exception as exc:
        return {"ok": False, "reasons": [f"unreadable media: {exc}"]}
    if not frames:
        return {"ok": False, "reasons": ["no frames decoded"]}

    reasons: list[str] = []
    if not defs["allow_cropping"]:
        qrep = check_broll_quality(p, source_size=source_size, crop_size=crop_size)
        reasons.extend(qrep.get("reasons") or [])
        effective_zoom = 1.0
        if source_size is not None and crop_size is not None:
            sw, sh = int(source_size[0]), int(source_size[1])
            cw_eff, ch_eff = int(crop_size[0]), int(crop_size[1])
            effective_zoom = max(sw / float(max(1, cw_eff)), sh / float(max(1, ch_eff)))
    else:
        if (w, h) != (pw, ph):
            reasons.append(
                f"split-panel size {w}x{h} != expected container {pw}x{ph} (causes objectFit:cover clipping/shift)"
            )
        cover_scale = max(pw / float(max(1, w)), ph / float(max(1, h)))
        vis_w = pw / cover_scale
        vis_h = ph / cover_scale
        aspect_zoom = max(w / max(1e-6, vis_w), h / max(1e-6, vis_h), pw / float(max(1, w)), ph / float(max(1, h)))
        effective_zoom = aspect_zoom
        if source_size is not None:
            sw, sh = int(source_size[0]), int(source_size[1])
            cw_eff, ch_eff = crop_size if crop_size is not None else (w, h)
            src_zoom = max(sw / float(max(1, cw_eff)), sh / float(max(1, ch_eff)))
            effective_zoom = max(effective_zoom, src_zoom)
        if effective_zoom > zoom_lim + 1e-6:
            reasons.append(
                f"effective B-roll crop-zoom {effective_zoom:.2f}x > {zoom_lim:.2f}x cap"
            )

    grays = [
        0.2126 * fr[..., 0].astype(np.float32) + 0.7152 * fr[..., 1].astype(np.float32) + 0.0722 * fr[..., 2].astype(np.float32)
        for fr in frames
    ]
    fh, fw = grays[0].shape
    y_safe = max(1, min(fh - 1, int(round(fh * (1.0 - bottom_safe_frac)))))
    upper_shares: list[float] = []
    for g in grays:
        gx = np.abs(np.diff(g, axis=1, prepend=g[:, :1]))
        gy = np.abs(np.diff(g, axis=0, prepend=g[:1, :]))
        edge = np.hypot(gx, gy)
        tot = float(edge.sum())
        if tot > 1e-3:
            upper_shares.append(float(edge[:y_safe, :].sum()) / tot)
    upper_share = float(np.mean(upper_shares)) if upper_shares else 0.0
    if upper_share < min_upper_activity_share:
        reasons.append(
            f"active gameplay detail sits too low ({upper_share:.2f} < {min_upper_activity_share:.2f} in upper zone above bottom UI/caption band)"
        )

    bot_bands = [g[y_safe:, :] for g in grays]
    bot_edge, bot_row_peak = _band_hud_scores(bot_bands)
    if bot_edge > 0.045 or bot_row_peak > 0.18:
        reasons.append(
            f"persistent bottom-{int(round(bottom_safe_frac * 100))}% HUD/chrome detected in split panel "
            f"(static_edge={bot_edge:.3f}, row_peak={bot_row_peak:.3f})"
        )

    return {
        "ok": not reasons,
        "width": w,
        "height": h,
        "expected_panel": [pw, ph],
        "effective_zoom": round(effective_zoom, 3),
        "max_crop_zoom": zoom_lim,
        "upper_activity_share": round(upper_share, 3),
        "bottom_static_edge_share": round(bot_edge, 4),
        "bottom_row_peak": round(bot_row_peak, 4),
        "reasons": reasons,
    }


def check_window_length(
    duration_s: float,
    *,
    beat_duration_s: float | None = None,
    max_clip_s: float | None = None,
) -> dict[str, Any]:
    """Enforce fair-use B-roll window cap (<= house broll.max_clip_s) and optional beat duration match."""
    cap = _broll_defaults()["max_clip_s"] if max_clip_s is None else float(max_clip_s)
    reasons: list[str] = []
    codes: list[str] = []
    try:
        dur = float(duration_s)
    except (TypeError, ValueError):
        return {
            "ok": False,
            "duration_s": None,
            "beat_duration_s": beat_duration_s,
            "max_clip_s": cap,
            "codes": ["window_invalid"],
            "reasons": [f"window_invalid: non-numeric duration {duration_s!r}"],
        }
    if not math.isfinite(dur) or dur <= 0.0:
        codes.append("window_invalid")
        reasons.append(f"window_invalid: candidate window duration {dur!r}s must be positive and finite")
    elif dur > cap + 1e-6:
        codes.append("window_too_long")
        reasons.append(f"window_too_long: candidate window {dur:.3f}s > fair-use cap {cap:.3f}s (broll.max_clip_s)")

    beat_val: float | None = None
    if beat_duration_s is not None:
        try:
            beat_val = float(beat_duration_s)
        except (TypeError, ValueError):
            codes.append("beat_too_long")
            reasons.append(f"beat_too_long: non-numeric beat_duration_s {beat_duration_s!r}")
        else:
            if not math.isfinite(beat_val) or beat_val <= 0.0:
                codes.append("beat_too_long")
                reasons.append(f"beat_too_long: beat_duration_s {beat_val!r}s must be positive and finite")
            else:
                if beat_val > cap + 1e-6:
                    codes.append("beat_too_long")
                    reasons.append(f"beat_too_long: beat duration {beat_val:.3f}s > fair-use cap {cap:.3f}s (broll.max_clip_s)")
                if math.isfinite(dur) and dur > 0.0 and dur + 1e-6 < beat_val:
                    codes.append("window_shorter_than_beat")
                    reasons.append(f"window_shorter_than_beat: candidate window {dur:.3f}s < beat duration {beat_val:.3f}s")
    return {
        "ok": not reasons,
        "duration_s": round(dur, 4) if math.isfinite(dur) else None,
        "beat_duration_s": round(beat_val, 4) if (beat_val is not None and math.isfinite(beat_val)) else None,
        "max_clip_s": cap,
        "codes": codes,
        "reasons": reasons,
    }


def check_scene_cuts(
    path: str | Path,
    *,
    src_in: float = 0.0,
    duration_s: float | None = None,
    diff_thr: float = 0.25,
    max_cuts: int = 0,
) -> dict[str, Any]:
    """Detect internal hard scene cuts inside a candidate B-roll window via low-res RGB MAD."""
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "codes": ["missing_media"], "reasons": [f"missing_media: {p}"]}
    if p.suffix.lower() in IMAGE_EXTS:
        return {"ok": True, "frames_checked": 1, "cut_count": 0, "cut_times_s": [], "max_frame_diff": 0.0, "codes": [], "reasons": []}
    try:
        w, h, fps, _ = _probe_video_stream(p)
    except Exception as exc:
        return {"ok": False, "codes": ["unreadable_media"], "reasons": [f"unreadable_media: {exc}"]}
    if fps <= 0.0:
        return {"ok": False, "frames_checked": 0, "cut_count": 0, "cut_times_s": [], "max_frame_diff": 0.0, "codes": ["unreadable_media"], "reasons": [f"unreadable_media: invalid fps {fps}"]}

    sw = min(96, max(16, w))
    sw = max(2, sw - (sw % 2))
    sh = max(2, int(round(h * (sw / float(max(1, w))))))
    sh = sh - (sh % 2)
    cmd = [*_nice_prefix(), "ffmpeg", "-nostdin", "-v", "error", "-threads", "2", "-filter_threads", "2"]
    if src_in > 0.0:
        cmd += ["-ss", f"{float(src_in):.3f}"]
    if duration_s is not None and duration_s > 0.0:
        cmd += ["-t", f"{float(duration_s):.3f}"]
    cmd += [
        "-i", str(p),
        "-vf", f"scale={sw}:{sh}:flags=area",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    fb = sw * sh * 3
    prev: np.ndarray | None = None
    idx = 0
    max_diff = 0.0
    cut_times: list[float] = []
    dt_s = 1.0 / max(1e-3, fps)
    try:
        assert proc.stdout is not None
        while True:
            buf = proc.stdout.read(fb)
            if len(buf) < fb:
                break
            cur = np.frombuffer(buf, dtype=np.uint8).reshape(sh, sw, 3).astype(np.float32)
            if prev is not None:
                mad = float(np.mean(np.abs(cur - prev))) / 255.0
                if mad > max_diff:
                    max_diff = mad
                if mad >= float(diff_thr):
                    cut_times.append(round(src_in + idx * dt_s, 3))
            prev = cur
            idx += 1
    finally:
        if proc.stdout:
            proc.stdout.close()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

    codes: list[str] = []
    reasons: list[str] = []
    if idx == 0:
        codes.append("unreadable_media")
        reasons.append(f"unreadable_media: decoded 0 frames from {p}")
    elif len(cut_times) > int(max_cuts):
        codes.append("internal_scene_cut")
        reasons.append(
            f"internal_scene_cut: detected {len(cut_times)} hard scene cut(s) at {cut_times[:5]} "
            f"(max_diff={max_diff:.3f} >= {diff_thr:.2f})"
        )
    return {
        "ok": not reasons,
        "frames_checked": idx,
        "cut_count": len(cut_times),
        "cut_times_s": cut_times,
        "max_frame_diff": round(max_diff, 4),
        "codes": codes,
        "reasons": reasons,
    }


def candidate_key(
    *,
    source_url: str = "",
    path: str | Path = "",
    src_in: float = 0.0,
    duration_s: float | None = None,
) -> str:
    """Stable identifier for a sourced candidate window in rejected_candidates.json."""
    base = source_url.strip() if source_url and source_url.strip() else str(Path(path).resolve()) if path else ""
    dur_part = f"{float(duration_s):.3f}" if duration_s is not None else "*"
    return f"{base}@{max(0.0, float(src_in)):.3f}+{dur_part}"


def load_rejected_candidates(log_path: str | Path) -> list[dict[str, Any]]:
    p = Path(log_path)
    if not p.is_file():
        return []
    raw = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return [r for r in raw if isinstance(r, dict)]
    if isinstance(raw, dict) and isinstance(raw.get("rejected"), list):
        return [r for r in raw["rejected"] if isinstance(r, dict)]
    return []


def load_rejected_keys(log_path: str | Path) -> set[str]:
    return {str(r["candidate_key"]) for r in load_rejected_candidates(log_path) if r.get("candidate_key")}


def record_rejected_candidate(log_path: str | Path, entry: dict[str, Any]) -> Path:
    """Persist rejected candidate with named reasons atomically so subsequent rounds never re-pick it."""
    p = Path(log_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rows = load_rejected_candidates(p)
    ckey = str(entry.get("candidate_key") or candidate_key(
        source_url=str(entry.get("source_url", "")),
        path=str(entry.get("path", "")),
        src_in=float(entry.get("src_in", 0.0) or 0.0),
        duration_s=entry.get("duration_s"),
    ))
    record = {
        "candidate_key": ckey,
        "source_url": str(entry.get("source_url", "")),
        "path": str(entry.get("path", "")),
        "adapter": str(entry.get("adapter", "")),
        "src_in": float(entry.get("src_in", 0.0) or 0.0),
        "duration_s": entry.get("duration_s"),
        "codes": list(entry.get("codes") or []),
        "reasons": list(entry.get("reasons") or []),
        "rejected_at": str(entry.get("rejected_at") or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
    }
    if not any(r.get("candidate_key") == ckey for r in rows):
        rows.append(record)
    payload = json.dumps({"schema": "vp-broll-rejected/v1", "rejected": rows}, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), prefix=f".{p.name}.", suffix=".tmp")
    os.close(fd)
    tmp_p = Path(tmp_name)
    try:
        tmp_p.write_text(payload, encoding="utf-8")
        os.replace(tmp_p, p)
    finally:
        tmp_p.unlink(missing_ok=True)
    return p


def _classify_reason_code(reason: str) -> str:
    low = reason.lower()
    for prefix in (
        "missing_media", "unreadable_media", "window_invalid", "window_too_long",
        "beat_too_long", "window_shorter_than_beat", "cropped_or_nonstandard_aspect",
        "below_min_resolution", "below_min_fps", "low_bitrate", "watermark_corner",
        "watermark_diagonal", "watermark_logo_template", "hud_or_subtitle_bar",
        "luma_below_floor", "static_or_frozen", "internal_scene_cut",
    ):
        if low.startswith(prefix):
            return prefix
    if "corner watermark" in low:
        return "watermark_corner"
    if "diagonal stock watermark" in low:
        return "watermark_diagonal"
    if "logo template" in low:
        return "watermark_logo_template"
    if "hud/prompt" in low or "hud/bar" in low or "hud/chrome" in low or "subtitle" in low:
        return "hud_or_subtitle_bar"
    if "yavg" in low or "luma" in low or "dark frame" in low:
        return "luma_below_floor"
    if "frozen" in low or "still image has no temporal motion" in low or "too few decoded frames" in low:
        return "static_or_frozen"
    if "cropped" in low or "aspect" in low:
        return "cropped_or_nonstandard_aspect"
    if "below 720p" in low or "width" in low:
        return "below_min_resolution"
    if "fps" in low:
        return "below_min_fps"
    if "bitrate" in low:
        return "low_bitrate"
    if "scene cut" in low:
        return "internal_scene_cut"
    if "missing media" in low:
        return "missing_media"
    if "unreadable" in low:
        return "unreadable_media"
    return "precheck_failed"


def precheck_broll_candidate(
    path: str | Path,
    *,
    src_in: float = 0.0,
    duration_s: float = 3.0,
    beat_duration_s: float | None = None,
    source_url: str = "",
    adapter: str = "",
    allow_cropping: bool | None = None,
    min_yavg: float = DEFAULT_DARK_LUMA_MIN,
    require_motion: bool = True,
    enforce_resolution: bool = True,
    max_scene_cuts: int = 0,
    check_hud: bool = True,
    check_watermarks: bool = True,
    extra_logo_templates: list[np.ndarray] | None = None,
    rejected_log_path: str | Path | None = None,
    source_size: tuple[int, int] | None = None,
    crop_size: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Run full sourcing-time B-roll pre-check before conform/long-span download."""
    defs = _broll_defaults()
    can_crop = defs["allow_cropping"] if allow_cropping is None else bool(allow_cropping)
    p = Path(path)
    reasons: list[str] = []
    codes: list[str] = []
    checks: dict[str, Any] = {}

    def _add(chk_name: str, res: dict[str, Any]) -> None:
        checks[chk_name] = res
        for c in res.get("codes") or []:
            if c not in codes:
                codes.append(c)
        for r in res.get("reasons") or []:
            code = _classify_reason_code(r)
            if code not in codes:
                codes.append(code)
            reasons.append(r if r.startswith(f"{code}:") else f"{code}: {r}")

    win_res = check_window_length(duration_s, beat_duration_s=beat_duration_s, max_clip_s=defs["max_clip_s"])
    _add("window", win_res)

    if not p.is_file():
        _add("media", {"ok": False, "codes": ["missing_media"], "reasons": [f"missing_media: {p}"]})
    else:
        is_img = p.suffix.lower() in IMAGE_EXTS
        if enforce_resolution or (not is_img):
            q_res = check_broll_quality(
                p,
                allow_cropping=can_crop,
                source_size=source_size,
                crop_size=crop_size,
            )
            _add("quality", q_res)
        elif not can_crop:
            try:
                w, h, _, _ = _probe_video_stream(p)
                ar = w / float(max(1, h))
                if ar < 1.28:
                    _add("quality", {
                        "ok": False,
                        "width": w,
                        "height": h,
                        "aspect": round(ar, 3),
                        "codes": ["cropped_or_nonstandard_aspect"],
                        "reasons": [f"cropped_or_nonstandard_aspect: {w}x{h} (aspect {ar:.2f} < 4:3)"],
                    })
                else:
                    checks["quality"] = {"ok": True, "width": w, "height": h, "aspect": round(ar, 3), "reasons": []}
            except Exception as exc:
                _add("quality", {"ok": False, "codes": ["unreadable_media"], "reasons": [f"unreadable_media: {exc}"]})

        if check_watermarks:
            wm_res = check_frame_clean(
                p,
                extra_logo_templates=extra_logo_templates,
                src_in=src_in,
                duration_s=duration_s,
            )
            _add("watermark", wm_res)

        if check_hud:
            hud_res = check_vertical_crop_hud(
                p,
                uncropped=not can_crop,
                check_luma_floor=False,
                src_in=src_in,
                duration_s=duration_s,
            )
            _add("hud", hud_res)
            if "mean_YAVG" in hud_res:
                mean_y = float(hud_res["mean_YAVG"])
                luma_ok = mean_y >= float(min_yavg)
                luma_res: dict[str, Any] = {
                    "ok": luma_ok,
                    "mean_YAVG": mean_y,
                    "min_yavg_floor": float(min_yavg),
                    "reasons": [] if luma_ok else [
                        f"luma_below_floor: mean_YAVG={mean_y:.1f} < {float(min_yavg):.1f}; "
                        f"apply LGPL-2.1+ lift {LUMA_LIFT_FILTER} or pick a brighter span"
                    ],
                }
                if mean_y < DEFAULT_LUMA_LIFT_WARN:
                    luma_res["recommended_luma_lift_filter"] = LUMA_LIFT_FILTER
                _add("luma", luma_res)

        if require_motion:
            frz_res = check_broll_freeze(p, src_in=src_in, duration_s=duration_s)
            _add("motion", frz_res)

        if not is_img:
            cut_res = check_scene_cuts(p, src_in=src_in, duration_s=duration_s, max_cuts=max_scene_cuts)
            _add("scene_cuts", cut_res)

    ok = not reasons
    ckey = candidate_key(source_url=source_url, path=p, src_in=src_in, duration_s=duration_s)
    result: dict[str, Any] = {
        "ok": ok,
        "candidate_key": ckey,
        "path": str(p),
        "source_url": source_url,
        "src_in": float(src_in),
        "duration_s": float(duration_s),
        "beat_duration_s": beat_duration_s,
        "allow_cropping": can_crop,
        "codes": codes,
        "reasons": reasons,
        "checks": checks,
    }
    if (not ok) and rejected_log_path is not None:
        log_p = record_rejected_candidate(
            rejected_log_path,
            {
                "candidate_key": ckey,
                "source_url": source_url,
                "path": str(p),
                "adapter": adapter,
                "src_in": src_in,
                "duration_s": duration_s,
                "codes": codes,
                "reasons": reasons,
            },
        )
        result["rejected_log"] = str(log_p)
    return result


def _run_cli_for_media(media_path: str, args: Any, strip_path: str | None) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    if args.precheck:
        src_wh = _parse_wh(args.source_size) if args.source_size else None
        crop_wh = _parse_wh(args.crop_size) if args.crop_size else None
        dur_val = float(args.duration) if args.duration is not None else _broll_defaults()["max_clip_s"]
        return precheck_broll_candidate(
            media_path,
            src_in=float(args.src_in or 0.0),
            duration_s=dur_val,
            beat_duration_s=args.beat_duration,
            rejected_log_path=args.rejected_log,
            source_size=src_wh,
            crop_size=crop_wh,
        )
    if args.find_clean_crop:
        results.append(
            find_clean_vertical_crop(
                media_path,
                base_broll_pos=args.broll_pos,
                check_luma_floor=args.check_luma,
                contact_strip_out=strip_path,
            )
        )
    elif args.uncropped_hud or args.vertical_crop_hud or args.check_luma:
        uncropped_mode = bool(args.uncropped_hud or (args.check_luma and not args.vertical_crop_hud))
        results.append(
            check_vertical_crop_hud(
                media_path,
                broll_pos=args.broll_pos,
                check_luma_floor=args.check_luma,
                contact_strip_out=strip_path,
                uncropped=uncropped_mode,
            )
        )
    if args.check_freeze:
        results.append(
            check_broll_freeze(
                media_path,
                max_freeze_span_s=args.max_freeze_span,
                max_frozen_pct=args.max_frozen_pct,
            )
        )
    if args.check_quality:
        src_wh = _parse_wh(args.source_size) if args.source_size else None
        crop_wh = _parse_wh(args.crop_size) if args.crop_size else None
        results.append(check_broll_quality(media_path, source_size=src_wh, crop_size=crop_wh))
    if args.split_panel or args.split_bottom is not None or (args.source_size and not args.check_quality):
        pw, ph = _parse_wh(args.split_panel) if args.split_panel else (None, None)
        src_wh = _parse_wh(args.source_size) if args.source_size else None
        crop_wh = _parse_wh(args.crop_size) if args.crop_size else None
        results.append(
            check_split_panel_geometry(
                media_path,
                panel_w=pw,
                panel_h=ph,
                split_bottom_px=args.split_bottom,
                max_crop_zoom=args.max_crop_zoom,
                source_size=src_wh,
                crop_size=crop_wh,
            )
        )
    if not results:
        return check_frame_clean(media_path)

    merged: dict[str, Any] = {}
    all_reasons: list[str] = []
    for res in results:
        for k, v in res.items():
            if k not in ("ok", "reasons"):
                merged[k] = v
        all_reasons.extend(res.get("reasons") or [])
    merged["ok"] = all(bool(r.get("ok")) for r in results)
    merged["reasons"] = all_reasons
    return merged


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    ap = argparse.ArgumentParser(description="B-roll frame hygiene, freeze detection, split-panel geometry & 9:16 HUD check")
    ap.add_argument("media", nargs="+", help="One or more media paths to inspect")
    ap.add_argument("--precheck", action="store_true", help="Run full sourcing-time B-roll pre-check (aspect, motion, luma>=32, HUD, watermark, scene cuts, <=3.0s window)")
    ap.add_argument("--src-in", type=float, default=0.0, help="Candidate window start offset in seconds")
    ap.add_argument("--duration", type=float, default=None, help="Candidate window length in seconds (<= broll.max_clip_s)")
    ap.add_argument("--beat-duration", type=float, default=None, help="Target beat duration in seconds (<= broll.max_clip_s)")
    ap.add_argument("--rejected-log", default=None, help="Persist rejected candidates JSON log so subsequent rounds skip them")
    ap.add_argument("--vertical-crop-hud", action="store_true")
    ap.add_argument("--uncropped-hud", action="store_true", help="Inspect full uncropped frame for persistent HUD bars and luma floor")
    ap.add_argument("--find-clean-crop", action="store_true")
    ap.add_argument("--check-luma", action="store_true", help="Enforce split-panel luma/contrast floor (mean>=45, min>=38, p90-p10>=28)")
    ap.add_argument("--check-freeze", action="store_true", help="Reject motion B-roll clips with freeze span > house max or frozen share > house max")
    ap.add_argument("--check-quality", action="store_true", help="Enforce >= 720p B-roll floor, >= 24 fps, and uncropped framing")
    ap.add_argument("--split-panel", default=None, help="Enforce exact split-panel container WxH (e.g. 1080x860)")
    ap.add_argument("--split-bottom", type=int, default=None, help="Compute split-panel height as short_height - split_bottom (e.g. 1060 -> 1080x860)")
    ap.add_argument("--source-size", default=None, help="Original source WxH before cropping to enforce <= 1.8x crop-zoom cap")
    ap.add_argument("--crop-size", default=None, help="Pre-scale crop WxH taken from --source-size (defaults to clip size)")
    ap.add_argument("--max-freeze-span", type=float, default=None, help="Override house broll.max_freeze_span_s")
    ap.add_argument("--max-frozen-pct", type=float, default=None, help="Override house broll.max_frozen_pct")
    ap.add_argument("--max-crop-zoom", type=float, default=None, help="Override house broll.max_crop_zoom")
    ap.add_argument("--broll-pos", default="50% 35%")
    ap.add_argument("--contact-strip", default=None)
    ap.add_argument("--json", action="store_true", help="Emit compact JSON report")
    args = ap.parse_args(argv)

    results: list[dict[str, Any]] = []
    for idx, media_path in enumerate(args.media):
        strip_path = args.contact_strip
        if strip_path and len(args.media) > 1:
            sp = Path(strip_path)
            strip_path = str(sp.with_name(f"{sp.stem}_{idx}{sp.suffix}"))
        results.append(_run_cli_for_media(media_path, args, strip_path))

    if len(results) == 1:
        out: dict[str, Any] = results[0]
    else:
        out = {
            "ok": all(bool(r.get("ok")) for r in results),
            "count": len(results),
            "failed": [str(m) for m, r in zip(args.media, results) if not r.get("ok")],
            "results": [{"path": str(m), **r} for m, r in zip(args.media, results)],
        }
    print(json.dumps(out, separators=(",", ":")) if args.json else json.dumps(out, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    import sys

    sys.exit(main())
