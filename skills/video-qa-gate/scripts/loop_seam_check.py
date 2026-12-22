#!/usr/bin/env python3
"""loop_seam_check.py LOOP.mp4 [--max-ratio R] [--phase-report [PATH]]

A seamless loop has a last->first frame step no bigger than a normal frame step. Decodes the clip (ffmpeg, downscaled gray),
computes the mean absolute difference of every consecutive pair and of (last, first); fails (exit 1) when the seam step exceeds
R x the median step (R = house `motion.loop_seam_max_ratio`). Build such loops with periodic phases (card motion-graphics-beats)."""
import argparse, json, os, pathlib, shutil, subprocess, sys
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts"))
import house_standards  # noqa: E402


def frames(path, w=160, h=90):
    raw = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-i", path, "-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                         check=True, capture_output=True, timeout=180).stdout
    n = len(raw) // (w * h)
    return np.frombuffer(raw[: n * w * h], dtype=np.uint8).reshape(n, h, w).astype(np.float32)


def seam_ratio(fr):
    steps = np.abs(np.diff(fr, axis=0)).mean(axis=(1, 2))
    seam = float(np.abs(fr[-1] - fr[0]).mean())
    med = float(np.median(steps))
    return seam, med, seam / max(med, 1e-6)


def phase_report(fr, max_ratio):
    if len(fr) < 2:
        raise ValueError(f"need at least 2 frames for seam analysis, got {len(fr)}")
    steps = np.abs(np.diff(fr, axis=0)).mean(axis=(1, 2))
    seam = float(np.abs(fr[-1] - fr[0]).mean())
    med = float(np.median(steps))
    ratio = float(seam / max(med, 1e-6))
    lim = float(max_ratio)
    hard_seam = bool(ratio > lim)
    return {
        "frame_count": int(len(fr)),
        "boundary_mad": seam,
        "median_step_mad": med,
        "p95_step_mad": float(np.percentile(steps, 95)),
        "max_step_mad": float(steps.max()),
        "seam_jump_ratio": ratio,
        "max_ratio_limit": lim,
        "hard_seam_detected": hard_seam,
        "ok": not hard_seam,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("video"); ap.add_argument("--max-ratio", type=float, default=None)
    ap.add_argument("--phase-report", nargs="?", const="-", default=None, help="Emit JSON boundary MAD and seam jump ratio report ('-' for stdout or file path).")
    a = ap.parse_args(argv)
    lim = a.max_ratio if a.max_ratio is not None else float(house_standards.get("motion.loop_seam_max_ratio"))
    fr = frames(a.video)
    seam, med, r = seam_ratio(fr)
    if a.phase_report is not None:
        rep = phase_report(fr, lim)
        rep["video"] = a.video
        payload = json.dumps(rep, indent=2)
        if a.phase_report == "-":
            print(payload)
        else:
            out_path = pathlib.Path(a.phase_report)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(payload + "\n", encoding="utf-8")
            print(f"seam_step={seam:.3f} median_step={med:.3f} ratio={r:.2f} limit={lim}")
    else:
        print(f"seam_step={seam:.3f} median_step={med:.3f} ratio={r:.2f} limit={lim}")
    return 0 if r <= lim else 1


if __name__ == "__main__":
    sys.exit(main())
