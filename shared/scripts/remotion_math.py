#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exact Python ports of the Remotion 4.0.549 maths (identical to 4.0.548) the effect skills depend on, so QA and plans can predict a render.

- random(seed): Remotion's deterministic random (string seeds hash with a 32-bit rolling hash, then mulberry32).
- spring(frame, fps, damping, stiffness, mass): Remotion's spring() with from 0, to 1 and no overshoot clamping, advanced one frame
  at a time exactly like remotion/dist/cjs/spring/spring-utils.js (delta time capped at 64 ms, resumed from the previous frame).
- interpolate_clamped(x, xs, ys): interpolate() with extrapolateLeft and extrapolateRight set to clamp, linear easing.

Checked against golden values produced by the REAL Remotion package: tests/fixtures/camera_fx/remotion_goldens.json
(regenerate with skills/camera-moves/scripts/gen_remotion_goldens.mjs after a Remotion upgrade).
"""
from __future__ import annotations

import math


def _imul(a: int, b: int) -> int:
    return ((a & 0xFFFFFFFF) * (b & 0xFFFFFFFF)) & 0xFFFFFFFF


def _to_int32(x: int) -> int:
    x &= 0xFFFFFFFF
    return x - 0x100000000 if x & 0x80000000 else x


def _mulberry32(a: int) -> float:
    t = (a + 0x6D2B79F5) & 0xFFFFFFFF
    t = _imul(t ^ (t >> 15), t | 1)
    t ^= (t + _imul(t ^ (t >> 7), t | 61)) & 0xFFFFFFFF
    return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296


def _hash_code(s: str) -> int:
    h = 0
    for ch in s:
        # JS charCodeAt is a UTF-16 code unit; every seed this repo uses is ASCII
        h = _to_int32((_to_int32(h << 5) - h) + ord(ch))
    return h


def random(seed: str | int | float) -> float:
    """Remotion random(seed). Strings hash first; numbers are multiplied by 1e10 like the original."""
    if isinstance(seed, str):
        return _mulberry32(_hash_code(seed) & 0xFFFFFFFF)
    return _mulberry32(int(seed * 10000000000) & 0xFFFFFFFF)


def _advance(cur: float, vel: float, to: float, last_ms: float, now_ms: float, c: float, m: float, k: float) -> tuple[float, float]:
    dt = min(now_ms - last_ms, 64.0)
    v0 = -vel
    x0 = to - cur
    zeta = c / (2 * math.sqrt(k * m))
    omega0 = math.sqrt(k / m)
    t = dt / 1000.0
    if zeta < 1:
        omega1 = omega0 * math.sqrt(1 - zeta ** 2)
        s1, c1 = math.sin(omega1 * t), math.cos(omega1 * t)
        env = math.exp(-zeta * omega0 * t)
        frag = env * (s1 * ((v0 + zeta * omega0 * x0) / omega1) + x0 * c1)
        return to - frag, zeta * omega0 * frag - env * (c1 * (v0 + zeta * omega0 * x0) - omega1 * x0 * s1)
    env = math.exp(-omega0 * t)
    return to - env * (x0 + (v0 + omega0 * x0) * t), env * (v0 * (t * omega0 - 1) + t * x0 * omega0 * omega0)


_SPRING_CACHE: dict[tuple[float, float, float, float], dict] = {}


def spring(frame: int, fps: float, damping: float = 10, stiffness: float = 100, mass: float = 1) -> float:
    """Remotion spring() for an integer frame (frames below 0 give 0). from 0 to 1, overshootClamping false."""
    f = max(0, int(frame))
    st = _SPRING_CACHE.setdefault((float(fps), float(damping), float(stiffness), float(mass)), {"v": [], "vel": 0.0, "last": 0.0})
    while len(st["v"]) <= f:
        now = (len(st["v"]) / fps) * 1000.0
        cur = st["v"][-1] if st["v"] else 0.0
        cur, st["vel"] = _advance(cur, st["vel"], 1.0, st["last"], now, damping, mass, stiffness)
        st["last"] = now
        st["v"].append(cur)
    return st["v"][f]


def interpolate_clamped(x: float, xs: list[float], ys: list[float]) -> float:
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    for i in range(1, len(xs)):
        if x <= xs[i]:
            u = (x - xs[i - 1]) / (xs[i] - xs[i - 1])
            return ys[i - 1] + (ys[i] - ys[i - 1]) * u
    return ys[-1]
