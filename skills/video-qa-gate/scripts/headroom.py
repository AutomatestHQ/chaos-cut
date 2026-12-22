#!/usr/bin/env python3
"""headroom.py ALPHA.mkv --size WxH [--video FINAL.mp4] [--yunet MODEL.onnx] [--plan PLAN.json]
                 [--split-beats S0:S1,..] [--split-panel Y0:Y1] [--source-alpha PLATE_ALPHA.mkv]

Headroom band with the golden-ratio eye line (house framing.eye_line and framing.headroom, set by Shorts Director under the owner's
2026-12-12 delegation). More headroom is NOT better: both have a minimum and a maximum.

Eye line: YuNet eye y (mean of the two eye landmarks) on the final frames (--video), or when the landmarks are unusable
the YuNet face-box top + framing.eye_line.face_box_eye_offset_frac * face-box height. Measured from the top of the frame
(full-frame) or of the top panel (split beats), divided by the panel height. FAIL outside [min_frac, max_frac].
Without --video the eye line cannot be measured: the report says eye_line_checked=false and the run FAILs in that case
only when --require-eye-line is given.

Headroom: panel top -> first presenter row (alpha >= framing.split_headroom.alpha_thr). Full-frame: FAIL below
full_frame.min_px (scaled by frame height / 1920). Split: FAIL below min_frac of the panel height. Both: FAIL above
max_frac of the panel height.

SOURCE_CROPPED_HAIR (presenter pixels on the SOURCE plate's top row) is a RESHOOT flag, not an edit FAIL: those frames are
listed and counted, never skipped silently, and are left out of the headroom band checks (the camera cut the hair). Exit 0 pass,
1 FAIL, 2 bad input, 3 reshoot flag only."""
import argparse, json, os, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402
import presenter_track as pt  # noqa: E402

MODEL_CANDIDATES = [
    os.environ.get("YUNET_MODEL", ""),
    os.path.join(HERE, "../../../shared/face_models/face_detection_yunet_2023mar.onnx"),
]


def find_model(arg):
    for c in ([arg] if arg else []) + MODEL_CANDIDATES:
        if c and os.path.isfile(c):
            return c
    return None


def bgr_frames(path, size):
    import cv2
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise pt.TrackError(f"cannot open video {path}")
    try:
        while True:
            ok, fr = cap.read()
            if not ok:
                break
            if (fr.shape[1], fr.shape[0]) != tuple(size):
                raise pt.TrackError(f"size mismatch: {path} is {fr.shape[1]}x{fr.shape[0]}, expected {size[0]}x{size[1]}")
            yield fr
    finally:
        cap.release()


