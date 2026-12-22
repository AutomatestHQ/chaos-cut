#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Acceptance & QA Gate for Selfie-Cam Speaker Restoration (skills/selfie-cam-restore).

Reads native yuv444p planes directly from FFmpeg (matching skinhue.py and vqmetrics.py with zero BT.601 drift),
enforces SPDX firewall & camera-original check, verifies house thresholds (shared/house-standards.json) plus
identity/detail lock invariants (character_detail_retention >= 0.92, face_identity_ssim_vs_lanczos >= 0.97),
and emits timestamp-aligned 2x side-by-side diagnostic crops (+ optional matte & VP9 transcode sim).
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/video-qa-gate/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/video-matting-flicker-free/scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import house_standards  # noqa: E402
import matte_flicker  # noqa: E402
import selfie_cam_restore as scr  # noqa: E402

IDENTITY_SSIM_MIN = 0.97


def compute_ssim_gray(img_a: np.ndarray, img_b: np.ndarray) -> float:
    """Standard Wang et al. 2004 grayscale SSIM (11x11 Gaussian sigma=1.5, L=255)."""
    a = np.asarray(img_a, dtype=np.float32)
    b = np.asarray(img_b, dtype=np.float32)
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    mu_a = cv2.GaussianBlur(a, (11, 11), 1.5)
    mu_b = cv2.GaussianBlur(b, (11, 11), 1.5)
    mu_a2 = mu_a * mu_a
    mu_b2 = mu_b * mu_b
    mu_ab = mu_a * mu_b
    sig_a2 = np.maximum(0.0, cv2.GaussianBlur(a * a, (11, 11), 1.5) - mu_a2)
    sig_b2 = np.maximum(0.0, cv2.GaussianBlur(b * b, (11, 11), 1.5) - mu_b2)
    sig_ab = cv2.GaussianBlur(a * b, (11, 11), 1.5) - mu_ab
    num = (2.0 * mu_ab + c1) * (2.0 * sig_ab + c2)
    den = (mu_a2 + mu_b2 + c1) * (sig_a2 + sig_b2 + c2)
    ssim_map = num / np.maximum(den, 1e-6)
    return float(np.mean(ssim_map))


def _mean_laplacian(img_gray: np.ndarray) -> float:
    return float(np.mean(np.abs(cv2.Laplacian(img_gray.astype(np.float32), cv2.CV_32F))))


def _validate_and_clamp_roi(roi: tuple[int, int, int, int], w: int, h: int, name: str) -> tuple[int, int, int, int]:
    if w < 16 or h < 16:
        raise ValueError(f"Frame dimensions {w}x{h} too small for ROI {name}")
    x, y, rw, rh = roi
    x = max(0, min(w - 16, int(x)))
    y = max(0, min(h - 16, int(y)))
    rw = max(16, min(w - x, int(rw)))
    rh = max(16, min(h - y, int(rh)))
    return x, y, rw, rh


