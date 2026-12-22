#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""matte_flicker.py ALPHA_VIDEO SOURCE_VIDEO [--face-box x,y,w,h] [--max-frames N] [--json OUT]

Temporal-flicker gate for a presenter matte (house qa_thresholds.matte_flicker). Four numbers, all on frames where the SOURCE is
static (box-9 mean |dY| < motion_thr and no smoothed |dY| > 2*motion_thr within 4 px), because an alpha change where nothing moved is flicker, not motion:
  edge_flicker_mean / edge_flicker_p95  mean |alpha_t - alpha_t-1| (8-bit) on the edge band (0.02 < alpha < 0.98, dilated 3 px)
  flash_frames                          frames where 'pop' pixels (|dalpha| > 0.5 on static source) exceed flash_area_pct of the presenter area
  interior_hole_pct_max                 worst frame: % of the solid core (5-frame median alpha > 0.9, eroded) with alpha < 0.5 (transient holes)
  fog_pct_max / fog_dalpha_mean         background fog: partial alpha (0.03-0.6) farther than 2.8 % of the width from the solid person, as % of the frame
                                        (worst frame) and mean |dalpha| on it (8-bit); invisible on a dark background, obvious on a light one
  face_alpha_min / face_dalpha_p95      face-interior box: lowest mean alpha, and p95 of mean |dalpha| (8-bit) frame to frame
Face box: --face-boxes (per-frame tracked YuNet boxes, preferred), --face-box as fractions of the frame, else the alpha head heuristic (top 22 % of the silhouette, inner 60 % of its columns).
Exit 0 pass, 1 fail, 2 bad input (including ALPHA and SOURCE frame counts that differ). Thresholds are INTERIM until calibrated on real takes (see the house key status)."""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
sys.path.insert(0, os.path.join(HERE, "../../matte-temporal-smoothing/scripts"))


def _box_blur(x, k):
    """Box mean with edge replication (numpy only, so the tests need no OpenCV)."""
    r = k // 2
    p = np.pad(np.asarray(x, np.float64), r, mode="edge")   # float64: a float32 cumsum over a 1080x1920 frame loses the low bits of the window sums
    c = p.cumsum(0, dtype=np.float64).cumsum(1, dtype=np.float64)
    c = np.pad(c, ((1, 0), (1, 0)))
    s = c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]
    return s / float(k * k)


def _dilate(m, r):
    out = m.copy()
    for _ in range(r):
        o = out.copy()
        o[1:] |= out[:-1]; o[:-1] |= out[1:]; o[:, 1:] |= out[:, :-1]; o[:, :-1] |= out[:, 1:]
        out = o
    return out


def _erode(m, r):
    return ~_dilate(~m, r)


def _fill_enclosed_holes(mask: np.ndarray) -> np.ndarray:
    """Fill enclosed False holes inside a boolean foreground mask (uses scipy if available, else pure-numpy iterative DFS)."""
    try:
        from scipy import ndimage
        return ndimage.binary_fill_holes(mask)
    except ImportError:
        h, w = mask.shape
        bg = ~mask
        ext = np.zeros_like(bg)
        stack = []
        for x in range(w):
            if bg[0, x] and not ext[0, x]: ext[0, x] = True; stack.append((0, x))
            if bg[h - 1, x] and not ext[h - 1, x]: ext[h - 1, x] = True; stack.append((h - 1, x))
        for y in range(h):
            if bg[y, 0] and not ext[y, 0]: ext[y, 0] = True; stack.append((y, 0))
            if bg[y, w - 1] and not ext[y, w - 1]: ext[y, w - 1] = True; stack.append((y, w - 1))
        while stack:
            cy, cx = stack.pop()
            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                if 0 <= ny < h and 0 <= nx < w and bg[ny, nx] and not ext[ny, nx]:
                    ext[ny, nx] = True; stack.append((ny, nx))
        return ~ext


def _trailing_ghost_islands(a: np.ndarray, sc: float, min_px: int) -> tuple[int, int]:
    """Count partial-alpha (0.08..0.60) islands detached from the dilated solid core."""
    solid = a >= 0.60
    rim = _dilate(solid, max(3, int(round(4.0 * sc))))
    ghost = (a >= 0.08) & (a < 0.60) & (~rim)
    if int(ghost.sum()) < min_px:
        return 0, 0
    try:
        from scipy import ndimage
        labels, num = ndimage.label(ghost)
        if num == 0:
            return 0, 0
        counts = np.bincount(labels.ravel())[1:]
        big = counts[counts >= min_px]
        return int(len(big)), int(big.sum())
    except ImportError:
        h, w = ghost.shape
        seen = np.zeros_like(ghost)
        islands = 0
        total_px = 0
        ys, xs = np.nonzero(ghost)
        for sy, sx in zip(ys.tolist(), xs.tolist()):
            if seen[sy, sx]:
                continue
            stack = [(sy, sx)]
            seen[sy, sx] = True
            cnt = 0
            while stack:
                cy, cx = stack.pop()
                cnt += 1
                for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if 0 <= ny < h and 0 <= nx < w and ghost[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
            if cnt >= min_px:
                islands += 1
                total_px += cnt
        return islands, total_px


def face_box_from_alpha(a, frac=0.22, inner=0.6):
    """Face-interior box from a silhouette: rows in the top frac of the person's vertical extent, inner share of its columns."""
    m = a > 0.5
    rows = np.where(m.any(1))[0]
    if rows.size == 0:
        return None
    y0, y1 = rows[0], rows[-1]
    hh = max(4, int((y1 - y0 + 1) * frac))
    ya, yb = y0 + hh // 4, y0 + hh   # skip the hair crown, where alpha is legitimately soft
    cols = np.where(m[ya:yb].any(0))[0]
    if cols.size == 0:
        return None
    cx, cw = (cols[0] + cols[-1]) / 2.0, (cols[-1] - cols[0] + 1) * inner
    xa, xb = int(cx - cw / 2), int(cx + cw / 2) + 1
    return ya, yb, max(0, xa), xb


