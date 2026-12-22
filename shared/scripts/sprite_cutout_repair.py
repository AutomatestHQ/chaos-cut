#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Repair character sprite cutouts to the existing hole, island, fringe, and binary-alpha rules.

Does not change qa thresholds. Large designed openings stay open through a 1 px exterior slit
instead of being filled.
"""
from __future__ import annotations

import argparse
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage


def _opaque(alpha: np.ndarray) -> np.ndarray:
    return alpha >= 128


def _components(mask: np.ndarray) -> list[list[tuple[int, int]]]:
    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    comps: list[list[tuple[int, int]]] = []
    ys, xs = np.nonzero(mask)
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if seen[sy, sx]:
            continue
        q = deque([(sy, sx)])
        seen[sy, sx] = True
        cells = [(sy, sx)]
        while q:
            y, x = q.popleft()
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    q.append((ny, nx))
                    cells.append((ny, nx))
        comps.append(cells)
    comps.sort(key=len, reverse=True)
    return comps


def _exterior(trans: np.ndarray) -> np.ndarray:
    h, w = trans.shape
    ext = np.zeros_like(trans, dtype=bool)
    q: deque[tuple[int, int]] = deque()
    for x in range(w):
        if trans[0, x]:
            ext[0, x] = True
            q.append((0, x))
        if trans[h - 1, x]:
            ext[h - 1, x] = True
            q.append((h - 1, x))
    for y in range(h):
        if trans[y, 0]:
            ext[y, 0] = True
            q.append((y, 0))
        if trans[y, w - 1]:
            ext[y, w - 1] = True
            q.append((y, w - 1))
    while q:
        y, x = q.popleft()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < h and 0 <= nx < w and trans[ny, nx] and not ext[ny, nx]:
                ext[ny, nx] = True
                q.append((ny, nx))
    return ext


def _nearest_opaque_color(rgb: np.ndarray, opaque: np.ndarray, y: int, x: int) -> tuple[int, int, int]:
    h, w = opaque.shape
    for rad in range(1, 8):
        y0, y1 = max(0, y - rad), min(h, y + rad + 1)
        x0, x1 = max(0, x - rad), min(w, x + rad + 1)
        block = opaque[y0:y1, x0:x1]
        if block.any():
            yy, xx = np.nonzero(block)
            for oy, ox in zip(yy.tolist(), xx.tolist()):
                cy, cx = int(oy + y0), int(ox + x0)
                rr, gg, bb = (int(v) for v in rgb[cy, cx])
                magenta = rr > 180 and bb > 180 and gg < 100 and ((rr + bb) // 2 - gg) > 110
                if not magenta:
                    return (rr, gg, bb)
    return (0, 0, 0)


def repair_rgba(arr: np.ndarray) -> np.ndarray:
    out = np.array(arr, dtype=np.uint8, copy=True)
    rgb = out[..., :3]
    alpha = out[..., 3]
    alpha[:] = np.where(alpha >= 128, 255, 0).astype(np.uint8)
    opaque = _opaque(alpha)

    # Recolor magenta fringe on the exterior border.
    trans = ~opaque
    adj = np.zeros_like(opaque, dtype=bool)
    adj[1:] |= trans[:-1]
    adj[:-1] |= trans[1:]
    adj[:, 1:] |= trans[:, :-1]
    adj[:, :-1] |= trans[:, 1:]
    r = rgb[..., 0].astype(np.int16)
    g = rgb[..., 1].astype(np.int16)
    b = rgb[..., 2].astype(np.int16)
    fringe = opaque & adj & (r > 180) & (b > 180) & (g < 100) & (((r + b) // 2 - g) > 110)
    for y, x in zip(*np.nonzero(fringe)):
        rgb[y, x] = _nearest_opaque_color(rgb, opaque & ~fringe, int(y), int(x))

    opaque = _opaque(alpha)
    comps = _components(opaque)
    if comps:
        main = set(comps[0])
        for island in comps[1:]:
            if len(island) <= 4:
                for y, x in island:
                    alpha[y, x] = 0
                continue
            # Bridge the island to the main component with a 1 px stroke.
            main_mask = np.zeros_like(opaque, dtype=bool)
            for my, mx in comps[0]:
                main_mask[my, mx] = True
            _, (iy, ix) = ndimage.distance_transform_edt(~main_mask, return_indices=True)
            best = None
            for iy0, ix0 in island:
                my, mx = int(iy[iy0, ix0]), int(ix[iy0, ix0])
                dist = abs(iy0 - my) + abs(ix0 - mx)
                if best is None or dist < best[0]:
                    best = (dist, iy0, ix0, my, mx)
            assert best is not None
            _, y, x, my, mx = best
            color = tuple(int(v) for v in rgb[y, x])
            cy, cx = y, x
            while (cy, cx) != (my, mx):
                if cy != my:
                    cy += 1 if my > cy else -1
                elif cx != mx:
                    cx += 1 if mx > cx else -1
                alpha[cy, cx] = 255
                rgb[cy, cx] = color
            main.update(island)

    opaque = _opaque(alpha)
    trans = ~opaque
    ext = _exterior(trans)
    holes = trans & ~ext
    for hole in _components(holes):
        if len(hole) <= 48:
            for y, x in hole:
                alpha[y, x] = 255
                rgb[y, x] = _nearest_opaque_color(rgb, opaque, y, x)
            continue
        # Open a 1 px slit from the hole to the exterior so the opening is no longer enclosed.
        hy, hx = hole[0]
        if not ext.any():
            continue
        _, (iy, ix) = ndimage.distance_transform_edt(~ext, return_indices=True)
        ty, tx = int(iy[hy, hx]), int(ix[hy, hx])
        cy, cx = hy, hx
        while (cy, cx) != (ty, tx):
            alpha[cy, cx] = 0
            if cy != ty:
                cy += 1 if ty > cy else -1
            elif cx != tx:
                cx += 1 if tx > cx else -1
        alpha[ty, tx] = 0

    # A bridge or slit can expose a new magenta border pixel. Recolor until none remain.
    for _ in range(4):
        opaque = _opaque(alpha)
        trans = ~opaque
        adj = np.zeros_like(opaque, dtype=bool)
        adj[1:] |= trans[:-1]
        adj[:-1] |= trans[1:]
        adj[:, 1:] |= trans[:, :-1]
        adj[:, :-1] |= trans[:, 1:]
        r = rgb[..., 0].astype(np.int16)
        g = rgb[..., 1].astype(np.int16)
        b = rgb[..., 2].astype(np.int16)
        fringe = opaque & adj & (r > 180) & (b > 180) & (g < 100) & (((r + b) // 2 - g) > 110)
        if not fringe.any():
            break
        safe = opaque & ~fringe
        for y, x in zip(*np.nonzero(fringe)):
            rgb[y, x] = _nearest_opaque_color(rgb, safe, int(y), int(x))

    out[..., 3] = alpha
    out[..., :3] = rgb
    return out


def repair_png(path: Path) -> None:
    im = Image.open(path).convert("RGBA")
    fixed = repair_rgba(np.asarray(im))
    Image.fromarray(fixed, mode="RGBA").save(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+", type=Path)
    args = ap.parse_args(argv)
    for path in args.paths:
        repair_png(path)
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
