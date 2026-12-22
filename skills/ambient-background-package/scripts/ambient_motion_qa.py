#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Real-motion QA for rendered ambient backgrounds and anime character renders (frames as uint8 arrays). House keys ambient.qa_motion, ambient.subtle.

Checks (each returns numbers and a list of (level, message)):
  * true 60 fps: frames that are exact duplicates although the declared timeline moves on every frame, and held runs longer than the
    declared step (stepped animation declares its step; otherwise every frame must be new);
  * warp detector: non-rigid local deformation. Consecutive frames are aligned by the best whole translation (phase correlation) and the
    10th percentile SSIM over the static part of the picture (pixels whose temporal spread is in the lower part) is compared with the
    house minimum. Rigid translation, sprite swaps and drawn frames keep it high; mesh warps, ripples, liquify and Ken Burns zooms lower it;
  * edge smear and resampling blur: edge sharpness (variance of the Laplacian) of the static part of the frames against the same measure
    on the source plates, as a ratio; scoped to intervals without a declared depth-of-field blur, or compared with the declared blur;
  * subtle motion: whole-frame motion energy ceiling and, when a foreground or presenter mask is given, the background motion ceiling
    relative to the foreground.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "shared/scripts"))
import house_standards  # noqa: E402


def hs(key: str):
    return house_standards.get(key)


def _cv2():
    import cv2  # type: ignore
    return cv2


def gray(f: np.ndarray) -> np.ndarray:
    return (0.299 * f[..., 0] + 0.587 * f[..., 1] + 0.114 * f[..., 2]).astype(np.float32)


def frame_diffs(frames: np.ndarray) -> np.ndarray:
    return np.abs(np.diff(frames.astype(np.float32), axis=0)).mean(axis=(1, 2, 3))


# ------------------------------------------------------------------ (1) true 60 fps
def duplicate_check(frames: np.ndarray, declared_step: int = 1, declared_every_frame: np.ndarray | None = None) -> tuple[dict, list]:
    """declared_step: frames per animation step the timeline declares (1 = every frame is new).
    declared_every_frame: optional bool per transition, True where the timeline itself does not change (allowed duplicates)."""
    d = frame_diffs(frames)
    thr = float(hs("ambient.qa_motion.duplicate_frame_diff_max"))
    dup = d <= thr
    res = []
    allowed = np.zeros(len(d), dtype=bool)
    if declared_step > 1:
        idx = np.arange(len(d))
        allowed |= ((idx + 1) % declared_step) != 0  # inside a held step
    if declared_every_frame is not None:
        allowed |= ~np.asarray(declared_every_frame, dtype=bool)
    bad = dup & ~allowed
    # held runs longer than declared
    run, runs = 0, []
    for i, x in enumerate(dup):
        run = run + 1 if x else 0
        runs.append(run)
    longest = max(runs) if runs else 0
    tol = int(hs("ambient.qa_motion.held_run_tolerance_frames"))
    if bad.any():
        res.append(("error", f"{int(bad.sum())} duplicated or held frame transitions although the timeline declares motion on every frame (first at frame {int(np.argmax(bad)) + 1}); house key ambient.qa_motion.duplicate_frame_diff_max"))
    # stepped animation on the pixel grid can hold several steps while slow motion accumulates one pixel block; the limit is then
    # "no static second" (house key ambient.qa_motion.stepped_held_run_max_frames), not the declared step
    limit = max(1, declared_step - 1) + tol
    if declared_step > 1:
        limit = max(limit, int(hs("ambient.qa_motion.stepped_held_run_max_frames")))
    if longest > limit and not bad.any():
        res.append(("error", f"a held run of {longest} frames is longer than allowed ({limit} frames; declared step {declared_step}; house keys ambient.qa_motion.held_run_tolerance_frames and stepped_held_run_max_frames)"))
    return {"duplicate_transitions": int(dup.sum()), "undeclared_duplicates": int(bad.sum()), "longest_held_run": int(longest), "declared_step": declared_step}, res


def fps_check(path: str) -> tuple[dict, list]:
    import json
    import subprocess
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate,avg_frame_rate", "-of", "json", str(path)], capture_output=True, text=True, check=True, timeout=30).stdout
    st = json.loads(out)["streams"][0]
    def val(s):
        a, b = s.split("/")
        return float(a) / float(b) if float(b) else 0.0
    r, a = val(st["r_frame_rate"]), val(st["avg_frame_rate"])
    res = []
    if abs(r - 60) > 0.01 or abs(a - 60) > 0.01:
        res.append(("error", f"frame rate is {r} (average {a}), not 60 fps"))
    return {"r_frame_rate": r, "avg_frame_rate": a}, res


