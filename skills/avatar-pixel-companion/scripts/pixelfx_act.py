#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Deterministic seeded 16-bit hit-stop acting with separate color and light buffers."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

PARTICLE_HZ = 120
POSE_FPS = 12


def _rng(seed: int) -> np.random.Generator:
    return np.random.default_rng(int(seed))


def load_act(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in ("windup_ms", "hit_t", "freeze_frames", "recovery_ms"):
        if key not in data:
            raise ValueError(f".act missing {key}")
    return data


def pose_index(t_s: float, act: dict) -> int:
    hit = float(act["hit_t"])
    freeze = int(act["freeze_frames"]) / 30.0
    if t_s < hit:
        phase = t_s
    elif t_s < hit + freeze:
        phase = hit
    else:
        phase = t_s - freeze
    return int(phase * POSE_FPS)


def draw(t_s: float, seed: int, *, width: int = 64, height: int = 64, act: dict | None = None) -> dict:
    act = act or {"windup_ms": 80, "hit_t": 0.2, "freeze_frames": 4, "recovery_ms": 120}
    rng = _rng(seed)
    color = np.zeros((height, width, 4), dtype=np.uint16)
    light = np.zeros((height, width), dtype=np.uint16)
    steps = max(1, int(round(t_s * PARTICLE_HZ)))
    particles = rng.integers(0, 65535, size=(8, 2), dtype=np.uint16)
    vel = rng.integers(-3, 4, size=(8, 2))
    for _ in range(steps):
        particles = (particles.astype(np.int32) + vel) % np.array([width, height])
    pose = pose_index(t_s, act)
    cx, cy = width // 2, height // 2 + (pose % 3)
    color[cy - 6 : cy + 6, cx - 4 : cx + 4] = (40000, 28000, 18000, 65535)
    for px, py in particles:
        x, y = int(px) % width, int(py) % height
        light[y, x] = np.uint16(min(65535, int(light[y, x]) + 12000))
    return {"color": color, "light": light, "pose": pose, "seed": int(seed)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--act", type=Path, required=True)
    ap.add_argument("--t", type=float, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    frame = draw(args.t, args.seed, act=load_act(args.act))
    np.savez(args.out, color=frame["color"], light=frame["light"], pose=frame["pose"], seed=frame["seed"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
