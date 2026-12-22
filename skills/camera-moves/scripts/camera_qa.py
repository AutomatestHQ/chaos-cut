#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""camera_qa.py VIDEO [--plan PLAN.json] [--width N]: measure what the camera really did in a PLATE-ONLY render.

Decodes the clip (ffmpeg, gray, downscaled), matches ORB features of every frame against frame 0 and fits a similarity (scale,
rotation, translation). A rigid camera move is explained by that fit; a warped, smeared or perspective-faked plate is not.
Checks (limits are house camera.measure.*, the zoom cap is qa_thresholds.presenter_zoom_max):
  rigid_motion      median match error after the fit and rotation stay under the limits, enough features survive
  zoom_trace        measured relative scale follows the plan (when --plan is given)
  zoom_cap_render   plan start scale x measured peak relative scale stays under the zoom cap
  no_smear          detail (Laplacian variance, centre 80 %) stays above house camera.measure.sharpness_min_rel of frame 0 warped by the measured move
  no_duplicate_frames   frames inside a moving segment are not repeated (real animated frames, not held ones)
Exit 1 on any FAIL. Run it on the clean plate render (no captions, no overlays: static overlays would pin the fit).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "shared" / "scripts"))
sys.path.insert(0, str(HERE))
import house_standards  # noqa: E402
import camera_moves as cm  # noqa: E402


def decode(path: str, width: int) -> list[np.ndarray]:
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", path],
                           check=True, capture_output=True, text=True, timeout=30).stdout.strip().split(",")
    w0, h0 = int(probe[0]), int(probe[1])
    h = int(round(width * h0 / w0 / 2)) * 2
    raw = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-i", path, "-vf", f"scale={width}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"],
                         check=True, capture_output=True, timeout=180).stdout
    n = len(raw) // (width * h)
    return list(np.frombuffer(raw[: n * width * h], dtype=np.uint8).reshape(n, h, width))


def measure(frames: list[np.ndarray]) -> list[dict]:
    """Per frame: relative scale, rotation (deg), translation (px at the analysis width), match count, inlier ratio, median error (px)."""
    import cv2
    orb = cv2.ORB_create(nfeatures=2000, fastThreshold=10)
    bf = cv2.BFMatcher(cv2.NORM_HAMMING)
    ref = frames[0]
    kp0, d0 = orb.detectAndCompute(ref, None)
    out = []
    for i, fr in enumerate(frames):
        if i == 0:
            out.append({"frame": 0, "scale": 1.0, "rot_deg": 0.0, "tx": 0.0, "ty": 0.0, "matches": len(kp0 or []), "inlier_ratio": 1.0, "median_err_px": 0.0})
            continue
        kp, d = orb.detectAndCompute(fr, None)
        rec = {"frame": i, "scale": float("nan"), "rot_deg": float("nan"), "tx": 0.0, "ty": 0.0, "matches": 0, "inlier_ratio": 0.0, "median_err_px": float("inf")}
        if d is not None and d0 is not None and len(kp) >= 8:
            good = []
            for pair in bf.knnMatch(d0, d, k=2):
                if len(pair) == 2 and pair[0].distance < 0.8 * pair[1].distance:
                    good.append(pair[0])
            rec["matches"] = len(good)
            if len(good) >= 8:
                a = np.float32([kp0[m.queryIdx].pt for m in good])
                b = np.float32([kp[m.trainIdx].pt for m in good])
                M, inl = cv2.estimateAffinePartial2D(a, b, method=cv2.RANSAC, ransacReprojThreshold=2.0, maxIters=4000, confidence=0.999)
                if M is not None:
                    pred = a @ M[:, :2].T + M[:, 2]
                    err = np.linalg.norm(pred - b, axis=1)
                    rec["M"] = M
                    rec.update(scale=float(math.hypot(M[0, 0], M[1, 0])), rot_deg=float(math.degrees(math.atan2(M[1, 0], M[0, 0]))),
                               tx=float(M[0, 2]), ty=float(M[1, 2]), inlier_ratio=float(inl.mean()), median_err_px=float(np.median(err)))
        out.append(rec)
    return out


