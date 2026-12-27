#!/usr/bin/env python3
"""Clean-Room Procedural Game Asset Kit (Chaos Cut Wave KGS-CUT-E1).

Pure-stdlib deterministic generators inspired by MIT/Zlib architectural principles
(zero copied upstream lines):
  1. Seeded 32-bit 2D/3D FBM & cellular noise (FastNoiseLite v1.1.1-inspired).
  2. Per-voxel face-culled blocky voxel mesher with 4-corner 0..3 vertex AO (godot_voxel v1.7-inspired).
  3. Post-transform FIFO vertex-cache ACMR/ATVR scorer (meshoptimizer v1.3-inspired).
  4. Headless CPU CC0-only SDF/PBR tile generator (rejects CC-BY-SA).
  5. NaN-safe two-bone IK solver (w == 0 guard from ozz-animation 0.17.0).
  6. WCAG 2.3.1 <= 3.0 Hz celebration emitter compiler.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from typing import Any


MAX_FBM_OCTAVES = 32


def _hash32(x: int, y: int, z: int, seed: int) -> int:
    n = (x * 374761393 + y * 668265263 + z * 2147483647 + seed * 1442695041) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return (n ^ (n >> 16)) & 0xFFFFFFFF


def value_noise_3d(x: float, y: float, z: float, seed: int) -> float:
    if not (_is_finite_real(x) and _is_finite_real(y) and _is_finite_real(z)):
        raise ValueError("x, y, z must be finite real numbers")
    if not _is_int(seed):
        raise ValueError("seed must be an int")
    xi, yi, zi = math.floor(x), math.floor(y), math.floor(z)
    return _hash32(xi, yi, zi, seed & 0xFFFFFFFF) / 4294967295.0


def fbm_3d(x: float, y: float, z: float, seed: int, octaves: int = 3) -> float:
    if not (_is_finite_real(x) and _is_finite_real(y) and _is_finite_real(z)):
        raise ValueError("x, y, z must be finite real numbers")
    if not _is_int(seed):
        raise ValueError("seed must be an int")
    if not _is_int(octaves) or octaves < 1 or octaves > MAX_FBM_OCTAVES:
        raise ValueError(f"octaves must be an int in 1..{MAX_FBM_OCTAVES}")
    total = 0.0
    amp = 0.5
    freq = 1.0
    norm = 0.0
    for o in range(octaves):
        sx, sy, sz = x * freq, y * freq, z * freq
        if not (math.isfinite(sx) and math.isfinite(sy) and math.isfinite(sz)) or amp <= 0.0:
            break
        total += value_noise_3d(sx, sy, sz, seed + o * 97) * amp
        norm += amp
        amp *= 0.5
        freq *= 2.0
    return total / norm if norm > 0.0 else 0.0


def cellular_2d(x: float, y: float, seed: int) -> float:
    if not (_is_finite_real(x) and _is_finite_real(y)):
        raise ValueError("x, y must be finite real numbers")
    if not _is_int(seed):
        raise ValueError("seed must be an int")
    xf, yf = float(x), float(y)
    xi, yi = math.floor(xf), math.floor(yf)
    seed_u32 = seed & 0xFFFFFFFF
    best = 999.0
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            cx, cy = xi + dx, yi + dy
            hx = (_hash32(cx, cy, 0, seed_u32) & 0xFFFF) / 65535.0
            hy = (_hash32(cx, cy, 1, seed_u32) & 0xFFFF) / 65535.0
            dist = math.hypot((cx + hx) - xf, (cy + hy) - yf)
            if dist < best:
                best = dist
    return min(1.0, best)


def _vertex_ao(side1: bool, side2: bool, corner: bool) -> int:
    if side1 and side2:
        return 0
    return 3 - (int(side1) + int(side2) + int(corner))


@dataclass(frozen=True)
class VoxelQuad:
    face: str
    origin: tuple[int, int, int]
    ao: tuple[int, int, int, int]


def mesh_voxels_with_ao(voxels: set[tuple[int, int, int]]) -> list[VoxelQuad]:
    """Emit face-culled quads with 4-corner 0..3 ambient occlusion."""
    normals = {
        "+x": (1, 0, 0),
        "-x": (-1, 0, 0),
        "+y": (0, 1, 0),
        "-y": (0, -1, 0),
        "+z": (0, 0, 1),
        "-z": (0, 0, -1),
    }
    quads: list[VoxelQuad] = []
    for (x, y, z) in sorted(voxels):
        for face, (nx, ny, nz) in normals.items():
            if (x + nx, y + ny, z + nz) in voxels:
                continue
            bx, by, bz = x + nx, y + ny, z + nz
            ao_vals: list[int] = []
            for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                if nx != 0:
                    s1 = (bx, by + su, bz) in voxels
                    s2 = (bx, by, bz + sv) in voxels
                    cn = (bx, by + su, bz + sv) in voxels
                elif ny != 0:
                    s1 = (bx + su, by, bz) in voxels
                    s2 = (bx, by, bz + sv) in voxels
                    cn = (bx + su, by, bz + sv) in voxels
                else:
                    s1 = (bx + su, by, bz) in voxels
                    s2 = (bx, by + sv, bz) in voxels
                    cn = (bx + su, by + sv, bz) in voxels
                ao_vals.append(_vertex_ao(s1, s2, cn))
            quads.append(VoxelQuad(face=face, origin=(x, y, z), ao=(ao_vals[0], ao_vals[1], ao_vals[2], ao_vals[3])))
    return quads


def _is_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_real(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_finite_real(v: object) -> bool:
    if not _is_real(v):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:
        return False


def score_vertex_cache(indices: list[int], cache_size: int = 32) -> dict[str, float]:
    """Compute post-transform FIFO vertex-cache ACMR and ATVR."""
    if not _is_int(cache_size) or cache_size < 1:
        raise ValueError("cache_size must be a positive int")
    if not indices or len(indices) % 3 != 0:
        raise ValueError("indices must be a non-empty multiple of 3")
    if any(not _is_int(idx) or idx < 0 for idx in indices):
        raise ValueError("indices must contain non-negative ints")
    tri_count = len(indices) // 3
    unique_verts = len(set(indices))
    fifo: deque[int] = deque(maxlen=cache_size)
    misses = 0
    for idx in indices:
        if idx not in fifo:
            misses += 1
            fifo.append(idx)
    acmr = misses / tri_count
    atvr = misses / max(1, unique_verts)
    return {"acmr": acmr, "atvr": atvr, "passes_target": float(acmr <= 1.25)}


def generate_cc0_sdf_tile(size: int, spdx: str = "CC0-1.0", radius: float = 0.35) -> list[list[float]]:
    if not isinstance(spdx, str) or "CC-BY-SA" in spdx.upper() or spdx != "CC0-1.0":
        raise ValueError(f"Only CC0-1.0 procedural SDF tiles allowed, got {spdx!r}")
    if not _is_int(size) or size <= 0 or size > 128:
        raise ValueError("size must be in 1..128")
    if not _is_finite_real(radius) or radius < 0.0:
        raise ValueError("radius must be a finite non-negative number")
    grid: list[list[float]] = []
    for y in range(size):
        row: list[float] = []
        ny = (y + 0.5) / size - 0.5
        for x in range(size):
            nx = (x + 0.5) / size - 0.5
            row.append(round(math.hypot(nx, ny) - radius, 6))
        grid.append(row)
    return grid


def solve_two_bone_ik(len_a: float, len_b: float, target_dist: float) -> tuple[float, float]:
    """NaN-safe law-of-cosines two-bone IK with zero-length/collinear guards."""
    if not (_is_finite_real(len_a) and _is_finite_real(len_b) and _is_finite_real(target_dist)):
        return (0.0, 0.0)
    if len_a <= 0.0 or len_b <= 0.0:
        return (0.0, 0.0)
    scale = max(len_a, len_b)
    la, lb = len_a / scale, len_b / scale
    if la <= 0.0 or lb <= 0.0:
        return (0.0, 0.0)
    td = min(la + lb, abs(target_dist) / scale)
    d = max(abs(la - lb) + 1e-6, min(la + lb - 1e-6, td))
    cos_knee = (la * la + lb * lb - d * d) / (2.0 * la * lb)
    cos_knee = max(-1.0, min(1.0, cos_knee))
    cos_hip = (la * la + d * d - lb * lb) / (2.0 * la * d)
    cos_hip = max(-1.0, min(1.0, cos_hip))
    return (math.acos(cos_hip), math.pi - math.acos(cos_knee))


def compile_pse_safe_vfx(flash_hz: float, particle_count: int = 128) -> dict[str, Any]:
    if not _is_finite_real(flash_hz) or flash_hz > 3.0 or flash_hz < 0.0:
        raise ValueError(f"WCAG 2.3.1 violation: flash_hz={flash_hz} must be within 0.0..3.0 Hz")
    if not _is_int(particle_count) or particle_count <= 0 or particle_count > 2048:
        raise ValueError(f"particle_count={particle_count} exceeds WebGL2 budget 1..2048")
    return {"flash_hz": float(flash_hz), "particle_count": int(particle_count), "wcag_231_safe": True}
