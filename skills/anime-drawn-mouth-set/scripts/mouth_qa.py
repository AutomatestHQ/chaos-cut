#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""QA helpers for reusable anime mouth sets (#66, #59):
  - build_contact_sheet(plate, mouths_dir, out_png, mouth_box, old_mouths_dir=None)
  - check_nowarp_identity(rendered_frames, plate_rgba, mouth_layers, logged_ids, mouth_box, mae_max=2.0)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw


def alpha_over_rgba(dst: np.ndarray, src: np.ndarray) -> np.ndarray:
    d = dst.astype(np.float32)
    s = src.astype(np.float32)
    sa = s[..., 3:4] / 255.0
    da = d[..., 3:4] / 255.0
    out_a = sa + da * (1.0 - sa)
    out_rgb = (s[..., :3] * sa + d[..., :3] * da * (1.0 - sa)) / np.maximum(out_a, 1e-6)
    return np.clip(np.concatenate([out_rgb, out_a * 255.0], axis=2) + 0.5, 0, 255).astype(np.uint8)


def build_contact_sheet(
    plate_path: str | Path,
    mouths_dir: str | Path,
    out_png: str | Path,
    mouth_box: list[int],
    *,
    old_mouths_dir: str | Path | None = None,
    shapes: tuple[str, ...] = ("X", "X_smile", "A", "B", "C", "D", "E", "F", "G", "H"),
) -> Path:
    """Create a labelled contact sheet of full-face/mouth composites (plus old-vs-new row if old_mouths_dir given)."""
    plate = np.asarray(Image.open(plate_path).convert("RGBA"), dtype=np.uint8)
    x0, y0, x1, y1 = [int(v) for v in mouth_box]
    cw, ch = max(64, x1 - x0), max(64, y1 - y0)
    cols = len(shapes)
    rows = 2 if old_mouths_dir is not None else 1
    sheet = Image.new("RGBA", (cols * (cw + 8) + 8, rows * (ch + 28) + 8), (18, 22, 30, 255))
    draw = ImageDraw.Draw(sheet)

    dirs = ([Path(old_mouths_dir), Path(mouths_dir)] if old_mouths_dir is not None else [Path(mouths_dir)])
    labels = (["old", "new"] if old_mouths_dir is not None else ["new"])
    for r_idx, (mdir, tag) in enumerate(zip(dirs, labels)):
        for c_idx, sh in enumerate(shapes):
            mp = mdir / f"mouth_{sh}.png"
            if mp.is_file():
                m_arr = np.asarray(Image.open(mp).convert("RGBA"), dtype=np.uint8)
                comp = alpha_over_rgba(plate[y0:y1, x0:x1], m_arr[y0:y1, x0:x1])
            else:
                comp = plate[y0:y1, x0:x1]
            ox = 8 + c_idx * (cw + 8)
            oy = 8 + r_idx * (ch + 28)
            sheet.paste(Image.fromarray(comp, mode="RGBA"), (ox, oy))
            draw.text((ox + 2, oy + ch + 4), f"{tag}:{sh}", fill=(235, 240, 248, 255))

    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_p)
    return out_p


def check_nowarp_identity(
    rendered_frames: list[np.ndarray],
    plate_rgba: np.ndarray,
    mouth_layers: dict[str, np.ndarray],
    logged_ids: list[str],
    mouth_box: list[int],
    *,
    mae_max: float = 2.0,
) -> dict[str, Any]:
    """Per-frame no-warp identity gate: every rendered mouth crop must match its exact logged library drawing
    (MAE <= mae_max/255) and be the closest match among all distinct library drawings."""
    x0, y0, x1, y1 = [int(v) for v in mouth_box]
    plate_crop = plate_rgba[y0:y1, x0:x1]
    expected_crops = {
        mid: alpha_over_rgba(plate_crop, arr[y0:y1, x0:x1])[..., :3].astype(np.float32)
        for mid, arr in mouth_layers.items()
    }
    if not rendered_frames or len(rendered_frames) != len(logged_ids):
        return {
            "ok": False,
            "frames": len(rendered_frames),
            "logged_ids": len(logged_ids),
            "max_mae": 0.0,
            "mae_limit": mae_max,
            "failures": [{"reason": f"frame count ({len(rendered_frames)}) != logged_ids count ({len(logged_ids)}) or empty"}],
        }
    worst_mae = 0.0
    failures: list[dict[str, Any]] = []
    for idx, (frame, mid) in enumerate(zip(rendered_frames, logged_ids)):
        crop = frame[y0:y1, x0:x1, :3].astype(np.float32)
        if mid not in expected_crops:
            failures.append({"frame": idx, "reason": f"unknown logged mouth id {mid!r}"})
            continue
        mae = float(np.mean(np.abs(crop - expected_crops[mid])))
        worst_mae = max(worst_mae, mae)
        best_id, best_mae = min(
            ((k, float(np.mean(np.abs(crop - v)))) for k, v in expected_crops.items()),
            key=lambda kv: kv[1],
        )
        if mae > mae_max:
            failures.append({"frame": idx, "logged": mid, "mae": round(mae, 3), "reason": "warped or mismatched mouth"})
        elif best_id != mid and (mae - best_mae) > 0.25:
            failures.append({"frame": idx, "logged": mid, "best": best_id, "mae": round(mae, 3), "best_mae": round(best_mae, 3), "reason": "wrong logged mouth id"})
    return {
        "ok": len(rendered_frames) > 0 and not failures,
        "frames": len(rendered_frames),
        "max_mae": round(worst_mae, 4),
        "mae_limit": mae_max,
        "failures": failures[:10],
    }