# ------------------------------------------------------------------ (2) warp detector
def ssim_map(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    cv2 = _cv2()
    C1, C2 = 6.5, 58.5
    k = (11, 11)
    ma, mb = cv2.GaussianBlur(a, k, 1.5), cv2.GaussianBlur(b, k, 1.5)
    va = cv2.GaussianBlur(a * a, k, 1.5) - ma * ma
    vb = cv2.GaussianBlur(b * b, k, 1.5) - mb * mb
    cab = cv2.GaussianBlur(a * b, k, 1.5) - ma * mb
    return ((2 * ma * mb + C1) * (2 * cab + C2)) / ((ma * ma + mb * mb + C1) * (va + vb + C2))


def align_translation(ref: np.ndarray, x: np.ndarray) -> np.ndarray:
    cv2 = _cv2()
    (dx, dy), _ = cv2.phaseCorrelate(ref.astype(np.float64), x.astype(np.float64))
    M = np.float32([[1, 0, -dx], [0, 1, -dy]])
    return cv2.warpAffine(x, M, (x.shape[1], x.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


def static_mask(frames: np.ndarray, pct: float = 40.0) -> np.ndarray:
    st = np.stack([gray(f) for f in frames])
    sd = st.std(axis=0)
    return sd < np.percentile(sd, pct)


def affine_params(ref: np.ndarray, x: np.ndarray):
    """ECC affine fit of x onto ref. Returns (aligned x, scale x, scale y, shear) or (translation-aligned, None) when ECC fails."""
    cv2 = _cv2()
    w = np.eye(2, 3, dtype=np.float32)
    try:
        _, w = cv2.findTransformECC(ref, x, w, cv2.MOTION_AFFINE, (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-5), None, 5)
    except cv2.error:
        return align_translation(ref, x), None
    al = cv2.warpAffine(x, w, (x.shape[1], x.shape[0]), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REFLECT)
    sx = float(np.hypot(w[0, 0], w[1, 0]))
    sy = float(np.hypot(w[0, 1], w[1, 1]))
    shear = float(abs(w[0, 0] * w[0, 1] + w[1, 0] * w[1, 1]) / max(1e-9, sx * sy))
    return al, (sx, sy, shear)


def warp_check(frames: np.ndarray, exclude: np.ndarray | None = None, lag: int = 6, stepped: bool = False) -> tuple[dict, list]:
    """exclude: bool per frame, True where a declared blur is active (skipped). lag: frames between the compared pair.
    Two signs of fakery: (a) after the best affine alignment the static regions still differ (mesh warp, ripple, liquify);
    (b) the best affine fit itself scales, stretches or shears the picture (Ken Burns zoom, stretch-as-animation)."""
    n = len(frames)
    static = static_mask(frames)
    vals, scale_dev, shears = [], [], []
    for i in range(0, n - lag, lag):
        if exclude is not None and (exclude[i] or exclude[i + lag]):
            continue
        a, b = gray(frames[i]), gray(frames[i + lag])
        al, par = affine_params(a, b)
        s = ssim_map(a, al)
        vals.append(float(np.percentile(s[static], 10)))
        if par:
            scale_dev.append(max(abs(par[0] - 1), abs(par[1] - 1)))
            shears.append(par[2])
    if not vals:
        return {"pairs": 0}, [("warning", "warp detector: no unblurred frame pairs to check")]
    # stepped pixel animation moves whole blocks of sprites at once, which dips a few pairs; judge the median of pairs there
    lo = float(np.median(vals)) if stepped else float(np.min(vals))
    scale_stat = (lambda v: float(np.median(v))) if stepped else (lambda v: float(np.percentile(v, 90)))
    lim = float(hs("ambient.qa_motion.warp_static_ssim_min"))
    res = []
    if lo < lim:
        res.append(("error", f"warp detector: aligned SSIM of static regions drops to {lo:.4f}, below {lim} (non-rigid deformation such as a mesh warp, ripple or liquify; house key ambient.qa_motion.warp_static_ssim_min)"))
    strain = []
    cv2 = _cv2()
    for i in range(0, n - lag, lag):
        if exclude is not None and (exclude[i] or exclude[i + lag]):
            continue
        a, b = gray(frames[i]), gray(frames[i + lag])
        f = cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 4, 21, 5, 7, 1.5, 0)
        u, v = f[..., 0], f[..., 1]
        ux = cv2.Sobel(u, cv2.CV_32F, 1, 0, ksize=3) / 8
        uy = cv2.Sobel(u, cv2.CV_32F, 0, 1, ksize=3) / 8
        vx = cv2.Sobel(v, cv2.CV_32F, 1, 0, ksize=3) / 8
        vy = cv2.Sobel(v, cv2.CV_32F, 0, 1, ksize=3) / 8
        e = np.sqrt(ux ** 2 + vy ** 2 + 0.5 * (uy + vx) ** 2)
        strain.append(float(np.percentile(e[static], 90)))
    st = float(np.median(strain)) if strain else 0.0
    stlim = float(hs("ambient.qa_motion.warp_flow_strain_max"))
    if st > stlim:
        res.append(("error", f"warp detector: local flow strain {st:.3f} on static regions above {stlim} (mesh warp, ripple or liquify; house key ambient.qa_motion.warp_flow_strain_max)"))
    sd = scale_stat(scale_dev) if scale_dev else 0.0
    sh = scale_stat(shears) if shears else 0.0
    slim = float(hs("ambient.qa_motion.affine_scale_dev_max"))
    hlim = float(hs("ambient.qa_motion.affine_shear_max"))
    if sd > slim:
        res.append(("error", f"warp detector: the picture is scaled or stretched by {sd * 100:.2f} percent per {lag} frames, above {slim * 100:.2f} percent (Ken Burns zoom or stretch used as animation; house key ambient.qa_motion.affine_scale_dev_max)"))
    if sh > hlim:
        res.append(("error", f"warp detector: affine shear {sh:.4f} above {hlim} (house key ambient.qa_motion.affine_shear_max)"))
    return {"pairs": len(vals), "lag": lag, "min_static_ssim": round(lo, 4), "median_static_ssim": round(float(np.median(vals)), 4), "limit": lim,
            "scale_dev_p90": round(sd, 5), "shear_p90": round(sh, 5), "flow_strain": round(st, 4)}, res


# ------------------------------------------------------------------ (3) edge smear / resampling blur
def acutance(g: np.ndarray) -> float | None:
    """Edge sharpness: median gradient magnitude divided by local contrast, on the strongest edge pixels (gradient maxima in the top 2 percent).
    0.5 is a one-pixel step edge; blur, smearing and upscaling lower it."""
    cv2 = _cv2()
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3) / 8
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3) / 8
    gm = np.hypot(gx, gy)
    mx = cv2.dilate(gm, np.ones((3, 3), np.uint8))
    k = np.ones((5, 5), np.uint8)
    c = cv2.dilate(g, k) - cv2.erode(g, k)
    sel = (gm >= mx - 1e-6) & (gm >= np.percentile(gm, 98)) & (c > 20)
    if sel.sum() < 5:
        return None
    return float(np.median(gm[sel] / c[sel]))


