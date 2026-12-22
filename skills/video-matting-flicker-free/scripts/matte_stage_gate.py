#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Consolidated matte-stage quality gate (Issue #39).

Single entry command run right after a 5 s smoke matte AND right after the full matte:
  1. Generate (if not supplied) tracked YuNet face boxes via face_boxes.py.
  2. Run matte_flicker.py (edge flicker, flash frames, interior holes, face alpha stability, fog, and face_enclosed_hole_frames_max).
  3. Run interim edge_halo.py on (ALPHA, SOURCE) if present (non-blocking warning on 1/3; error only on rc=2).
  4. Optionally run source_feasibility.py scan when --feasibility-out and --window-s are given.

Usage:
  matte_stage_gate.py ALPHA.mkv SOURCE.mp4 [--face-boxes FB.json] [--size 540x960]
                      [--feasibility-out FEAS.json --window-s 30.0] [--json]
Exit 0 PASS, 1 FAIL, 2 bad input."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def _python_bin() -> str:
    vp = ROOT / ".venv/bin/python3"
    return str(vp) if vp.is_file() else sys.executable


def _run(script: Path, args: list[str]) -> tuple[int, str, str]:
    p = subprocess.run([_python_bin(), str(script), *args], capture_output=True, text=True, timeout=900)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def _probe_video_info(media: Path) -> tuple[float | None, int, int]:
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height:format=duration", "-of", "json", str(media)],
        capture_output=True, text=True, check=False, timeout=30,
    )
    try:
        d = json.loads(p.stdout or "{}")
        st = (d.get("streams") or [{}])[0]
        dur = float((d.get("format") or {}).get("duration") or 0) or None
        return dur, int(st.get("width") or 0), int(st.get("height") or 0)
    except (ValueError, TypeError):
        return None, 0, 0


def run_matte_stage_gate(
    alpha: Path,
    source: Path,
    face_boxes: Path | None = None,
    size: str = "540x960",
    max_frames: int | None = None,
    feasibility_out: Path | None = None,
    window_s: float | None = None,
    sample_fps: float = 10.0,
) -> tuple[int, dict[str, Any]]:
    if not alpha.is_file():
        return 2, {"ok": False, "error": f"alpha file not found: {alpha}"}
    if not source.is_file():
        return 2, {"ok": False, "error": f"source file not found: {source}"}

    rep: dict[str, Any] = {"alpha": str(alpha), "source": str(source), "size": size}
    fb_path = face_boxes
    with tempfile.TemporaryDirectory(prefix="matte_gate_") as td:
        if fb_path is None:
            cand_fb = Path(td) / "face_boxes.json"
            fb_rc, fb_out, fb_err = _run(HERE / "face_boxes.py", [str(source), str(cand_fb)])
            if fb_rc == 0 and cand_fb.is_file():
                fb_path = cand_fb
                rep["face_boxes"] = {"generated": True, "ok": True}
            else:
                rep["face_boxes"] = {"generated": False, "ok": False, "warn": (fb_out or fb_err)[:200]}
        else:
            if not fb_path.is_file():
                return 2, {"ok": False, "error": f"face-boxes file not found: {fb_path}"}
            rep["face_boxes"] = {"path": str(fb_path), "ok": True}

        mf_args = [str(alpha), str(source), "--size", size]
        if fb_path is not None:
            mf_args += ["--face-boxes", str(fb_path)]
        if max_frames is not None:
            mf_args += ["--max-frames", str(max_frames)]
        mf_rc, mf_out, mf_err = _run(HERE / "matte_flicker.py", mf_args)
        try:
            mf_data = json.loads(mf_out) if mf_out else {"error": mf_err}
        except json.JSONDecodeError:
            mf_data = {"raw": mf_out or mf_err}
        rep["matte_flicker"] = {"rc": mf_rc, "ok": mf_rc == 0, "metrics": mf_data}
        if mf_rc >= 2:
            rep["ok"] = False
            return 2, rep

        eh_script = ROOT / "skills/video-qa-gate/scripts/edge_halo.py"
        if eh_script.is_file():
            eh_rc, eh_out, eh_err = _run(eh_script, [str(alpha), str(source)])
            try:
                eh_data = json.loads(eh_out) if eh_out else {"raw": eh_err}
            except json.JSONDecodeError:
                eh_data = {"raw": eh_out or eh_err}
            rep["edge_halo_interim"] = {"rc": eh_rc, "ok": eh_rc in (0, 1, 3), "data": eh_data}
            if eh_rc == 2:
                rep["ok"] = False
                return 2, rep

        if feasibility_out is None and max_frames is None:
            dur_s, sw, sh = _probe_video_info(source)
            if dur_s is not None and dur_s >= 10.0 and (sw, sh) == (1080, 1920):
                feasibility_out = source.parent / "source_feasibility.json"
                if window_s is None:
                    window_s = round(max(1.0, dur_s - 0.5), 2)
        if feasibility_out is not None and window_s is not None:
            sf_script = ROOT / "skills/video-qa-gate/scripts/source_feasibility.py"
            feasibility_out.parent.mkdir(parents=True, exist_ok=True)
            sf_args = [
                "scan", "--plate", str(source), "--alpha", str(alpha),
                "--window-s", str(window_s), "--out", str(feasibility_out),
            ]
            if sample_fps and sample_fps > 0:
                sf_args += ["--sample-fps", str(sample_fps)]
            sf_rc, sf_out, sf_err = _run(sf_script, sf_args)
            rep["source_feasibility"] = {"rc": sf_rc, "ok": sf_rc == 0, "out": str(feasibility_out), "detail": (sf_out or sf_err)[:240]}
            if sf_rc != 0:
                rep["ok"] = False
                return 2, rep

    ok = mf_rc == 0
    rep["ok"] = ok
    return (0 if ok else 1), rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Consolidated matte-stage QA gate (flicker + enclosed face holes + interim halo + feasibility)")
    ap.add_argument("alpha", type=Path)
    ap.add_argument("source", type=Path)
    ap.add_argument("--face-boxes", type=Path)
    ap.add_argument("--size", default="540x960")
    ap.add_argument("--max-frames", type=int)
    ap.add_argument("--feasibility-out", type=Path)
    ap.add_argument("--window-s", type=float)
    ap.add_argument("--sample-fps", type=float, default=10.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rc, rep = run_matte_stage_gate(
        a.alpha,
        a.source,
        face_boxes=a.face_boxes,
        size=a.size,
        max_frames=a.max_frames,
        feasibility_out=a.feasibility_out,
        window_s=a.window_s,
        sample_fps=a.sample_fps,
    )
    if a.json:
        print(json.dumps(rep, indent=2))
    else:
        print(json.dumps(rep))
    return rc


if __name__ == "__main__":
    sys.exit(main())
