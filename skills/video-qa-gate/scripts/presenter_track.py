#!/usr/bin/env python3
"""presenter_track.py ALPHA.mkv [--out track.json]: per-frame head+hair box of the presenter from the alpha in FINAL-frame coordinates.

Shared by overlay_face_overlap.py, split_headroom.py and framing_stability.py. The head box runs from the top of the hair to the neck
(the narrowest opaque row between house framing.face_keepout.neck_search_pct of the figure height) and spans the widest head columns.
Every decode is checked: a short read, a size mismatch or a non-zero ffmpeg exit raises TrackError (callers FAIL, never pass)."""
import argparse, json, os, shutil, subprocess, sys
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts"))
import house_standards  # noqa: E402


class TrackError(RuntimeError):
    pass


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate",
                          "-of", "csv=p=0", path], capture_output=True, text=True, timeout=30)
    if out.returncode or not out.stdout.strip():
        raise TrackError(f"cannot probe {path}: {out.stderr.strip()}")
    w, h, fr = out.stdout.strip().split(",")[:3]
    n, _, d = fr.partition("/")
    return int(w), int(h), float(n) / float(d or 1)


def frames(path, size=None):
    """Yield gray uint8 frames; raise TrackError on a size mismatch or a decode error."""
    w, h, _ = probe(path)
    if size and (w, h) != tuple(size):
        raise TrackError(f"size mismatch: {path} is {w}x{h}, expected {size[0]}x{size[1]}")
    p = subprocess.Popen([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "3", "-i", path, "-f", "rawvideo", "-pix_fmt", "gray", "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    n = w * h
    try:
        while True:
            b = p.stdout.read(n)
            if not b:
                break
            if len(b) < n:
                raise TrackError(f"truncated frame in {path}")
            yield np.frombuffer(b, np.uint8).reshape(h, w)
    finally:
        p.stdout.close(); err = p.stderr.read().decode(errors="replace"); p.stderr.close(); rc = p.wait()
    if rc != 0:
        raise TrackError(f"ffmpeg decode error ({rc}) on {path}: {err.strip()[:300]}")


def head_box(fr, thr):
    """(x, y, w, h) of the head+hair (top of hair to neck) or None when no presenter pixels."""
    m = fr >= thr
    rows = np.flatnonzero(m.any(axis=1))
    if rows.size == 0:
        return None
    top, bot = int(rows[0]), int(rows[-1])
    lo_pct, hi_pct = house_standards.get("framing.face_keepout.neck_search_pct")
    tall = bot - top + 1
    a, b = top + max(1, int(lo_pct * tall)), top + max(2, int(hi_pct * tall))
    widths = m[a:b + 1].sum(axis=1)
    neck = a + int(np.argmin(widths)) if widths.size else bot
    cols = np.flatnonzero(m[top:neck + 1].any(axis=0))
    return int(cols[0]), top, int(cols[-1] - cols[0] + 1), int(neck - top + 1)


def track(path, size=None, thr=None):
    thr = int(house_standards.get("framing.face_keepout.alpha_thr") if thr is None else thr)
    return [head_box(f, thr) for f in frames(path, size)]


def load_track_json(json_path, expected_size=None):
    """Load cached presenter_track.py --out JSON -> (width, height, fps, boxes)."""
    d = json.load(open(json_path, encoding="utf-8"))
    w, h, fps = int(d["width"]), int(d["height"]), float(d["fps"])
    if expected_size and (w, h) != tuple(expected_size):
        raise TrackError(f"track cache size mismatch: {json_path} is {w}x{h}, expected {expected_size[0]}x{expected_size[1]}")
    boxes = [tuple(b) if b is not None else None for b in d["boxes"]]
    return w, h, fps, boxes


def keepout(box, W, H):
    if box is None:
        return None
    m = float(house_standards.get("framing.face_keepout.margin_px"))
    x0, y0 = max(0.0, box[0] - m), max(0.0, box[1] - m)
    x1, y1 = min(float(W), box[0] + box[2] + m), min(float(H), box[1] + box[3] + m)
    return x0, y0, x1 - x0, y1 - y0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0]); ap.add_argument("alpha"); ap.add_argument("--out")
    a = ap.parse_args(argv)
    try:
        w, h, fps = probe(a.alpha); t = track(a.alpha)
    except TrackError as e:
        print(f"error: {e}", file=sys.stderr); return 2
    js = json.dumps({"fps": fps, "width": w, "height": h, "boxes": t})
    open(a.out, "w").write(js) if a.out else print(js)
    return 0


if __name__ == "__main__":
    sys.exit(main())
