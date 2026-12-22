#!/usr/bin/env python3
"""face_boxes.py VIDEO OUT.json [--size WxH] [--yunet MODEL.onnx] [--score 0.6]

Per-frame tracked face-interior boxes for matte_flicker.py --face-boxes (the preferred face box; the silhouette heuristic of the alpha also counts the background
corner of a tilted head and reads a false alpha dip). YuNet detects the largest face per frame, missed frames are interpolated, a 5-frame median smooths the track,
and the box is the face interior: x + 0.2 w, y + 0.3 h, 0.6 w by 0.6 h, as fractions of the frame (one [x, y, w, h] per frame, same count as the video).
Exit 0 written, 2 no model, no readable video or no face found in any frame."""
import argparse, json, math, os, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../matte-temporal-smoothing/scripts"))
MODELS = [os.environ.get("YUNET_MODEL", ""), os.path.join(HERE, "../../../shared/face_models/face_detection_yunet_2023mar.onnx")]


def filter_plausible_raw_boxes(raw, h, *, max_y_frac=0.55, max_jump_frac=0.18, reset_streak=4):
    """Drop lower-frame false detections (y >= 0.55*H) and single-frame teleport jumps (> 0.18*H), re-anchoring after persistent jumps."""
    max_y = float(max_y_frac) * float(h)
    max_jump = float(max_jump_frac) * float(h)
    out = []
    prev = None
    jump_streak = 0
    for r in raw:
        if r is None or len(r) < 4:
            out.append(None)
            continue
        x, y, bw, bh = float(r[0]), float(r[1]), float(r[2]), float(r[3])
        if bw <= 0.0 or bh <= 0.0 or y >= max_y:
            out.append(None)
            continue
        if prev is not None:
            cx, cy = x + 0.5 * bw, y + 0.5 * bh
            pcx, pcy = prev[0] + 0.5 * prev[2], prev[1] + 0.5 * prev[3]
            if math.hypot(cx - pcx, cy - pcy) > max_jump:
                jump_streak += 1
                if jump_streak < int(reset_streak):
                    out.append(None)
                    continue
        jump_streak = 0
        prev = (x, y, bw, bh)
        out.append([x, y, bw, bh])
    return out


def smooth_raw_boxes(raw, w, h):
    """Filter, interpolate, and 5-frame-median-smooth pixel [x, y, bw, bh] detections. Returns None if no face found."""
    raw = filter_plausible_raw_boxes(raw, h)
    n = len(raw)
    arr = np.full((n, 4), np.nan)
    for i, r in enumerate(raw):
        if r is not None:
            arr[i] = r
    idx = np.where(~np.isnan(arr[:, 0]))[0]
    if len(idx) == 0:
        return None
    for k in range(4):
        arr[:, k] = np.interp(np.arange(n), idx, arr[idx, k])
    return np.stack([np.median(arr[max(0, i - 2):i + 3], 0) for i in range(n)])


def full_boxes(raw, w, h):
    """raw -> normalized canonical full YuNet [x, y, w, h] fractions (None if no face)."""
    sm = smooth_raw_boxes(raw, w, h)
    if sm is None:
        return None
    out = []
    for x, y, bw, bh in sm:
        fx, fy = max(0.0, x / w), max(0.0, y / h)
        fw, fh = min(bw / w, 1.0 - fx), min(bh / h, 1.0 - fy)
        out.append([round(fx, 4), round(fy, 4), round(fw, 4), round(fh, 4)])
    return out


def inner_boxes(raw, w, h):
    """raw: per frame None or [x, y, bw, bh] in pixels of a w x h frame -> per-frame face-interior [x, y, w, h] fractions. None when no frame has a face."""
    sm = smooth_raw_boxes(raw, w, h)
    if sm is None:
        return None
    out = []
    for x, y, bw, bh in sm:
        fx, fy = max(0.0, (x + 0.2 * bw) / w), max(0.0, (y + 0.3 * bh) / h)
        fw, fh = 0.6 * bw / w, 0.6 * bh / h
        out.append([round(fx, 4), round(fy, 4), round(min(fw, 1 - fx), 4), round(min(fh, 1 - fy), 4)])
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("video"); ap.add_argument("out"); ap.add_argument("--size", default="540x960")
    ap.add_argument("--yunet"); ap.add_argument("--score", type=float, default=0.6)
    ap.add_argument("--full-out", help="Optional path to also write canonical unshrunk YuNet [x,y,w,h] fractions")
    a = ap.parse_args(argv)
    model = next((m for m in ([a.yunet] if a.yunet else []) + MODELS if m and os.path.isfile(m)), None)
    if not model:
        print(json.dumps({"error": "YuNet model not found: set YUNET_MODEL or pass --yunet"})); return 2
    try:
        w, h = (int(v) for v in a.size.lower().split("x"))
        import cv2
        from _vio import read_frames
        det = None
        if os.environ.get("VP_YUNET_DEVICE", "auto") != "cpu" and hasattr(cv2, "cuda"):
            try:
                if cv2.cuda.getCudaEnabledDeviceCount() > 0:
                    det = cv2.FaceDetectorYN.create(model, "", (w, h), a.score, backend_id=cv2.dnn.DNN_BACKEND_CUDA, target_id=cv2.dnn.DNN_TARGET_CUDA_FP16)
            except Exception:
                det = None
        if det is None:
            det = cv2.FaceDetectorYN.create(model, "", (w, h), a.score)
        raw = []
        for f in read_frames(a.video, w, h, "rgb24"):
            _, faces = det.detect(cv2.cvtColor(f, cv2.COLOR_RGB2BGR))
            if faces is None or not len(faces):
                raw.append(None)
            else:
                plaus = [fc for fc in faces if float(fc[1]) < 0.55 * float(h) and float(fc[2]) > 0 and float(fc[3]) > 0]
                raw.append(None if not plaus else [float(v) for v in max(plaus, key=lambda fc: float(fc[2]) * float(fc[3]))[:4]])
    except (ValueError, OSError, ImportError) as e:
        print(json.dumps({"error": str(e)})); return 2
    boxes = inner_boxes(raw, w, h)
    if boxes is None:
        print(json.dumps({"error": "no face detected in any frame", "frames": len(raw)})); return 2
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(boxes, fh)
    if a.full_out:
        fboxes = full_boxes(raw, w, h)
        with open(a.full_out, "w", encoding="utf-8") as fh:
            json.dump(fboxes, fh)
    print(json.dumps({"frames": len(raw), "detected": sum(r is not None for r in raw), "out": a.out, "full_out": a.full_out}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

