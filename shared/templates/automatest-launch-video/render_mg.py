#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Renderer-neutral motion-graphics interface (#64): render_mg(storyboard, words, brand, qa_mode) -> frames.

Default renderer: Motion Canvas headless (MIT) via mc-launch/render.mjs:
  node render.mjs <project> <pass:back|front|gfx> <name> <fromSec> <toSec>
Frames land in mc-launch/output/<name>/NNNNNN.png and are collected into out_dir.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
_SHARED_SCRIPTS = HERE.parents[1] / "scripts"
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))
import heavy_build_lock  # noqa: E402
MC_DIR = HERE / "mc-launch"
SUPPORTED_RENDERERS = ("motion-canvas",)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_frame_determinism(frames_a: list[Path], frames_b: list[Path]) -> dict[str, Any]:
    """Verify two independent renders produce byte-identical frame SHA-256 lists."""
    if not frames_a or len(frames_a) != len(frames_b):
        return {
            "ok": False,
            "count_a": len(frames_a),
            "count_b": len(frames_b),
            "mismatches": [],
            "error": "frame count mismatch or empty render",
        }
    mismatches = []
    for idx, (pa, pb) in enumerate(zip(frames_a, frames_b)):
        ha, hb = _sha256(pa), _sha256(pb)
        if ha != hb:
            mismatches.append({"frame": idx, "a": ha, "b": hb})
    return {
        "ok": not mismatches,
        "frames": len(frames_a),
        "mismatches": mismatches[:10],
    }


def render_mg(
    storyboard: dict[str, Any] | str | Path,
    words: dict[str, Any] | str | Path,
    brand: dict[str, Any] | str | Path,
    qa_mode: bool = False,
    *,
    out_dir: str | Path,
    shot: str = "reveal",
    pass_name: str | None = None,
    render_name: str | None = None,
    t_from: float = 0.0,
    t_to: float | None = None,
    renderer: str = "motion-canvas",
    runner: Any = None,
) -> list[Path]:
    """Render 1080p60 motion-graphics frames through the provider-neutral renderer interface.

    When qa_mode=True, renders the graphics-only (`gfx`) pass (background drift frozen, presenter hidden).
    """
    if renderer not in SUPPORTED_RENDERERS:
        raise ValueError(f"unsupported renderer {renderer!r}; supported: {SUPPORTED_RENDERERS}")

    sb = json.loads(Path(storyboard).read_text(encoding="utf-8")) if isinstance(storyboard, (str, Path)) else storyboard
    wd = json.loads(Path(words).read_text(encoding="utf-8")) if isinstance(words, (str, Path)) else words
    bk = json.loads(Path(brand).read_text(encoding="utf-8")) if isinstance(brand, (str, Path)) else brand

    if not isinstance(sb, dict) or not (sb.get("states") or sb.get("beats")):
        raise ValueError("storyboard must contain non-empty 'states' or 'beats'")
    if not isinstance(wd, (dict, list)):
        raise ValueError("words must be a JSON object or list")
    if not isinstance(bk, dict):
        raise ValueError("brand must be a JSON object")

    effective_pass = "gfx" if qa_mode else (pass_name or "back")
    out_path = Path(out_dir).resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    name = render_name or f"{shot}-{effective_pass}-{out_path.name}"

    dur = float(t_to) if t_to is not None else max(0.1, float(sb.get("t1", 10.0)) - float(sb.get("t0", 0.0)))
    # Exact CLI order of mc-launch/render.mjs: <project> <pass> <name> <fromSec> <toSec>
    cmd = [
        "node", str(MC_DIR / "render.mjs"),
        shot, effective_pass, name, str(t_from), str(dur),
    ]
    env = dict(os.environ)
    env["MC_QA_MODE"] = "1" if qa_mode else "0"

    if runner is not None:
        runner(cmd=cmd, cwd=MC_DIR, env=env, out_dir=out_path, render_name=name, qa_mode=qa_mode, pass_name=effective_pass)
    else:
        with heavy_build_lock.heavy_build_lock(apply_nice=True):
            run_env = {**dict(os.environ), "MC_QA_MODE": "1" if qa_mode else "0"}
            res = subprocess.run(cmd, cwd=MC_DIR, env=run_env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"Motion Canvas render failed ({res.returncode}): {res.stderr[-500:]}")
        mc_out = MC_DIR / "output" / name
        if mc_out.is_dir():
            for png in sorted(mc_out.glob("*.png")):
                shutil.copy2(png, out_path / png.name)

    frames = sorted(out_path.glob("*.png"))
    if not frames:
        raise RuntimeError(f"render_mg produced zero PNG frames in {out_path}")
    return frames
