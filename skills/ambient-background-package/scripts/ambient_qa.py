#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""QA for rendered ambient backgrounds (frames from a video or from the preview). Pure numpy. House keys: ambient.*

Checks:
  * motion energy: mean absolute luma difference between consecutive frames, per second. Every second must be at or above the minimum
    (no static stretches) and the whole-frame mean must stay below the maximum (nothing competes with the character or captions).
  * reserved zones (character, captions): the zone's energy relative to the whole frame stays below its ratio.
  * loop seam: the step across the loop boundary compared with the largest step elsewhere in the clip.
  * photosensitivity: relative-luminance flashes per second, general-flash rule of WCAG 2.3.1 (the Harding limits: a pair of opposing
    changes of 10 percent of maximum luminance or more, darker frame below 0.80, more than three per second over a quarter of the area
    fails). This is a screen for obvious violations and a stricter house limit; it is not the certified Harding test.
Luminance is computed from sRGB linearised values. Frames are uint8 (n, h, w, 3) at the energy grid (house key ambient.energy_grid_px).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "shared/scripts"))
import house_standards  # noqa: E402


def hs(key: str):
    return house_standards.get(key)


def luma(frames: np.ndarray) -> np.ndarray:
    f = frames.astype(np.float32)
    return 0.299 * f[..., 0] + 0.587 * f[..., 1] + 0.114 * f[..., 2]


def rel_luminance(frames: np.ndarray) -> np.ndarray:
    c = frames.astype(np.float32) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]


def step_energy(L: np.ndarray, rect=None) -> np.ndarray:
    """Per-transition mean abs luma difference (optionally inside rect = (x0, y0, x1, y1) in grid pixels)."""
    if rect is not None:
        x0, y0, x1, y1 = rect
        L = L[:, y0:y1, x0:x1]
    return np.abs(np.diff(L, axis=0)).mean(axis=(1, 2))


