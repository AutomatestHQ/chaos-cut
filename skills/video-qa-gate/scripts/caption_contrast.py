#!/usr/bin/env python3
"""caption_contrast.py FINAL.mp4 CAPTIONS.json [--clean CLEAN_RENDER.mp4] [--image IMG --clean-image CLEAN_IMG]

Caption legibility on the FINAL frames (house captions.min_contrast_ratio; method in qa_thresholds.caption_contrast_note): for each
exported caption box (captions.json from export_overlays.ts) grab the frame at the box's mid time, take the plate luma as the median
inside the box and the text luma as the 5th or 95th percentile (whichever is farther from the plate), and compute the WCAG contrast
ratio. With --clean (Orchestrator round 9 P2) the text is the pixels the caption changed against the overlay-free render, and a caption that changed almost nothing is reported missing and FAILs. Every caption must reach the minimum. Exit 0 pass, 1 low contrast, 2 bad input."""
import json, math, os, shutil, subprocess, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402


def lum(y8):
    v = y8 / 255.0
    return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4


def _probe_video(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,r_frame_rate,nb_frames:format=duration", "-of", "json", path],
        capture_output=True, text=True, timeout=30,
    )
    if r.returncode != 0 or not r.stdout.strip():
        raise ValueError(f"cannot probe {path}")
    d = json.loads(r.stdout)
    st = (d.get("streams") or [{}])[0]
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    if w <= 0 or h <= 0:
        raise ValueError(f"invalid video dimensions for {path}")
    num, _, den = str(st.get("r_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1)
    nb_raw = st.get("nb_frames")
    if nb_raw and str(nb_raw).isdigit():
        nb = int(nb_raw)
    else:
        dur = float((d.get("format") or {}).get("duration") or 0.0)
        if dur > 0:
            nb = max(1, int(round(dur * fps)))
        else:
            cp = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
                 "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", path],
                capture_output=True, text=True, timeout=60,
            )
            txt = (cp.stdout or "").strip().splitlines()[0].strip().strip(",") if (cp.returncode == 0 and cp.stdout.strip()) else "1"
            nb = max(1, int(txt)) if txt.isdigit() else 1
    return w, h, fps, max(1, nb)


def grab_batch(path, timestamps):
    """Single-pass decode of requested timestamps {round(t,3): uint8 RGB HxWx3}, exact-matching ffmpeg -ss."""
    w, h, fps, nb = _probe_video(path)
    t_to_idx = {}
    for t in timestamps:
        rt = round(float(t), 3)
        idx = 0 if nb <= 1 else min(nb - 1, max(0, math.ceil(rt * fps - 1e-6)))
        t_to_idx[rt] = idx
    uniq = sorted(set(t_to_idx.values()))
    if not uniq:
        return {}
    expr = "+".join(f"eq(n\\,{i})" for i in uniq)
    _nice = ["nice", "-n", "10"] if shutil.which("nice") else []
    cmd = [*_nice, "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-i", path, "-vf", f"select='{expr}'", "-vsync", "0", "-frames:v", str(len(uniq)), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=180)
    fsz = w * h * 3
    if r.returncode != 0 or len(r.stdout) < len(uniq) * fsz:
        # Fallback: single frame 0 if 1-frame stream had non-standard PTS, else fast -ss per frame
        if nb <= 1:
            r0 = subprocess.run([*_nice, "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-i", path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=180)
            if r0.returncode == 0 and len(r0.stdout) >= fsz:
                fr0 = np.frombuffer(r0.stdout[:fsz], np.uint8).reshape(h, w, 3)
                return {rt: fr0 for rt in t_to_idx}
        by_idx = {}
        for rt, idx in t_to_idx.items():
            if idx not in by_idx:
                r1 = subprocess.run([*_nice, "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-ss", f"{rt:.3f}", "-i", path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=180)
                if r1.returncode != 0 or len(r1.stdout) < fsz:
                    raise ValueError(f"cannot grab frame at {rt}s from {path}: {r1.stderr.decode(errors='replace')[:200]}")
                by_idx[idx] = np.frombuffer(r1.stdout[:fsz], np.uint8).reshape(h, w, 3)
        return {rt: by_idx[idx] for rt, idx in t_to_idx.items()}
    by_idx = {idx: np.frombuffer(r.stdout[k * fsz:(k + 1) * fsz], np.uint8).reshape(h, w, 3) for k, idx in enumerate(uniq)}
    return {rt: by_idx[idx] for rt, idx in t_to_idx.items()}


def grab(path, t, box):
    """RGB crop (h, w, 3) of the frame at t."""
    x, y, w, h = (int(round(box[k])) for k in ("x", "y", "w", "h"))
    r = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1", "-vf", f"crop={w}:{h}:{x}:{y},format=rgb24",
                        "-f", "rawvideo", "-"], capture_output=True, timeout=180)
    if r.returncode != 0 or len(r.stdout) < w * h * 3:
        raise ValueError(f"cannot grab the caption box at {t:.2f}s from {path}")
    return np.frombuffer(r.stdout[: w * h * 3], np.uint8).reshape(h, w, 3).astype(np.float64)


