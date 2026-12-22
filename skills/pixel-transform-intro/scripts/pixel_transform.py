#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""pixel_transform.py: reference model and QA of the 8-bit pixel transformation intro from the retro "Control" v4 render.

The effect (see skills/pixel-transform-intro/SKILL.md): a spring punch-in with a decaying shake on the A-roll, then a 12-frame stepped
8-bit pixel dissolve (12 x 22 cells, seeded random order, ink cells with a diagonal accent pattern, never over the face), a hard cut to a
typed retro title card, and a reverse dissolve back into the plate. This file reproduces the maths exactly (Remotion random and spring
included) so a render can be predicted, measured and failed mechanically.

Usage:
  pixel_transform.py params                           print the v4 parameters
  pixel_transform.py cells FRAME [--reverse] [--box x0,y0,x1,y1]    which cells are drawn at a dissolve-local frame, as JSON
  pixel_transform.py mask FRAME OUT.png [--reverse] [--box ...]     RGBA mask of that frame (what Remotion paints)
  pixel_transform.py timeline FRAME                   cold-open state at a frame: plate zoom, shake, typed characters, which layer
  pixel_transform.py check VIDEO --start N [--len N] [--reverse] [--keepout-json F --keepout-offset K] [--scale-from-cold-open]
                                                      (K = the plate frame shown at sequence frame 0, e.g. 560 for v4; index = K + start + i)
                                                      measure a rendered dissolve against the model; exit 1 on FAIL
Numbers for the QA come from shared/house-standards.json (pixel_transform.*).
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "shared" / "scripts"))
import house_standards  # noqa: E402
import remotion_math as rm  # noqa: E402

PARAMS_PATH = HERE.parent / "templates" / "pixel-transform-intro.v4.json"


def load_params(path: str | Path | None = None) -> dict:
    return json.loads(Path(path or PARAMS_PATH).read_text(encoding="utf-8"))


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def threshold(params: dict, r: int, c: int) -> float:
    return rm.random(params["dissolve"]["seed"].format(r=r, c=c))


def cell_rect(params: dict, r: int, c: int) -> tuple[float, float, float, float]:
    g = params["grid"]
    return c * g["pitch_x"], r * g["pitch_y"], c * g["pitch_x"] + g["cell_w"], r * g["pitch_y"] + g["cell_h"]


def hits_keepout(params: dict, r: int, c: int, box) -> bool:
    if not box:
        return False
    x0, y0, x1, y1 = cell_rect(params, r, c)
    # the original compares left < box right, right > box left, top < box bottom, bottom > box top
    return x0 < box[2] and x1 > box[0] and y0 < box[3] and y1 > box[1]


def cells(params: dict, frame: int, reverse: bool = False, box=None) -> list[tuple[int, int, str]]:
    """Cells drawn at dissolve-local frame (row, col, 'ink'|'accent') in paint order (later cells paint over earlier ones)."""
    d, g = params["dissolve"], params["grid"]
    p = frame / d["len_frames"]
    out = []
    for r in range(g["rows"]):
        for c in range(g["cols"]):
            th = threshold(params, r, c)
            if hits_keepout(params, r, c, box):
                continue
            if (th > p) if reverse else (th < p):
                out.append((r, c, "accent" if (r + c) % d["accent_every"] == 0 else "ink"))
    return out


def _snap(v: float) -> int:
    return int(math.floor(v + 0.5))


def mask(params: dict, frame: int, reverse: bool = False, box=None) -> np.ndarray:
    """RGBA uint8 mask, cell edges snapped like a browser snaps layout boxes to device pixels."""
    f = params["frame"]
    m = np.zeros((f["h"], f["w"], 4), np.uint8)
    cols = {"ink": hex_rgb(params["dissolve"]["ink"]), "accent": hex_rgb(params["dissolve"]["accent"])}
    for r, c, kind in cells(params, frame, reverse, box):
        x0, y0, x1, y1 = (_snap(v) for v in cell_rect(params, r, c))
        m[max(0, y0):min(f["h"], y1), max(0, x0):min(f["w"], x1), :3] = cols[kind]
        m[max(0, y0):min(f["h"], y1), max(0, x0):min(f["w"], x1), 3] = 255
    return m


def keepout_box(params: dict, raw_box, scale: float, reverse: bool = False):
    """The face box for a dissolve frame: v4 maps the raw box through the plate zoom about origin_px and grows it by pad_px.
    The reverse wipe uses the main plate's own origin and padding (cold_open.reverse_dissolve.keepout)."""
    if reverse:
        k = params["cold_open"]["reverse_dissolve"]["keepout"]
        ox, oy = k["origin_px"]
        pad = k["pad_px"]
    else:
        ox, oy = params["cold_open"]["plate_zoom"]["origin_px"]
        pad = params["dissolve"]["keepout"]["pad_px"]
    if raw_box is None:
        return params["dissolve"]["keepout"]["fallback_box"]
    m = lambda x, o: o + (x - o) * scale
    return [m(raw_box[0], ox) - pad, m(raw_box[1], oy) - pad, m(raw_box[2], ox) + pad, m(raw_box[3], oy) + pad]


