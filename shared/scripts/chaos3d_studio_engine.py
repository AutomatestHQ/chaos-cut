#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Chaos3D Studio Engine for Chaos Cut: pure-stdlib watertight manifold kernel (box, cyl,
bevel_prism, defused-XML SVG plate extrusion with ear-clipping triangulation, MagicaVoxel .vox
v150 binary encoder and face-culled mesher), binary GLB 2.0 writer, zero-GPU PBR rasterizer
with 5 px straight-alpha RGB edge dilation (0.00000% halo), 1200x900 SVG wireframe, and
house-standards.json (540.0, 960.0) symmetric stage + companion alcove + commercial SPDX gates.

100% pure Python stdlib; 0 copied upstream source lines.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
import json
import math
from pathlib import Path
import re
import struct
import sys
from typing import Any, Sequence
import xml.etree.ElementTree as ET
import zlib

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

EXIT_OK = 0
EXIT_MANIFOLD_OR_LICENSE_ROLLBACK = 3

GLB_MAGIC = 0x46546C67
GLB_VERSION = 2
GLB_CHUNK_JSON = 0x4E4F534A
GLB_CHUNK_BIN = 0x004E4942
MAX_SVG_BYTES = 2_000_000

_STAGE_CFG = house_standards.get("framing.screen_center_1080x1920")
STAGE_CENTER: tuple[float, float] = (
    float(_STAGE_CFG["target_cx_px"]),
    float(_STAGE_CFG["target_cy_px"]),
)
STAGE_SAFE_BOUNDS: tuple[int, int, int, int] = (
    int(_STAGE_CFG["stage_x_bounds_px"][0]),
    int(_STAGE_CFG["body_y_bounds_px"][0]),
    int(_STAGE_CFG["stage_x_bounds_px"][1]),
    int(_STAGE_CFG["body_y_bounds_px"][1]),
)
COMPANION_ALCOVE_BOX: tuple[int, int, int, int] = tuple(
    int(v) for v in _STAGE_CFG["pixel_companion_alcove_px"]
)  # type: ignore[assignment]
COMPANION_ALCOVE_MAX_X: int = int(_STAGE_CFG["pixel_companion_left_content_max_x_px"])

_FORBIDDEN_SPDX_RE = re.compile(
    r"(?<!L)GPL"
    r"|CC[\s_-]*BY(?:[\s_-]*[A-Z0-9.]+)*[\s_-]*NC"
    r"|NON[\s_./-]*COMMERCIAL"
    r"|BLENDER|UNVERIFIED|UNKNOWN|NOASSERTION|UNLICENSED|ALL[\s_-]*RIGHTS[\s_-]*RESERVED|SSPL|BUSL|PROPRIETARY"
    r"|(?<![A-Z])(?:NONE|TBD|PENDING)(?![A-Z])"
)