def evaluate_restoration_pair(
    raw_frames: list[np.ndarray],
    res_frames: list[np.ndarray],
    face_roi: tuple[int, int, int, int],
    detail_roi: tuple[int, int, int, int],
    bg_roi: tuple[int, int, int, int] | None = None,
    has_replacement_bg: bool = False,
    input_is_ycrcb: bool = False,
) -> dict[str, Any]:
    """Compute objective restoration & identity-lock metrics across aligned frame pairs.

    When input_is_ycrcb=True, frames are interleaved [Y, Cr, Cb] decoded cleanly via FFmpeg yuv444p
    so measurements match skinhue.py and vqmetrics.py with zero BT.601 conversion drift.
    """
    n = min(len(raw_frames), len(res_frames))
    if n < 2:
        raise ValueError("Need at least 2 aligned frames for restoration QA evaluation")

    fh, fw = res_frames[0].shape[:2]
    rx, ry, rw, rh = _validate_and_clamp_roi(face_roi, fw, fh, "face_roi")
    dx, dy, dw, dh = _validate_and_clamp_roi(detail_roi, fw, fh, "detail_roi")
    bg_clamped = _validate_and_clamp_roi(bg_roi, fw, fh, "bg_roi") if bg_roi is not None else None

    speckles: list[float] = []
    face_ys: list[float] = []
    skin_hues: list[float] = []
    cheek_chroma_sigmas: list[float] = []
    detail_ratios: list[float] = []
    ssims: list[float] = []
    bg_tdiff_hp: list[float] = []
    prev_bg_hp: np.ndarray | None = None

    k_imm = np.array([[1.0, -2.0, 1.0], [-2.0, 4.0, -2.0], [1.0, -2.0, 1.0]], dtype=np.float32)

    def _immerkaer(plane: np.ndarray) -> float:
        ph, pw = plane.shape
        if ph < 4 or pw < 4:
            return 0.0
        s = float(np.abs(cv2.filter2D(plane.astype(np.float32), -1, k_imm))[1:-1, 1:-1].sum())
        return float(s * math.sqrt(0.5 * math.pi) / (6.0 * (pw - 2) * (ph - 2)))

    for i in range(n):
        raw_frm = raw_frames[i]
        res_frm = res_frames[i]
        if raw_frm.shape[:2] != (fh, fw):
            raw_frm = cv2.resize(raw_frm, (fw, fh), interpolation=cv2.INTER_LANCZOS4)

        raw_ycrcb = raw_frm if input_is_ycrcb else cv2.cvtColor(raw_frm, cv2.COLOR_BGR2YCrCb)
        res_ycrcb = res_frm if input_is_ycrcb else cv2.cvtColor(res_frm, cv2.COLOR_BGR2YCrCb)

        y_face = res_ycrcb[ry:ry + rh, rx:rx + rw, 0].astype(np.uint8)
        cr_face = res_ycrcb[ry:ry + rh, rx:rx + rw, 1].astype(np.float32) - 128.0
        cb_face = res_ycrcb[ry:ry + rh, rx:rx + rw, 2].astype(np.float32) - 128.0
        med5 = cv2.medianBlur(y_face, 5).astype(np.float32)
        speckles.append(float(np.mean(np.abs(y_face.astype(np.float32) - med5) > 10.0) * 100.0))
        face_ys.append(float(np.mean(y_face)))
        skin_hues.append(float(math.degrees(math.atan2(float(np.mean(cr_face)), float(np.mean(cb_face)))) % 360.0))
        cheek_chroma_sigmas.append(0.5 * (_immerkaer(cr_face) + _immerkaer(cb_face)))

        raw_f = raw_ycrcb[ry:ry + rh, rx:rx + rw, 0].astype(np.float32)
        res_f = y_face.astype(np.float32)
        ssims.append(compute_ssim_gray(raw_f - np.mean(raw_f) + 128.0, res_f - np.mean(res_f) + 128.0))

        raw_det = _mean_laplacian(raw_ycrcb[dy:dy + dh, dx:dx + dw, 0])
        res_det = _mean_laplacian(res_ycrcb[dy:dy + dh, dx:dx + dw, 0])
        if raw_det > 1e-4:
            detail_ratios.append(res_det / raw_det)

        if bg_clamped is not None:
            bx, by, bw, bh = bg_clamped
            yb = res_ycrcb[by:by + bh, bx:bx + bw, 0].astype(np.float32)
            hp = yb - cv2.GaussianBlur(yb, (0, 0), 1.5)
            if prev_bg_hp is not None:
                bg_tdiff_hp.append(float(np.mean(np.abs(hp - prev_bg_hp))))
            prev_bg_hp = hp

    face_speckle_max = float(house_standards.get("qa_thresholds.face_speckle_pct_max"))
    bg_boil_max = float(house_standards.get("qa_thresholds.static_boil_tdiff_hp_max"))
    luma_lo, luma_hi = (float(x) for x in house_standards.get("picture.face_luma_target_8bit"))
    hue_lo, hue_hi = (float(x) for x in house_standards.get("picture.skin_hue_target_deg"))

    metrics = {
        "frames_evaluated": n,
        "face_speckle_pct": round(float(np.mean(speckles)), 3),
        "face_mean_y": round(float(np.mean(face_ys)), 2),
        "skin_hue_deg": round(float(np.mean(skin_hues)), 2),
        "cheek_chroma_sigma": round(float(np.mean(cheek_chroma_sigmas)), 3),
        "character_detail_retention": round(float(np.mean(detail_ratios)) if detail_ratios else 1.0, 4),
        "face_identity_ssim_vs_lanczos": round(float(np.mean(ssims)), 4),
        "static_boil_tdiff_hp": round(float(np.mean(bg_tdiff_hp)), 3) if bg_tdiff_hp else None,
        "has_replacement_bg": bool(has_replacement_bg),
    }

    failures: list[str] = []
    if metrics["face_speckle_pct"] > face_speckle_max:
        failures.append(f"face_speckle_pct {metrics['face_speckle_pct']} > {face_speckle_max}")
    if not (luma_lo <= metrics["face_mean_y"] <= luma_hi):
        failures.append(f"face_mean_y {metrics['face_mean_y']} outside [{luma_lo}, {luma_hi}]")
    if not (hue_lo <= metrics["skin_hue_deg"] <= hue_hi):
        failures.append(f"skin_hue_deg {metrics['skin_hue_deg']} outside [{hue_lo}, {hue_hi}]")
    detail_ret_min = float(house_standards.get("qa_thresholds.character_detail_retention_min"))
    if metrics["character_detail_retention"] < detail_ret_min:
        failures.append(f"character_detail_retention {metrics['character_detail_retention']} < {detail_ret_min}")
    if metrics["face_identity_ssim_vs_lanczos"] < IDENTITY_SSIM_MIN:
        failures.append(f"face_identity_ssim_vs_lanczos {metrics['face_identity_ssim_vs_lanczos']} < {IDENTITY_SSIM_MIN}")
    if (not has_replacement_bg) and metrics["static_boil_tdiff_hp"] is not None and metrics["static_boil_tdiff_hp"] > bg_boil_max:
        failures.append(f"static_boil_tdiff_hp {metrics['static_boil_tdiff_hp']} > {bg_boil_max}")

    return {"metrics": metrics, "failures": failures, "ok": len(failures) == 0}


