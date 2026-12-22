#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""jitter_gate.py RAW_VIDEO PROC_VIDEO [--face-boxes BOXES.json] [--polish-manifest MANIFEST.json] [--fps FPS] [--out JSON]

Fast CPU-only processed-vs-raw face-ROI jitter gate (issue #150).
Compares duration-normalized Parseval 5-15 Hz shake band power, acceleration RMS, and
velocity reversal rate (per second) on PROC_VIDEO vs RAW_VIDEO (normalized to 1080px
short edge for portrait / 1920px wide edge for landscape) so pipeline-injected shake
fails shift-left before matting/compositing/Remotion render and can never be waived as INPUT-LIMITED.

Exit 0 = PASS, 1 = FAIL (pipeline-injected jitter, truncation/FPS mismatch, outlier jump, or tripod-bypass violation), 2 = bad input.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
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


def _parse_fps(fps_s: str) -> float:
    if "/" in fps_s:
        num, den = fps_s.split("/", 1)
        return float(num) / max(1e-6, float(den))
    return float(fps_s)


def _median_face_roi(
    boxes: list[Any] | None,
    w: int,
    h: int,
) -> tuple[int, int, int, int]:
    """Return `(x0, y0, x1, y1)` ROI in downscaled coordinates covering the presenter face."""
    valid = [b for b in (boxes or []) if isinstance(b, (list, tuple)) and len(b) >= 4]
    if valid:
        arr = np.array([[float(b[0]), float(b[1]), float(b[2]), float(b[3])] for b in valid], dtype=np.float64)
        fx, fy, fw, fh = np.median(arr, axis=0)
        pad_x = 0.20 * fw
        pad_y = 0.20 * fh
        x0 = max(0, int(math.floor((fx - pad_x) * w)))
        x1 = min(w, int(math.ceil((fx + fw + pad_x) * w)))
        y0 = max(0, int(math.floor((fy - pad_y) * h)))
        y1 = min(h, int(math.ceil((fy + fh + pad_y) * h)))
    else:
        x0, x1 = int(round(0.20 * w)), int(round(0.80 * w))
        y0, y1 = int(round(0.12 * h)), int(round(0.52 * h))
    if x1 - x0 < 16:
        cx = w // 2
        x0, x1 = max(0, cx - 16), min(w, cx + 16)
    if y1 - y0 < 16:
        cy = h // 3
        y0, y1 = max(0, cy - 16), min(h, cy + 16)
    return x0, y0, x1, y1


def _decode_gray_rois(
    video: Path,
    est_w: int,
    est_h: int,
    roi: tuple[int, int, int, int],
    *,
    max_frames: int | None = None,
) -> np.ndarray:
    x0, y0, x1, y1 = roi
    rw, rh = x1 - x0, y1 - y0
    cmd = [
        *(["nice", "-n", "10"] if shutil.which("nice") else []),
        "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-i", str(video),
        "-vf", f"scale={est_w}:{est_h}:flags=area,crop={rw}:{rh}:{x0}:{y0}",
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    proc: subprocess.Popen[bytes] | None = None
    fbytes = rw * rh
    chunks: list[np.ndarray] = []
    rc = 0
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
        assert proc.stdout is not None
        while max_frames is None or len(chunks) < max_frames:
            buf = proc.stdout.read(fbytes)
            if len(buf) < fbytes:
                break
            chunks.append(np.frombuffer(buf, dtype=np.uint8).reshape(rh, rw).copy())
    finally:
        if proc is not None:
            if proc.stdout:
                proc.stdout.close()
            try:
                rc = proc.wait(timeout=15.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg decode failed for {video} (exit {rc})")
    if not chunks:
        raise RuntimeError(f"no frames decoded from {video}")
    return np.stack(chunks, axis=0)


def compute_motion_metrics(
    rois: np.ndarray,
    fps: float,
    scale_to_ref: float,
    *,
    vel_deadzone_px: float = 0.35,
    outlier_jump_px: float = 60.0,
) -> dict[str, Any]:
    """Compute reversal rate (per s), accel RMS, outlier jumps, and duration-invariant Parseval 5-15 Hz band power."""
    n, rh, rw = rois.shape
    if n < 4:
        return {
            "frames": int(n),
            "vel_reversals": 0,
            "vel_reversals_per_s": 0.0,
            "acc_rms_px_per_fr2": 0.0,
            "shake_psd_5_15hz": 0.0,
            "low_psd_0_2_2hz": 0.0,
            "high_to_low_ratio": 0.0,
            "dx_abs_p95_px": 0.0,
            "dy_abs_p95_px": 0.0,
            "jump_outliers": 0,
        }
    win = cv2.createHanningWindow((rw, rh), cv2.CV_32F)
    vx = np.zeros(n - 1, dtype=np.float64)
    vy = np.zeros(n - 1, dtype=np.float64)
    jump_outliers = 0
    # Pre-apply mean removal and Hanning window ourselves: avoids DC bias and OpenCV 4.10 in-place mutation when reusing prev.
    prev_f = rois[0].astype(np.float32)
    prev_w = (prev_f - float(prev_f.mean())) * win
    for i in range(1, n):
        cur_f = rois[i].astype(np.float32)
        cur_w = (cur_f - float(cur_f.mean())) * win
        (dx, dy), _ = cv2.phaseCorrelate(prev_w, cur_w)
        sdx = float(dx) * scale_to_ref
        sdy = float(dy) * scale_to_ref
        if abs(sdx) > outlier_jump_px or abs(sdy) > outlier_jump_px:
            jump_outliers += 1
            vx[i - 1] = max(-outlier_jump_px, min(outlier_jump_px, sdx))
            vy[i - 1] = max(-outlier_jump_px, min(outlier_jump_px, sdy))
        else:
            vx[i - 1] = sdx
            vy[i - 1] = sdy
        prev_w = cur_w

    def _reversals(v: np.ndarray) -> int:
        sig = np.sign(v[np.abs(v) >= vel_deadzone_px])
        if len(sig) < 2:
            return 0
        return int(np.sum(sig[1:] * sig[:-1] < 0))

    m = len(vx)
    dur_s = m / max(1e-6, fps)
    revs = _reversals(vx) + _reversals(vy)
    revs_per_s = float(revs) / max(1e-6, dur_s)
    if m >= 2:
        ax = np.diff(vx)
        ay = np.diff(vy)
        acc_rms = float(np.sqrt(np.mean(ax * ax + ay * ay)))
    else:
        acc_rms = 0.0

    # Parseval-normalized band power (duration-invariant across 0.5s .. 60s clips)
    hw = np.hanning(m)
    win_pow = float(np.sum(hw * hw)) or 1.0
    fx = np.fft.rfft((vx - float(np.mean(vx))) * hw)
    fy = np.fft.rfft((vy - float(np.mean(vy))) * hw)
    freqs = np.fft.rfftfreq(m, d=1.0 / max(1e-6, fps))
    power = (np.abs(fx) ** 2 + np.abs(fy) ** 2) / (win_pow * float(m))
    # Double non-DC, non-Nyquist bins for one-sided Parseval band variance
    if len(power) > 2:
        power[1 : (-1 if m % 2 == 0 else None)] *= 2.0
    hi_mask = (freqs >= 5.0) & (freqs <= 15.0)
    lo_mask = (freqs >= 0.2) & (freqs <= 2.0)
    shake_psd = float(np.sum(power[hi_mask])) if np.any(hi_mask) else 0.0
    low_psd = float(np.sum(power[lo_mask])) if np.any(lo_mask) else 0.0
    return {
        "frames": int(n),
        "vel_reversals": int(revs),
        "vel_reversals_per_s": round(revs_per_s, 4),
        "acc_rms_px_per_fr2": round(acc_rms, 4),
        "shake_psd_5_15hz": round(shake_psd, 4),
        "low_psd_0_2_2hz": round(low_psd, 4),
        "high_to_low_ratio": round(shake_psd / max(low_psd, 1e-6), 4),
        "dx_abs_p95_px": round(float(np.percentile(np.abs(vx), 95)), 3),
        "dy_abs_p95_px": round(float(np.percentile(np.abs(vy), 95)), 3),
        "jump_outliers": int(jump_outliers),
    }


def _evaluate_metric(
    name: str,
    raw_v: float,
    proc_v: float,
    *,
    ratio_max: float,
    raw_floor: float,
    abs_max_when_still: float,
) -> tuple[float | None, bool, str | None]:
    if raw_v < raw_floor:
        ok = proc_v <= abs_max_when_still
        ratio = None if raw_v <= 0.0 else round(proc_v / raw_v, 3)
        msg = None if ok else f"{name} {proc_v:.4g} > abs_max {abs_max_when_still} (raw still: {raw_v:.4g})"
        return ratio, ok, msg
    ratio = proc_v / raw_v
    ok = ratio <= ratio_max
    msg = None if ok else f"{name}_ratio {ratio:.3f} > {ratio_max} (raw={raw_v:.4g}, proc={proc_v:.4g})"
    return round(ratio, 3), ok, msg


def _check_manifest(man: dict[str, Any]) -> tuple[bool, list[str]]:
    errs: list[str] = []
    if not isinstance(man, dict):
        return True, ["tripod_bypass_violated: polish manifest is not a JSON object"]
    mode = str(man.get("stabilizationMode") or "")
    locked = man.get("tripodLocked") is True or mode == "tripod_bypass"
    if locked:
        for key in ("maxAppliedShiftPx", "shiftClampSaturationPct"):
            if key not in man:
                errs.append(f"tripod_bypass_violated: missing {key} on tripod-locked take")
                continue
            raw_val = man.get(key)
            if isinstance(raw_val, bool):
                errs.append(f"tripod_bypass_violated: boolean {key}={raw_val!r}")
                continue
            try:
                val = float(raw_val)
            except (TypeError, ValueError):
                errs.append(f"tripod_bypass_violated: non-numeric {key}={raw_val!r}")
                continue
            if not math.isfinite(val) or abs(val) > 0.0:
                errs.append(f"tripod_bypass_violated: {key}={val} on tripod-locked take")
    return bool(errs), errs


def evaluate_jitter(
    raw_video: Path,
    proc_video: Path,
    *,
    face_boxes_json: Path | None = None,
    polish_manifest_json: Path | None = None,
    fps_override: float | None = None,
    est_width: int = 180,
) -> dict[str, Any]:
    """Compare PROC_VIDEO vs RAW_VIDEO face-ROI motion and enforce house jitter ratios."""
    cfg = house_standards.get("qa_thresholds.presenter_jitter_gate")
    rw, rh, rfps_s, _ = ffmpeg_safe.probe_video_stream(raw_video, default_pix_fmt="yuv420p")
    pw, ph, pfps_s, _ = ffmpeg_safe.probe_video_stream(proc_video, default_pix_fmt="yuv420p")
    rfps = _parse_fps(rfps_s)
    pfps = _parse_fps(pfps_s)
    fps = float(fps_override) if fps_override is not None else pfps
    if not math.isfinite(fps) or fps <= 0.0 or not math.isfinite(rfps) or rfps <= 0.0:
        raise ValueError(f"invalid fps: raw={rfps_s!r}, proc={pfps_s!r}")

    ew = max(64, min(rw, pw, int(est_width)))
    eh = max(64, int(round(ph * (ew / float(max(1, pw))))))
    ref_w = 1080.0 if ph >= pw else 1920.0
    scale_to_ref = ref_w / float(ew)

    boxes = json.loads(face_boxes_json.read_text(encoding="utf-8")) if face_boxes_json else None
    roi = _median_face_roi(boxes, ew, eh)
    raw_rois = _decode_gray_rois(raw_video, ew, eh, roi)
    proc_rois = _decode_gray_rois(proc_video, ew, eh, roi)
    n_common = min(len(raw_rois), len(proc_rois))
    frame_delta = abs(len(raw_rois) - len(proc_rois))
    dz = float(cfg.get("vel_deadzone_px", 0.35))
    min_frames = int(cfg.get("min_frames", 10))
    max_delta = int(cfg.get("max_frame_count_delta", 2))
    max_fps_delta = float(cfg.get("max_fps_delta", 0.05))

    reasons: list[str] = []
    if n_common < min_frames:
        reasons.append(f"insufficient_frames: compared {n_common} < min_frames {min_frames}")
    if frame_delta > max_delta:
        reasons.append(f"frame_count_delta: {frame_delta} > max {max_delta} (raw={len(raw_rois)}, proc={len(proc_rois)})")
    if abs(rfps - pfps) > max_fps_delta:
        reasons.append(f"fps_mismatch: raw={rfps:.3f} vs proc={pfps:.3f}")
    if fps * 0.5 <= 5.0:
        reasons.append(f"nyquist_too_low: fps={fps:.3f} cannot observe 5-15 Hz shake band")

    raw_m = compute_motion_metrics(raw_rois[:n_common], fps, scale_to_ref, vel_deadzone_px=dz)
    proc_m = compute_motion_metrics(proc_rois[:n_common], fps, scale_to_ref, vel_deadzone_px=dz)
    if proc_m["jump_outliers"] > raw_m["jump_outliers"]:
        reasons.append(
            f"jump_outliers_introduced: proc={proc_m['jump_outliers']} > raw={raw_m['jump_outliers']}"
        )

    psd_ratio, psd_ok, psd_msg = _evaluate_metric(
        "shake_psd",
        float(raw_m["shake_psd_5_15hz"]),
        float(proc_m["shake_psd_5_15hz"]),
        ratio_max=float(cfg["shake_psd_ratio_max"]),
        raw_floor=float(cfg["raw_psd_floor"]),
        abs_max_when_still=float(cfg["abs_psd_max_when_raw_still"]),
    )
    acc_ratio, acc_ok, acc_msg = _evaluate_metric(
        "acc_rms",
        float(raw_m["acc_rms_px_per_fr2"]),
        float(proc_m["acc_rms_px_per_fr2"]),
        ratio_max=float(cfg["acc_rms_ratio_max"]),
        raw_floor=float(cfg["raw_acc_floor"]),
        abs_max_when_still=float(cfg["abs_acc_max_when_raw_still"]),
    )
    rev_ratio, rev_ok, rev_msg = _evaluate_metric(
        "vel_reversals_per_s",
        float(raw_m["vel_reversals_per_s"]),
        float(proc_m["vel_reversals_per_s"]),
        ratio_max=float(cfg["vel_reversals_ratio_max"]),
        raw_floor=float(cfg["raw_reversals_per_s_floor"]),
        abs_max_when_still=float(cfg["abs_reversals_per_s_max_when_raw_still"]),
    )
    reasons.extend(m for m in (psd_msg, acc_msg, rev_msg) if m)

    tripod_bypass_violated = False
    if polish_manifest_json is not None:
        man = json.loads(polish_manifest_json.read_text(encoding="utf-8"))
        viol, man_errs = _check_manifest(man)
        if viol:
            tripod_bypass_violated = True
            reasons.extend(man_errs)

    pipeline_injected = bool(reasons) or not (psd_ok and acc_ok and rev_ok and not tripod_bypass_violated)
    return {
        "ok": not pipeline_injected,
        "pipeline_injected_jitter": pipeline_injected,
        "tripod_bypass_violated": tripod_bypass_violated,
        "frames_compared": int(n_common),
        "frame_count_delta": int(frame_delta),
        "fps": round(fps, 3),
        "shake_psd_ratio": psd_ratio,
        "acc_rms_ratio": acc_ratio,
        "vel_reversals_ratio": rev_ratio,
        "thresholds": {
            "shake_psd_ratio_max": float(cfg["shake_psd_ratio_max"]),
            "acc_rms_ratio_max": float(cfg["acc_rms_ratio_max"]),
            "vel_reversals_ratio_max": float(cfg["vel_reversals_ratio_max"]),
        },
        "raw": raw_m,
        "processed": proc_m,
        "reasons": reasons,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("raw_video", type=Path)
    ap.add_argument("proc_video", type=Path)
    ap.add_argument("--face-boxes", type=Path, default=None)
    ap.add_argument("--polish-manifest", type=Path, default=None)
    ap.add_argument("--fps", type=float, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    try:
        rep = evaluate_jitter(
            args.raw_video,
            args.proc_video,
            face_boxes_json=args.face_boxes,
            polish_manifest_json=args.polish_manifest,
            fps_override=args.fps,
        )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}))
        return 2
    payload = json.dumps(rep)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