def timeline(params: dict, f: int) -> dict:
    """Cold-open state at sequence frame f, as the v4 ColdOpen computes it."""
    co, fps = params["cold_open"], params["fps"]
    z, sh = co["plate_zoom"], co["shake"]
    pin = rm.spring(f - z["start"], fps, **z["spring"])
    scale = 1 + z["amount"] * pin
    st = f - sh["start"]
    amp = sh["amp"] * math.exp(-st / sh["tau"]) if 0 <= st < sh["frames"] else 0.0
    dx = (rm.random(f"{sh['seed_x']}{f}") - 0.5) * 2 * amp
    dy = (rm.random(f"{sh['seed_y']}{f}") - 0.5) * 2 * amp
    layer = "plate" if f < co["plate_until"] else "title_card"
    in_dissolve = co["dissolve_at"] <= f < co["plate_until"]
    return {"frame": f, "layer": layer, "plate_scale": scale, "shake_dx": dx, "shake_dy": dy,
            "dissolve_frame": (f - co["dissolve_at"]) if in_dissolve else None,
            "typed_chars": max(0, math.floor((f - co["title_card"]["typed"]["start"]) * co["title_card"]["typed"]["chars_per_frame"])) if f >= co["title_card_at"] else 0}


# ------------------------------------------------------------------------------------------------------------ measurement
def decode_rgb(path: str, start: int, n: int, w: int, h: int) -> list[np.ndarray]:
    raw = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-i", path, "-vf", f"select='between(n,{start},{start + n - 1})',scale={w}:{h}:flags=neighbor,format=rgb24",
                          "-vsync", "0", "-f", "rawvideo", "-"], check=True, capture_output=True, timeout=180).stdout
    k = len(raw) // (w * h * 3)
    return list(np.frombuffer(raw[: k * w * h * 3], dtype=np.uint8).reshape(k, h, w, 3))


def measure(params: dict, frames: list[np.ndarray], reverse: bool, boxes: list | None) -> dict:
    """Compare every frame of a dissolve with the model. boxes[i] is the keep-out box of dissolve frame i (or None)."""
    pt = house_standards.get("pixel_transform")
    g, d = params["grid"], params["dissolve"]
    ink, acc = np.array(hex_rgb(d["ink"]), float), np.array(hex_rgb(d["accent"]), float)
    inset = int(pt["inset_px"])
    n_pred = n_hit = n_acc_pred = n_acc_hit = n_false = n_face = 0
    cover = []
    per_frame = []
    for i, fr in enumerate(frames):
        box = boxes[i] if boxes else None
        pred = {(r, c): k for r, c, k in cells(params, i, reverse, box)}
        ncov = 0
        for r in range(g["rows"]):
            for c in range(g["cols"]):
                x0, y0, x1, y1 = (_snap(v) for v in cell_rect(params, r, c))
                patch = fr[y0 + inset:y1 - inset, x0 + inset:x1 - inset].reshape(-1, 3).astype(float)
                if patch.size == 0:
                    continue
                mean = patch.mean(0)
                flat = float(patch.std(0).max()) <= pt["cell_std_max"]
                kind = "ink" if np.abs(mean - ink).max() <= pt["palette_tol"] else "accent" if np.abs(mean - acc).max() <= pt["palette_tol"] else None
                covered = flat and kind is not None
                ncov += covered
                if hits_keepout(params, r, c, box) and float(patch.std(0).max()) <= pt["face_std_max"] and (
                        np.abs(mean - ink).max() <= pt["face_tol"] or np.abs(mean - acc).max() <= pt["face_tol"]):
                    n_face += 1   # an exact ink or accent cell sits on the face box: the face is covered
                if (r, c) in pred and not hits_keepout(params, r, c, box):
                    n_pred += 1
                    n_hit += covered
                    if pred[(r, c)] == "accent":
                        n_acc_pred += 1
                        n_acc_hit += covered and kind == "accent"
                elif (r, c) not in pred and not hits_keepout(params, r, c, box) and kind == "accent" and flat:
                    n_false += 1   # an accent-coloured flat cell that the model did not draw (ink-coloured plate areas are not counted)
        cover.append(ncov)
        per_frame.append({"frame": i, "drawn_cells": len(pred), "measured_cells": ncov})
    mono = all(b >= a - 2 for a, b in zip(cover, cover[1:])) if not reverse else all(b <= a + 2 for a, b in zip(cover, cover[1:]))
    return {"cells_predicted": n_pred, "recall": n_hit / n_pred if n_pred else 0.0,
            "accent_predicted": n_acc_pred, "accent_match": n_acc_hit / n_acc_pred if n_acc_pred else 1.0,
            "stray_accent_cells": n_false, "face_cells": n_face, "coverage_monotone": mono, "per_frame": per_frame}


