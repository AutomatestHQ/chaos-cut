#!/usr/bin/env python3
"""alpha_check.py ALPHA.mkv FINAL.mp4 [--plan PLAN.json]

Alpha-vs-render check (Orchestrator addendum P2): the presenter alpha must describe THIS final. FAIL (exit 1) when the frame counts differ,
or when the presenter is found on fewer than qa_thresholds.alpha_presenter_min_pct of the frames inside the plan's presenter windows
(plan["presenter"], exported by export_overlays.ts; without a plan, of all frames). Geometric alignment (Orchestrator round 9 P1-4, qa_thresholds.alpha_align):
on sampled frames the YuNet face box found on the FINAL must be covered by the alpha (face_box_coverage_min), and the alpha top within the face-box
columns must sit at the expected distance above the face-box bottom (top_to_face_bottom_over_face_h_range). FAIL when more than frames_fail_pct_max
of the judged frames are misaligned. Exit 2 = bad input."""
import argparse, json, os, subprocess, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402
import presenter_track as pt  # noqa: E402


def nframes(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", path],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0 or not r.stdout.strip():
        raise ValueError(f"cannot count frames of {path}")
    return int(r.stdout.strip().splitlines()[0].strip().strip(","))   # ffprobe csv can end the value with a comma


def colour_frames(path, size):
    import cv2
    cap = cv2.VideoCapture(path)
    try:
        while True:
            ok, fr = cap.read()
            if not ok:
                break
            if fr.shape[1] != size[0] or fr.shape[0] != size[1]:
                fr = cv2.resize(fr, size)
            yield fr
    finally:
        cap.release()


def alignment(alpha_path, final_path, size, thr):
    import cv2
    q = house_standards.get("qa_thresholds.alpha_align")
    model = os.path.join(HERE, "../../../shared/face_models/face_detection_yunet_2023mar.onnx")
    model = os.environ.get("YUNET_MODEL") or model
    if not os.path.isfile(model):
        return {"aligned": "unknown", "why": "YuNet model not found"}
    W, H = size
    sw, sh = max(64, W // 2), max(64, H // 2)
    det = cv2.FaceDetectorYN.create(model, "", (sw, sh), 0.6)
    judged, bad, sample = 0, [], []
    reasons = {"coverage": 0, "top_ratio": 0, "translation_drift": 0}
    lo, hi = q["top_to_face_bottom_over_face_h_range"]
    for i, (a_full, f) in enumerate(zip(pt.frames(alpha_path, (W, H)), colour_frames(final_path, (sw, sh)))):
        if i % 3:
            continue
        a = cv2.resize(a_full, (sw, sh), interpolation=cv2.INTER_NEAREST)
        m = a >= thr
        if not m.any():
            continue
        _, faces = det.detect(f)
        if faces is None or len(faces) == 0:
            continue
        upper_faces = [r for r in faces if (float(r[1]) + 0.5 * float(r[3])) < 0.60 * float(sh)]
        b = max(upper_faces or faces, key=lambda r: r[2] * r[3])
        x0, y0 = max(0, int(b[0])), max(0, int(b[1]))
        x1, y1 = min(sw, int(b[0] + b[2])), min(sh, int(b[1] + b[3]))
        fw, fh = float(b[2]), float(b[3])
        if x1 <= x0 or y1 <= y0 or fw <= 0 or fh <= 0:
            continue
        judged += 1
        cov = float(m[y0:y1, x0:x1].mean())
        rows = np.flatnonzero(m[:, x0:x1].any(axis=1))
        top = int(rows[0]) if rows.size else sh
        ratio = (float(b[1]) + fh - top) / fh
        why = []

        # Distinguish source chin-angle missing corners from spatial translation drift between render and alpha
        if cov < float(q["face_box_coverage_min"]):
            band = m[y0:y1, x0:x1]
            if band.any():
                ys_b, xs_b = np.nonzero(band)
                acx = float(x0 + xs_b.mean())
                acy = float(y0 + ys_b.mean())
                fcx, fcy = float(b[0] + 0.5 * fw), float(b[1] + 0.5 * fh)
                if abs(acx - fcx) > 0.18 * fw or abs(acy - fcy) > 0.25 * fh:
                    why.append(f"spatial translation drift dx={acx - fcx:+.1f}px dy={acy - fcy:+.1f}px")
                    reasons["translation_drift"] += 1

        if cov < float(q["face_box_coverage_min"]):
            why.append(f"face box coverage {cov:.3f} < {q['face_box_coverage_min']}"); reasons["coverage"] += 1
        if top > 0 and not (lo <= ratio <= hi):
            why.append(f"alpha top vs face bottom ratio {ratio:.3f} outside {lo}-{hi}"); reasons["top_ratio"] += 1
        if why:
            bad.append(i); sample.append({"frame": i, "why": why})
    if judged == 0:
        return {"aligned": "unknown", "why": "no face detected on the final", "frames_judged": 0}
    pct = 100.0 * len(bad) / judged
    return {"aligned": pct <= float(q["frames_fail_pct_max"]), "frames_judged": judged, "misaligned_frames": len(bad),
            "misaligned_pct": round(pct, 1), "reasons": reasons, "sample": sample[:10]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("alpha"); ap.add_argument("final"); ap.add_argument("--plan")
    ap.add_argument("--track-json", help="cached presenter_track.py --out JSON to avoid re-decoding ALPHA_VIDEO")
    a = ap.parse_args(argv)
    try:
        na, nf = nframes(a.alpha), nframes(a.final)
        w, h, fps = pt.probe(a.final)
        if a.track_json:
            _, _, _, boxes = pt.load_track_json(a.track_json, (w, h))
        else:
            boxes = pt.track(a.alpha, (w, h), int(house_standards.get("framing.face_keepout.alpha_thr")))
        wins = [(float(p["t0"]), float(p["t1"])) for p in json.load(open(a.plan, encoding="utf-8")).get("presenter", [])] if a.plan else []
    except (ValueError, OSError, KeyError, pt.TrackError) as e:
        print(json.dumps({"error": str(e)})); return 2
    keep = [i for i in range(len(boxes)) if not wins or any(t0 <= i / fps < t1 for t0, t1 in wins)]
    found = sum(1 for i in keep if boxes[i] is not None)
    pct = 100.0 * found / len(keep) if keep else 0.0
    need = float(house_standards.get("qa_thresholds.alpha_presenter_min_pct"))
    rep = {"alpha_frames": na, "final_frames": nf, "frames_checked": len(keep), "presenter_pct": round(pct, 2), "need_pct": need}
    try:
        al = alignment(a.alpha, a.final, (w, h), int(house_standards.get("framing.face_keepout.alpha_thr")))
    except (pt.TrackError, ValueError, OSError) as e:
        print(json.dumps({"error": str(e)})); return 2
    rep["alignment"] = al
    print(json.dumps(rep))
    ok = na == nf and keep and pct >= need and al.get("aligned") is not False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
