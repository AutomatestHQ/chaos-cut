#!/usr/bin/env python3
"""framing_stability.py ALPHA.mkv: vertical bounce of the presenter against the background.

Tracks the head top per frame (presenter_track.py), removes slow moves with a 0.5 s running median and reports the largest
remaining vertical jitter in px. Handheld camera shake keyed over a static background reads as the presenter bouncing
(Control v4, 2026-12-11). Exit 1 when it exceeds house qa_thresholds.presenter_vertical_jitter_px_max; 2 on bad input."""
import argparse, json, os, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402
import presenter_track as pt  # noqa: E402


def jitter(tops, fps):
    y = np.array([np.nan if t is None else t for t in tops], float)
    k = max(3, int(round(fps * 0.5)) | 1); r = k // 2; out = []
    for i in range(len(y)):
        win = y[max(0, i - r):i + r + 1]
        if np.isnan(y[i]) or np.all(np.isnan(win)):
            continue
        out.append(abs(y[i] - np.nanmedian(win)))
    return max(out) if out else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0]); ap.add_argument("alpha")
    ap.add_argument("--track-json", help="cached presenter_track.py --out JSON to avoid re-decoding ALPHA_VIDEO")
    a = ap.parse_args(argv)
    try:
        if a.track_json:
            _, _, fps, boxes = pt.load_track_json(a.track_json)
        else:
            _, _, fps = pt.probe(a.alpha); boxes = pt.track(a.alpha)
    except pt.TrackError as e:
        print(json.dumps({"error": str(e)})); return 2
    j = jitter([b[1] if b else None for b in boxes], fps)
    if j is None:
        print(json.dumps({"error": "no presenter"})); return 2
    lim = float(house_standards.get("qa_thresholds.presenter_vertical_jitter_px_max"))
    print(json.dumps({"max_vertical_jitter_px": round(float(j), 1), "limit_px": lim}))
    return 0 if j <= lim else 1


if __name__ == "__main__":
    sys.exit(main())