class Result:
    def __init__(self, cid, status, detail):
        self.cid, self.status, self.detail = cid, status, detail

    def line(self):
        return f"{self.status} {self.cid}: {self.detail}"


def check_frames(params: dict, frames: list[np.ndarray], reverse: bool, boxes: list | None = None) -> list[Result]:
    pt = house_standards.get("pixel_transform")
    lo, hi = pt["dissolve_len_frames"]
    res: list[Result] = []
    L = len(frames)
    res.append(Result("dissolve_length", "PASS" if lo <= L <= hi else "FAIL", f"{L} frames vs allowed {lo}-{hi} (house pixel_transform.dissolve_len_frames)"))
    m = measure(params, frames, reverse, boxes)
    res.append(Result("cells_match_model", "PASS" if m["recall"] >= pt["cell_recall_min"] else "FAIL",
                      f"{m['recall']:.3f} of {m['cells_predicted']} predicted cells found in the render, min {pt['cell_recall_min']} (blocks hard-edged, on the 12x22 grid, ink or accent)"))
    res.append(Result("accent_pattern", "PASS" if m["accent_match"] >= pt["accent_match_min"] else "FAIL",
                      f"{m['accent_match']:.3f} of {m['accent_predicted']} predicted accent cells are accent-coloured, min {pt['accent_match_min']}"))
    res.append(Result("no_stray_cells", "PASS" if m["stray_accent_cells"] <= pt["stray_cells_max"] else "FAIL",
                      f"{m['stray_accent_cells']} flat accent cells the model did not draw, max {pt['stray_cells_max']}"))
    if boxes:
        res.append(Result("face_clear", "PASS" if m["face_cells"] == 0 else "FAIL", f"{m['face_cells']} dissolve cells cover the face box (house framing.face_keepout.overlap_px_max is {house_standards.get('framing.face_keepout.overlap_px_max')} px)"))
    else:
        res.append(Result("face_clear", "WARN", "not checked: no face boxes given (--keepout-json); the final-frame face keep-out gate still runs on the render"))
    res.append(Result("coverage_monotone", "PASS" if m["coverage_monotone"] else "FAIL", "coverage only " + ("shrinks" if reverse else "grows") + " across the dissolve" if m["coverage_monotone"] else "coverage goes the wrong way mid-dissolve"))
    return res


def parse_box(s):
    return [float(x) for x in s.split(",")] if s else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("params")
    sp = sub.add_parser("cells"); sp.add_argument("frame", type=int); sp.add_argument("--reverse", action="store_true"); sp.add_argument("--box")
    sp = sub.add_parser("mask"); sp.add_argument("frame", type=int); sp.add_argument("out"); sp.add_argument("--reverse", action="store_true"); sp.add_argument("--box")
    sp = sub.add_parser("timeline"); sp.add_argument("frame", type=int)
    sp = sub.add_parser("check"); sp.add_argument("video"); sp.add_argument("--start", type=int, required=True); sp.add_argument("--len", type=int, default=None)
    sp.add_argument("--reverse", action="store_true"); sp.add_argument("--keepout-json"); sp.add_argument("--keepout-offset", type=int, default=0)
    sp.add_argument("--scale-from-cold-open", action="store_true", help="map the keep-out boxes through the cold-open plate zoom (forward dissolve of the v4 cold open)")
    sp.add_argument("--params")
    a = ap.parse_args(argv)
    params = load_params(getattr(a, "params", None))
    if a.cmd == "params":
        print(json.dumps(params, indent=2))
    elif a.cmd == "cells":
        print(json.dumps(cells(params, a.frame, a.reverse, parse_box(a.box))))
    elif a.cmd == "mask":
        import cv2
        cv2.imwrite(a.out, cv2.cvtColor(mask(params, a.frame, a.reverse, parse_box(a.box)), cv2.COLOR_RGBA2BGRA))
    elif a.cmd == "timeline":
        print(json.dumps(timeline(params, a.frame)))
    else:
        n = a.len or params["dissolve"]["len_frames"]
        f = params["frame"]
        frames = decode_rgb(a.video, a.start, n, f["w"], f["h"])
        boxes = None
        if a.keepout_json:
            ko = json.loads(Path(a.keepout_json).read_text(encoding="utf-8"))
            boxes = []
            for i in range(len(frames)):
                if a.reverse:   # box of the main plate: index max(0, global frame - cold frames), no punch-in active
                    j = max(0, a.start + i - params["cold_open"]["frames"])
                    boxes.append(keepout_box(params, ko[j] if j < len(ko) else None, 1.0, reverse=True))
                    continue
                k = a.keepout_offset + a.start + i   # keep-out list index = plate frame at sequence frame 0 + sequence frame
                raw = ko[k] if k < len(ko) else None
                sc = timeline(params, a.start + i)["plate_scale"] if a.scale_from_cold_open else 1.0
                boxes.append(keepout_box(params, raw, sc))
        res = check_frames(params, frames, a.reverse, boxes)
        for r in res:
            print(r.line())
        return 1 if any(r.status == "FAIL" for r in res) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