def eye_y(det, fr, offset):
    """(eye y, method) or (None, None)."""
    import cv2
    H, W = fr.shape[:2]
    s = cv2.resize(fr, (W // 2, H // 2))
    det.setInputSize((W // 2, H // 2))
    _, faces = det.detect(s)
    if faces is None or len(faces) == 0:
        return None, None
    b = max(faces, key=lambda r: r[2] * r[3]) * 2.0
    top, fh = float(b[1]), float(b[3])
    e1, e2 = float(b[5]), float(b[7])
    if fh > 0 and top < e1 < top + fh and top < e2 < top + fh:
        return (e1 + e2) / 2.0, "yunet_landmarks"
    if fh > 0:
        return top + offset * fh, "face_box_offset"
    return None, None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("alpha"); ap.add_argument("--size", required=True); ap.add_argument("--plan")
    ap.add_argument("--video"); ap.add_argument("--yunet"); ap.add_argument("--require-eye-line", action="store_true")
    ap.add_argument("--split-beats", default=""); ap.add_argument("--split-top", type=int, default=None)
    ap.add_argument("--source-alpha"); ap.add_argument("--split-panel")
    a = ap.parse_args(argv)
    hr = house_standards.get("framing.headroom")
    el = house_standards.get("framing.eye_line")
    thr = int(house_standards.get("framing.split_headroom.alpha_thr"))
    W, H = (int(v) for v in a.size.lower().split("x"))
    beats = [tuple(float(x) for x in s.split(":")) for s in a.split_beats.split(",") if s]
    split_top, split_bottom = 0, None
    if a.split_top is not None:
        split_top = a.split_top
    if a.split_panel:
        split_top, split_bottom = (int(v) for v in a.split_panel.split(":"))
    presenter = None
    if a.plan:
        try:
            plan = json.load(open(a.plan, encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(json.dumps({"error": f"plan: {e}"})); return 2
        if plan.get("split_beats") and not beats:
            beats = [tuple(float(x) for x in s.split(":")) for s in str(plan["split_beats"]).split(",") if s]
        if plan.get("split_panel") and not a.split_panel and a.split_top is None:
            split_top, split_bottom = (int(v) for v in str(plan["split_panel"]).split(":"))
        if plan.get("presenter"):
            presenter = [(float(s["t0"]), float(s["t1"])) for s in plan["presenter"]]
    ff_min = float(hr["full_frame"]["min_px"]) * H / 1920.0
    split_min_frac = float(hr["min_frac"])
    max_frac = float(hr["max_frac"])
    e_min, e_max = float(el["min_frac"]), float(el["max_frac"])
    offset = float(el["face_box_eye_offset_frac"])
    det = None
    if a.video:
        model = find_model(a.yunet)
        if not model:
            print(json.dumps({"error": "YuNet model not found: set YUNET_MODEL or pass --yunet"})); return 2
        import cv2
        det = cv2.FaceDetectorYN.create(model, "", (W // 2, H // 2), 0.6)
    try:
        _, _, fps = pt.probe(a.alpha)
        src_top = None
        if a.source_alpha:
            src_top = [bool((fr[0] >= thr).any()) for fr in pt.frames(a.source_alpha)]
        vid = bgr_frames(a.video, (W, H)) if a.video else None
        fails, cropped, heads, eyes, checked, undetected, methods = [], [], [], [], 0, [], {}
        for i, fr in enumerate(pt.frames(a.alpha, (W, H))):
            colour = next(vid, None) if vid is not None else None
            if vid is not None and colour is None:
                raise pt.TrackError(f"{a.video} has fewer frames than {a.alpha}")
            t = i / fps
            if presenter is not None and not any(x <= t < y for x, y in presenter):
                continue
            m = fr >= thr
            ys = np.flatnonzero(m.any(axis=1))
            if ys.size == 0:
                continue
            checked += 1
            split = any(x <= t < y for x, y in beats)
            ptop = split_top if split else 0
            ph = ((split_bottom - split_top) if split_bottom is not None else 1060.0 * H / 1920.0) if split else float(H)
            head = int(ys[0]) - ptop
            floor = split_min_frac * ph if split else ff_min
            ceil_ = max_frac * ph
            heads.append(head / ph)
            is_crop = bool(src_top is not None and i < len(src_top) and src_top[i])
            if is_crop:
                cropped.append(i)
            lay = "split" if split else "full_frame"
            if head < floor and not is_crop:
                fails.append({"frame": i, "layout": lay, "why": "headroom below minimum", "headroom_px": head, "min_px": round(floor, 1)})
            if head > ceil_ and not is_crop:
                fails.append({"frame": i, "layout": lay, "why": "headroom above maximum (subject looks like it is sinking)", "headroom_px": head, "max_px": round(ceil_, 1)})
            if det is not None:
                ey, meth = eye_y(det, colour, offset)
                if ey is None:
                    undetected.append(i)
                else:
                    methods[meth] = methods.get(meth, 0) + 1
                    ef = (ey - ptop) / ph
                    eyes.append(ef)
                    if ef < e_min:
                        fails.append({"frame": i, "layout": lay, "why": "eye line too high", "eye_frac": round(ef, 3), "min_frac": e_min})
                    elif ef > e_max:
                        fails.append({"frame": i, "layout": lay, "why": "eye line too low", "eye_frac": round(ef, 3), "max_frac": e_max})
        if vid is not None and next(vid, None) is not None:
            raise pt.TrackError(f"{a.video} has more frames than {a.alpha}")
    except pt.TrackError as e:
        print(json.dumps({"error": str(e)})); return 2
    und_pct = round(100.0 * len(undetected) / checked, 1) if checked else None
    rep = {"frames_checked": checked,
           "headroom_frac_median": round(float(np.median(heads)), 3) if heads else None,
           "headroom_frac_min": round(min(heads), 3) if heads else None, "headroom_frac_max": round(max(heads), 3) if heads else None,
           "headroom_band": {"full_frame_min_px": round(ff_min, 1), "split_min_frac": split_min_frac, "max_frac": max_frac},
           "eye_line_checked": det is not None,
           "eye_line_frac_median": round(float(np.median(eyes)), 3) if eyes else None,
           "eye_line_band": {"target_frac": float(el["target_frac"]), "min_frac": e_min, "max_frac": e_max},
           "eye_line_methods": methods, "face_undetected_frames": len(undetected), "face_undetected_pct": und_pct,
           "failed_frames": len({f["frame"] for f in fails}), "failures": fails[:20],
           "source_checked": src_top is not None, "source_cropped_frames": len(cropped), "source_cropped_sample": cropped[:20]}
    if det is None:
        rep["eye_line_note"] = "VIDEO not given: eye line not measured"
        if a.require_eye_line:
            fails.append({"frame": None, "why": "eye line required but no video given"})
    elif und_pct is not None and und_pct > float(el["undetected_pct_max"]):
        fails.append({"frame": None, "why": f"face not found on {und_pct}% of presenter frames (> {el['undetected_pct_max']}%)"})
        rep["failed_frames"] = max(rep["failed_frames"], 1)
    if cropped:
        rep["reshoot_flag"] = "SOURCE_CROPPED_HAIR: hair cut by the camera on the source plate; reshoot with headroom (not an edit FAIL)"
    if src_top is None:
        rep["source_note"] = "SOURCE_ALPHA not given: source-cropped hair could not be checked"
    print(json.dumps(rep))
    if fails or checked == 0:
        return 1
    return 3 if cropped else 0


if __name__ == "__main__":
    sys.exit(main())
