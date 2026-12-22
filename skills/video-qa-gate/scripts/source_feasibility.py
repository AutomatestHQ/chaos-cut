#!/usr/bin/env python3
"""source_feasibility.py scan --plate PLATE.mp4 --alpha ALPHA.mkv --window-s S --out REPORT.json [--source NAME] [--panel-h 1060] [--fps 10|30]

Source-feasibility scan for the presenter framing gates (headroom + eye line, framing_stability, alpha_vs_render face coverage).
Question it answers, per gate: can ANY window of the take, as long as the Short needs, pass this gate at the house thresholds, with the person never scaled
(house rule) and a constant upward shift of the panel crop as the only allowed reframing? If no window can, the gate's FAIL is input-limited (see
input_limited.py and the video-qa-gate SKILL), and the report carries the measured numbers and shoot feedback. A window that can pass means the gate's FAIL is ours to fix.

PLATE and ALPHA are the whole take at the same size (1080x1920) and frame count, scanned at native fps by default or `--fps`/`--sample-fps` (e.g. 10 or 30); ALPHA is the REAL matte of every sampled frame
(never a brightness proxy: a dark-hair proxy overstated the hair top by about 30 px on the take that motivated this tool). Sampling can only hide a violation, so a
"no window passes" result is conservative. Thresholds are read from shared/house-standards.json and never changed here. Exit 0 report written, 2 bad input."""
import argparse, json, os, shutil, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402

SCHEMA = "retro.source_feasibility.v1"
PIN_SCHEMA = "retro.source_window_pin.v1"
W, H = 1080, 1920


def reject_outliers(y, k=15, tol=60.0):
    """Frames whose eye row is more than tol px from the running median (a wrong face or a landmark slip) are dropped and re-interpolated."""
    y = np.asarray(y, float).copy(); r = k // 2
    for _ in range(2):
        med = np.array([np.nanmedian(y[max(0, i - r):i + r + 1]) if not np.all(np.isnan(y[max(0, i - r):i + r + 1])) else np.nan for i in range(len(y))])
        y[np.abs(y - med) > tol] = np.nan
    idx = np.arange(len(y)); ok = ~np.isnan(y)
    if ok.sum() == 0:
        return y
    return np.interp(idx, idx[ok], y[ok])


def jitter(tops, fps):
    """The framing_stability measure: largest deviation of the head top from its 0.5 s running median (same code path as framing_stability.py)."""
    import framing_stability as fs
    return fs.jitter([None if np.isnan(t) else float(t) for t in tops], fps)


def bands(panel_h):
    el = house_standards.get("framing.eye_line"); hr = house_standards.get("framing.headroom")
    al = house_standards.get("qa_thresholds.alpha_align")
    return {"eye_min": float(el["min_frac"]) * panel_h, "eye_max": float(el["max_frac"]) * panel_h, "eye_target_frac": float(el["target_frac"]),
            "head_min": float(hr["min_frac"]) * panel_h, "head_max": float(hr["max_frac"]) * panel_h,
            "jitter_max": float(house_standards.get("qa_thresholds.presenter_vertical_jitter_px_max")),
            "cov_min": float(al["face_box_coverage_min"]), "fail_pct_max": float(al["frames_fail_pct_max"])}


def window_headroom(eye, top, b):
    """(feasible, shift range, frames outside with no shift). A constant upward shift dy >= 0 of the crop is the one allowed reframing (never a scale-down)."""
    lo = max(0.0, float(np.max(eye - b["eye_max"])), float(np.max(top - b["head_max"])))
    hi = min(float(np.min(eye - b["eye_min"])), float(np.min(top - b["head_min"])))
    bad0 = int(np.sum((eye > b["eye_max"]) | (eye < b["eye_min"]) | (top < b["head_min"]) | (top > b["head_max"])))
    return lo <= hi, (round(lo, 1), round(hi, 1)), bad0