def luma(rgb):
    return 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]


def rel_lum(y8):
    v = y8 / 255.0
    return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4


PLATE_MIN_SHARE = 0.50    # one flat colour is at least this share of the changed pixels
PLATE_MIN_FILL = 0.35     # and fills at least this much of its own bounding box (bare text strokes fill about a third or less; a plate with text on it fills more, and two lines of different width leave empty corners)
PLATE_MIN_ENCLOSED = 0.85  # and the text lies inside the plate's box (a hard shadow or border may spill a little)
PLATE_TOL = 28            # a plate over a changing shot drifts this far in any channel (0.14 of the background's range)
PLATE_MIN_OTHERS = 64     # and there is something else (the text) on it


def crop_border_inset(arr, border_px):
    """Trim an outer border_px ring from every side when the crop is large enough to preserve interior text + plate."""
    b = int(border_px or 0)
    if b > 0 and arr.shape[0] > 2 * b + 4 and arr.shape[1] > 2 * b + 4:
        return arr[b:-b, b:-b]
    return arr


def _dominant_color_cluster(px: np.ndarray):
    """Find dominant flat-color cluster across overlapping 32-step bins so H.264 yuv420p #111111 never splits octants."""
    px_i = px.astype(np.int64)
    best_mask = None
    best_count = -1
    for shift in (0, 16):
        q = np.clip(px_i + shift, 0, 255) // 32
        key = q @ np.array([64, 8, 1])
        vals, counts = np.unique(key, return_counts=True)
        idx = int(counts.argmax())
        cnt = int(counts[idx])
        if cnt > best_count:
            best_count = cnt
            best_mask = key == vals[idx]
    return best_mask, best_count


def _opaque_plate_core(fin, changed):
    """Core opaque plate detector on an already border-trimmed array."""
    px = fin[changed]
    if len(px) <= PLATE_MIN_OTHERS:
        return None
    top_mask, top_count = _dominant_color_cluster(px)
    if top_count < 0.25 * len(px):
        return None
    # a translucent plate takes a little of the shot behind it, so it is a cluster around its modal colour, not one exact colour
    c0 = np.median(px[top_mask], axis=0)
    m = changed & (np.abs(fin - c0).max(axis=2) <= PLATE_TOL)
    if m.sum() < PLATE_MIN_SHARE * len(px) or len(px) - m.sum() <= PLATE_MIN_OTHERS:
        return None
    ys, xs = np.nonzero(m)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    if m.sum() < PLATE_MIN_FILL * (y1 - y0) * (x1 - x0):
        return None
    others = changed & ~m
    oy, ox = np.nonzero(others)
    enclosed = ((oy >= y0) & (oy < y1) & (ox >= x0) & (ox < x1))
    if float(enclosed.mean()) >= PLATE_MIN_ENCLOSED:
        return np.median(fin[m], axis=0)
    # Fallback for an unlabelled coloured border frame around the plate (up to 8 px thick):
    # if trimming <= 8 px perimeter around (y0..y1, x0..x1) removes the border pixels while leaving >= PLATE_MIN_OTHERS interior text pixels, accept the plate.
    for pad in range(1, 9):
        if y1 - y0 <= 2 * pad + 4 or x1 - x0 <= 2 * pad + 4:
            break
        iy0, iy1, ix0, ix1 = y0 + pad, y1 - pad, x0 + pad, x1 - pad
        inner_others = others[iy0:iy1, ix0:ix1]
        if int(inner_others.sum()) <= PLATE_MIN_OTHERS:
            continue
        inner_fin = fin[iy0:iy1, ix0:ix1]
        inner_m = m[iy0:iy1, ix0:ix1]
        if int(inner_m.sum()) >= PLATE_MIN_OTHERS:
            return np.median(inner_fin[inner_m], axis=0)
    return None