def per_second(e: np.ndarray, fps: int) -> list[float]:
    out = [float(e[i:i + fps].mean()) for i in range(0, len(e) - fps // 2, fps)]
    return out


def zone_rect_to_grid(rect, delivery, grid):
    sx, sy = grid[0] / delivery[0], grid[1] / delivery[1]
    x, y, w, h = rect
    return (max(0, int(x * sx)), max(0, int(y * sy)), min(grid[0], int(np.ceil((x + w) * sx))), min(grid[1], int(np.ceil((y + h) * sy))))


def seam_ratio(L: np.ndarray, loop_frames: int) -> float | None:
    if len(L) <= loop_frames:
        return None
    e = np.abs(np.diff(L, axis=0)).mean(axis=(1, 2))
    others = np.delete(e, loop_frames - 1)
    ref = float(others.max()) or 1e-6  # the largest step anywhere else (sprite cell swaps are legitimate spikes)
    return float(e[loop_frames - 1] / ref)  # transition from frame Lf-1 to frame Lf (the boundary)


def flash_stats(frames: np.ndarray, fps: int) -> dict:
    """Opposing luminance changes per pixel (hysteresis at the flash threshold), counted in sliding one second windows.
    Returns the worst flashes per second (changes / 2) over pixels and the share of pixels above the WCAG and house limits."""
    Y = rel_luminance(frames)
    n, h, w = Y.shape
    T = float(hs("ambient.flash_luminance_delta"))
    dark = float(hs("ambient.flash_dark_luminance_below"))
    ext = Y[0].copy()
    direction = np.zeros((h, w), dtype=np.int8)
    ev = np.zeros((n, h, w), dtype=np.uint8)
    for t in range(1, n):
        y = Y[t]
        up, dn = direction == 1, direction == -1
        und = direction == 0
        # undecided: a first swing of T or more fixes a direction
        sw_up = und & (y - ext >= T)
        sw_dn = und & (ext - y >= T)
        # rising: track the maximum, a drop of T from it is an opposing change
        ext_up = np.where(up & (y > ext), y, ext)
        rev_dn = up & (ext - y >= T) & (np.minimum(ext, y) < dark)
        ext_dn = np.where(dn & (y < ext), y, ext)
        rev_up = dn & (y - ext >= T) & (np.minimum(ext, y) < dark)
        new_ext = np.where(up & ~rev_dn, ext_up, np.where(dn & ~rev_up, ext_dn, ext))
        change = rev_dn | rev_up | (sw_up & (np.minimum(ext, y) < dark)) | (sw_dn & (np.minimum(ext, y) < dark))
        new_ext = np.where(rev_dn | rev_up | sw_up | sw_dn, y, new_ext)
        direction = np.where(rev_dn | sw_dn, -1, np.where(rev_up | sw_up, 1, direction)).astype(np.int8)
        ext = np.where(und & ~(sw_up | sw_dn), np.where(np.abs(y - ext) < T, ext, y), new_ext)
        ev[t] = change
    cs = np.cumsum(ev, axis=0, dtype=np.int32)
    win = cs[fps:] - cs[:-fps] if n > fps else cs[-1:]
    changes = win.max(axis=0) if len(win) else cs[-1]
    flashes = changes / 2.0
    wc, hw = float(hs("ambient.flash_max_per_second")), float(hs("ambient.flash_house_max_per_second"))
    return {"worst_flashes_per_s": float(flashes.max()), "area_pct_over_wcag": float((flashes > wc).mean() * 100), "area_pct_over_house": float((flashes > hw).mean() * 100),
            "global_flashes_per_s": _global_flashes(Y.mean(axis=(1, 2)), fps, T, dark)}


def concurrent_flash_stats(frames: np.ndarray, fps: int) -> dict:
    """WCAG 2.3.1 / ITU-R BT.1702 concurrent regional luminance flash screen (Issue #40).

    Tests whole-frame mean luminance AND a dense overlapping grid of >= flash_area_pct_max windows
    (aspect-matched boxes, horizontal strips, vertical strips). A window transition counts only when both
    its mean luminance swings >= T (with darker < dark) AND >= 50% of its pixels move in the same direction,
    eliminating false positives from out-of-phase scrolling 16-bit textures while catching full, partial (>=25%),
    and counter-phase flashes."""
    Y = rel_luminance(frames)
    n, h, w = Y.shape
    T = float(hs("ambient.flash_luminance_delta"))
    dark = float(hs("ambient.flash_dark_luminance_below"))
    area_frac = float(hs("ambient.flash_area_pct_max")) / 100.0
    wc, hw = float(hs("ambient.flash_max_per_second")), float(hs("ambient.flash_house_max_per_second"))

    wins: list[tuple[int, int, int, int]] = []
    side = float(np.sqrt(area_frac))
    bh, bw = max(1, int(round(h * side))), max(1, int(round(w * side)))
    sy = max(1, (h - bh) // 4) if h > bh else 1
    sx = max(1, (w - bw) // 4) if w > bw else 1
    ys = sorted(set(list(range(0, h - bh + 1, sy)) + [max(0, h - bh)]))
    xs = sorted(set(list(range(0, w - bw + 1, sx)) + [max(0, w - bw)]))
    for y0 in ys:
        for x0 in xs:
            wins.append((y0, y0 + bh, x0, x0 + bw))
    sh = max(1, int(round(h * area_frac)))
    for y0 in sorted(set(list(range(0, h - sh + 1, max(1, sh // 2))) + [max(0, h - sh)])):
        wins.append((y0, y0 + sh, 0, w))
    sw = max(1, int(round(w * area_frac)))
    for x0 in sorted(set(list(range(0, w - sw + 1, max(1, sw // 2))) + [max(0, w - sw)])):
        wins.append((0, h, x0, x0 + sw))

    worst_win_fps = 0.0
    for y0, y1, x0, x1 in wins:
        sub = Y[:, y0:y1, x0:x1]
        means = sub.mean(axis=(1, 2))
        ext_m = means[0]
        ext_f = sub[0]
        d = 0
        ev = np.zeros(n, dtype=np.int32)
        for t in range(1, n):
            v = means[t]
            if d == 0:
                if abs(v - ext_m) >= T:
                    want_up = v > ext_m
                    coh = float(((sub[t] - ext_f >= T * 0.5) if want_up else (ext_f - sub[t] >= T * 0.5)).mean())
                    if coh >= 0.5:
                        d, ext_m, ext_f = (1 if want_up else -1), v, sub[t]
            elif d == 1:
                if v > ext_m:
                    ext_m, ext_f = v, sub[t]
                elif ext_m - v >= T and min(ext_m, v) < dark:
                    coh = float((ext_f - sub[t] >= T * 0.5).mean())
                    if coh >= 0.5:
                        ev[t], d, ext_m, ext_f = 1, -1, v, sub[t]
            else:
                if v < ext_m:
                    ext_m, ext_f = v, sub[t]
                elif v - ext_m >= T and min(ext_m, v) < dark:
                    coh = float((sub[t] - ext_f >= T * 0.5).mean())
                    if coh >= 0.5:
                        ev[t], d, ext_m, ext_f = 1, 1, v, sub[t]
        cs = np.cumsum(ev)
        fl = float(((cs[fps:] - cs[:-fps]).max() if n > fps else cs[-1]) / 2.0)
        if fl > worst_win_fps:
            worst_win_fps = fl

    glob = _global_flashes(Y.mean(axis=(1, 2)), fps, T, dark)
    return {
        "worst_flashes_per_s": float(max(worst_win_fps, glob)),
        "area_pct_over_wcag": float(area_frac * 100.0 if worst_win_fps > wc else 0.0),
        "area_pct_over_house": float(area_frac * 100.0 if worst_win_fps > hw else 0.0),
        "global_flashes_per_s": float(glob),
    }


def _global_flashes(y: np.ndarray, fps: int, T: float, dark: float) -> float:
    ext, d, ev = y[0], 0, np.zeros(len(y), dtype=np.int32)
    for t in range(1, len(y)):
        v = y[t]
        if d == 0:
            if abs(v - ext) >= T:
                d, ext = (1 if v > ext else -1), v
        elif d == 1:
            if v > ext:
                ext = v
            elif ext - v >= T and min(ext, v) < dark:
                ev[t], d, ext = 1, -1, v
        else:
            if v < ext:
                ext = v
            elif v - ext >= T and min(ext, v) < dark:
                ev[t], d, ext = 1, 1, v
    cs = np.cumsum(ev)
    return float(((cs[fps:] - cs[:-fps]).max() if len(y) > fps else cs[-1]) / 2.0)


def analyze(frames: np.ndarray, manifest: dict, fps: int = 60) -> dict:
    """All QA numbers and the list of (level, message) results."""
    L = luma(frames)
    e = step_energy(L)
    sec = per_second(e, fps)
    res: list[tuple[str, str]] = []
    lo, hi = float(hs("ambient.motion_energy_min_per_s")), float(hs("ambient.motion_energy_max"))
    for k, v in enumerate(sec):
        if v < lo:
            res.append(("error", f"second {k}: motion energy {v:.3f} below {lo} (static stretch; house key ambient.motion_energy_min_per_s)"))
    if float(e.mean()) > hi:
        res.append(("error", f"whole-frame motion energy {e.mean():.2f} above {hi} (competes with the character and captions; house key ambient.motion_energy_max)"))
    delivery = (manifest["canvas"]["delivery_width"], manifest["canvas"]["delivery_height"])
    grid = (frames.shape[2], frames.shape[1])
    cap = float(hs("ambient.zone_energy_ratio_max"))
    zones = {}
    gmean = float(e.mean()) or 1e-9
    for z in manifest.get("reserved_zones", []):
        r = zone_rect_to_grid(z["rect"], delivery, grid)
        ze = float(step_energy(L, r).mean())
        ratio = ze / gmean
        zones[z["name"]] = round(ratio, 3)
        lim = min(float(z.get("max_energy_ratio", cap)), cap)
        if ratio > lim:
            res.append(("error", f"zone {z['name']}: motion {ratio:.2f} times the frame average, above {lim} (keep ambient motion away from the character and captions)"))
    loopf = int(round(manifest["loop"]["length_s"] * fps))
    sr = seam_ratio(L, loopf)
    if sr is None:
        res.append(("warning", f"clip has {len(frames)} frames, a loop is {loopf}: render at least one frame more than a loop to check the seam"))
    elif sr > float(hs("ambient.loop_seam_ratio_max")):
        res.append(("error", f"loop seam step is {sr:.2f} times the largest other step, above {hs('ambient.loop_seam_ratio_max')} (house key ambient.loop_seam_ratio_max)"))
    fs = flash_stats(frames, fps)
    area = float(hs("ambient.flash_area_pct_max"))
    if fs["worst_flashes_per_s"] > float(hs("ambient.flash_max_per_second")) and fs["area_pct_over_wcag"] >= area:
        res.append(("error", f"photosensitivity: more than {hs('ambient.flash_max_per_second')} flashes per second over {fs['area_pct_over_wcag']:.0f} percent of the frame (WCAG 2.3.1)"))
    if fs["global_flashes_per_s"] > float(hs("ambient.flash_max_per_second")):
        res.append(("error", f"photosensitivity: whole-frame luminance flashes {fs['global_flashes_per_s']:.1f} per second (WCAG 2.3.1)"))
    if fs["area_pct_over_house"] >= area or fs["global_flashes_per_s"] > float(hs("ambient.flash_house_max_per_second")):
        res.append(("error", f"flashes above the house limit of {hs('ambient.flash_house_max_per_second')} per second (house key ambient.flash_house_max_per_second)"))
    return {"energy_per_second": [round(v, 4) for v in sec], "energy_mean": round(float(e.mean()), 4), "zone_ratio": zones,
            "seam_ratio": None if sr is None else round(sr, 3), "flash": {k: round(v, 3) for k, v in fs.items()}, "results": res, "ok": not any(l == "error" for l, _ in res)}


def decode_video(path: str, grid: tuple[int, int], fps: int = 60, seconds: float | None = None) -> np.ndarray:
    cmd = [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-i", str(path)]
    if seconds:
        cmd += ["-t", str(seconds)]
    cmd += ["-vf", f"fps={fps},scale={grid[0]}:{grid[1]}:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True, timeout=900).stdout
    frame = grid[0] * grid[1] * 3
    n = len(raw) // frame
    return np.frombuffer(raw[: n * frame], dtype=np.uint8).reshape(n, grid[1], grid[0], 3)
