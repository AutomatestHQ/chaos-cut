#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Procedural ambient motion for an ambient background package: manifest -> a LOOPED per-frame timeline (pure numpy, seeded).

Every number with a house value is read from shared/house-standards.json (keys under "ambient"). The timeline covers exactly one loop
(loop_length_s * 60 frames); the renderer plays it as frame index modulo the loop, so the loop is seamless by construction.
Loop closure rules the generators follow (a QA check re-verifies them):
  * periodic noise uses only integer multiples of 1/loop_length (flicker, sway, camera, turbulence);
  * drifting particles (smoke, clouds, dust) live L/m seconds with integer m and fade to zero at both ends of their life;
  * birds cross once: their position is a function of (t - start) mod L, invisible outside the crossing;
  * water tiles scroll an integer number of tile widths per loop.
Nothing here draws text. Randomness is seeded per element so a render is reproducible, and never metronomic (several random harmonics,
random holds, random paths).
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "shared/scripts"))
import house_standards  # noqa: E402

SLOTS = ("sky", "far", "mid", "near", "fx")
KINDS = ("birds", "flicker", "smoke", "clouds", "dust", "sway", "water")


def hs(key: str):
    return house_standards.get(key)


def load_manifest(pkg) -> dict:
    return json.loads((Path(pkg) / "ambient.json").read_text(encoding="utf-8"))


def slot_depth(slot: str) -> float:
    return float(hs("ambient.parallax_depth")["near" if slot == "fx" else slot])


def loop_frames(m: dict) -> int:
    return int(round(m["loop"]["length_s"] * m["canvas"]["fps"]))


def width_scale(m: dict) -> float:
    return m["canvas"]["delivery_width"] / 1080.0


# ------------------------------------------------------------------ building blocks
def periodic_noise(rng, n: int, fps: int, loop_s: float, band_hz, components: int, slope: float = 0.5):
    """Zero-mean band-limited noise in [-1, 1], exactly periodic over n frames. Returns (series, chosen frequencies in Hz)."""
    lo, hi = float(band_hz[0]), float(band_hz[1])
    ks = [k for k in range(1, int(hi * loop_s) + 1) if lo <= k / loop_s <= hi]
    if not ks:
        raise ValueError(f"no integer harmonic of 1/{loop_s} s in the band {lo}-{hi} Hz")
    pick = sorted(rng.choice(ks, size=min(components, len(ks)), replace=False).tolist())
    t = np.arange(n) / fps
    x = np.zeros(n)
    for k in pick:
        x += rng.uniform(0.5, 1.0) / (k / loop_s) ** slope * np.sin(2 * math.pi * k * t / loop_s + rng.uniform(0, 2 * math.pi))
    x -= x.mean()
    x /= max(1e-9, np.abs(x).max())
    return x, [k / loop_s for k in pick]


def smoothstep(a: float, b: float, x: np.ndarray) -> np.ndarray:
    u = np.clip((x - a) / (b - a), 0, 1)
    return u * u * (3 - 2 * u)