def static_mask(y, py, thr, box):
    """True where the source did not move: box mean |dY| < thr AND no 3x3-smoothed |dY| > 2*thr within box//2 px.
    The second test stops a thin moving edge (diluted by the box mean) from counting as static; a flickering matte
    never changes the source, so a stricter static mask cannot hide flicker."""
    d = np.abs(y - py)
    moving = _dilate(_box_blur(d, 3) > 2.0 * thr, box // 2)
    return (_box_blur(d, box) < thr) & ~moving


DEFAULTS = {
    "motion_thr": 6.0, "motion_box": 9, "flash_area_pct": 0.5, "core_erode_px": 4,
    "fog_near_frac": 0.028, "fog_alpha_hi": 0.6,
    "glasses_roi_alpha_thr": 0.45, "glasses_close_px_at_540": 0.0, "glasses_hole_min_px_at_540": 32,
}


def measure(alphas, lumas, face_box=None, params=None, visible=None):
    """alphas: iterable of float alpha frames in [0,1]; lumas: iterable of luma frames (0-255). Returns the metric dict.

    visible: optional per-frame bools. Hidden frames (presenter covered by a cutaway) are excluded from the
    score and break temporal pairing so a hidden-frame hold cannot quietly improve the metric.
    """
    p = dict(DEFAULTS, **(params or {}))
    win = collections.deque(maxlen=5)
    edge, face_d, face_mean, holes = [], [], [], []
    fog_pct, fog_d = [], []; pfog = None
    flash = 0; n = 0; pa = py = None
    excluded = 0
    hidden_holds = []
    vis_iter = iter(visible) if visible is not None else None
    enclosed_hole_frames = 0; enclosed_hole_px_max = 0
    trailing_ghost_frames = 0; trailing_ghost_islands_max = 0; trailing_ghost_px_max = 0
    for a, y in zip(alphas, lumas):
        a = np.asarray(a, np.float32); y = np.asarray(y, np.float32); n += 1
        shown = True if vis_iter is None else bool(next(vis_iter, True))
        if not shown:
            excluded += 1
            if pa is not None and np.array_equal(a, pa):
                hidden_holds.append(n - 1)
            win.clear()
            pa = py = None
            pfog = None
            continue
        h, w = a.shape
        sc = w / 540.0
        g_islands, g_px = _trailing_ghost_islands(a, sc, max(12, int(round(20.0 * (sc ** 2)))))
        if g_islands > 0:
            trailing_ghost_frames += 1
            trailing_ghost_islands_max = max(trailing_ghost_islands_max, g_islands)
            trailing_ghost_px_max = max(trailing_ghost_px_max, g_px)
        win.append(a)
        # fog: partial alpha (0.03-0.6) farther than fog_near_frac*width from the solid person (alpha >= 0.6); source-motion independent
        rr = max(3, int(round(p["fog_near_frac"] * w)))
        near = _box_blur((a >= p["fog_alpha_hi"]).astype(np.float32), 2 * rr + 1) > 0
        fog = (a > 0.03) & (a < p["fog_alpha_hi"]) & ~near
        fog_pct.append(100.0 * float(fog.mean()))
        if pa is not None and pfog is not None and (fog.any() or pfog.any()):
            fog_d.append(float(np.abs(a - pa)[fog | pfog].mean()) * 255.0)
        pfog = fog
        if len(win) == win.maxlen:   # transient holes: the 5-frame median says solid, this frame says hole
            mid = win[2]
            core = _erode(np.median(np.stack(win), 0) > 0.9, p["core_erode_px"])
            if core.any():
                holes.append(100.0 * float(((mid < 0.5) & core).sum()) / float(core.sum()))
        if face_box is not None:
            # one (x, y, w, h) fraction box for the whole clip, or a list of them, one per frame (tracked face, preferred)
            fx, fy, fw, fh = face_box[min(n - 1, len(face_box) - 1)] if isinstance(face_box[0], (list, tuple)) else face_box
            fb = (max(0, int(fy * h)), min(h, int((fy + fh) * h)), max(0, int(fx * w)), min(w, int((fx + fw) * w)))
            # Expanded eye/glasses ROI: catch enclosed lens/face holes (even angled/outer-rim ones missed by core holes)
            gx0 = max(0, int((fx - 0.35 * fw) * w)); gx1 = min(w, int((fx + 1.35 * fw) * w))
            gy0 = max(0, int((fy - 0.25 * fh) * h)); gy1 = min(h, int((fy + 0.75 * fh) * h))
            if gx1 > gx0 + 4 and gy1 > gy0 + 4:
                sc = w / 540.0
                top_h = min(h, gy1 + max(8, int(round(20.0 * sc))))
                fg_top = a[:top_h, :] >= float(p["glasses_roi_alpha_thr"])
                if fg_top[gy0:gy1, gx0:gx1].any():
                    cr = max(0, int(round(float(p["glasses_close_px_at_540"]) * sc)))
                    closed = fg_top if cr == 0 else _erode(_dilate(fg_top, cr), cr)
                    filled = _fill_enclosed_holes(closed)
                    pure_holes = (filled & ~closed)[gy0:gy1, gx0:gx1]
                    hole_px = int(pure_holes.sum())
                    min_px = int(round(float(p["glasses_hole_min_px_at_540"]) * (sc ** 2)))
                    if hole_px > enclosed_hole_px_max:
                        enclosed_hole_px_max = hole_px
                    if hole_px > min_px:
                        enclosed_hole_frames += 1
        else:
            fb = face_box_from_alpha(np.median(np.stack(win), 0) if len(win) >= 3 else a)
        if fb is not None:
            face_mean.append(float(a[fb[0]:fb[1], fb[2]:fb[3]].mean()))
        if pa is not None:
            static = static_mask(y, py, p["motion_thr"], int(p["motion_box"]))
            d = np.abs(a - pa)
            band = _dilate(((a > 0.02) & (a < 0.98)) | ((pa > 0.02) & (pa < 0.98)), 3) & static
            if band.any():
                edge.append(float(d[band].mean()) * 255.0)
            area = max(1.0, float((a > 0.5).sum()))
            if 100.0 * float(((d > 0.5) & static).sum()) / area > p["flash_area_pct"]:
                flash += 1
            if fb is not None:
                face_d.append(float(d[fb[0]:fb[1], fb[2]:fb[3]].mean()) * 255.0)
        pa, py = a, y
    pct = lambda v, q: round(float(np.percentile(v, q)), 3) if v else None
    return {
        "frames": n,
        "edge_flicker_mean": round(float(np.mean(edge)), 3) if edge else None,
        "edge_flicker_p95": pct(edge, 95),
        "flash_frames": flash,
        "interior_hole_pct_max": round(max(holes), 4) if holes else 0.0,
        "face_alpha_min": round(min(face_mean), 4) if face_mean else None,
        "face_dalpha_p95": pct(face_d, 95),
        "fog_pct_mean": round(float(np.mean(fog_pct)), 4),
        "fog_pct_max": round(float(np.max(fog_pct)), 4),
        "fog_dalpha_mean": round(float(np.mean(fog_d)), 3) if fog_d else 0.0,
        "face_enclosed_hole_frames": enclosed_hole_frames,
        "face_enclosed_hole_px_max": enclosed_hole_px_max,
        "trailing_ghost_frames": trailing_ghost_frames,
        "trailing_ghost_islands_max": trailing_ghost_islands_max,
        "trailing_ghost_px_max": trailing_ghost_px_max,
        "excluded_frames": excluded,
        "hidden_frame_holds": hidden_holds,
    }


def _visibility_mask(n_frames, exclude_ranges, visibility_json):
    if not exclude_ranges and not visibility_json:
        return None
    visible = [True] * int(n_frames)
    if exclude_ranges:
        for part in str(exclude_ranges).split(","):
            part = part.strip()
            if not part:
                continue
            if ":" not in part:
                raise ValueError(f"exclude range must be START:END, got {part!r}")
            a, b = part.split(":", 1)
            lo, hi = int(a), int(b)
            for i in range(max(0, lo), min(n_frames - 1, hi) + 1):
                visible[i] = False
    if visibility_json:
        raw = json.loads(open(visibility_json, encoding="utf-8").read())
        if isinstance(raw, dict) and isinstance(raw.get("visible"), list):
            flags = raw["visible"]
            if len(flags) != n_frames:
                raise ValueError(f"visibility list has {len(flags)} frames, clip has {n_frames}")
            visible = [bool(v) and visible[i] for i, v in enumerate(flags)]
        elif isinstance(raw, dict) and raw.get("schema") == "vp.alpha_timeline.v1":
            total = int(raw.get("total_frames") or 0)
            if total != n_frames:
                raise ValueError(
                    f"alpha timeline frames {total} != matte frames {n_frames}; refusing to guess hidden ranges"
                )
            covered = [False] * n_frames
            for sh in raw.get("shots") or []:
                if not isinstance(sh, dict):
                    continue
                if str(sh.get("layout") or "") not in ("presenter", "split"):
                    continue
                lo = int(sh.get("global_from_frame") or 0)
                hi = int(sh.get("global_to_frame") or 0)
                for i in range(max(0, lo), min(n_frames, hi)):
                    covered[i] = True
            visible = [covered[i] and visible[i] for i in range(n_frames)]
        else:
            raise ValueError("visibility json must be vp.alpha_timeline.v1 or {visible:[...]}")
    return visible


def thresholds():
    import house_standards
    return house_standards.get("qa_thresholds.matte_flicker")


def verdict(m, t):
    fails = []
    def chk(name, ok):
        if not ok:
            fails.append(name)
    chk("edge_flicker_mean", m["edge_flicker_mean"] is not None and m["edge_flicker_mean"] <= t["edge_flicker_mean_max"])
    chk("edge_flicker_p95", m["edge_flicker_p95"] is not None and m["edge_flicker_p95"] <= t["edge_flicker_p95_max"])
    chk("flash_frames", m["flash_frames"] <= t["flash_frames_max"])
    chk("interior_hole_pct_max", m["interior_hole_pct_max"] <= t["interior_hole_pct_max"])
    chk("face_alpha_min", m["face_alpha_min"] is not None and m["face_alpha_min"] >= t["face_alpha_min"])
    chk("face_dalpha_p95", m["face_dalpha_p95"] is not None and m["face_dalpha_p95"] <= t["face_dalpha_p95_max"])
    chk("fog_pct_max", m["fog_pct_max"] <= t["fog_pct_max_max"])
    chk("fog_dalpha_mean", m["fog_dalpha_mean"] <= t["fog_dalpha_mean_max"])
    if "face_enclosed_hole_frames" in m and "face_enclosed_hole_frames_max" in t:
        chk("face_enclosed_hole_frames", m["face_enclosed_hole_frames"] <= t["face_enclosed_hole_frames_max"])
    if "trailing_ghost_islands_max" in t:
        chk("trailing_ghost_islands_max", m["trailing_ghost_islands_max"] <= t["trailing_ghost_islands_max"])
    return fails


def validate_face_boxes(boxes, n_frames):
    """Error text for an unusable face-box list, else None. One [x,y,w,h] fraction box per frame is required: an empty list or a list
    shorter than the clip would silently reuse the last box (or crash), so it is bad input (exit 2), never a pass."""
    if not isinstance(boxes, (list, tuple)) or len(boxes) == 0:
        return "face boxes are empty: one [x, y, w, h] fraction box per frame is required"
    if len(boxes) < n_frames:
        return f"face boxes cover {len(boxes)} frames but the clip has {n_frames}: one box per frame is required"
    for i, b in enumerate(boxes):
        if not isinstance(b, (list, tuple)) or len(b) != 4 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0.0 <= v <= 1.0 for v in b):
            return f"face box {i} is not four fractions in [0, 1]: {b!r}"
        if b[2] <= 0 or b[3] <= 0:
            return f"face box {i} has no area: {b!r}"
    return None


