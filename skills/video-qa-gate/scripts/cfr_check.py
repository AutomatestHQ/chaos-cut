#!/usr/bin/env python3
"""cfr_check.py FILE [--max-jitter 0.05] [--frames 600]: is the video constant frame rate?

Fails (exit 1) when r_frame_rate and avg_frame_rate disagree, or when the largest deviation of any presentation-time step from
the median step exceeds --max-jitter frames. Phone video is usually VFR: conform it once to CFR (`picture.conform_vf`) before
denoise/matte, and the FINAL file must be CFR too. Prints `cfr ok|vfr  jitter=<frames> r=<..> avg=<..>`."""
import argparse, json, statistics, subprocess, sys


def frac(s):
    n, _, d = s.partition("/"); return float(n) / float(d or 1) if float(d or 1) else 0.0


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("file"); ap.add_argument("--max-jitter", type=float, default=0.05); ap.add_argument("--frames", type=int, default=600)
    a = ap.parse_args(argv)
    j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate,avg_frame_rate", "-of", "json", a.file], capture_output=True, text=True, timeout=30).stdout or "{}")
    st = (j.get("streams") or [{}])[0]; r, avg = st.get("r_frame_rate", "0/1"), st.get("avg_frame_rate", "0/1")
    pk = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", f"%+#{a.frames + 16}", "-show_entries", "packet=pts_time", "-of", "csv=p=0", a.file], capture_output=True, text=True, timeout=180).stdout.split()
    ts = sorted(float(x) for x in pk if x not in ("N/A", ""))[: a.frames]
    if len(ts) < 3:
        print("cfr unknown (too few frames)"); return 1
    steps = [b - a_ for a_, b in zip(ts, ts[1:])]; med = statistics.median(steps)
    jitter = max(abs(s - med) for s in steps) / med if med else 99.0
    rate_mismatch = abs(frac(r) - frac(avg)) > 0.01 * max(frac(r), 1.0)
    ok = jitter <= a.max_jitter and not rate_mismatch
    print(f"cfr {'ok' if ok else 'vfr'}  jitter={jitter:.3f} frames r={r} avg={avg}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