def _read_sampled_ycrcb(video_path: Path, ss: float, dur: float, max_frames: int) -> list[np.ndarray]:
    """Read native FFmpeg yuv444p frames into interleaved [Y, Cr, Cb] uint8 arrays (exact BT.709 match)."""
    w, h, _, _ = scr._ffprobe_dims_fps(video_path)
    cmd = [
        *(["nice", "-n", "10"] if shutil.which("nice") else []),
        "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-ss", str(ss), "-t", str(dur), "-i", str(video_path),
        "-frames:v", str(max_frames),
        "-vf", "scale=in_color_matrix=bt709:out_color_matrix=bt709:out_range=tv:sws_dither=none,format=yuv444p",
        "-f", "rawvideo", "-",
    ]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    nbytes = w * h * 3
    out: list[np.ndarray] = []
    try:
        assert p.stdout is not None
        while len(out) < max_frames:
            buf = p.stdout.read(nbytes)
            if len(buf) < nbytes:
                break
            planes = np.frombuffer(buf, np.uint8).reshape(3, h, w)
            out.append(np.stack([planes[0], planes[2], planes[1]], axis=-1).copy())
    finally:
        if p.stdout:
            p.stdout.close()
        p.wait()
    return out


def _read_single_bgr_at(video_path: Path, timestamp_s: float) -> np.ndarray | None:
    """Decode one exact frame at timestamp_s in BT.709 BGR for timestamp-aligned visual crop comparison."""
    ycc = _read_sampled_ycrcb(video_path, timestamp_s, 0.25, 1)
    return scr.ycrcb_to_bgr_bt709(ycc[0]) if ycc else None