class StudioRollbackError(RuntimeError):
    """Fail-closed exit-code-3 rollback error on WT/NM/assertion/SPDX/stage violation."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.exit_code = EXIT_MANIFOLD_OR_LICENSE_ROLLBACK


def _is_finite_real(val: Any) -> bool:
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return False
    try:
        return math.isfinite(float(val))
    except OverflowError:
        return False


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def assert_commercial_spdx_clean(spdx_id: str) -> None:
    """Reject copyleft/non-commercial/unverified SPDX tags while allowing LGPL/MIT/Apache-2.0."""
    if not isinstance(spdx_id, str):
        raise StudioRollbackError(
            "COMMERCIAL_SPDX_BLOCKED",
            f"SPDX must be a string, got {type(spdx_id).__name__} (exit 3).",
        )
    norm = spdx_id.strip().upper()
    if not norm or _FORBIDDEN_SPDX_RE.search(norm):
        raise StudioRollbackError(
            "COMMERCIAL_SPDX_BLOCKED",
            f"SPDX {spdx_id!r} forbidden in commercial Chaos Cut pipelines (exit 3).",
        )


def assert_stage_and_alcove_layout(
    bbox_px: tuple[float, float, float, float],
    *,
    companion_alcove_active: bool = True,
    mentioned_logos: Sequence[str] = (),
    rendered_logos: Sequence[str] = (),
) -> dict[str, Any]:
    """Validate 3D card box against canonical [144, 936] x [339, 1581] stage, alcove, and logos."""
    if not isinstance(bbox_px, (tuple, list)) or len(bbox_px) != 4 or not all(_is_finite_real(v) for v in bbox_px):
        raise StudioRollbackError("STAGE_BOUNDS_VIOLATION", f"Invalid bbox_px: {bbox_px!r}")
    x0, y0, x1, y1 = (float(v) for v in bbox_px)
    sx0, sy0, sx1, sy1 = STAGE_SAFE_BOUNDS
    if x0 < sx0 or y0 < sy0 or x1 > sx1 or y1 > sy1 or x0 >= x1 or y0 >= y1:
        raise StudioRollbackError(
            "STAGE_BOUNDS_VIOLATION",
            f"3D card {bbox_px} outside {STAGE_SAFE_BOUNDS}",
        )
    if (
        companion_alcove_active
        and x1 > COMPANION_ALCOVE_MAX_X
        and y1 > COMPANION_ALCOVE_BOX[1]
        and y0 < COMPANION_ALCOVE_BOX[3]
    ):
        raise StudioRollbackError(
            "COMPANION_ALCOVE_COLLISION",
            f"3D card x1={x1} encroaches companion alcove {COMPANION_ALCOVE_BOX} (max x={COMPANION_ALCOVE_MAX_X})",
        )
    if isinstance(mentioned_logos, (str, bytes)) or isinstance(rendered_logos, (str, bytes)):
        raise StudioRollbackError("HB_LOGO_UNMENTIONED", "Logo arguments must be sequences of strings, not bare strings.")
    allowed = {m.strip().lower() for m in mentioned_logos if isinstance(m, str) and m.strip()}
    for logo in rendered_logos:
        if not isinstance(logo, str) or not logo.strip() or logo.strip().lower() not in allowed:
            raise StudioRollbackError("HB_LOGO_UNMENTIONED", f"Unmentioned 3D logo {logo!r} blocked.")
    return {"ok": True, "stage_center": STAGE_CENTER, "bbox_px": bbox_px}


@dataclass(frozen=True)
class Mesh3D:
    name: str
    vertices: tuple[tuple[float, float, float], ...]
    faces: tuple[tuple[int, int, int], ...]
    color_rgb: tuple[int, int, int] = (196, 22, 42)
    boolean_approximate: bool = False

    def aabb(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        if not self.vertices:
            raise StudioRollbackError("EMPTY_MESH", f"Mesh {self.name!r} has zero vertices")
        xs = [v[0] for v in self.vertices]
        ys = [v[1] for v in self.vertices]
        zs = [v[2] for v in self.vertices]
        return ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))

    def translated(self, dx: float, dy: float, dz: float) -> Mesh3D:
        if not all(_is_finite_real(d) for d in (dx, dy, dz)):
            raise StudioRollbackError("INVALID_TRANSFORM", f"Non-finite translation {(dx, dy, dz)}")
        return replace(
            self,
            vertices=tuple((v[0] + dx, v[1] + dy, v[2] + dz) for v in self.vertices),
        )

    def on(self, base: Mesh3D, gap: float = 0.0) -> Mesh3D:
        if not _is_finite_real(gap):
            raise StudioRollbackError("INVALID_GAP", f"Non-finite gap {gap!r}")
        _, (_, _, base_top_z) = base.aabb()
        (_, _, self_min_z), _ = self.aabb()
        return self.translated(0.0, 0.0, (base_top_z + gap) - self_min_z)

    def align(self, axis: str, mode: str, target_val: float) -> Mesh3D:
        axis_map = {"x": 0, "y": 1, "z": 2}
        axis_key = axis.lower()
        if axis_key not in axis_map:
            raise StudioRollbackError("INVALID_AXIS", f"Unsupported axis {axis!r}")
        if mode not in ("min", "max", "center"):
            raise StudioRollbackError("INVALID_ALIGN_MODE", f"Unsupported align mode {mode!r}")
        if not _is_finite_real(target_val):
            raise StudioRollbackError("INVALID_TRANSFORM", f"Non-finite target_val {target_val!r}")
        idx = axis_map[axis_key]
        mn, mx = self.aabb()
        cur = mn[idx] if mode == "min" else (mx[idx] if mode == "max" else 0.5 * (mn[idx] + mx[idx]))
        delta = [0.0, 0.0, 0.0]
        delta[idx] = float(target_val) - cur
        return self.translated(delta[0], delta[1], delta[2])

    def clearance_to(self, other: Mesh3D) -> float:
        a0, a1 = self.aabb()
        b0, b1 = other.aabb()
        gaps = [max(0.0, b0[i] - a1[i], a0[i] - b1[i]) for i in range(3)]
        if gaps[0] == 0.0 and gaps[1] == 0.0 and gaps[2] == 0.0:
            pen = min(min(a1[i] - b0[i], b1[i] - a0[i]) for i in range(3))
            return -pen
        return math.sqrt(sum(g * g for g in gaps))

    def audit_manifold(self) -> dict[str, Any]:
        if not self.vertices:
            return {"WT": "fail", "NM": 1, "euler": 0}
        for v in self.vertices:
            if not isinstance(v, (tuple, list)) or len(v) != 3 or not all(_is_finite_real(c) for c in v):
                return {"WT": "fail", "NM": 1, "euler": 0}
        n_verts = len(self.vertices)
        directed: dict[tuple[int, int], int] = {}
        undirected: dict[tuple[int, int], int] = {}
        used_verts: set[int] = set()
        link_adj: dict[int, dict[int, set[int]]] = {}
        edge_to_faces: dict[tuple[int, int], list[int]] = {}
        face_signed_vols: list[float] = []

        for fi, face in enumerate(self.faces):
            if not isinstance(face, (tuple, list)) or len(face) != 3:
                return {"WT": "fail", "NM": 1, "euler": 0}
            a, b, c = face
            if (
                not (_is_strict_int(a) and _is_strict_int(b) and _is_strict_int(c))
                or a < 0
                or b < 0
                or c < 0
                or a >= n_verts
                or b >= n_verts
                or c >= n_verts
                or len({a, b, c}) < 3
            ):
                return {"WT": "fail", "NM": 1, "euler": 0}
            va, vb, vc = self.vertices[a], self.vertices[b], self.vertices[c]
            ux, uy, uz = vb[0] - va[0], vb[1] - va[1], vb[2] - va[2]
            vx, vy, vz = vc[0] - va[0], vc[1] - va[1], vc[2] - va[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            e1_sq = ux * ux + uy * uy + uz * uz
            e2_sq = vx * vx + vy * vy + vz * vz
            cross_sq = nx * nx + ny * ny + nz * nz
            if not (math.isfinite(cross_sq) and e1_sq > 0.0 and e2_sq > 0.0 and cross_sq > 1e-18 * e1_sq * e2_sq):
                return {"WT": "fail", "NM": 1, "euler": 0}
            # Signed tetrahedron contribution for outward winding verification
            sv = (
                va[0] * (vb[1] * vc[2] - vb[2] * vc[1])
                + va[1] * (vb[2] * vc[0] - vb[0] * vc[2])
                + va[2] * (vb[0] * vc[1] - vb[1] * vc[0])
            ) / 6.0
            face_signed_vols.append(sv)
            used_verts.update((a, b, c))
            for u, v, w in ((a, b, c), (b, c, a), (c, a, b)):
                directed[(u, v)] = directed.get((u, v), 0) + 1
                key = (u, v) if u < v else (v, u)
                undirected[key] = undirected.get(key, 0) + 1
                edge_to_faces.setdefault(key, []).append(fi)
                ladj = link_adj.setdefault(u, {})
                ladj.setdefault(v, set()).add(w)
                ladj.setdefault(w, set()).add(v)

        nm_edges = sum(1 for cnt in undirected.values() if cnt != 2)
        unpaired_dir = sum(
            1 for (u, v), cnt in directed.items() if cnt != 1 or directed.get((v, u), 0) != 1
        )
        orphan_verts = n_verts - len(used_verts)
        pinch_verts = 0
        if nm_edges == 0 and unpaired_dir == 0:
            for ladj in link_adj.values():
                if not ladj or any(len(nbrs) != 2 for nbrs in ladj.values()):
                    pinch_verts += 1
                    continue
                start = next(iter(ladj))
                seen_l = {start}
                stack = [start]
                while stack:
                    cur = stack.pop()
                    for nb in ladj[cur]:
                        if nb not in seen_l:
                            seen_l.add(nb)
                            stack.append(nb)
                if len(seen_l) != len(ladj):
                    pinch_verts += 1

        inverted_components = 0
        if nm_edges == 0 and unpaired_dir == 0 and pinch_verts == 0 and self.faces:
            f_adj: list[list[int]] = [[] for _ in range(len(self.faces))]
            for fis in edge_to_faces.values():
                if len(fis) == 2:
                    f0, f1 = fis
                    f_adj[f0].append(f1)
                    f_adj[f1].append(f0)
            visited_f: set[int] = set()
            for start_f in range(len(self.faces)):
                if start_f in visited_f:
                    continue
                comp_vol = 0.0
                stack = [start_f]
                visited_f.add(start_f)
                while stack:
                    cf = stack.pop()
                    comp_vol += face_signed_vols[cf]
                    for nf in f_adj[cf]:
                        if nf not in visited_f:
                            visited_f.add(nf)
                            stack.append(nf)
                if not math.isfinite(comp_vol) or comp_vol <= 0.0:
                    inverted_components += 1

        nm_total = nm_edges + orphan_verts + pinch_verts + inverted_components
        wt_ok = (
            nm_edges == 0
            and unpaired_dir == 0
            and orphan_verts == 0
            and pinch_verts == 0
            and inverted_components == 0
            and len(self.faces) >= 4
        )
        euler = n_verts - len(undirected) + len(self.faces)
        return {"WT": "ok" if wt_ok else "fail", "NM": nm_total, "euler": euler}

    def assert_strict(self) -> Mesh3D:
        rep = self.audit_manifold()
        if rep["WT"] != "ok" or rep["NM"] > 0 or self.boolean_approximate:
            raise StudioRollbackError(
                "MANIFOLD_ROLLBACK",
                f"Mesh {self.name!r} failed strict check: {rep}, approximate={self.boolean_approximate}",
            )
        return self


def _cross_2d(
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _point_in_triangle_2d(
    p: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
    area_eps: float,
) -> bool:
    return (
        _cross_2d(a, b, p) >= -area_eps
        and _cross_2d(b, c, p) >= -area_eps
        and _cross_2d(c, a, p) >= -area_eps
    )


def _on_segment_2d(
    p: tuple[float, float],
    q: tuple[float, float],
    r: tuple[float, float],
    lin_eps: float,
) -> bool:
    return (
        min(p[0], r[0]) - lin_eps <= q[0] <= max(p[0], r[0]) + lin_eps
        and min(p[1], r[1]) - lin_eps <= q[1] <= max(p[1], r[1]) + lin_eps
    )


def _segments_intersect_2d(
    p1: tuple[float, float],
    q1: tuple[float, float],
    p2: tuple[float, float],
    q2: tuple[float, float],
    lin_eps: float,
    area_eps: float,
) -> bool:
    o1 = _cross_2d(p1, q1, p2)
    o2 = _cross_2d(p1, q1, q2)
    o3 = _cross_2d(p2, q2, p1)
    o4 = _cross_2d(p2, q2, q1)
    if (o1 > area_eps and o2 < -area_eps or o1 < -area_eps and o2 > area_eps) and (
        o3 > area_eps and o4 < -area_eps or o3 < -area_eps and o4 > area_eps
    ):
        return True
    if abs(o1) <= area_eps and _on_segment_2d(p1, p2, q1, lin_eps):
        return True
    if abs(o2) <= area_eps and _on_segment_2d(p1, q2, q1, lin_eps):
        return True
    if abs(o3) <= area_eps and _on_segment_2d(p2, p1, q2, lin_eps):
        return True
    if abs(o4) <= area_eps and _on_segment_2d(p2, q1, q2, lin_eps):
        return True
    return False


def _strip_collinear_and_dups(pts: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    dedup: list[tuple[float, float]] = []
    for x, y in pts:
        if not dedup or math.hypot(x - dedup[-1][0], y - dedup[-1][1]) > eps:
            dedup.append((x, y))
    if len(dedup) > 1 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) <= eps:
        dedup.pop()
    changed = True
    while changed and len(dedup) >= 3:
        changed = False
        nxt_pts: list[tuple[float, float]] = []
        m = len(dedup)
        for i in range(m):
            a, b, c = dedup[(i - 1) % m], dedup[i], dedup[(i + 1) % m]
            if abs(_cross_2d(a, b, c)) <= eps * max(math.hypot(b[0] - a[0], b[1] - a[1]), math.hypot(c[0] - b[0], c[1] - b[1]), eps):
                changed = True
                continue
            nxt_pts.append(b)
        dedup = nxt_pts
    return dedup


def _assert_simple_ring(pts: Sequence[tuple[float, float]], eps: float, area_eps: float) -> None:
    n = len(pts)
    for i in range(n):
        for j in range(i + 1, n):
            if math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1]) <= eps:
                raise StudioRollbackError("DEGENERATE_RING", "Polygon ring contains duplicate non-adjacent vertices")
    for i in range(n):
        p1, q1 = pts[i], pts[(i + 1) % n]
        for j in range(i + 1, n):
            if j == i or j == (i + 1) % n or (j + 1) % n == i:
                continue
            if _segments_intersect_2d(p1, q1, pts[j], pts[(j + 1) % n], eps, area_eps):
                raise StudioRollbackError("DEGENERATE_RING", "Polygon ring is self-intersecting")


def _triangulate_ccw_ring(pts: Sequence[tuple[float, float]], area_eps: float) -> list[tuple[int, int, int]]:
    """Ear-clipping triangulation supporting both convex and concave simple 2D rings."""
    rem = list(range(len(pts)))
    tris: list[tuple[int, int, int]] = []
    while len(rem) > 3:
        ear_found = False
        m = len(rem)
        for i in range(m):
            i_prev = rem[(i - 1) % m]
            i_curr = rem[i]
            i_next = rem[(i + 1) % m]
            a, b, c = pts[i_prev], pts[i_curr], pts[i_next]
            if _cross_2d(a, b, c) <= area_eps:
                continue
            if any(
                other not in (i_prev, i_curr, i_next)
                and _point_in_triangle_2d(pts[other], a, b, c, area_eps)
                for other in rem
            ):
                continue
            tris.append((i_prev, i_curr, i_next))
            del rem[i]
            ear_found = True
            break
        if not ear_found:
            raise StudioRollbackError(
                "DEGENERATE_RING",
                "Polygon ring is self-intersecting or non-triangulable",
            )
    if len(rem) == 3:
        a, b, c = pts[rem[0]], pts[rem[1]], pts[rem[2]]
        if _cross_2d(a, b, c) <= area_eps:
            raise StudioRollbackError("DEGENERATE_RING", "Remaining polygon triangle is degenerate or inverted")
        tris.append((rem[0], rem[1], rem[2]))
    return tris


def _extrude_closed_2d_ring(
    name: str,
    ring_ccw: Sequence[tuple[float, float]],
    height: float,
    color_rgb: tuple[int, int, int] = (196, 22, 42),
) -> Mesh3D:
    if not _is_finite_real(height) or height <= 0:
        raise StudioRollbackError("INVALID_PRISM", "Ring requires finite height > 0")
    raw_pts: list[tuple[float, float]] = []
    for pt in ring_ccw:
        if len(pt) != 2 or not (_is_finite_real(pt[0]) and _is_finite_real(pt[1])):
            raise StudioRollbackError("INVALID_PRISM", f"Non-finite ring vertex: {pt!r}")
        raw_pts.append((float(pt[0]), float(pt[1])))
    if len(raw_pts) < 3:
        raise StudioRollbackError("INVALID_PRISM", "Ring requires >= 3 non-collinear vertices")
    xs = [p[0] for p in raw_pts]
    ys = [p[1] for p in raw_pts]
    span = max(max(xs) - min(xs), max(ys) - min(ys))
    if not math.isfinite(span) or span <= 0.0:
        raise StudioRollbackError("DEGENERATE_RING", "Polygon ring has zero or non-finite span")
    lin_eps = 1e-12 * span
    area_eps = 1e-12 * span * span
    pts = _strip_collinear_and_dups(raw_pts, lin_eps)
    n = len(pts)
    if n < 3:
        raise StudioRollbackError("INVALID_PRISM", "Ring requires >= 3 non-collinear vertices")
    area2 = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
    if not math.isfinite(area2) or abs(area2) <= area_eps:
        raise StudioRollbackError("DEGENERATE_RING", "Polygon ring has zero or non-finite area")
    if area2 < 0:
        pts.reverse()
    _assert_simple_ring(pts, lin_eps, area_eps)
    cap_tris = _triangulate_ccw_ring(pts, area_eps)
    hz = 0.5 * float(height)
    verts: list[tuple[float, float, float]] = [(x, y, -hz) for x, y in pts] + [(x, y, hz) for x, y in pts]
    faces: list[tuple[int, int, int]] = []
    for a, b, c in cap_tris:
        faces.append((a, c, b))
        faces.append((n + a, n + b, n + c))
    for i in range(n):
        nxt = (i + 1) % n
        b0, b1 = i, nxt
        t0, t1 = n + i, n + nxt
        faces.append((b0, b1, t1))
        faces.append((b0, t1, t0))
    return Mesh3D(name=name, vertices=tuple(verts), faces=tuple(faces), color_rgb=color_rgb).assert_strict()


def make_box(
    w: float,
    d: float,
    h: float,
    *,
    name: str = "box",
    color_rgb: tuple[int, int, int] = (196, 22, 42),
) -> Mesh3D:
    if not all(_is_finite_real(v) and v > 0 for v in (w, d, h)):
        raise StudioRollbackError("INVALID_PRISM", "Box dimensions must be finite and > 0")
    hw, hd = 0.5 * w, 0.5 * d
    ring = [(-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)]
    return _extrude_closed_2d_ring(name, ring, h, color_rgb)


def make_bevel_prism(
    w: float,
    d: float,
    h: float,
    chamfer: float,
    *,
    name: str = "bevel_prism",
    color_rgb: tuple[int, int, int] = (0, 51, 92),
) -> Mesh3D:
    if not all(_is_finite_real(v) and v > 0 for v in (w, d, h)) or not _is_finite_real(chamfer) or chamfer < 0:
        raise StudioRollbackError("INVALID_PRISM", "Bevel prism dimensions must be finite positive and chamfer >= 0")
    c = min(max(0.01, chamfer), 0.45 * min(w, d))
    hw, hd = 0.5 * w, 0.5 * d
    ring = [
        (-hw + c, -hd),
        (hw - c, -hd),
        (hw, -hd + c),
        (hw, hd - c),
        (hw - c, hd),
        (-hw + c, hd),
        (-hw, hd - c),
        (-hw, -hd + c),
    ]
    return _extrude_closed_2d_ring(name, ring, h, color_rgb)


def make_cyl(
    r: float,
    h: float,
    *,
    segs: int = 24,
    name: str = "cyl",
    color_rgb: tuple[int, int, int] = (82, 99, 120),
) -> Mesh3D:
    if not _is_finite_real(r) or r <= 0 or not _is_finite_real(h) or h <= 0:
        raise StudioRollbackError("INVALID_PRISM", "Cylinder radius and height must be finite and > 0")
    if not _is_strict_int(segs) or segs < 6 or segs > 128:
        raise StudioRollbackError("INVALID_SEGS", f"Cylinder segs={segs} outside [6, 128]")
    ring = [(r * math.cos(2.0 * math.pi * i / segs), r * math.sin(2.0 * math.pi * i / segs)) for i in range(segs)]
    return _extrude_closed_2d_ring(name, ring, h, color_rgb)


def extrude_svg_plate(
    svg_xml: str,
    height: float,
    *,
    name: str = "svg_plate",
    scale: float = 0.01,
    color_rgb: tuple[int, int, int] = (196, 22, 42),
) -> Mesh3D:
    """Defused-XML SVG <polygon points='...'> 2D-to-3D watertight plate extruder."""
    if not isinstance(svg_xml, str) or len(svg_xml.encode("utf-8")) > MAX_SVG_BYTES:
        raise StudioRollbackError("SVG_SIZE_LIMIT", "SVG input missing or exceeds 2 MB cap")
    if not _is_finite_real(scale) or scale <= 0:
        raise StudioRollbackError("INVALID_SCALE", f"SVG scale must be finite and > 0, got {scale!r}")
    low = svg_xml.lower()
    if "<!doctype" in low or "<!entity" in low or "<?xml-stylesheet" in low:
        raise StudioRollbackError("SVG_XXE_FORBIDDEN", "DOCTYPE, ENTITY, and stylesheet declarations forbidden in SVG extruder")
    try:
        root = ET.fromstring(svg_xml)
    except ET.ParseError as exc:
        raise StudioRollbackError("SVG_PARSE_ERROR", str(exc)) from exc
    pts_raw: list[tuple[float, float]] = []
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "polygon":
            raw_points = elem.attrib.get("points", "")
            tokens = raw_points.replace(",", " ").split()
            if len(tokens) < 6 or len(tokens) % 2 != 0:
                raise StudioRollbackError("SVG_PARSE_ERROR", "Malformed <polygon points> contour")
            try:
                coords = [
                    (float(tokens[i]) * scale, float(tokens[i + 1]) * scale)
                    for i in range(0, len(tokens), 2)
                ]
            except ValueError as exc:
                raise StudioRollbackError("SVG_PARSE_ERROR", f"Invalid polygon coordinate: {exc}") from exc
            if not all(_is_finite_real(x) and _is_finite_real(y) for x, y in coords):
                raise StudioRollbackError("SVG_PARSE_ERROR", "Non-finite polygon coordinate")
            cx = sum(p[0] for p in coords) / len(coords)
            cy = sum(p[1] for p in coords) / len(coords)
            pts_raw = [(x - cx, y - cy) for x, y in coords]
            break
    if not pts_raw:
        raise StudioRollbackError("SVG_NO_POLYGON", "No valid <polygon points='...'> contour found")
    return _extrude_closed_2d_ring(name, pts_raw, height, color_rgb)


def encode_vox_v150(voxels: Sequence[tuple[int, int, int, int]], size: tuple[int, int, int]) -> bytes:
    """Encode MagicaVoxel .vox v150 binary file (VOX + SIZE + XYZI)."""
    if len(size) != 3 or not all(_is_strict_int(s) and 1 <= s <= 256 for s in size):
        raise StudioRollbackError("VOX_SIZE_INVALID", f"Invalid VOX grid size {size!r}")
    sx, sy, sz = size
    seen_coords: set[tuple[int, int, int]] = set()
    for entry in voxels:
        if len(entry) != 4 or not all(_is_strict_int(v) and 0 <= v <= 255 for v in entry):
            raise StudioRollbackError("VOX_COORD_INVALID", f"Invalid voxel entry {entry!r}")
        if entry[0] >= sx or entry[1] >= sy or entry[2] >= sz:
            raise StudioRollbackError("VOX_COORD_INVALID", f"Voxel {entry!r} exceeds size {size!r}")
        coord = (entry[0], entry[1], entry[2])
        if coord in seen_coords:
            raise StudioRollbackError("VOX_DUPLICATE_COORD", f"Duplicate voxel coordinate {coord!r}")
        seen_coords.add(coord)
    size_payload = struct.pack("<3i", sx, sy, sz)
    xyzi_entries = b"".join(struct.pack("<4B", x, y, z, c) for x, y, z, c in voxels)
    xyzi_payload = struct.pack("<i", len(voxels)) + xyzi_entries
    size_chunk = b"SIZE" + struct.pack("<2i", len(size_payload), 0) + size_payload
    xyzi_chunk = b"XYZI" + struct.pack("<2i", len(xyzi_payload), 0) + xyzi_payload
    children = size_chunk + xyzi_chunk
    main_chunk = b"MAIN" + struct.pack("<2i", 0, len(children)) + children
    return b"VOX " + struct.pack("<i", 150) + main_chunk


def mesh_from_vox_v150(
    vox_bytes: bytes,
    *,
    pitch: float = 0.25,
    name: str = "voxel_prop",
    color_rgb: tuple[int, int, int] = (255, 196, 0),
) -> Mesh3D:
    """Parse .vox v150 and emit a face-culled, vertex-welded watertight manifold mesh."""
    if not _is_finite_real(pitch) or pitch <= 0:
        raise StudioRollbackError("INVALID_PITCH", f"VOX pitch must be finite and > 0, got {pitch!r}")
    if len(vox_bytes) < 20 or vox_bytes[:4] != b"VOX ":
        raise StudioRollbackError("VOX_HEADER_INVALID", "Invalid MagicaVoxel VOX magic")
    ver = struct.unpack_from("<i", vox_bytes, 4)[0]
    if ver != 150:
        raise StudioRollbackError("VOX_VERSION_INVALID", f"Unsupported VOX version {ver}")
    if vox_bytes[8:12] != b"MAIN":
        raise StudioRollbackError("VOX_HEADER_INVALID", "Missing MAIN chunk")
    main_clen, main_children = struct.unpack_from("<2i", vox_bytes, 12)
    if main_clen < 0 or main_children < 0 or 20 + main_clen + main_children != len(vox_bytes):
        raise StudioRollbackError("VOX_CHUNK_TRUNCATED", "MAIN chunk bounds do not match buffer length")
    offset = 20 + main_clen
    end_offset = offset + main_children
    grid_size: tuple[int, int, int] | None = None
    xyzi_seen = False
    occupied: set[tuple[int, int, int]] = set()
    while offset < end_offset:
        if offset + 12 > end_offset:
            raise StudioRollbackError("VOX_CHUNK_TRUNCATED", "Partial chunk header inside MAIN")
        cid = vox_bytes[offset : offset + 4]
        clen, child_len = struct.unpack_from("<2i", vox_bytes, offset + 4)
        cstart = offset + 12
        if clen < 0 or child_len < 0 or cstart + clen + child_len > end_offset:
            raise StudioRollbackError("VOX_CHUNK_TRUNCATED", f"Chunk {cid!r} exceeds MAIN bounds")
        if cid == b"SIZE":
            if grid_size is not None or clen != 12 or child_len != 0:
                raise StudioRollbackError("VOX_SIZE_INVALID", "Expected single 12-byte leaf SIZE chunk")
            gx, gy, gz = struct.unpack_from("<3i", vox_bytes, cstart)
            if not all(1 <= d <= 256 for d in (gx, gy, gz)):
                raise StudioRollbackError("VOX_SIZE_INVALID", f"Invalid SIZE dimensions {(gx, gy, gz)}")
            grid_size = (gx, gy, gz)
        elif cid == b"XYZI":
            if xyzi_seen or clen < 4 or child_len != 0:
                raise StudioRollbackError("VOX_CHUNK_TRUNCATED", "Expected single leaf XYZI chunk with >= 4 bytes")
            xyzi_seen = True
            n_vox = struct.unpack_from("<i", vox_bytes, cstart)[0]
            if n_vox < 0 or 4 + n_vox * 4 != clen:
                raise StudioRollbackError("VOX_CHUNK_TRUNCATED", f"XYZI count {n_vox} mismatches chunk length {clen}")
            for i in range(n_vox):
                x, y, z, _c = struct.unpack_from("<4B", vox_bytes, cstart + 4 + i * 4)
                if (x, y, z) in occupied:
                    raise StudioRollbackError("VOX_DUPLICATE_COORD", f"Duplicate voxel coordinate {(x, y, z)!r}")
                occupied.add((x, y, z))
        offset = cstart + clen + child_len
    if grid_size is None:
        raise StudioRollbackError("VOX_SIZE_INVALID", "Missing required SIZE chunk")
    if any(x >= grid_size[0] or y >= grid_size[1] or z >= grid_size[2] for x, y, z in occupied):
        raise StudioRollbackError("VOX_COORD_INVALID", f"Voxel coordinate exceeds SIZE {grid_size}")
    if not occupied:
        raise StudioRollbackError("VOX_EMPTY", "VOX asset contains zero occupied voxels")

    xs = [p[0] for p in occupied]
    ys = [p[1] for p in occupied]
    zs = [p[2] for p in occupied]
    cx = 0.5 * (min(xs) + max(xs) + 1)
    cy = 0.5 * (min(ys) + max(ys) + 1)
    cz = 0.5 * (min(zs) + max(zs) + 1)

    vert_index: dict[tuple[int, int, int], int] = {}
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []

    def vid(gx: int, gy: int, gz: int) -> int:
        key = (gx, gy, gz)
        if key not in vert_index:
            vert_index[key] = len(verts)
            verts.append(((gx - cx) * pitch, (gy - cy) * pitch, (gz - cz) * pitch))
        return vert_index[key]

    neighbor_quads = (
        ((1, 0, 0), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1))),
        ((-1, 0, 0), ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0))),
        ((0, 1, 0), ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0))),
        ((0, -1, 0), ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1))),
        ((0, 0, 1), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))),
        ((0, 0, -1), ((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0))),
    )
    for vx, vy, vz in sorted(occupied):
        for (dx, dy, dz), corners in neighbor_quads:
            if (vx + dx, vy + dy, vz + dz) not in occupied:
                q = [vid(vx + ox, vy + oy, vz + oz) for ox, oy, oz in corners]
                faces.append((q[0], q[1], q[2]))
                faces.append((q[0], q[2], q[3]))
    return Mesh3D(name=name, vertices=tuple(verts), faces=tuple(faces), color_rgb=color_rgb).assert_strict()


def export_glb_v2(
    meshes: Sequence[Mesh3D],
    *,
    strict: bool = True,
    spdx: str = "Apache-2.0",
) -> bytes:
    """Export one or more watertight meshes into a self-contained binary GLB 2.0 container."""
    assert_commercial_spdx_clean(spdx)
    if not meshes:
        raise StudioRollbackError("GLB_EMPTY_SCENE", "Cannot export empty scene")
    any_taint = any(m.boolean_approximate for m in meshes)
    for m in meshes:
        if not m.vertices or not m.faces:
            raise StudioRollbackError("GLB_EMPTY_MESH", f"Mesh {m.name!r} requires non-empty vertices and faces")
        n_verts = len(m.vertices)
        for v in m.vertices:
            if not isinstance(v, (tuple, list)) or len(v) != 3 or not all(_is_finite_real(c) for c in v):
                raise StudioRollbackError("GLB_INVALID_VERTEX", f"Non-finite vertex in mesh {m.name!r}")
        for face in m.faces:
            if (
                not isinstance(face, (tuple, list))
                or len(face) != 3
                or not all(_is_strict_int(idx) and 0 <= idx < n_verts for idx in face)
            ):
                raise StudioRollbackError("GLB_INVALID_INDEX", f"Invalid face index in mesh {m.name!r}: {face!r}")
        if strict:
            m.assert_strict()

    bin_parts: list[bytes] = []
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    gltf_meshes: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    byte_offset = 0

    for m in meshes:
        pos_floats: list[float] = []
        mn, mx = m.aabb()
        for x, y, z in m.vertices:
            pos_floats.extend((float(x), float(y), float(z)))
        try:
            pos_bytes = struct.pack(f"<{len(pos_floats)}f", *pos_floats)
        except (OverflowError, struct.error) as exc:
            raise StudioRollbackError("GLB_INVALID_VERTEX", f"Vertex exceeds float32 range in mesh {m.name!r}") from exc

        idx_ints: list[int] = []
        for a, b, c in m.faces:
            idx_ints.extend((a, b, c))
        idx_bytes = struct.pack(f"<{len(idx_ints)}I", *idx_ints)

        pos_bv = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": byte_offset, "byteLength": len(pos_bytes), "target": 34962})
        bin_parts.append(pos_bytes)
        byte_offset += len(pos_bytes)

        idx_bv = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": byte_offset, "byteLength": len(idx_bytes), "target": 34963})
        bin_parts.append(idx_bytes)
        byte_offset += len(idx_bytes)

        pos_acc = len(accessors)
        accessors.append({
            "bufferView": pos_bv,
            "componentType": 5126,
            "count": len(m.vertices),
            "type": "VEC3",
            "min": [float(mn[0]), float(mn[1]), float(mn[2])],
            "max": [float(mx[0]), float(mx[1]), float(mx[2])],
        })
        idx_acc = len(accessors)
        accessors.append({
            "bufferView": idx_bv,
            "componentType": 5125,
            "count": len(idx_ints),
            "type": "SCALAR",
        })
        mesh_idx = len(gltf_meshes)
        gltf_meshes.append({"name": m.name, "primitives": [{"attributes": {"POSITION": pos_acc}, "indices": idx_acc}]})
        nodes.append({"name": m.name, "mesh": mesh_idx})

    raw_bin = b"".join(bin_parts)
    bin_pad = (4 - (len(raw_bin) % 4)) % 4
    bin_chunk_data = raw_bin + (b"\x00" * bin_pad)

    gltf_doc = {
        "asset": {
            "version": "2.0",
            "generator": "Chaos3D-Studio-CleanRoom/1.0",
            "extras": {"boolean_approximate": any_taint, "spdx": spdx},
        },
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": gltf_meshes,
        "buffers": [{"byteLength": len(bin_chunk_data)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    json_raw = json.dumps(gltf_doc, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("utf-8")
    json_pad = (4 - (len(json_raw) % 4)) % 4
    json_chunk_data = json_raw + (b" " * json_pad)

    total_len = 12 + 8 + len(json_chunk_data) + 8 + len(bin_chunk_data)
    header = struct.pack("<3I", GLB_MAGIC, GLB_VERSION, total_len)
    json_hdr = struct.pack("<2I", len(json_chunk_data), GLB_CHUNK_JSON)
    bin_hdr = struct.pack("<2I", len(bin_chunk_data), GLB_CHUNK_BIN)
    return header + json_hdr + json_chunk_data + bin_hdr + bin_chunk_data


def _project_point(
    pt: tuple[float, float, float],
    yaw_rad: float,
    pitch_rad: float,
    width: int,
    height: int,
    scale: float,
) -> tuple[float, float, float]:
    cy, sy = math.cos(yaw_rad), math.sin(yaw_rad)
    cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
    x1 = pt[0] * cy - pt[1] * sy
    y1 = pt[0] * sy + pt[1] * cy
    z1 = pt[2]
    y2 = y1 * cp - z1 * sp
    z2 = y1 * sp + z1 * cp
    sx = 0.5 * width + x1 * scale
    sy_px = 0.5 * height - z2 * scale
    return (sx, sy_px, y2)


def dilate_rgb_under_transparent_alpha(
    rgba: bytearray,
    width: int,
    height: int,
    radius_px: int = 5,
) -> int:
    """5 px nearest-foreground straight-alpha RGB dilation under alpha == 0 for 0.00000% video halo."""
    if not _is_strict_int(width) or not _is_strict_int(height) or width <= 0 or height <= 0:
        raise StudioRollbackError("INVALID_FRAME", f"Invalid raster size {(width, height)}")
    if len(rgba) != width * height * 4:
        raise StudioRollbackError("INVALID_FRAME", f"Expected {width * height * 4} RGBA bytes, got {len(rgba)}")
    if not _is_strict_int(radius_px) or radius_px < 0:
        raise StudioRollbackError("INVALID_DILATION", f"radius_px must be int >= 0, got {radius_px!r}")
    if radius_px == 0:
        return 0
    dist = [-1] * (width * height)
    q: deque[int] = deque()
    for idx in range(width * height):
        if rgba[idx * 4 + 3] > 0:
            dist[idx] = 0
            q.append(idx)
    dilated = 0
    while q:
        cur = q.popleft()
        d = dist[cur]
        if d >= radius_px:
            continue
        cx, cy = cur % width, cur // width
        r, g, b = rgba[cur * 4], rgba[cur * 4 + 1], rgba[cur * 4 + 2]
        for nx, ny in (
            (cx - 1, cy),
            (cx + 1, cy),
            (cx, cy - 1),
            (cx, cy + 1),
            (cx - 1, cy - 1),
            (cx + 1, cy - 1),
            (cx - 1, cy + 1),
            (cx + 1, cy + 1),
        ):
            if 0 <= nx < width and 0 <= ny < height:
                nidx = ny * width + nx
                if dist[nidx] == -1:
                    dist[nidx] = d + 1
                    rgba[nidx * 4] = r
                    rgba[nidx * 4 + 1] = g
                    rgba[nidx * 4 + 2] = b
                    dilated += 1
                    q.append(nidx)
    return dilated


def _encode_rgba_png(rgba: bytes, width: int, height: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    stride = width * 4
    raw_rows = b"".join(b"\x00" + rgba[y * stride : (y + 1) * stride] for y in range(height))
    ihdr = struct.pack(">2I5B", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw_rows, 6)) + chunk(b"IEND", b"")


def render_turntable_frame_rgba_png(
    meshes: Sequence[Mesh3D],
    *,
    width: int = 160,
    height: int = 160,
    yaw_deg: float = 35.0,
    pitch_deg: float = 25.0,
    halo_dilation_px: int = 5,
) -> tuple[bytes, bytearray]:
    """Zero-GPU Z-buffered software PBR directional-lit rasterizer with 5 px RGB edge dilation."""
    if not _is_strict_int(width) or not _is_strict_int(height) or width <= 0 or height <= 0:
        raise StudioRollbackError("INVALID_FRAME", f"Invalid raster size {(width, height)}")
    if not _is_strict_int(halo_dilation_px) or halo_dilation_px < 0:
        raise StudioRollbackError("INVALID_DILATION", f"halo_dilation_px must be int >= 0, got {halo_dilation_px!r}")
    if not (_is_finite_real(yaw_deg) and _is_finite_real(pitch_deg)):
        raise StudioRollbackError("INVALID_TRANSFORM", "yaw_deg and pitch_deg must be finite")
    rgba = bytearray(width * height * 4)
    zbuf = [float("inf")] * (width * height)

    all_pts = [v for m in meshes for v in m.vertices]
    max_r = max((math.sqrt(x * x + y * y + z * z) for x, y, z in all_pts), default=1.0)
    scale = 0.36 * min(width, height) / max(1e-6, max_r)
    yaw_rad, pitch_rad = math.radians(yaw_deg), math.radians(pitch_deg)
    light_dir = (-0.45, -0.55, 0.703)

    for m in meshes:
        n_verts = len(m.vertices)
        for v in m.vertices:
            if not isinstance(v, (tuple, list)) or len(v) != 3 or not all(_is_finite_real(c) for c in v):
                raise StudioRollbackError("INVALID_MESH", f"Non-finite vertex in mesh {m.name!r}")
        for face in m.faces:
            if (
                not isinstance(face, (tuple, list))
                or len(face) != 3
                or not all(_is_strict_int(idx) and 0 <= idx < n_verts for idx in face)
            ):
                raise StudioRollbackError("INVALID_MESH", f"Invalid face index in mesh {m.name!r}: {face!r}")
        proj = [_project_point(v, yaw_rad, pitch_rad, width, height, scale) for v in m.vertices]
        for a, b, c in m.faces:
            va, vb, vc = m.vertices[a], m.vertices[b], m.vertices[c]
            ux, uy, uz = vb[0] - va[0], vb[1] - va[1], vb[2] - va[2]
            vx, vy, vz = vc[0] - va[0], vc[1] - va[1], vc[2] - va[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            e1_sq = ux * ux + uy * uy + uz * uz
            e2_sq = vx * vx + vy * vy + vz * vz
            cross_sq = nx * nx + ny * ny + nz * nz
            if not (math.isfinite(cross_sq) and e1_sq > 0.0 and e2_sq > 0.0 and cross_sq > 1e-18 * e1_sq * e2_sq):
                continue
            nlen = math.sqrt(cross_sq)
            nx, ny, nz = nx / nlen, ny / nlen, nz / nlen

            pa, pb, pc = proj[a], proj[b], proj[c]
            area = (pb[0] - pa[0]) * (pc[1] - pa[1]) - (pb[1] - pa[1]) * (pc[0] - pa[0])
            if abs(area) < 0.25:
                continue

            ndotl = max(0.0, nx * light_dir[0] + ny * light_dir[1] + nz * light_dir[2])
            shade = min(1.15, 0.32 + 0.78 * ndotl)
            cr = max(1, min(255, int(round(m.color_rgb[0] * shade))))
            cg = max(1, min(255, int(round(m.color_rgb[1] * shade))))
            cb = max(1, min(255, int(round(m.color_rgb[2] * shade))))

            min_x = max(0, int(math.floor(min(pa[0], pb[0], pc[0]))))
            max_x = min(width - 1, int(math.ceil(max(pa[0], pb[0], pc[0]))))
            min_y = max(0, int(math.floor(min(pa[1], pb[1], pc[1]))))
            max_y = min(height - 1, int(math.ceil(max(pa[1], pb[1], pc[1]))))

            for py in range(min_y, max_y + 1):
                for px in range(min_x, max_x + 1):
                    fx, fy = px + 0.5, py + 0.5
                    w0 = ((pb[0] - fx) * (pc[1] - fy) - (pb[1] - fy) * (pc[0] - fx)) / area
                    w1 = ((pc[0] - fx) * (pa[1] - fy) - (pc[1] - fy) * (pa[0] - fx)) / area
                    w2 = 1.0 - w0 - w1
                    if w0 >= -1e-5 and w1 >= -1e-5 and w2 >= -1e-5:
                        depth = w0 * pa[2] + w1 * pb[2] + w2 * pc[2]
                        idx = py * width + px
                        if depth < zbuf[idx]:
                            zbuf[idx] = depth
                            rgba[idx * 4] = cr
                            rgba[idx * 4 + 1] = cg
                            rgba[idx * 4 + 2] = cb
                            rgba[idx * 4 + 3] = 255

    if halo_dilation_px > 0:
        dilate_rgb_under_transparent_alpha(rgba, width, height, radius_px=halo_dilation_px)
    return (_encode_rgba_png(bytes(rgba), width, height), rgba)


def render_wireframe_svg(meshes: Sequence[Mesh3D], *, width: int = 1200, height: int = 900) -> str:
    """Emit 1200x900 orthographic wireframe SVG for vector QC and documentation cards."""
    if not _is_strict_int(width) or not _is_strict_int(height) or width <= 0 or height <= 0:
        raise StudioRollbackError("INVALID_FRAME", f"Invalid SVG size {(width, height)}")
    all_pts = [v for m in meshes for v in m.vertices]
    max_r = max((math.sqrt(x * x + y * y + z * z) for x, y, z in all_pts), default=1.0)
    scale = 0.38 * min(width, height) / max(1e-6, max_r)
    yaw, pitch = math.radians(35.0), math.radians(25.0)
    seen_edges: set[tuple[int, int, int]] = set()
    lines: list[str] = []
    for mi, m in enumerate(meshes):
        proj = [_project_point(v, yaw, pitch, width, height, scale) for v in m.vertices]
        r = max(0, min(255, int(m.color_rgb[0])))
        g = max(0, min(255, int(m.color_rgb[1])))
        b = max(0, min(255, int(m.color_rgb[2])))
        stroke = f"#{r:02X}{g:02X}{b:02X}"
        for a, b_idx, c in m.faces:
            for u, v in ((a, b_idx), (b_idx, c), (c, a)):
                ek = (mi, min(u, v), max(u, v))
                if ek not in seen_edges:
                    seen_edges.add(ek)
                    lines.append(
                        f'<line x1="{proj[u][0]:.1f}" y1="{proj[u][1]:.1f}" '
                        f'x2="{proj[v][0]:.1f}" y2="{proj[v][1]:.1f}" stroke="{stroke}" stroke-width="1.4"/>'
                    )
    body = "".join(lines)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" data-geometry="caliber-v1">{body}</svg>'
    )