def scan_series(eye, top, cov, fps, window_s, panel_h, span=None):
    """The pure part: per-gate feasibility over every window of window_s seconds. eye, top (px rows in the frame) and cov (face-box coverage by the alpha) are per sampled frame.
    span=(start_s, end_s) restricts the search to the windows that lie inside that source range (a pinned window); None = the whole take."""
    eye = reject_outliers(eye); top = np.asarray(top, float); cov = np.asarray(cov, float)
    n = len(eye); w = max(2, int(round(window_s * fps))); b = bands(panel_h)
    if n < w:
        raise ValueError(f"take has {n} sampled frames, a {window_s:g} s window needs {w}")
    starts = range(0, n - w + 1)
    if span is not None:
        a0, a1 = float(span[0]), float(span[1])
        starts = [s for s in starts if s / fps >= a0 - 1.0 / fps + 1e-6 and (s + w) / fps <= a1 + 1.0 / fps - 1e-6]   # one sample of slack: the pin need not fall on a sampled frame
        if not starts:
            raise ValueError(f"the pinned source range {a0:g}-{a1:g} s holds no {window_s:g} s window")
    res = {"headroom": None, "framing_stability": None, "alpha_vs_render": None}
    feas = {k: False for k in res}
    for s in starts:
        sl = slice(s, s + w); e, t, c = eye[sl], top[sl], cov[sl]
        if np.isnan(t).any() or np.isnan(e).any():
            continue
        ok, shift, bad0 = window_headroom(e, t, b)
        score = bad0
        if res["headroom"] is None or (ok, -score) > (res["headroom"]["_ok"], -res["headroom"]["_score"]):
            res["headroom"] = {"_ok": ok, "_score": score, "start_s": round(s / fps, 2), "eye_px": [round(float(e.min()), 1), round(float(e.max()), 1)],
                               "hair_top_px": [round(float(t.min()), 1), round(float(t.max()), 1)], "frames_outside_band": bad0, "shift_range_px": list(shift)}
        feas["headroom"] |= ok
        j = jitter(t, fps); j = float("inf") if j is None else float(j)
        if res["framing_stability"] is None or j < res["framing_stability"]["_score"]:
            res["framing_stability"] = {"_ok": j <= b["jitter_max"], "_score": j, "start_s": round(s / fps, 2), "max_vertical_jitter_px": round(j, 1)}
        feas["framing_stability"] |= j <= b["jitter_max"]
        cc = c[~np.isnan(c)]
        if len(cc):
            mis = 100.0 * float(np.mean(cc < b["cov_min"]))
            if res["alpha_vs_render"] is None or mis < res["alpha_vs_render"]["_score"]:
                res["alpha_vs_render"] = {"_ok": mis <= b["fail_pct_max"], "_score": mis, "start_s": round(s / fps, 2), "misaligned_pct": round(mis, 1),
                                          "face_box_coverage_median": round(float(np.median(cc)), 3)}
            feas["alpha_vs_render"] |= mis <= b["fail_pct_max"]
    out = {}
    for k, v in res.items():
        if v is None:
            raise ValueError(f"no measurable window for {k} (no presenter or no face in any window)")
        v = {a: b_ for a, b_ in v.items() if not a.startswith("_")}
        out[k] = {"feasible": bool(feas[k]), "windows_checked": len(starts), "best_window": v}
    return out


def _boolean_spans(mask, fps, min_dur_s=0.1):
    """Return [[t0, t1], ...] contiguous time intervals where mask[i] is True."""
    spans = []
    start = None
    for i, val in enumerate(mask):
        if val and start is None:
            start = i
        elif not val and start is not None:
            t0, t1 = round(start / fps, 3), round(i / fps, 3)
            if t1 - t0 >= min_dur_s:
                spans.append([t0, t1])
            start = None
    if start is not None:
        t0, t1 = round(start / fps, 3), round(len(mask) / fps, 3)
        if t1 - t0 >= min_dur_s:
            spans.append([t0, t1])
    return spans


def compute_top_and_split_spans(top, fps, panel_h):
    """Export top_cropped_spans_s (top == 0) and feasible_split_spans_s (top >= split head_min)."""
    top_arr = np.asarray(top, float)
    b = bands(panel_h)
    cropped_mask = (~np.isnan(top_arr)) & (top_arr <= 0.5)
    split_ok_mask = (~np.isnan(top_arr)) & (top_arr >= b["head_min"])
    return _boolean_spans(cropped_mask, fps), _boolean_spans(split_ok_mask, fps)