def _evaluate_matte(
    alpha_path: Path,
    source_path: Path,
    ss: float,
    dur: float,
    max_frames: int,
    face_box_frac: tuple[float, float, float, float] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    w, h, _, _ = scr._ffprobe_dims_fps(source_path)
    mf = house_standards.get("qa_thresholds.matte_flicker")
    _nice = ["nice", "-n", "10"] if shutil.which("nice") else []
    rd_a = subprocess.Popen([*_nice, "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "3", "-ss", str(ss), "-t", str(dur), "-i", str(alpha_path), "-frames:v", str(max_frames), "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "gray", "-"], stdout=subprocess.PIPE)
    rd_y = subprocess.Popen([*_nice, "ffmpeg", "-nostdin", "-v", "error", "-threads", "3", "-ss", str(ss), "-t", str(dur), "-i", str(source_path), "-frames:v", str(max_frames), "-f", "rawvideo", "-pix_fmt", "gray", "-"], stdout=subprocess.PIPE)
    alphas, lumas = [], []
    nbytes = w * h
    mismatch = False
    try:
        assert rd_a.stdout is not None and rd_y.stdout is not None
        while len(alphas) < max_frames:
            ba = rd_a.stdout.read(nbytes)
            by = rd_y.stdout.read(nbytes)
            if bool(len(ba) < nbytes) != bool(len(by) < nbytes):
                mismatch = True
                break
            if len(ba) < nbytes:
                break
            alphas.append(np.frombuffer(ba, np.uint8).reshape(h, w).astype(np.float32) / 255.0)
            lumas.append(np.frombuffer(by, np.uint8).reshape(h, w).astype(np.float32))
    finally:
        for p in (rd_a, rd_y):
            if p.stdout:
                p.stdout.close()
            p.wait()
    if mismatch:
        return {"error": "alpha/source frame count mismatch"}, ["matte_flicker: alpha/source frame count mismatch"]
    if len(alphas) < 2:
        return {"error": "insufficient matte frames"}, ["matte_flicker: <2 aligned frames"]
    rep = matte_flicker.measure(alphas, lumas, face_box=face_box_frac, params={
        "motion_thr": float(mf["motion_thr"]),
        "motion_box": int(mf["motion_box"]),
        "flash_area_pct": float(mf["flash_area_pct"]),
        "fog_near_frac": float(mf["fog_near_frac"]),
        "fog_alpha_hi": float(mf["fog_alpha_hi"]),
        "glasses_roi_alpha_thr": float(mf["glasses_roi_alpha_thr"]),
        "glasses_close_px_at_540": float(mf["glasses_close_px_at_540"]),
        "glasses_hole_min_px_at_540": float(mf["glasses_hole_min_px_at_540"]),
    })
    fails = matte_flicker.verdict(rep, mf)
    return rep, fails


def _probe_audio_metrics(video_path: Path) -> dict[str, Any]:
    info = scr.probe_media(video_path)
    has_audio = any(s.get("codec_type") == "audio" for s in (info.get("streams") or []))
    if not has_audio:
        return {"present": False}
    proc = subprocess.run(
        [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-filter_threads", "3", "-threads", "4", "-i", str(video_path), "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, check=False, timeout=180,
    )
    txt = (proc.stderr or "") + (proc.stdout or "")
    tail = txt.split("Summary:")[-1]
    lufs = tp = None
    for line in tail.splitlines():
        s = line.strip()
        if s.startswith("I:") and lufs is None:
            lufs = float(s.split()[1])
        elif s.startswith("Peak:") and tp is None:
            tp = float(s.split()[1])
    return {"present": True, "integrated_lufs": lufs, "true_peak_dbtp": tp}


def build_diagnostic_crops(
    raw_frame: np.ndarray,
    res_frame: np.ndarray,
    face_roi: tuple[int, int, int, int],
    out_path: Path,
    compare_frame: np.ndarray | None = None,
    vp9_frame: np.ndarray | None = None,
) -> None:
    """Emit 2x nearest-neighbor diagnostic crops comparing timestamp-aligned raw CFR vs restored (+ v3 / VP9 sim)."""
    x, y, rw, rh = face_roi
    h, w = res_frame.shape[:2]
    cy0 = max(0, y - int(0.25 * rh))
    cy1 = min(h, y + int(1.65 * rh))
    cx0 = max(0, x - int(0.25 * rw))
    cx1 = min(w, x + int(1.25 * rw))
    panels: list[tuple[str, np.ndarray]] = []
    for label, frm in (
        ("RAW_CFR", raw_frame),
        ("COMPARE", compare_frame),
        ("RESTORED_v4", res_frame),
        ("VP9_3M_SIM", vp9_frame),
    ):
        if frm is None:
            continue
        if frm.shape[:2] != (h, w):
            frm = cv2.resize(frm, (w, h), interpolation=cv2.INTER_LANCZOS4)
        crop = frm[cy0:cy1, cx0:cx1]
        zoom = cv2.resize(crop, (crop.shape[1] * 2, crop.shape[0] * 2), interpolation=cv2.INTER_NEAREST)
        cv2.rectangle(zoom, (0, 0), (340, 44), (10, 14, 24), -1)
        cv2.putText(zoom, label, (14, 31), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2, cv2.LINE_AA)
        panels.append((label, zoom))
    sheet = np.concatenate([p for _, p in panels], axis=1)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), sheet)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Mechanical QA gate & 2x crop emitter for selfie-cam-restore.")
    ap.add_argument("--raw", type=Path, required=True)
    ap.add_argument("--restored", type=Path, required=True)
    ap.add_argument("--compare", type=Path, default=None, help="Optional baseline video (e.g., v3 render) for side-by-side crops")
    ap.add_argument("--alpha", type=Path, default=None, help="Optional matte alpha MKV")
    ap.add_argument("--tools", nargs="*", default=["ffmpeg", "opencv", "yunet"], help="Declared SPDX tools")
    ap.add_argument("--experimental-ab", action="store_true")
    ap.add_argument("--ss", type=float, default=1.0)
    ap.add_argument("--t", type=float, default=6.0)
    ap.add_argument("--max-frames", type=int, default=45)
    ap.add_argument("--face-roi", default=None, help="x:y:w:h in restored coords")
    ap.add_argument("--detail-roi", default=None, help="x:y:w:h in restored coords")
    ap.add_argument("--bg-roi", default=None, help="x:y:w:h in restored coords")
    ap.add_argument("--has-replacement-bg", action="store_true")
    ap.add_argument("--vp9-sim", action="store_true", help="Also transcode restored clip through libvpx-vp9 3M sim")
    ap.add_argument("--json", dest="json_out", type=Path, required=True)
    ap.add_argument("--crops", type=Path, default=None)
    a = ap.parse_args(argv)

    try:
        scr.check_spdx_firewall(a.tools, experimental_ab=a.experimental_ab)
        scr.check_raw_input_lock(a.raw)
    except scr.RestorationRefusal as exc:
        print(json.dumps({"ok": False, "spdx_commercial_safe": False, "error": exc.message}), file=sys.stderr)
        return 2

    raw_ycc = _read_sampled_ycrcb(a.raw, a.ss, a.t, a.max_frames)
    res_ycc = _read_sampled_ycrcb(a.restored, a.ss, a.t, a.max_frames)
    if not raw_ycc or not res_ycc:
        print(json.dumps({"ok": False, "error": "Failed to decode frames"}), file=sys.stderr)
        return 2

    h, w = res_ycc[0].shape[:2]
    res_mid = len(res_ycc) // 2
    res_mid_bgr = scr.ycrcb_to_bgr_bt709(res_ycc[res_mid])

    def _parse_roi(raw_str: str | None, default: tuple[int, int, int, int], name: str) -> tuple[int, int, int, int]:
        if raw_str is None:
            return _validate_and_clamp_roi(default, w, h, name)
        parts = [int(v) for v in raw_str.split(":")]
        if len(parts) != 4:
            raise ValueError(f"Invalid --{name.replace('_', '-')} format x:y:w:h: {raw_str!r}")
        return _validate_and_clamp_roi((parts[0], parts[1], parts[2], parts[3]), w, h, name)

    try:
        if a.face_roi:
            face_roi = _parse_roi(a.face_roi, (0, 0, 32, 32), "face_roi")
        else:
            tracks = scr.track_yunet_faces([res_mid_bgr])
            if tracks and tracks[0] is not None:
                bx, by, bw, bh = tracks[0]["bbox"]
                face_roi = _validate_and_clamp_roi((int(bx + 0.18 * bw), int(by + 0.20 * bh), max(32, int(0.64 * bw)), max(32, int(0.45 * bh))), w, h, "face_roi")
            else:
                face_roi = _validate_and_clamp_roi((int(0.35 * w), int(0.22 * h), max(32, int(0.30 * w)), max(32, int(0.18 * h))), w, h, "face_roi")
        detail_roi = _parse_roi(
            a.detail_roi,
            (face_roi[0], face_roi[1] + int(0.35 * face_roi[3]), face_roi[2], max(32, int(0.95 * face_roi[3]))),
            "detail_roi",
        )
        bg_roi = _parse_roi(a.bg_roi, (16, 16, max(48, w // 6), max(48, h // 8)), "bg_roi")
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2

    res = evaluate_restoration_pair(
        raw_ycc, res_ycc, face_roi, detail_roi, bg_roi,
        has_replacement_bg=a.has_replacement_bg, input_is_ycrcb=True,
    )

    matte_rep = None
    if a.alpha is not None:
        face_frac = (face_roi[0] / max(1, w), face_roi[1] / max(1, h), face_roi[2] / max(1, w), face_roi[3] / max(1, h))
        matte_rep, matte_fails = _evaluate_matte(a.alpha, a.restored, a.ss, a.t, a.max_frames, face_box_frac=face_frac)
        if matte_fails:
            res["failures"].extend(matte_fails)
            res["ok"] = False

    aud = _probe_audio_metrics(a.restored)
    if aud.get("present"):
        ti = float(house_standards.get("loudness.integrated_lufs"))
        tol = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
        tp_max = float(house_standards.get("loudness.true_peak_max_dbtp"))
        if aud.get("integrated_lufs") is not None and abs(aud["integrated_lufs"] - ti) > tol:
            res["failures"].append(f"integrated_lufs {aud['integrated_lufs']} outside {ti} +/- {tol}")
            res["ok"] = False
        if aud.get("true_peak_dbtp") is not None and aud["true_peak_dbtp"] > tp_max:
            res["failures"].append(f"true_peak_dbtp {aud['true_peak_dbtp']} > {tp_max}")
            res["ok"] = False

    _, _, fps_rat, _ = scr._ffprobe_dims_fps(a.restored)
    num_f, den_f = (float(p) for p in fps_rat.split("/")) if "/" in fps_rat else (float(fps_rat), 1.0)
    fps_val = num_f / max(1.0, den_f)
    mid_ts = a.ss + res_mid / max(1.0, fps_val)

    vp9_mid_bgr: np.ndarray | None = None
    if a.vp9_sim:
        with tempfile.TemporaryDirectory() as td:
            vp9_path = Path(td) / "vp9_sim.webm"
            subprocess.run([
                *(["nice", "-n", "10"] if shutil.which("nice") else []),
                "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "3", "-ss", str(a.ss), "-t", str(a.t),
                "-i", str(a.restored), "-threads", "4", "-c:v", "libvpx-vp9", "-b:v", "3M", "-an", str(vp9_path),
            ], check=True, timeout=900)
            vp9_ycc = _read_sampled_ycrcb(vp9_path, 0.0, a.t, a.max_frames)
            if len(vp9_ycc) >= 2:
                m_cnt = min(len(raw_ycc), len(vp9_ycc))
                vp9_eval = evaluate_restoration_pair(
                    raw_ycc[:m_cnt], vp9_ycc[:m_cnt], face_roi, detail_roi, bg_roi,
                    has_replacement_bg=True, input_is_ycrcb=True,
                )
                res["vp9_sim"] = vp9_eval["metrics"]
                vp9_idx = min(res_mid, len(vp9_ycc) - 1)
                vp9_mid_bgr = scr.ycrcb_to_bgr_bt709(vp9_ycc[vp9_idx])

    if a.crops is not None:
        raw_mid_bgr = scr.ycrcb_to_bgr_bt709(raw_ycc[min(res_mid, len(raw_ycc) - 1)])
        comp_mid_bgr = _read_single_bgr_at(a.compare, mid_ts) if a.compare else None
        build_diagnostic_crops(
            raw_mid_bgr, res_mid_bgr, face_roi, a.crops,
            compare_frame=comp_mid_bgr, vp9_frame=vp9_mid_bgr,
        )

    report = {"spdx_commercial_safe": True, "audio": aud, "matte": matte_rep, **res}
    a.json_out.parent.mkdir(parents=True, exist_ok=True)
    a.json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
