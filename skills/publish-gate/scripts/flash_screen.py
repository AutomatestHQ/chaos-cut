#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Photosensitivity screen for a WHOLE final render (any length), reusing the repo's flash test from ambient-background-package (ambient_qa.flash_stats).

WCAG 2.3.1 / Harding style limits, read from the house keys ambient.flash_*: a screen for obvious violations plus a stricter house limit. It is NOT a
certificate (PEAT is the reference tester when one is needed). The video is decoded in 4 s windows with 1 s overlap, so memory stays small and every
one-second window is tested whole.

Usage: flash_screen.py FINAL.mp4 [--json] [--report out.json]     Exit 0 pass, 1 fail, 2 cannot decode.
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "skills/ambient-background-package/scripts"))
sys.path.insert(0, str(ROOT / "shared/scripts"))
import ambient_qa as aq  # noqa: E402
import house_standards  # noqa: E402

WINDOW_S = 4


def probe(path: str) -> tuple[int, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True, timeout=30).stdout
    st = json.loads(out)["streams"][0]
    return int(st["width"]), int(st["height"])


def grid_for(w: int, h: int) -> tuple[int, int]:
    gw, gh = house_standards.get("ambient.energy_grid_px")  # portrait grid, e.g. 90x160
    return (gw, gh) if h >= w else (gh, gw)


def _strict_pos_float(val: object, key: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) <= 0.0:
        raise ValueError(f"Flash threshold {key} must be a finite positive non-bool number, got {val!r}")
    return float(val)


def load_flash_thresholds(house_data: dict | None = None) -> dict[str, float]:
    """Load flash-screen thresholds strictly from house-standards.json (single source of truth)."""
    if house_data is None:
        hs = house_standards.get
        return {
            "decode_fps": _strict_pos_float(hs("publish_gate.flash_decode_fps"), "publish_gate.flash_decode_fps"),
            "luminance_delta": _strict_pos_float(hs("ambient.flash_luminance_delta"), "ambient.flash_luminance_delta"),
            "dark_luminance_below": _strict_pos_float(hs("ambient.flash_dark_luminance_below"), "ambient.flash_dark_luminance_below"),
            "wcag_max_per_second": _strict_pos_float(hs("ambient.flash_max_per_second"), "ambient.flash_max_per_second"),
            "house_max_per_second": _strict_pos_float(hs("ambient.flash_house_max_per_second"), "ambient.flash_house_max_per_second"),
            "area_pct_max": _strict_pos_float(hs("ambient.flash_area_pct_max"), "ambient.flash_area_pct_max"),
        }
    if not isinstance(house_data, dict):
        raise ValueError(f"house_data must be a dict, got {type(house_data).__name__}")
    amb = house_data.get("ambient")
    pg = house_data.get("publish_gate")
    if not isinstance(amb, dict):
        raise ValueError("house_data['ambient'] must be a dict")
    if not isinstance(pg, dict):
        raise ValueError("house_data['publish_gate'] must be a dict")
    missing = [
        k for sec, prefix, keys in (
            (pg, "publish_gate", ("flash_decode_fps",)),
            (amb, "ambient", (
                "flash_luminance_delta",
                "flash_dark_luminance_below",
                "flash_max_per_second",
                "flash_house_max_per_second",
                "flash_area_pct_max",
            )),
        )
        for k in (f"{prefix}.{sub}" for sub in keys if sub not in sec)
    ]
    if missing:
        raise ValueError(f"Missing required flash threshold key(s): {', '.join(missing)}")
    return {
        "decode_fps": _strict_pos_float(pg["flash_decode_fps"], "publish_gate.flash_decode_fps"),
        "luminance_delta": _strict_pos_float(amb["flash_luminance_delta"], "ambient.flash_luminance_delta"),
        "dark_luminance_below": _strict_pos_float(amb["flash_dark_luminance_below"], "ambient.flash_dark_luminance_below"),
        "wcag_max_per_second": _strict_pos_float(amb["flash_max_per_second"], "ambient.flash_max_per_second"),
        "house_max_per_second": _strict_pos_float(amb["flash_house_max_per_second"], "ambient.flash_house_max_per_second"),
        "area_pct_max": _strict_pos_float(amb["flash_area_pct_max"], "ambient.flash_area_pct_max"),
    }