def camera_offsets(m: dict, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Camera drift (dx, dy) in delivery pixels per frame: a few integer harmonics of the loop, random phases, peak = amplitude."""
    fps, L = m["canvas"]["fps"], m["loop"]["length_s"]
    rng = np.random.default_rng(int(m["camera"].get("seed", 0)))
    t = np.arange(n) / fps
    out = []
    for amp in m["camera"]["amplitude_px"]:
        x = np.zeros(n)
        for k in hs("ambient.camera_harmonics"):
            x += rng.uniform(0.5, 1.0) / k * np.sin(2 * math.pi * k * t / L + rng.uniform(0, 2 * math.pi))
        x -= x.mean()
        out.append(x / max(1e-9, np.abs(x).max()) * float(amp))
    return out[0], out[1]


def cell_sequence(rng, n: int, ncells: int, hold, loopable: bool = True) -> np.ndarray:
    """Random cell indices with random holds (frames) that wrap exactly at n; consecutive cells always differ."""
    seq: list[int] = []
    last = int(rng.integers(ncells))
    while len(seq) < n:
        h = int(rng.integers(hold[0], hold[1] + 1))
        seq += [last] * h
        nxt = int(rng.integers(ncells))
        last = nxt if nxt != last or ncells == 1 else (nxt + 1) % ncells
    seq = seq[:n]
    if loopable and ncells > 1 and seq[-1] == seq[0]:
        k = n - 1
        while k > 0 and seq[k] == seq[-1]:
            k -= 1
        for j in range(k + 1, n):
            seq[j] = (seq[0] + 1) % ncells
    return np.array(seq)


def _inst(el: dict, name: str, n: int, sprite: str | None = None) -> dict:
    return {"id": name, "element": el["id"], "slot": el["layer"], "sprite": sprite or el["sprite"],
            "x": np.zeros(n), "y": np.zeros(n), "sx": np.ones(n), "sy": np.ones(n), "rot": np.zeros(n), "op": np.zeros(n), "cell": np.zeros(n, dtype=int)}


# ------------------------------------------------------------------ element generators
def gen_birds(m, el, sprites, n):
    p, fps, L = el["params"], m["canvas"]["fps"], m["loop"]["length_s"]
    rng = np.random.default_rng(int(el["seed"]))
    sp = sprites[el["sprite"]]
    x0, y0, rw, rh = el["region"]
    out = []
    count = int(p["count"])
    base_start = rng.uniform(0, L)
    for b in range(count):
        d = p.get("direction", "ltr")
        direction = 1 if d == "ltr" else -1 if d == "rtl" else (1 if rng.random() < 0.5 else -1)
        if b == 0 or d != "mixed":
            leader_dir = direction
        direction = leader_dir if d != "mixed" else direction
        size = float(rng.uniform(*p["size_px"]))
        speed = float(rng.uniform(*p["speed_px_s"]))
        margin = size
        travel = rw + 2 * margin
        dur = travel / speed
        start = (base_start + rng.uniform(0, p.get("spread_s", 1.2)) + b * rng.uniform(0.0, 0.4)) % L
        y_base = rng.uniform(y0, y0 + rh)
        w1, w2 = rng.uniform(0.6, 1.4), rng.uniform(1.6, 3.0)
        a1, a2 = float(p.get("wobble_px", 14)) * rng.uniform(0.5, 1.0), float(p.get("wobble_px", 14)) * rng.uniform(0.2, 0.5)
        ph1, ph2 = rng.uniform(0, 2 * math.pi, 2)
        wing_hz = float(rng.uniform(*p["wingbeat_hz"]))
        wing_hz = max(1, round(wing_hz * L)) / L  # a whole number of wingbeats per loop, so the wing cycle closes at the seam
        wph = rng.uniform(0, 1)
        inst = _inst(el, f"{el['id']}.b{b}", n)
        t = np.arange(n) / fps
        age = np.mod(t - start, L)
        vis = age < dur
        u = np.clip(age / dur, 0.0, 1.0)  # parked at the far end (invisible) until the loop wraps, so a visible bird never jumps
        xs = (x0 - margin + u * travel) if direction == 1 else (x0 + rw + margin - u * travel)
        ys = y_base + a1 * np.sin(2 * math.pi * w1 * u + ph1) + a2 * np.sin(2 * math.pi * w2 * u + ph2)
        slope = np.gradient(ys) / np.maximum(1e-6, np.abs(np.gradient(xs)))
        inst["x"], inst["y"] = xs, ys
        inst["sx"] = np.full(n, size / sp["cell_size"][0] * direction)
        inst["sy"] = np.full(n, size / sp["cell_size"][0])
        inst["rot"] = np.clip(np.degrees(np.arctan(np.where(vis, slope, 0))) * 0.6, -15, 15) * direction
        edge = smoothstep(0.0, 0.04, u) * (1 - smoothstep(0.96, 1.0, u))
        inst["op"] = np.where(vis, edge, 0.0)
        inst["cell"] = (np.floor((t * wing_hz + wph) * sp["cells"]) % sp["cells"]).astype(int)
        out.append(inst)
    return out


def gen_flicker(m, el, sprites, n):
    p, fps, L = el["params"], m["canvas"]["fps"], m["loop"]["length_s"]
    rng = np.random.default_rng(int(el["seed"]))
    sp = sprites[el["sprite"]]
    x0, y0, rw, rh = el["region"]
    cx, cy = x0 + rw / 2, y0 + rh / 2
    lag_lo, lag_hi = hs("ambient.metronome_lag_window_s")
    for _try in range(32):  # redraw the random harmonics until the flicker is not metronomic
        nz, freqs = periodic_noise(rng, n, fps, L, p.get("band_hz", hs("ambient.flicker_band_hz")), int(p.get("components", hs("ambient.flicker_components_min"))))
        if autocorr_peak(nz, fps, lag_lo, min(lag_hi, L / 2)) <= hs("ambient.metronome_autocorr_max") - 0.05:
            break
    nz2, _ = periodic_noise(rng, n, fps, L, p.get("band_hz", hs("ambient.flicker_band_hz")), 3)
    nz3, _ = periodic_noise(rng, n, fps, L, [0.5, 3.0], 3)
    base, depth = float(p["base_opacity"]), float(p["depth"])
    inst = _inst(el, el["id"] + ".glow", n)
    inst["x"] = cx + nz3 * float(p.get("jitter_px", 1.5))
    inst["y"] = cy + nz2 * float(p.get("jitter_px", 1.5))
    s = rw / sp["cell_size"][0]
    inst["sx"] = s * (1 + 0.04 * nz2)
    inst["sy"] = s * (1 + 0.06 * nz)
    inst["op"] = np.clip(base * (1 + depth * nz), 0, 1)
    if sp["cells"] > 1:
        inst["cell"] = cell_sequence(rng, n, sp["cells"], p.get("cell_hold_frames", [3, 9]))
    inst["flicker_hz"] = freqs
    return [inst]


def gen_drift(m, el, sprites, n):
    """smoke, clouds, dust: particles with life L/k, fading in and out, so the loop closes without a visible reset."""
    p, fps, L = el["params"], m["canvas"]["fps"], m["loop"]["length_s"]
    rng = np.random.default_rng(int(el["seed"]))
    sp = sprites[el["sprite"]]
    x0, y0, rw, rh = el["region"]
    t = np.arange(n) / fps
    out = []
    for i in range(int(p["count"])):
        life_want = float(rng.uniform(*p["life_s"]))
        k = max(1, int(round(L / life_want)))
        life = L / k
        phase = (i + rng.uniform(0, 1)) / p["count"] * life
        age = np.mod(t + phase, life) / life
        rise = float(rng.uniform(*p.get("rise_px_s", [0, 0])))
        wind = float(rng.uniform(*p.get("wind_px_s", [0, 0])))
        ox = x0 + rng.uniform(0, rw)
        oy = y0 + rng.uniform(0, rh)
        turb_n, _ = periodic_noise(rng, n, fps, L, [0.2, 1.5], 3)
        size0 = float(rng.uniform(*p["size_px"]))
        grow = float(rng.uniform(*p.get("grow", [1, 1])))
        inst = _inst(el, f"{el['id']}.p{i}", n)
        inst["x"] = ox + wind * age * life + turb_n * float(p.get("turbulence_px", 0)) * age
        inst["y"] = oy - rise * age * life
        sc = size0 / sp["cell_size"][0] * (1 + (grow - 1) * age)
        inst["sx"] = sc
        inst["sy"] = sc
        inst["rot"] = np.degrees(0.3 * np.sin(2 * math.pi * age + i))
        inst["op"] = float(p["peak_opacity"]) * smoothstep(0.0, 0.2, age) * (1 - smoothstep(0.55, 1.0, age))
        if sp["cells"] > 1:
            inst["cell"] = np.full(n, i % sp["cells"])
        out.append(inst)
    return out


def gen_sway(m, el, sprites, n):
    p, fps, L = el["params"], m["canvas"]["fps"], m["loop"]["length_s"]
    rng = np.random.default_rng(int(el["seed"]))
    sp = sprites[el["sprite"]]
    x0, y0, rw, rh = el["region"]
    nz, freqs = periodic_noise(rng, n, fps, L, p.get("band_hz", [0.25, 1.5]), 3, slope=0.8)
    inst = _inst(el, el["id"] + ".sway", n)
    ax, ay = sp.get("anchor", [0.5, 1.0])
    inst["x"] = np.full(n, x0 + rw * ax)
    inst["y"] = np.full(n, y0 + rh * ay)
    s = rw / sp["cell_size"][0]
    inst["sx"] = np.full(n, s)
    inst["sy"] = np.full(n, rh / sp["cell_size"][1])
    inst["rot"] = nz * float(p["angle_deg_max"])
    inst["op"] = np.full(n, float(p.get("opacity", 1.0)))
    inst["sway_hz"] = freqs
    return [inst]


def gen_water(m, el, sprites, n):
    p, fps, L = el["params"], m["canvas"]["fps"], m["loop"]["length_s"]
    rng = np.random.default_rng(int(el["seed"]))
    sp = sprites[el["sprite"]]
    x0, y0, rw, rh = el["region"]
    tile_w = sp["cell_size"][0] * rh / sp["cell_size"][1]  # tile scaled to the strip height
    k = max(1, int(round(float(rng.uniform(*p["speed_px_s"])) * L / tile_w)))
    speed = k * tile_w / L
    direction = -1 if p.get("direction", "rtl") == "rtl" else 1
    t = np.arange(n) / fps
    bob, _ = periodic_noise(rng, n, fps, L, [0.25, 1.0], 2)
    shimmer, _ = periodic_noise(rng, n, fps, L, [0.5, 2.5], 3)
    count = int(math.ceil((rw + 2 * tile_w) / tile_w)) + 1
    out = []
    for j in range(count):
        inst = _inst(el, f"{el['id']}.t{j}", n)
        off = np.mod(direction * speed * t, tile_w)
        inst["x"] = x0 - tile_w + j * tile_w + off + tile_w / 2
        inst["y"] = y0 + rh / 2 + bob * float(p.get("bob_px", 2))
        s = rh / sp["cell_size"][1]
        inst["sx"] = np.full(n, s + 0.002)
        inst["sy"] = np.full(n, s)
        inst["op"] = np.clip(float(p["opacity"]) * (1 + float(p.get("shimmer", 0.1)) * shimmer), 0, 1)
        out.append(inst)
    return out


GENERATORS = {"birds": gen_birds, "flicker": gen_flicker, "smoke": gen_drift, "clouds": gen_drift, "dust": gen_drift, "sway": gen_sway, "water": gen_water}


# ------------------------------------------------------------------ timeline
def sprite_table(m: dict) -> dict:
    t = {}
    for s in m["sprites"]:
        t[s["id"]] = {"file": s["file"], "cells": int(s.get("cells", 1)), "cell_size": list(s["cell_size"]), "anchor": list(s.get("anchor", [0.5, 0.5]))}
    return t


def build_timeline(m: dict) -> dict:
    fps, n = m["canvas"]["fps"], loop_frames(m)
    sprites = sprite_table(m)
    cdx, cdy = camera_offsets(m, n)
    slot_off = {s: np.stack([cdx * slot_depth(s), cdy * slot_depth(s)], 1) for s in SLOTS}
    insts = []
    for el in m["elements"]:
        insts += GENERATORS[el["kind"]](m, el, sprites, n)
    style = style_of(m)
    if style == "retro-pixel":
        pixelize(m, slot_off, insts, n)
    r2 = lambda a, d=2: np.round(np.asarray(a, dtype=float), d).tolist()
    out = {
        "schema": "ambient-timeline-1", "fps": fps, "n": n, "loop_s": m["loop"]["length_s"],
        "canvas": [m["canvas"]["delivery_width"], m["canvas"]["delivery_height"]],
        "camera": {"dx": r2(cdx, 3), "dy": r2(cdy, 3)},
        "slot_offset": {s: r2(v, 3) for s, v in slot_off.items()},
        "sprites": [{"id": i["id"], "element": i["element"], "slot": i["slot"], "sprite": i["sprite"], "x": r2(i["x"]), "y": r2(i["y"]), "sx": r2(i["sx"], 4), "sy": r2(i["sy"], 4),
                     "rot": r2(i["rot"], 3), "op": r2(i["op"], 3), "cell": np.asarray(i["cell"]).astype(int).tolist(),
                     **({"flicker_hz": i["flicker_hz"]} if "flicker_hz" in i else {}), **({"sway_hz": i["sway_hz"]} if "sway_hz" in i else {})} for i in insts],
    }
    out["style_profile"] = style
    out["step"] = step_frames(m)
    out["blur"] = blur_curve(m, n)
    return out


# ------------------------------------------------------------------ style profiles, stepping and declared blur
def style_of(m: dict) -> str:
    return m.get("style_profile", "painted")


def step_frames(m: dict) -> int:
    """Frames per animation step: 1 (every frame) unless the manifest asks for stepped animation (stepped_fps divides 60)."""
    sfps = (m.get("pixel") or {}).get("stepped_fps")
    if not sfps:
        return 1
    return max(1, int(round(m["canvas"]["fps"] / int(sfps))))


def hold_steps(a, k: int):
    a = np.asarray(a)
    if k <= 1:
        return a
    idx = (np.arange(len(a)) // k) * k
    return a[idx]


def pixelize(m: dict, slot_off: dict, insts: list, n: int) -> None:
    """retro pixel profile: whole-pixel movement on the pixel grid, no rotation, no smooth fades, optional stepped animation."""
    P = int(m["pixel"]["pixel_size"])
    k = step_frames(m)
    for s in SLOTS:
        slot_off[s] = np.round(hold_steps(slot_off[s], k) / P) * P
    kinds = {e["id"]: e["kind"] for e in m["elements"]}
    levels = np.array([0.0, 0.5, 1.0])
    for i in insts:
        kind = kinds[i["element"]]
        for key in ("x", "y", "rot", "sx", "sy", "op"):
            i[key] = hold_steps(i[key], k)
        i["cell"] = hold_steps(i["cell"], k)
        i["x"] = np.round(i["x"] / P) * P
        i["y"] = np.round(i["y"] / P) * P
        i["rot"] = np.zeros(n)  # rotation resamples pixels: pixel art never rotates
        if kind in ("smoke", "clouds", "dust", "water", "birds"):
            # on/off only: a partial opacity would blend new colours into the limited palette
            i["op"] = (np.asarray(i["op"]) >= 0.5).astype(float)
        if kind == "flicker":
            # flicker is stepped in size (whole pixel blocks), never in opacity
            i["op"] = (np.asarray(i["op"]) > 0.01).astype(float)
        if kind != "birds":
            sx0 = float(np.round(np.median(i["sx"]), 4)) if kind == "water" else float(i["sx"][0])
            i["sx"] = np.full(n, sx0)
            i["sy"] = np.full(n, float(i["sy"][0]))


def blur_curve(m: dict, n: int) -> list:
    """Declared depth-of-field blur radius (delivery px) per frame of the loop, eased (smoothstep) ramps in and out. Zero when nothing is declared."""
    fps = m["canvas"]["fps"]
    out = np.zeros(n)
    for b in m.get("dof_blur", []) or []:
        s0, s1, r, ramp = float(b["start_s"]) * fps, float(b["end_s"]) * fps, float(b["radius_px"]), max(1e-6, float(b["ramp_s"]) * fps)
        t = np.arange(n)
        up = smoothstep(s0 - ramp, s0, t)
        down = 1 - smoothstep(s1, s1 + ramp, t)
        out = np.maximum(out, r * np.minimum(up, down))
    return np.round(out, 3).tolist()


# ------------------------------------------------------------------ timeline checks (analytic, no render needed)
def autocorr_peak(x: np.ndarray, fps: int, lo_s: float, hi_s: float) -> float:
    """Highest circular autocorrelation at a lag beyond the first zero crossing (smooth noise correlates with itself at tiny lags; a
    metronome correlates again after one period). Lags are searched from lo_s to hi_s seconds."""
    x = np.asarray(x, dtype=float) - np.mean(x)
    den = float(np.dot(x, x)) or 1.0
    ac = np.array([float(np.dot(x, np.roll(x, lag)) / den) for lag in range(0, int(hi_s * fps) + 1)])
    neg = np.where(ac < 0)[0]
    start = max(int(lo_s * fps), int(neg[0]) if len(neg) else len(ac))
    return float(ac[start:].max()) if start < len(ac) else 0.0


def check_timeline(tl: dict, m: dict) -> list[tuple[str, str]]:
    res: list[tuple[str, str]] = []
    fps, n, L = tl["fps"], tl["n"], tl["loop_s"]
    ws = width_scale(m)
    if fps != hs("ambient.fps"):
        res.append(("error", f"fps {fps} is not the house value (house key ambient.fps)"))
    lo, hi = hs("ambient.loop_length_s_range")
    if not lo <= L <= hi:
        res.append(("error", f"loop length {L} s outside the house range {lo}-{hi} s (house key ambient.loop_length_s_range)"))
    # camera
    cdx, cdy = np.array(tl["camera"]["dx"]), np.array(tl["camera"]["dy"])
    sp = np.hypot(np.diff(np.append(cdx, cdx[0])), np.diff(np.append(cdy, cdy[0]))) * fps
    cap = hs("ambient.camera_speed_px_per_s_max_at_1080w") * ws
    if sp.max() > cap:
        res.append(("error", f"camera speed {sp.max():.1f} px/s above {cap:.1f} (house key ambient.camera_speed_px_per_s_max_at_1080w)"))
    amp_cap = hs("ambient.camera_drift_pct_of_width_max") / 100 * m["canvas"]["delivery_width"]
    if max(np.abs(cdx).max(), np.abs(cdy).max()) > amp_cap + 1e-6:
        res.append(("error", f"camera drift amplitude above {amp_cap:.1f} px (house key ambient.camera_drift_pct_of_width_max)"))
    if np.abs(cdx).max() + np.abs(cdy).max() < 1e-6:
        res.append(("error", "camera drift is zero: a static background is not allowed (parallax and drift are required)"))
    step_cap = hs("ambient.sprite_step_px_max_at_1080w") * ws
    pixel = style_of(m) == "retro-pixel"
    k_step = int(tl.get("step", 1) or 1) if pixel else 1
    if pixel:
        # stepped pixel animation moves once per held step, so the per-move cap scales with the hold
        step_cap = step_cap * k_step
    for s in tl["sprites"]:
        x, y, op = np.array(s["x"]), np.array(s["y"]), np.array(s["op"])
        el = next(e for e in m["elements"] if e["id"] == s["element"])
        # loop closure: step from the last frame to the first must look like any other step
        d = np.hypot(np.diff(np.append(x, x[0])), np.diff(np.append(y, y[0])))
        dop = np.abs(np.diff(np.append(op, op[0])))
        vis = (np.append(op, op[0])[:-1] > 0.01) | (np.append(op, op[0])[1:] > 0.01)
        if el["kind"] != "water":
            if (d * vis).max() > step_cap:
                res.append(("error", f"{s['id']}: a visible per-frame jump of {(d * vis).max():.1f} px above {step_cap:.1f} (house key ambient.sprite_step_px_max_at_1080w)"))
        if dop.max() > 0.2 and el["kind"] != "flicker" and not pixel:  # pixel profile: on/off is the style (checked off-screen below)
            res.append(("error", f"{s['id']}: opacity pops by {dop.max():.2f} in one frame (fade in and out instead)"))
        if el["kind"] != "water":
            seam = math.hypot(x[0] - x[-1], y[0] - y[-1]) if (op[0] > 0.01 or op[-1] > 0.01) else 0.0
            typ = float(np.median(d)) or 0.0
            if seam > max(3 * typ, 1.0):
                res.append(("error", f"{s['id']}: the loop seam jumps {seam:.1f} px (typical step {typ:.2f})"))
    # elements
    for el in m["elements"]:
        mine = [s for s in tl["sprites"] if s["element"] == el["id"]]
        if el["kind"] == "birds":
            if (el["region"][2] + 2 * el["params"]["size_px"][1]) / el["params"]["speed_px_s"][0] > L:
                res.append(("error", f"{el['id']}: the slowest bird needs more than the loop length {L} s to cross; raise the speed or widen nothing (a crossing must fit the loop)"))
            if len(mine) > hs("ambient.bird_count_max"):
                res.append(("error", f"{el['id']}: {len(mine)} birds above {hs('ambient.bird_count_max')} (house key ambient.bird_count_max)"))
            for s in mine:
                x, op = np.array(s["x"]), np.array(s["op"])
                if pixel and k_step > 1:
                    dv = np.abs(x[k_step:] - x[:-k_step]) * fps / k_step
                    v = dv[(op[k_step:] > 0.5) & (op[:-k_step] > 0.5)]
                else:
                    dv = np.abs(np.diff(x)) * fps
                    v = dv[(op[:-1] > 0.5) & (op[1:] > 0.5)]
                lo_s, hi_s = hs("ambient.bird_speed_px_per_s_range")
                if len(v) and (v.min() < lo_s * 0.7 * ws or v.max() > hi_s * 1.3 * ws):
                    res.append(("error", f"{s['id']}: bird speed {v.min():.0f}-{v.max():.0f} px/s outside the house range (house key ambient.bird_speed_px_per_s_range)"))
                if not (op > 0.5).any():
                    res.append(("error", f"{s['id']}: never visible in the loop"))
            ys = [np.array(s["y"]) for s in mine]
            if len(ys) > 1 and max(float(np.ptp(y)) for y in ys) < 1.0:
                res.append(("error", f"{el['id']}: bird paths are straight lines; randomise the paths"))
        if el["kind"] == "flicker" and mine:
            s = mine[0]
            op = np.array(s["op"])
            base = float(el["params"]["base_opacity"])
            depth_meas = float(np.ptp(op)) / max(1e-9, 2 * base)
            if depth_meas > hs("ambient.flicker_depth_max") + 1e-6:
                res.append(("error", f"{el['id']}: flicker depth {depth_meas:.2f} above {hs('ambient.flicker_depth_max')} (house key ambient.flicker_depth_max)"))
            if len(s.get("flicker_hz", [])) < hs("ambient.flicker_components_min"):
                res.append(("error", f"{el['id']}: flicker needs at least {hs('ambient.flicker_components_min')} random components (house key ambient.flicker_components_min)"))
            if autocorr_peak(op, fps, hs("ambient.metronome_lag_window_s")[0], min(hs("ambient.metronome_lag_window_s")[1], L / 2)) > hs("ambient.metronome_autocorr_max"):
                res.append(("error", f"{el['id']}: flicker is metronomic (autocorrelation above house key ambient.metronome_autocorr_max)"))
            lo_f, hi_f = hs("ambient.flicker_band_hz")
            if any(not lo_f - 1e-6 <= f <= hi_f + 1e-6 for f in s["flicker_hz"]):
                res.append(("error", f"{el['id']}: flicker frequency outside the band (house key ambient.flicker_band_hz)"))
    return res
