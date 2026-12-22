#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""camera_moves.py: plan, evaluate and check camera moves (angle cuts, zoom in/out, punch-ins, slides, shake) for a Short.

A camera plan (schema camera-plan/1) describes how ONE plate (presenter clip, B-roll or background) is framed over time.
Every move is a RIGID transform of the whole plate: uniform scale about a fixed origin plus a translation. Nothing bends,
skews, rotates, blurs or warps the picture (owner rule 2026-12-12: real motion, no image-distortion fakery).

Usage:
  camera_moves.py eval PLAN.json FRAME            one frame as JSON: scale, origin, dx, dy
  camera_moves.py sample PLAN.json [--out F]      every frame as JSON (what a renderer applies)
  camera_moves.py check PLAN.json [--house F]     PASS/FAIL lines against the house camera rules; exit 1 on any FAIL
  camera_moves.py qa-plan PLAN.json               the {"presenter":[{"zoom_max":..}]} fragment video-qa-gate's zoom check reads

The same maths runs in Remotion through templates/camera_math.ts (checked frame by frame against this file in CI).
Numbers (zoom cap, eye line band, headroom, safe zones, punch-in defaults) are read from shared/house-standards.json.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "shared" / "scripts"))
import house_standards  # noqa: E402
import remotion_math as rm  # noqa: E402

SCHEMA = "camera-plan/1"
RAMP_TYPES = ("push_in", "zoom_in", "pull_out", "zoom_out")
MOVE_KEYS = {
    "hold": {"id", "type", "t0", "t1"},
    "push_in": {"id", "type", "t0", "t1", "from", "to", "ease"},
    "zoom_in": {"id", "type", "t0", "t1", "from", "to", "ease"},
    "pull_out": {"id", "type", "t0", "t1", "from", "to", "ease"},
    "zoom_out": {"id", "type", "t0", "t1", "from", "to", "ease"},
    "punch_in": {"id", "type", "t0", "amount", "hold_frames", "release_frames", "spring", "release"},
    "angle_cut": {"id", "type", "t", "scale", "origin", "label"},
    "pan": {"id", "type", "t0", "t1", "dx", "dy", "ease"},
    "shake": {"id", "type", "t0", "frames", "amp", "tau", "seed"},
}
# anything that bends, rotates or smears the plate is refused by name, wherever it appears in a move
FORBIDDEN_WORDS = ("rotate", "skew", "perspective", "blur", "warp", "distort", "displace", "lens", "wobble", "scalex", "scaley", "filter", "zoompan_nonuniform")


def ease(name: str, t: float) -> float:
    t = min(1.0, max(0.0, t))
    if name == "linear":
        return t
    if name == "in_out_sine":
        return 0.5 - math.cos(math.pi * t) / 2
    if name == "in_out_cubic":
        return 4 * t ** 3 if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2
    if name == "in_out_quad":
        return 2 * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 2) / 2
    if name == "out_cubic":
        return 1 - (1 - t) ** 3
    raise ValueError(f"unknown ease {name!r}")


EASES = ("linear", "in_out_sine", "in_out_cubic", "in_out_quad", "out_cubic")


def house(key: str):
    return house_standards.get(key)


def start_frame(mv: dict) -> int:
    return int(mv["t"] if mv["type"] == "angle_cut" else mv["t0"])


def end_frame(mv: dict, fps: float) -> int:
    """First frame at which the move no longer changes the picture."""
    t = mv["type"]
    if t == "angle_cut":
        return int(mv["t"])
    if t == "punch_in":
        pi = house("camera.punch_in")
        return int(mv["t0"]) + int(mv.get("hold_frames", pi["hold_frames"])) + int(mv.get("release_frames", pi["release_frames"]))
    if t == "shake":
        return int(mv["t0"]) + int(mv["frames"])
    return int(mv["t1"])


def punch_defaults(mv: dict) -> tuple[float, dict, dict, int]:
    pi = house("camera.punch_in")
    amount = float(mv.get("amount", pi["amount"]))
    up = {**pi["spring"], **(mv.get("spring") or {})}
    rel = {"damping": pi["release_damping"], "stiffness": up["stiffness"], "mass": up["mass"], **(mv.get("release") or {})}
    return amount, up, rel, int(mv.get("hold_frames", pi["hold_frames"]))