def evaluate_flash_stats(worst: dict[str, float], thresholds: dict[str, float] | None = None) -> list[str]:
    """Evaluate worst-window flash stats against house and WCAG 2.3.1 thresholds."""
    thr = load_flash_thresholds() if thresholds is None else thresholds
    wc = float(thr["wcag_max_per_second"])
    hw = float(thr["house_max_per_second"])
    area = float(thr["area_pct_max"])
    problems: list[str] = []
    if worst["worst_flashes_per_s"] > wc and worst["area_pct_over_wcag"] >= area:
        problems.append(f"more than {wc:g} flashes per second over {worst['area_pct_over_wcag']:.0f} percent of the frame (WCAG 2.3.1)")
    if worst["global_flashes_per_s"] > wc:
        problems.append(f"whole-frame luminance flashes {worst['global_flashes_per_s']:.1f} per second (WCAG 2.3.1)")
    if worst["area_pct_over_house"] >= area or worst["global_flashes_per_s"] > hw:
        problems.append(f"flashes above the house limit of {hw:g} per second (house key ambient.flash_house_max_per_second)")
    return problems


def screen(path: str, fps: int | None = None) -> dict:
    thresholds = load_flash_thresholds()
    fps = fps or int(thresholds["decode_fps"])
    w, h = probe(path)
    gw, gh = grid_for(w, h)
    frame_bytes = gw * gh * 3
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vf", f"fps={fps},scale={gw}:{gh}:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n_win = WINDOW_S * fps
    buf: list[np.ndarray] = []
    total = 0
    start = 0  # frame index where the current window begins
    worst_at = {"seconds": 0.0, "area": -1.0}
    worst = {"worst_flashes_per_s": 0.0, "area_pct_over_wcag": 0.0, "area_pct_over_house": 0.0, "global_flashes_per_s": 0.0}

    def run(frames: list[np.ndarray]) -> None:
        if len(frames) < 2:
            return
        st = aq.concurrent_flash_stats(np.stack(frames), fps)
        for k in worst:
            worst[k] = max(worst[k], st[k])
        score = max(st["area_pct_over_house"], st["global_flashes_per_s"])
        if score > worst_at["area"]:
            worst_at.update(seconds=round(start / fps, 1), area=score)

    assert proc.stdout is not None
    while True:
        raw = proc.stdout.read(frame_bytes)
        if len(raw) < frame_bytes:
            break
        buf.append(np.frombuffer(raw, dtype=np.uint8).reshape(gh, gw, 3))
        total += 1
        if len(buf) >= n_win:
            run(buf)
            start += len(buf) - fps
            buf = buf[-fps:]
    proc.wait()
    if proc.returncode not in (0, None) or total < 2:
        raise RuntimeError(f"cannot decode {path} (frames {total}, ffmpeg exit {proc.returncode})")
    run(buf)
    hs = house_standards.get
    problems = evaluate_flash_stats(worst, thresholds)
    return {"file": str(path), "decode_fps": fps, "grid": [gw, gh], "frames": total, "seconds": round(total / fps, 2),
            "method": "wcag_concurrent_region_v1",
            "stats": {k: round(v, 3) for k, v in worst.items()}, "worst_window_starts_s": worst_at["seconds"], "window_s": WINDOW_S, "problems": problems, "ok": not problems,
            "note": str(hs("ambient.flash_standard"))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("video")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--report", type=Path)
    a = ap.parse_args(argv)
    try:
        rep = screen(a.video)
    except (RuntimeError, subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if a.report:
        a.report.parent.mkdir(parents=True, exist_ok=True)
        a.report.write_text(json.dumps(rep, indent=1), encoding="utf-8")
    if a.json:
        print(json.dumps(rep, indent=1))
    else:
        print(f"flash screen {rep['seconds']}s at {rep['decode_fps']} fps: {rep['stats']}; worst {rep['window_s']} s window starts at {rep['worst_window_starts_s']} s")
        for p in rep["problems"]:
            print("FAIL:", p)
        print("PASS" if rep["ok"] else "FAIL")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