def check(frames: list[np.ndarray], plan: dict | None = None) -> list[cm.Result]:
    ms = house_standards.get("camera.measure")
    tr = measure(frames)
    res: list[cm.Result] = []
    bad = [t for t in tr[1:] if (not math.isfinite(t["scale"])) or t["matches"] < ms["min_matches"] or t["inlier_ratio"] < ms["min_inlier_ratio"]
           or t["median_err_px"] > ms["max_median_error_px"] or abs(t["rot_deg"]) > ms["max_rotation_deg"]]
    worst = max((t for t in tr[1:]), key=lambda t: (t["median_err_px"] if math.isfinite(t["median_err_px"]) else 1e9), default=None)
    res.append(cm.Result("rigid_motion", "FAIL" if bad else "PASS",
                         (f"{len(bad)} of {len(tr) - 1} frames are not a rigid move of frame 0; first frame {bad[0]['frame']}: matches {bad[0]['matches']}, "
                          f"inliers {bad[0]['inlier_ratio']:.2f}, median error {bad[0]['median_err_px']:.2f}px, rotation {bad[0]['rot_deg']:.2f} deg")
                         if bad else f"all {len(tr) - 1} frames fit one scale + translation (worst median error {worst['median_err_px']:.2f}px)" if worst else "single frame"))
    s0 = 1.0
    if plan:
        s0 = float(cm.evaluate(plan, 0)["scale"])
        n = min(len(frames), int(plan["duration_frames"]))
        dev = [(t["frame"], t["scale"], cm.evaluate(plan, t["frame"])["scale"] / s0) for t in tr[:n] if math.isfinite(t["scale"])]
        off = [(f, round(m, 4), round(p, 4)) for f, m, p in dev if abs(m - p) > ms["scale_tol"]]
        res.append(cm.Result("zoom_trace", "FAIL" if off else "PASS",
                             f"{len(off)} frames off the plan by more than {ms['scale_tol']}, first (frame, measured, planned) {off[0]}" if off else f"measured zoom follows the plan on {len(dev)} frames"))
    cap = float(house_standards.get("qa_thresholds.presenter_zoom_max"))
    fin = [t["scale"] for t in tr if math.isfinite(t["scale"])]
    peak = s0 * (max(fin) if fin else 1.0)
    res.append(cm.Result("zoom_cap_render", "PASS" if peak <= cap + ms["scale_tol"] else "FAIL", f"rendered peak zoom {peak:.3f} vs cap {cap:g} (house qa_thresholds.presenter_zoom_max)"))
    import cv2
    h, w = frames[0].shape
    y0, y1, x0, x1 = h // 10, h - h // 10, w // 10, w - w // 10
    soft = []
    for t, fr in zip(tr[1:], frames[1:]):
        if t.get("M") is None or not math.isfinite(t["scale"]):
            continue
        ref_w = cv2.warpAffine(frames[0], t["M"], (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        lv_ref = float(cv2.Laplacian(ref_w[y0:y1, x0:x1], cv2.CV_64F).var())
        rel = float(cv2.Laplacian(fr[y0:y1, x0:x1], cv2.CV_64F).var()) / max(lv_ref, 1e-9)
        if rel < ms["sharpness_min_rel"]:
            soft.append((t["frame"], round(rel, 3)))
    res.append(cm.Result("no_smear", "FAIL" if soft else "PASS",
                         f"{len(soft)} frames hold less detail than frame 0 warped by the same move, first (frame, ratio) {soft[0]} vs min {ms['sharpness_min_rel']}" if soft else f"detail kept on every frame (min ratio {ms['sharpness_min_rel']})"))
    # duplicate frames while the camera is moving
    moving, dup = 0, 0
    for i in range(1, len(frames)):
        a, b = tr[i - 1], tr[i]
        if plan:
            p0, p1 = cm.evaluate(plan, i - 1), cm.evaluate(plan, i)
            mv = abs(p1["scale"] - p0["scale"]) > 1e-4 or math.hypot(p1["dx"] - p0["dx"], p1["dy"] - p0["dy"]) > 0.05
        else:
            mv = math.isfinite(a["scale"]) and math.isfinite(b["scale"]) and abs(b["scale"] - a["scale"]) > 1e-3
        if mv:
            moving += 1
            if float(np.mean(np.abs(frames[i].astype(np.int16) - frames[i - 1].astype(np.int16)))) < ms["dup_frame_mad_min"]:
                dup += 1
    ratio = dup / moving if moving else 0.0
    res.append(cm.Result("no_duplicate_frames", "FAIL" if ratio > ms["dup_frame_max_ratio"] else "PASS", f"{dup} repeated frames out of {moving} moving frames (limit {ms['dup_frame_max_ratio']:.0%})"))
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("video"); ap.add_argument("--plan"); ap.add_argument("--width", type=int, default=None)
    a = ap.parse_args(argv)
    width = a.width or int(house_standards.get("camera.measure.width_px"))
    plan = json.loads(Path(a.plan).read_text(encoding="utf-8")) if a.plan else None
    res = check(decode(a.video, width), plan)
    for r in res:
        print(r.line())
    return 1 if any(r.status == "FAIL" for r in res) else 0


if __name__ == "__main__":
    sys.exit(main())