def evaluate(plan: dict, f: int) -> dict:
    """Camera state at frame f: scale, origin (fractions of the frame), dx and dy (pixels, applied before the scale)."""
    fps = float(plan["fps"])
    st = plan.get("start", {})
    base = float(st.get("scale", 1.0))
    o = st.get("origin", {"x": 0.5, "y": 0.5})
    ox, oy = float(o["x"]), float(o["y"])
    inprog = None
    mult = 1.0
    px = py = 0.0
    sx = sy = 0.0
    for mv in sorted(plan.get("moves", []), key=lambda m: (start_frame(m), m.get("id", ""))):
        typ = mv["type"]
        s0 = start_frame(mv)
        if f < s0:
            continue
        if typ in RAMP_TYPES:
            frm = float(mv["from"]) if "from" in mv else base
            to = float(mv["to"])
            t1 = int(mv["t1"])
            if f >= t1:
                base = to
            else:
                inprog = frm + (to - frm) * ease(mv.get("ease", house("camera.ramp.default_ease")), (f - s0) / (t1 - s0))
        elif typ == "angle_cut":
            base = float(mv["scale"])
            inprog = None
            if "origin" in mv:
                ox, oy = float(mv["origin"]["x"]), float(mv["origin"]["y"])
        elif typ == "punch_in":
            amount, up, rel, hold = punch_defaults(mv)
            if f < end_frame(mv, fps):
                a = rm.spring(f - s0, fps, up["damping"], up["stiffness"], up["mass"])
                b = rm.spring(f - s0 - hold, fps, rel["damping"], rel["stiffness"], rel["mass"])
                mult *= 1 + amount * a - amount * b
        elif typ == "pan":
            t1 = int(mv["t1"])
            k = 1.0 if f >= t1 else ease(mv.get("ease", house("camera.ramp.default_ease")), (f - s0) / (t1 - s0))
            px += float(mv.get("dx", 0)) * k
            py += float(mv.get("dy", 0)) * k
        elif typ == "shake":
            t = f - s0
            if 0 <= t < int(mv["frames"]):
                amp = float(mv["amp"]) * math.exp(-t / float(mv.get("tau", house("camera.shake.tau_frames"))))
                seed = mv.get("seed", "")
                sx += (rm.random(f"{seed}x{f}") - 0.5) * 2 * amp
                sy += (rm.random(f"{seed}y{f}") - 0.5) * 2 * amp
    scale = (inprog if inprog is not None else base) * mult
    return {"frame": f, "scale": scale, "ox": ox, "oy": oy, "dx": px + sx, "dy": py + sy}


def sample(plan: dict) -> list[dict]:
    n = int(plan["duration_frames"])
    return [evaluate(plan, f) for f in range(n)]


def zoom_max(plan: dict) -> float:
    return max(s["scale"] for s in sample(plan))


def fit_scale(plan: dict) -> float:
    """Scale of the source plate into its box before any camera move (cover: both sides filled). 1.0 means source pixels map 1:1."""
    p = plan.get("plate", {})
    src, box = p.get("src"), p.get("box") or {"w": plan["frame"]["w"], "h": plan["frame"]["h"]}
    if not src:
        return 1.0
    return max(float(box["w"]) / float(src["w"]), float(box["h"]) / float(src["h"]))


# ---------------------------------------------------------------------------------------------------------------- checks
class Result:
    def __init__(self, cid: str, status: str, detail: str):
        self.cid, self.status, self.detail = cid, status, detail

    def line(self) -> str:
        return f"{self.status} {self.cid}: {self.detail}"