def feedback(checks, eye, top, panel_h, frame_h=H):
    d = float(np.nanmedian(reject_outliers(eye) - np.asarray(top, float)))
    b = bands(panel_h); lines = []
    c = checks
    if not c["headroom"]["feasible"]:
        bw = c["headroom"]["best_window"]
        lines.append("headroom/eye line: in the best window the eye line spans %.0f-%.0f px and the hair top reaches %.0f px; the split panel needs the eye line in %.0f-%.0f px with the hair top at least %.0f px from the panel top, so the head must stay within about %.0f px. "
                     "Median eye-to-hair is %.2f of the frame height (house reference 0.19): film with the camera a little further back and the head steadier, or seat the presenter lower in frame." %
                     (bw["eye_px"][0], bw["eye_px"][1], bw["hair_top_px"][0], b["eye_min"], b["eye_max"], b["head_min"], b["eye_max"] - b["eye_min"] - 0, d / frame_h))
    if not c["framing_stability"]["feasible"]:
        lines.append("framing_stability: the head top bobs %.1f px against the %.0f px limit even in the steadiest window: prop the phone or use a tripod, and avoid nodding toward the lens." %
                     (c["framing_stability"]["best_window"]["max_vertical_jitter_px"], b["jitter_max"]))
    if not c["alpha_vs_render"]["feasible"]:
        bw = c["alpha_vs_render"]["best_window"]
        lines.append("alpha_vs_render: the YuNet face box is covered by the presenter alpha on only %.0f%% of frames at best (need %.0f%% of frames at coverage >= %.2f): "
                     "a close, tilted face leaves background in the box corners at the chin; film further back with the head upright." %
                     (100 - bw["misaligned_pct"], 100 - b["fail_pct_max"], b["cov_min"]))
    return lines