def edge_check(frames: np.ndarray, source_acutance: float | None, exclude: np.ndarray | None = None) -> tuple[dict, list]:
    """Ratio of the frames' edge acutance to the source plates' acutance. Frames inside a declared depth-of-field blur are excluded."""
    if source_acutance is None or source_acutance <= 0:
        return {"skipped": "no source plates given"}, [("warning", "edge-smear check skipped: pass the package so the source plates can be measured")]
    vals = []
    for i in range(0, len(frames), 3):
        if exclude is not None and exclude[i]:
            continue
        a = acutance(gray(frames[i]))
        if a is not None:
            vals.append(a)
    if not vals:
        return {"skipped": "no measurable edges outside declared blur intervals"}, []
    ratio = float(np.median(vals)) / source_acutance
    lim = float(hs("ambient.qa_motion.edge_acutance_ratio_min"))
    res = []
    if ratio < lim:
        res.append(("error", f"edge smear: edges are {ratio:.2f} times as sharp as the source plates, below {lim} (resampling blur, upscaling or an undeclared blur; house key ambient.qa_motion.edge_acutance_ratio_min)"))
    return {"edge_ratio": round(ratio, 3), "limit": lim, "frames_checked": len(vals)}, res


def source_acutance_of_plates(pkg: Path, manifest: dict) -> float | None:
    """Acutance of the sharpest source plate, each plate first brought to delivery scale (plates are stored with a bleed and at most at delivery scale)."""
    from PIL import Image
    vals = []
    W = manifest["canvas"]["delivery_width"]
    for pl in manifest.get("plates", []):
        f = Path(pkg) / pl["file"]
        if not f.is_file():
            continue
        im = Image.open(f).convert("RGB")
        s = im.width / (W + 2 * max(0, -pl["offset"][0]))
        if s > 1.01:
            im = im.resize((int(round(im.width / s)), int(round(im.height / s))), Image.BOX)
        a = acutance(gray(np.asarray(im)))
        if a:
            vals.append(a)
    return max(vals) if vals else None


# ------------------------------------------------------------------ subtle motion
def subtle_check(frames: np.ndarray, foreground_mask: np.ndarray | None = None, fps: int = 60) -> tuple[dict, list]:
    L = np.stack([gray(f) for f in frames])
    e = np.abs(np.diff(L, axis=0))
    mean = float(e.mean())
    res = []
    ceil = float(hs("ambient.subtle.motion_energy_ceiling"))
    if mean > ceil:
        res.append(("error", f"background motion energy {mean:.2f} above the subtle-motion ceiling {ceil} (house key ambient.subtle.motion_energy_ceiling)"))
    out = {"energy_mean": round(mean, 4), "ceiling": ceil}
    if foreground_mask is not None:
        fm = foreground_mask.astype(bool)
        if fm.shape != L.shape[1:]:
            res.append(("warning", "foreground mask size differs from the analysis frames"))
        elif fm.any() and (~fm).any():
            inside, outside = float(e[:, fm].mean()), float(e[:, ~fm].mean())
            ratio = outside / inside if inside > 1e-9 else float("inf")
            out.update({"foreground_energy": round(inside, 4), "background_energy": round(outside, 4), "background_to_foreground": round(ratio, 3)})
            lim = float(hs("ambient.subtle.foreground_motion_ratio_max"))
            if ratio > lim:
                res.append(("error", f"background motion is {ratio:.2f} times the foreground motion, above {lim} (the background must stay in the background; house key ambient.subtle.foreground_motion_ratio_max)"))
    return out, res