def _words(obj, path="") -> list[str]:
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if any(w in str(k).lower() for w in FORBIDDEN_WORDS):
                hits.append(f"{path}/{k}")
            hits += _words(v, f"{path}/{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits += _words(v, f"{path}[{i}]")
    elif isinstance(obj, str) and path.rsplit("/", 1)[-1] in ("type", "ease"):
        if any(w in obj.lower() for w in FORBIDDEN_WORDS):
            hits.append(f"{path}={obj}")
    return hits


def check(plan: dict) -> list[Result]:
    out: list[Result] = []
    fps = float(plan.get("fps", 0))
    moves = plan.get("moves", [])
    if plan.get("schema") != SCHEMA or fps <= 0 or "duration_frames" not in plan or "frame" not in plan:
        return [Result("plan_shape", "FAIL", f"need schema {SCHEMA}, fps, duration_frames and frame{{w,h}}")]
    W, H = float(plan["frame"]["w"]), float(plan["frame"]["h"])
    kind = plan.get("plate", {}).get("kind", "presenter")

    # 1. rigid transforms only (no warp, skew, rotation, blur, non-uniform scale)
    bad = []
    for i, mv in enumerate(moves):
        t = mv.get("type")
        if t not in MOVE_KEYS:
            bad.append(f"move {i}: unknown type {t!r}")
            continue
        extra = sorted(set(mv) - MOVE_KEYS[t])
        if extra:
            bad.append(f"move {i} ({t}): keys not allowed {extra}")
    bad += [f"forbidden name {h}" for h in _words(plan.get("moves", []), "moves")]
    out.append(Result("rigid_only", "FAIL" if bad else "PASS", "; ".join(bad[:5]) if bad else f"{len(moves)} moves, all uniform scale plus translation"))
    if any(b.startswith("move") and "unknown type" in b for b in bad):
        return out

    # 2. ramp shape: duration, direction, ease name, continuity
    probs = []
    ramp_min = float(house("camera.ramp.min_s"))
    for i, mv in enumerate(moves):
        if mv["type"] in RAMP_TYPES:
            dur = (int(mv["t1"]) - int(mv["t0"])) / fps
            if dur < ramp_min - 1e-9:
                probs.append(f"move {i} {mv['type']} lasts {dur:.2f}s, under the {ramp_min}s ramp minimum (a faster zoom is a punch_in)")
            if mv.get("ease", house("camera.ramp.default_ease")) not in EASES:
                probs.append(f"move {i}: unknown ease {mv.get('ease')!r}")
            if "from" in mv:
                before = evaluate({**plan, "moves": [m for m in moves if m is not mv]}, int(mv["t0"]))["scale"]
                if abs(before - float(mv["from"])) > 1e-6:
                    probs.append(f"move {i}: from {mv['from']} jumps from the previous framing {before:.4f} (use an angle_cut for a deliberate jump)")
            frm = float(mv["from"]) if "from" in mv else evaluate({**plan, "moves": [m for m in moves if m is not mv]}, int(mv["t0"]))["scale"]
            up = mv["type"] in ("push_in", "zoom_in")
            if (mv["to"] < frm - 1e-9) if up else (mv["to"] > frm + 1e-9):
                probs.append(f"move {i}: {mv['type']} goes {frm:g} -> {mv['to']:g}, the wrong direction for its name")
    out.append(Result("ramp_shape", "FAIL" if probs else "PASS", "; ".join(probs[:4]) if probs else "ramps are slow enough, eased, continuous and the right direction"))

    # 3. no two scale moves overlap (ramps, punch-ins)
    scale_moves = sorted((m for m in moves if m["type"] in RAMP_TYPES + ("punch_in",)), key=start_frame)
    over = [f"{a.get('id', a['type'])}/{b.get('id', b['type'])}" for a, b in zip(scale_moves, scale_moves[1:]) if start_frame(b) < end_frame(a, fps)]
    out.append(Result("scale_moves_do_not_overlap", "FAIL" if over else "PASS", f"overlap: {over[:4]}" if over else "one scale move at a time"))

    # 4. zoom cap (the gate P1-3 reads the PEAK, including spring overshoot, never an extrapolated value) and effective upscale
    track = sample(plan)
    peak = max(s["scale"] for s in track)
    cap = float(house("qa_thresholds.presenter_zoom_max"))
    if kind == "presenter":
        out.append(Result("zoom_cap", "PASS" if peak <= cap + 1e-9 else "FAIL", f"peak zoom {peak:.4f} vs presenter cap {cap:g} (house qa_thresholds.presenter_zoom_max)"))
    else:
        out.append(Result("zoom_cap", "PASS", f"peak zoom {peak:.4f} on a {kind} plate; its limit is the effective upscale below"))
    eff = peak * fit_scale(plan)
    eff_max = float(house("camera.effective_upscale_max"))
    out.append(Result("effective_upscale", "PASS" if eff <= eff_max + 1e-9 else "FAIL",
                      f"peak zoom {peak:.4f} x fit {fit_scale(plan):.4f} = {eff:.4f} source pixels per output pixel vs max {eff_max:g} (house camera.effective_upscale_max)"))

    # 5. punch-in and shake limits
    pi = house("camera.punch_in")
    sh = house("camera.shake")
    lim = []
    for i, mv in enumerate(moves):
        if mv["type"] == "punch_in" and float(mv.get("amount", pi["amount"])) > float(pi["amount_max"]) + 1e-9:
            lim.append(f"move {i}: punch amount {mv['amount']} over {pi['amount_max']}")
        if mv["type"] == "shake":
            if int(mv["frames"]) > int(sh["max_frames"]):
                lim.append(f"move {i}: shake {mv['frames']} frames over {sh['max_frames']}")
            if float(mv["amp"]) > float(sh["amp_px_max"]):
                lim.append(f"move {i}: shake amplitude {mv['amp']} px over {sh['amp_px_max']}")
    out.append(Result("punch_and_shake_limits", "FAIL" if lim else "PASS", "; ".join(lim[:4]) if lim else "punch amounts and shakes within the house limits"))

    # 6. angle cuts: the framing must change enough to read as another camera angle, and not strobe
    cuts = sorted((m for m in moves if m["type"] == "angle_cut"), key=start_frame)
    ratio_min = float(house("camera.angle_cut.min_scale_ratio"))
    hold_min = float(house("camera.angle_cut.min_hold_s"))
    cp = []
    prev_t = None
    for mv in cuts:
        t = int(mv["t"])
        before = evaluate(plan, t - 1)
        after = evaluate(plan, t)
        r = max(before["scale"], after["scale"]) / min(before["scale"], after["scale"])
        moved_origin = abs(before["ox"] - after["ox"]) + abs(before["oy"] - after["oy"]) > 1e-9
        if r < ratio_min - 1e-9 and not moved_origin:
            cp.append(f"cut at {t}: scale ratio {r:.3f} under {ratio_min:g} and the origin did not move, so it reads as a glitch, not a new angle")
        if prev_t is not None and (t - prev_t) / fps < hold_min - 1e-9:
            cp.append(f"cut at {t}: only {(t - prev_t) / fps:.2f}s after the previous cut, under {hold_min:g}s")
        prev_t = t
    out.append(Result("angle_cuts", "FAIL" if cp else "PASS", "; ".join(cp[:4]) if cp else f"{len(cuts)} angle cuts, each a visible reframe and spaced out"))

    # 7. presenter geometry: eye line band and headroom, predicted on every frame, with the safe top zone left to the text layer
    geo = plan.get("plate", {}).get("geometry")
    if kind == "presenter" and geo:
        el = house("framing.eye_line")
        hr = house("framing.headroom.full_frame")
        eye0, hair0 = float(geo["eye_y_frac"]) * H, float(geo["hair_top_y_frac"]) * H
        eye_bad, head_bad = [], []
        for s in track:
            oyp = s["oy"] * H
            eye = (oyp + (eye0 - oyp) * s["scale"] + s["dy"]) / H
            hair = oyp + (hair0 - oyp) * s["scale"] + s["dy"]
            if not (float(el["min_frac"]) - 1e-9 <= eye <= float(el["max_frac"]) + 1e-9):
                eye_bad.append((s["frame"], round(eye, 3)))
            if not (float(hr["min_px"]) - 1e-9 <= hair <= float(hr["max_px"]) + 1e-9):
                head_bad.append((s["frame"], round(hair)))
        out.append(Result("eye_line_band", "FAIL" if eye_bad else "PASS",
                          f"eye line leaves the band on {len(eye_bad)} frames, first {eye_bad[:2]} (house framing.eye_line)" if eye_bad else "predicted eye line stays inside the golden-ratio band on every frame"))
        out.append(Result("headroom_band", "FAIL" if head_bad else "PASS",
                          f"headroom leaves its band on {len(head_bad)} frames, first {head_bad[:2]} (house framing.headroom.full_frame)" if head_bad else "predicted headroom stays inside its band on every frame"))
    else:
        out.append(Result("eye_line_band", "WARN", "not checked: no plate.geometry (eye_y_frac, hair_top_y_frac at scale 1); the final-frame headroom and eye-line gates still run on the render"))

    # 8. camera never moves through the ending freeze
    frz = plan.get("static_from_frame")
    if frz is None:
        out.append(Result("static_ending", "WARN", "not checked: plan has no static_from_frame (the first frame of the ending freeze)"))
    else:
        moving = [s["frame"] for s in track if s["frame"] >= int(frz)
                  and (abs(s["scale"] - track[int(frz)]["scale"]) > 1e-9 or abs(s["dx"] - track[int(frz)]["dx"]) > 1e-9 or abs(s["dy"] - track[int(frz)]["dy"]) > 1e-9)]
        out.append(Result("static_ending", "FAIL" if moving else "PASS", f"camera still moving at frames {moving[:3]}" if moving else f"camera holds still from frame {frz}"))
    return out


def qa_plan_fragment(plan: dict) -> dict:
    return {"presenter": [{"id": plan.get("id", "camera"), "zoom_max": round(zoom_max(plan), 6)}]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("eval", "sample", "check", "qa-plan"):
        sp = sub.add_parser(name)
        sp.add_argument("plan")
        if name == "eval":
            sp.add_argument("frame", type=int)
        if name == "sample":
            sp.add_argument("--out")
    a = ap.parse_args(argv)
    plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
    if a.cmd == "eval":
        print(json.dumps(evaluate(plan, a.frame)))
    elif a.cmd == "sample":
        txt = json.dumps(sample(plan))
        if a.out:
            Path(a.out).write_text(txt, encoding="utf-8")
        else:
            print(txt)
    elif a.cmd == "qa-plan":
        print(json.dumps(qa_plan_fragment(plan)))
    else:
        res = check(plan)
        for r in res:
            print(r.line())
        return 1 if any(r.status == "FAIL" for r in res) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
