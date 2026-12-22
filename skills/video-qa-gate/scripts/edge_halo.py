#!/usr/bin/env python3
"""edge_halo.py ALPHA.mkv FINAL.mp4

Coloured-rim (edge halo) gate around the cut-out presenter (house qa_thresholds.edge_halo). Per sampled frame: mean chroma magnitude
sqrt((U-128)^2 + (V-128)^2) in the ring 1-4 px OUTSIDE the presenter alpha minus the same in the ring 8-12 px outside (the
background next to the person). A coloured rim (orange spill, green fringe) raises the inner ring above its surroundings.
The 95th percentile over EVERY frame with a presenter edge (at least edge_halo.min_frames when the clip has them, Course Producer next-job rule (a)) must be <= edge_halo.max.
The threshold is interim (set without a measurement on real takes); see the house key status. Exit 0 pass, 1 halo, 2 bad input, 3 fewer presenter-edge frames than min_frames. INTERIM and NON-BLOCKING in qa_gate.sh until calibrated (Orchestrator round 9 P1-5)."""
import json, os, shutil, subprocess, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402
import presenter_track as pt  # noqa: E402


def dilate(m, r):
    """Square dilation by r px without wrap-around at the frame edges."""
    out = m.copy()
    for ax in (0, 1):
        acc = out.copy()
        for k in range(1, r + 1):
            if ax == 0:
                acc[k:] |= out[:-k]; acc[:-k] |= out[k:]
            else:
                acc[:, k:] |= out[:, :-k]; acc[:, :-k] |= out[:, k:]
        out = acc
    return out


def yuv_frames(path, w, h, stride=1):
    vf = f"select=not(mod(n\\,{int(stride)}))" if int(stride) > 1 else None
    cmd = [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "3", "-i", path]
    if vf:
        cmd.extend(["-vf", vf, "-vsync", "vfr"])
    cmd.extend(["-f", "rawvideo", "-pix_fmt", "yuv444p", "-"])
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = w * h * 3
    try:
        while True:
            b = p.stdout.read(n)
            if len(b) < n:
                break
            yield np.frombuffer(b, np.uint8).reshape(3, h, w)
    finally:
        p.stdout.close(); p.wait()


def alpha_frames_strided(path, size, stride=1):
    if int(stride) <= 1:
        yield from pt.frames(path, size)
        return
    w, h = size
    p = subprocess.Popen(
        [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "3", "-i", path, "-vf", f"select=not(mod(n\\,{int(stride)})),scale={w}:{h}", "-vsync", "vfr", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        stdout=subprocess.PIPE,
    )
    n = w * h
    try:
        while True:
            b = p.stdout.read(n)
            if len(b) < n:
                break
            yield np.frombuffer(b, np.uint8).reshape(h, w)
    finally:
        p.stdout.close(); p.wait()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print(__doc__); return 2
    alpha, final = argv
    q = house_standards.get("qa_thresholds.edge_halo"); thr = int(house_standards.get("framing.face_keepout.alpha_thr"))
    if q.get("max") is None:
        print(json.dumps({"error": "qa_thresholds.edge_halo.max is not set"})); return 2
    try:
        w, h, _ = pt.probe(final)
        min_f = max(1, int(q["min_frames"]))
        try:
            probe_n = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", final],
                capture_output=True, text=True, timeout=120,
            )
            total_tok = probe_n.stdout.strip().split(",")[0].strip() if probe_n.stdout.strip() else ""
            total_f = int(total_tok) if total_tok.isdigit() else 0
        except subprocess.TimeoutExpired:
            print("WARN edge_halo: ffprobe packet count timed out; defaulting to stride=1", file=sys.stderr)
            total_f = 0
        stride = max(1, min(4, total_f // (min_f * 3))) if total_f > min_f * 4 else 1
        vals = []
        for a, yuv in zip(alpha_frames_strided(alpha, (w, h), stride=stride), yuv_frames(final, w, h, stride=stride)):
            m = a >= thr
            rows = np.flatnonzero(m.any(axis=1))
            if rows.size == 0:
                continue
            cols = np.flatnonzero(m.any(axis=0))
            pad = 14
            y0, y1 = max(0, int(rows[0]) - pad), min(h, int(rows[-1]) + 1 + pad)
            x0, x1 = max(0, int(cols[0]) - pad), min(w, int(cols[-1]) + 1 + pad)
            m_roi = m[y0:y1, x0:x1]
            d4 = dilate(m_roi, 4)
            d8 = dilate(d4, 4)
            d12 = dilate(d8, 4)
            inner, outer = d4 & ~m_roi, d12 & ~d8
            if not inner.any() or not outer.any():
                continue
            u = yuv[1, y0:y1, x0:x1].astype(np.float32) - 128
            v = yuv[2, y0:y1, x0:x1].astype(np.float32) - 128
            c = np.hypot(u, v)
            vals.append(float(c[inner].mean() - c[outer].mean()))
    except (pt.TrackError, ValueError, OSError) as e:
        print(json.dumps({"error": str(e)})); return 2
    if not vals:
        print(json.dumps({"error": "no frame with a presenter edge"})); return 2
    p95 = float(np.percentile(vals, 95))
    rep = {"frames": len(vals), "rim_chroma_p95": round(p95, 2), "max": q["max"], "min_frames": q["min_frames"], "interim": True,
           "blocking": False, "note": "INTERIM, non-blocking until calibrated on real takes; coloured rims only: luma halos and dark fringes are not detected"}
    print(json.dumps(rep))
    if len(vals) < int(q["min_frames"]):
        return 3   # too few presenter-edge frames for the p95 (Orchestrator round 9 P1-5)
    return 0 if p95 <= float(q["max"]) else 1


if __name__ == "__main__":
    sys.exit(main())