def count_frames(path):
    import subprocess
    out = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames",
                          "-of", "csv=p=0", path], capture_output=True, text=True, check=True, timeout=60).stdout.strip()
    return int(out.split(",")[0])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("alpha"); ap.add_argument("source")
    ap.add_argument("--face-box", help="x,y,w,h as fractions of the frame")
    ap.add_argument("--face-boxes", help="JSON file: list of [x,y,w,h] fractions, one per frame (tracked face box; overrides --face-box)")
    ap.add_argument("--max-frames", type=int, default=100000); ap.add_argument("--json")
    ap.add_argument("--size", help="WxH: decode both clips at this size (the calibrated 540x960; qa_gate.sh passes it); default: the alpha size")
    ap.add_argument("--max-ghost-islands", type=int, default=None, help="Optional upper limit on detached trailing ghost islands per frame")
    ap.add_argument("--exclude-ranges", default=None, help="Comma-separated inclusive frame ranges to exclude, e.g. 969:1025")
    ap.add_argument("--visibility-json", default=None, help="alpha_timeline.json or {visible:[bool]} listing presenter-visible frames")
    a = ap.parse_args(argv)
    from _vio import probe_wh, read_frames
    try:
        w, h = probe_wh(a.alpha)
        if a.size:
            w, h = (int(v) for v in a.size.lower().split("x"))
            if w < 16 or h < 16:
                raise ValueError(f"--size {a.size} is too small")
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": str(e)})); return 2
    na, ns = count_frames(a.alpha), count_frames(a.source)
    if na != ns:   # a one-frame offset misaligns the static mask and inflates every number (found on the 2026-12-12 baseline)
        print(json.dumps({"error": f"frame count differs: alpha {na}, source {ns}; decode both through the same pipeline"})); return 2
    t = thresholds()
    try:
        fb = tuple(float(v) for v in a.face_box.split(",")) if a.face_box else None
        if fb is not None:
            err = validate_face_boxes([fb], 1)
            if err:
                print(json.dumps({"error": "--face-box: " + err})); return 2
        if a.face_boxes:
            with open(a.face_boxes, encoding="utf-8") as fh:
                raw = json.load(fh)
            err = validate_face_boxes(raw, na)
            if err:
                print(json.dumps({"error": err})); return 2
            fb = [tuple(b) for b in raw]
    except (OSError, ValueError, TypeError) as e:
        print(json.dumps({"error": f"face boxes unreadable: {e}"})); return 2
    def lim(g):
        for i, f in enumerate(g):
            if i >= a.max_frames:
                break
            yield f
    al = (f.astype(np.float32) / 255.0 for f in lim(read_frames(a.alpha, w, h)))
    lu = lim(read_frames(a.source, w, h))
    visible = _visibility_mask(na, a.exclude_ranges, a.visibility_json)
    m = measure(al, lu, fb, {
        "motion_thr": t["motion_thr"], "motion_box": t["motion_box"], "flash_area_pct": t["flash_area_pct"],
        "fog_near_frac": t["fog_near_frac"], "fog_alpha_hi": t["fog_alpha_hi"],
        "glasses_roi_alpha_thr": t["glasses_roi_alpha_thr"], "glasses_close_px_at_540": t["glasses_close_px_at_540"],
        "glasses_hole_min_px_at_540": t["glasses_hole_min_px_at_540"],
    }, visible=visible)
    if visible is not None:
        hidden = [i for i, v in enumerate(visible) if not v]
        if hidden:
            print(f"matte_flicker: excluded {len(hidden)} presenter-hidden frames ({hidden[0]}-{hidden[-1]})", file=sys.stderr)
        if m.get("hidden_frame_holds"):
            print("matte_flicker: hidden-frame alpha holds " + ",".join(str(i) for i in m["hidden_frame_holds"]), file=sys.stderr)
    if m["frames"] < 2:
        print(json.dumps({"error": "fewer than 2 frames", **m})); return 2
    m["fails"] = verdict(m, t)
    if a.max_ghost_islands is not None:
        if m["trailing_ghost_islands_max"] > a.max_ghost_islands:
            m["fails"].append("trailing_ghost_islands_max")
    m["pass"] = not m["fails"]
    s = json.dumps(m)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            fh.write(s + "\n")
    print(s)
    return 0 if m["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