def measure(plate, alpha, panel_h, sample_fps=None):
    """Per sampled frame: eye row (YuNet landmarks), hair top row (alpha >= split_headroom.alpha_thr) and face-box coverage by the alpha."""
    import cv2, subprocess
    import presenter_track as pt
    thr = int(house_standards.get("framing.split_headroom.alpha_thr"))
    model = os.environ.get("YUNET_MODEL") or os.path.join(HERE, "../../../shared/face_models/face_detection_yunet_2023mar.onnx")
    if not os.path.isfile(model):
        raise ValueError("YuNet model not found")
    _, _, src_fps = pt.probe(alpha)
    stride = 1
    eff_fps = float(src_fps)
    if sample_fps and float(sample_fps) > 0 and src_fps > float(sample_fps) * 1.1:
        stride = max(1, int(round(src_fps / float(sample_fps))))
        eff_fps = float(src_fps) / stride
    det = cv2.FaceDetectorYN.create(model, "", (W // 2, H // 2), 0.6)
    ffmpeg_cmd = ["ffmpeg", "-nostdin", "-v", "error", "-threads", "3", "-i", plate, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    if shutil.which("nice"):
        ffmpeg_cmd = ["nice", "-n", "10", *ffmpeg_cmd]
    p = subprocess.Popen(ffmpeg_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    eye, top, cov = [], [], []
    try:
        for idx, a in enumerate(pt.frames(alpha, (W, H))):
            raw = p.stdout.read(W * H * 3)
            if len(raw) < W * H * 3:
                raise ValueError("plate has fewer frames than the alpha")
            if idx % stride != 0:
                continue
            f = np.frombuffer(raw, np.uint8).reshape(H, W, 3)
            m = a >= thr; rows = np.flatnonzero(m.any(axis=1)); top.append(float(rows[0]) if rows.size else np.nan)
            _, faces = det.detect(cv2.resize(f, (W // 2, H // 2)))
            if faces is None or not len(faces):
                eye.append(np.nan); cov.append(np.nan); continue
            r = max(faces, key=lambda r: r[2] * r[3])
            eye.append(float(r[5] + r[7]))
            x0, y0, x1, y1 = (max(0, int(r[0] * 2)), max(0, int(r[1] * 2)), min(W, int((r[0] + r[2]) * 2)), min(H, int((r[1] + r[3]) * 2)))
            cov.append(float(m[y0:y1, x0:x1].mean()) if x1 > x0 and y1 > y0 else np.nan)
        if p.stdout.read(W * H * 3):
            raise ValueError("plate has more frames than the alpha")
    finally:
        p.stdout.close(); p.stderr.close(); p.wait()
    return np.array(eye), np.array(top), np.array(cov), eff_fps


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0]); sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scan"); sc.add_argument("--plate", required=True); sc.add_argument("--alpha", required=True); sc.add_argument("--window-s", type=float, required=True)
    sc.add_argument("--out", required=True); sc.add_argument("--source", default=""); sc.add_argument("--panel-h", type=float, default=1060.0); sc.add_argument("--series-out")
    sc.add_argument("--sample-fps", "--fps", dest="sample_fps", type=float, default=None, help="sampling fps (e.g. 10 or native 30); default uses source native fps")
    sc.add_argument("--pin", help="owner/editorial content pin JSON (schema retro.source_window_pin.v1): scan only the pinned source window")
    se = sub.add_parser("series", help="same scan from a saved --series-out file (no video decode)")
    se.add_argument("--series", required=True); se.add_argument("--fps", type=float, required=True); se.add_argument("--window-s", type=float, required=True)
    se.add_argument("--out", required=True); se.add_argument("--source", default=""); se.add_argument("--panel-h", type=float, default=1060.0); se.add_argument("--pin")
    a = ap.parse_args(argv)
    pin = None; span = None
    try:
        if a.pin:
            pin = json.load(open(a.pin, encoding="utf-8"))
            if pin.get("schema") != PIN_SCHEMA or not pin.get("pinned_by") or not pin.get("reason"):
                raise ValueError("the pin must have schema %s, pinned_by and reason" % PIN_SCHEMA)
            span = (float(pin["start_s"]), float(pin["end_s"]))
        if a.cmd == "series":
            d = json.load(open(a.series, encoding="utf-8")); fps = a.fps
            eye, top, cov = (np.array([np.nan if x is None else float(x) for x in d[k]]) for k in ("eye", "top", "cov"))
            src = a.source or os.path.basename(a.series)
        else:
            eye, top, cov, fps = measure(a.plate, a.alpha, a.panel_h, sample_fps=a.sample_fps)
            src = a.source or os.path.basename(a.plate)
        checks = scan_series(eye, top, cov, fps, a.window_s, a.panel_h, span)
        top_cropped_spans, feasible_split_spans = compute_top_and_split_spans(top, fps, a.panel_h)
    except Exception as e:  # noqa: BLE001  any failure is bad input, never a quiet "feasible"
        print(json.dumps({"error": str(e)})); return 2
    rep = {"schema": SCHEMA, "source": src, "sample_fps": round(float(fps), 3), "frames": int(len(eye)), "window_s": a.window_s, "panel_h": a.panel_h,
           "allowed_reframing": "a constant upward shift of the panel crop (never a scale-down: house rule); none is built into the composition, all are evaluated",
           "thresholds": {k: v for k, v in bands(a.panel_h).items()}, "checks": checks,
           "top_cropped_spans_s": top_cropped_spans, "feasible_split_spans_s": feasible_split_spans,
           "feedback": feedback(checks, eye, top, a.panel_h),
           "owner_rule": "the owner, 2026-12-13: a framing fail the source footage cannot satisfy is reported INPUT-LIMITED, not blocked; thresholds unchanged"}
    if pin is not None:
        rep["scope"] = "pinned_window"
        rep["pinned_window"] = {k: pin[k] for k in ("source", "start_s", "end_s", "pinned_by", "reason", "decided") if k in pin}
    else:
        rep["scope"] = "whole_take"
    series_path = None
    if a.cmd == "scan":
        series_path = a.series_out or str(os.path.splitext(a.out)[0] + ".series.json")
        with open(series_path, "w", encoding="utf-8") as sfh:
            json.dump({"eye": [None if np.isnan(x) else round(float(x), 1) for x in eye],
                       "top": [None if np.isnan(x) else round(float(x), 1) for x in top],
                       "cov": [None if np.isnan(x) else round(float(x), 3) for x in cov]}, sfh)
        rep["series_file"] = series_path
    with open(a.out, "w", encoding="utf-8") as ofh:
        json.dump(rep, ofh, ensure_ascii=False, indent=1)
    print(json.dumps({k: v["feasible"] for k, v in checks.items()})); return 0


if __name__ == "__main__":
    sys.exit(main())