def opaque_plate(fin, changed, border_px=0):
    """RGB of an opaque caption plate or an outline (the dominant flat colour among the pixels the caption changed, with the text sitting on it), or None for a caption that is
    text only. The plate need not fill the box: it shrinks to its text."""
    b = int(border_px or 0)
    if b > 0:
        inner_fin = crop_border_inset(fin, b)
        inner_chg = crop_border_inset(changed, b)
        res = _opaque_plate_core(inner_fin, inner_chg)
        if res is not None:
            return res
    return _opaque_plate_core(fin, changed)


def plate_only(fin, changed):
    """True when the caption changed one solid rectangle of a single colour and nothing else: a plate with no visible text on it (text strokes never fill their box)."""
    px = fin[changed]
    if len(px) < 4 * PLATE_MIN_OTHERS:
        return False
    _, top_count = _dominant_color_cluster(px)
    if top_count < 0.98 * len(px):
        return False
    ys, xs = np.nonzero(changed)
    return bool(changed.sum() >= 0.9 * (ys.max() + 1 - ys.min()) * (xs.max() + 1 - xs.min()))


def _crop_box(frame_rgb, box):
    x, y, w, h = (int(round(box[k])) for k in ("x", "y", "w", "h"))
    fh, fw = frame_rgb.shape[:2]
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > fw or y + h > fh:
        raise ValueError(f"caption box {box} out of frame bounds {fw}x{fh}")
    return frame_rgb[y:y + h, x:x + w].astype(np.float64)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    clean = None
    image_mode = False
    if "--clean" in argv:
        i = argv.index("--clean"); clean = argv[i + 1]; argv = argv[:i] + argv[i + 2:]
    if "--clean-image" in argv:
        i = argv.index("--clean-image"); clean = argv[i + 1]; argv = argv[:i] + argv[i + 2:]; image_mode = True
    if "--image" in argv:
        i = argv.index("--image"); final = argv[i + 1]; argv = argv[:i] + argv[i + 2:]; image_mode = True
        if len(argv) != 1:
            print(__doc__); return 2
        caps = argv[0]
    else:
        if len(argv) != 2:
            print(__doc__); return 2
        final, caps = argv
    need = float(house_standards.get("captions.min_contrast_ratio"))
    lvl = int(house_standards.get("qa_thresholds.face_keepout_diff_level"))
    min_text_px = int(house_standards.get("qa_thresholds.face_keepout_diff_px_max"))
    try:
        with open(caps, encoding="utf-8") as fh:
            items = json.load(fh)
        items = items if isinstance(items, list) else items.get("captions", [])
        items = [c for c in items if "t0" in c and "t1" in c]
        if not items:
            raise ValueError("captions carry no t0/t1")
        if image_mode:
            from PIL import Image
            fin_im = np.asarray(Image.open(final).convert("RGB"), dtype=np.uint8)
            ref_im = np.asarray(Image.open(clean).convert("RGB"), dtype=np.uint8) if clean else None
            fin_cache = {round((float(c["t0"]) + float(c["t1"])) / 2, 3): fin_im for c in items}
            ref_cache = {round((float(c["t0"]) + float(c["t1"])) / 2, 3): ref_im for c in items} if ref_im is not None else {}
        else:
            times = [round((float(c["t0"]) + float(c["t1"])) / 2, 3) for c in items]
            fin_cache = grab_batch(final, times)
            ref_cache = grab_batch(clean, times) if clean else {}
        worst, bad, missing, rows = None, [], [], []
        for c in items:
            tm = round((float(c["t0"]) + float(c["t1"])) / 2, 3)
            fin = _crop_box(fin_cache[tm], c)
            if clean:
                ref = _crop_box(ref_cache[tm], c)
                changed = np.abs(fin - ref).max(axis=2) > lvl
                if int(changed.sum()) <= min_text_px:
                    missing.append({"id": c.get("id"), "changed_px": int(changed.sum())})
                    continue
                border_px = int(c.get("border_px", c.get("inset", 0)) or 0)
                plate_rgb = opaque_plate(fin, changed, border_px=border_px)
                if plate_rgb is not None:
                    # An opaque plate changes every pixel under it, so "what changed" is plate + text and the text-vs-plate contrast is what the viewer reads (Orchestrator round 11: the
                    # old measure took the plate for the text and the clean B-roll behind it for the plate, and failed a white-on-near-black caption at 1.3 over a mid-tone shot).
                    fin_eff = crop_border_inset(fin, border_px)
                    chg_eff = crop_border_inset(changed, border_px)
                    d = np.abs(fin_eff - plate_rgb).sum(axis=2)
                    text_mask = chg_eff & (d > 3 * lvl)
                    if int(text_mask.sum()) <= min_text_px:
                        missing.append({"id": c.get("id"), "changed_px": int(text_mask.sum()), "note": "plate only, no text pixels"})
                        continue
                    core = text_mask & (d >= np.percentile(d[text_mask], 60))
                    text_y = float(np.median(luma(fin_eff)[core]))
                    plate_y = float(luma(plate_rgb))
                elif plate_only(fin, changed):
                    missing.append({"id": c.get("id"), "changed_px": int(changed.sum()), "note": "plate only, no text pixels"})
                    continue
                else:
                    text_mask = changed
                    plate_mask = ~text_mask
                    plate_rgb = np.median(ref[plate_mask], axis=0) if plate_mask.any() else np.median(ref.reshape(-1, 3), axis=0)
                    d = np.abs(fin - plate_rgb).sum(axis=2)
                    tv = d[text_mask]
                    core = text_mask & (d >= np.percentile(tv, 60))
                    text_y = float(np.median(luma(fin)[core]))
                    plate_y = float(np.median(luma(ref)[plate_mask])) if plate_mask.any() else float(np.median(luma(ref)))
            else:
                px = luma(fin).ravel()
                plate_y = float(np.median(px)); lo, hi = np.percentile(px, [5, 95])
                text_y = hi if abs(hi - plate_y) >= abs(lo - plate_y) else lo
            a, b = sorted((rel_lum(plate_y), rel_lum(text_y)))
            ratio = (b + 0.05) / (a + 0.05)
            worst = ratio if worst is None else min(worst, ratio)
            rows.append({"id": c.get("id"), "ratio": round(ratio, 2)})
            if ratio < need:
                bad.append({"id": c.get("id"), "ratio": round(ratio, 2)})
    except (ValueError, OSError, KeyError) as e:
        print(json.dumps({"error": str(e)})); return 2
    print(json.dumps({"captions": len(items), "measured_on": "caption pixels vs the overlay-free render" if clean else "box percentiles (no CLEAN_RENDER)",
                      "min_ratio": None if worst is None else round(worst, 2), "need": need, "ratios": rows, "low": bad[:10],
                      "missing_captions": missing[:10]}))
    return 1 if bad or missing else 0


if __name__ == "__main__":
    sys.exit(main())
