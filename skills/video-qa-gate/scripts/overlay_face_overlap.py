#!/usr/bin/env python3
"""overlay_face_overlap.py OVERLAYS.json [--alpha ALPHA.mkv | --track-json TRACK | --alpha-image PNG | --header-only] [--render FINAL --clean CLEAN]

No overlay (graphics, callouts, sprite or mascot, captions) may overlap the presenter's face keep-out (house framing.face_keepout):
the head+hair box TRACKED PER FRAME from the presenter alpha in final-frame coordinates (presenter_track.py) plus margin_px.
1. Declared check: OVERLAYS.json is exported from the Remotion composition (export_overlays.ts), a NON-EMPTY list of
   {id, kind, x, y, w, h, t0, t1} (seconds, final timeline). Every item is checked against the keep-out of every frame in [t0, t1).
2. Pixel check (catches an overlay that is rendered but missing from the JSON): FINAL vs an overlay-free CLEAN render of the same
   composition (props {"overlays": false}); pixels whose colour (max difference over R, G, B) differs by more than qa_thresholds.face_keepout_diff_level inside
   the keep-out must not exceed qa_thresholds.face_keepout_diff_px_max on any frame.
3. Header-chrome check (`header_chrome_collisions`, runnable standalone via `--header-only` for presenter-free UI walkthroughs):
   forbids synthetic `camera_notch`/`phone_notch`/`notch_dot` overlays overlapping `top_app_bar`/`app_header`, and forbids
   redundant `corner_badge`/`chapter_badge` overlays overlapping `top_app_bar`/`app_header` (flagging active `chapter_rail`).
   Kind names accept snake_case, kebab-case, or CamelCase/PascalCase (e.g. `TopAppBar`, `cameraNotch`).
Exit 0 pass, 1 overlap, 2 bad or missing input (never a silent pass)."""
import argparse, json, os, re, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402
import presenter_track as pt  # noqa: E402


def overlap(a, b):
    ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return ix * iy


def load_items(path):
    data = json.load(open(path, encoding="utf-8"))
    items = data if isinstance(data, list) else data.get("overlays")
    if not isinstance(items, list) or not items:
        raise ValueError("overlays list is missing or empty (export it from the composition; an empty list is never a pass)")
    out = []
    for it in items:
        b = it.get("box", it)
        box = tuple(float(b[k]) for k in ("x", "y", "w", "h"))
        if box[2] <= 0 or box[3] <= 0:
            raise ValueError(f"overlay {it.get('id')} has a non-positive size {box[2]}x{box[3]}")
        t0, t1 = float(it.get("t0", 0.0)), float(it.get("t1", 1e9))
        if t1 <= t0:
            raise ValueError(f"overlay {it.get('id')} has t1 <= t0")
        out.append((it.get("id"), it.get("kind"), box, t0, t1))
    return out


def declared(items, kos, fps):
    worst, bad = 0.0, []
    for i, ko in enumerate(kos):
        if ko is None:
            continue
        t = i / fps
        for oid, kind, box, t0, t1 in items:
            if t0 <= t < t1:
                a = overlap(box, ko)
                if a > 0:
                    bad.append({"id": oid, "kind": kind, "frame": i, "overlap_px2": a})
                worst = max(worst, a)
    return worst, bad


NOTCH_KINDS = frozenset({"camera_notch", "phone_notch", "notch_dot"})
HEADER_KINDS = frozenset({"top_app_bar", "app_header"})
BADGE_KINDS = frozenset({"corner_badge", "chapter_badge"})
RAIL_KINDS = frozenset({"chapter_rail", "top_chapter_rail"})


def _norm_kind(kind):
    raw = str(kind or "").strip()
    if not raw:
        return ""
    # Normalize CamelCase / PascalCase / kebab-case / spaces to lowercase snake_case.
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", raw)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s)
    return re.sub(r"[\s-]+", "_", s).lower()


def header_chrome_collisions(items):
    """Forbid synthetic camera-notch dots over Android TopAppBar/app headers and redundant corner badges over live headers."""
    bad = []
    normed = [(ia, _norm_kind(ka), ba, a0, a1) for ia, ka, ba, a0, a1 in items]
    for ia, ka, ba, a0, a1 in normed:
        if ka in NOTCH_KINDS:
            for ib, kb, bb, b0, b1 in normed:
                if ib == ia or kb not in HEADER_KINDS or min(a1, b1) <= max(a0, b0):
                    continue
                area = overlap(ba, bb)
                if area > 0:
                    bad.append({"rule": "notch_over_app_header", "offender": ia, "covers": ib, "kind": kb, "overlap_px2": area})
        elif ka in BADGE_KINDS:
            for ib, kb, bb, b0, b1 in normed:
                if ib == ia or kb not in HEADER_KINDS:
                    continue
                inter_start = max(a0, b0)
                inter_end = min(a1, b1)
                if inter_end <= inter_start:
                    continue
                area = overlap(ba, bb)
                if area > 0:
                    has_rail = any(
                        kr in RAIL_KINDS and min(inter_end, r1) > max(inter_start, r0)
                        for _ir, kr, _br, r0, r1 in normed
                    )
                    bad.append({
                        "rule": "redundant_badge_over_header" if has_rail else "badge_over_app_header",
                        "offender": ia,
                        "covers": ib,
                        "kind": kb,
                        "chapter_rail_active": has_rail,
                        "overlap_px2": area,
                    })
    return bad


def collisions(items):
    """The sprite/mascot must not cover a banner, callout or caption while both are visible (agy P0-6)."""
    bad = []
    for _i, (ia, ka, ba, a0, a1) in enumerate(items):
        if ka not in ("sprite", "mascot"):
            continue
        for ib, kb, bb, b0, b1 in items:
            if ib == ia or kb in ("sprite", "mascot") or min(a1, b1) <= max(a0, b0):
                continue
            if overlap(ba, bb) > 0:
                bad.append({"sprite": ia, "covers": ib, "kind": kb})
    return bad


def rgb_frames(path, size):
    """Yield HxWx3 uint8 RGB frames (colour, so a red overlay on a grey head is seen even when luma barely changes)."""
    import shutil, subprocess
    w, h, _ = pt.probe(path)
    if (w, h) != tuple(size):
        raise pt.TrackError(f"size mismatch: {path} is {w}x{h}, expected {size[0]}x{size[1]}")
    p = subprocess.Popen([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "3", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    n = w * h * 3
    try:
        while True:
            b = p.stdout.read(n)
            if not b:
                break
            if len(b) < n:
                raise pt.TrackError(f"truncated frame in {path}")
            yield np.frombuffer(b, np.uint8).reshape(h, w, 3)
    finally:
        p.stdout.close(); err = p.stderr.read().decode(errors="replace"); p.stderr.close(); rc = p.wait()
    if rc != 0:
        raise pt.TrackError(f"ffmpeg decode error ({rc}) on {path}: {err.strip()[:300]}")


def _opened_mask_count(raw):
    if raw.shape[0] >= 2 and raw.shape[1] >= 2:
        e = raw[:-1, :-1] & raw[:-1, 1:] & raw[1:, :-1] & raw[1:, 1:]
        opened = np.zeros_like(raw)
        opened[:-1, :-1] |= e; opened[:-1, 1:] |= e; opened[1:, :-1] |= e; opened[1:, 1:] |= e
        return int(opened.sum())
    return int(raw.sum())


def _pixel_pair_diff(a, b, ko, diff_level=None):
    lvl = int(house_standards.get("qa_thresholds.face_keepout_diff_level")) if diff_level is None else int(diff_level)
    x, y, w, h = (int(round(v)) for v in ko)
    raw = np.abs(a[y:y + h, x:x + w].astype(np.int16) - b[y:y + h, x:x + w].astype(np.int16)).max(axis=2) > lvl
    return _opened_mask_count(raw)


def parse_box_arg(raw):
    """Parse 'x,y,w,h' string into integer box tuple (x, y, w, h)."""
    parts = [p.strip() for p in str(raw or "").split(",")]
    if len(parts) != 4:
        raise ValueError(f"--header-box must be 'x,y,w,h', got {raw!r}")
    vals = []
    for p in parts:
        fv = float(p)
        if not np.isfinite(fv):
            raise ValueError(f"--header-box contains non-finite value: {raw!r}")
        vals.append(int(round(fv)))
    x, y, w, h = vals
    if x < 0 or y < 0 or w <= 0 or h <= 0:
        raise ValueError(f"--header-box must have x,y >= 0 and w,h > 0, got {vals}")
    return (x, y, w, h)


def _validate_header_box(header_box, shape):
    x, y, w, h = (int(round(float(v))) for v in header_box)
    H, W = shape[:2]
    if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > W or y + h > H:
        raise ValueError(f"header_box {(x, y, w, h)} out of bounds for image {W}x{H}")
    return (x, y, w, h)


def check_header_frame_overlap(rendered_png, clean_header_png, header_box, *, diff_level=None, diff_px_max=None):
    """Compare rendered PNG vs clean reference PNG inside header_box; fail closed on pixel intrusions."""
    from PIL import Image
    rim = np.asarray(Image.open(rendered_png).convert("RGB"), dtype=np.uint8)
    cim = np.asarray(Image.open(clean_header_png).convert("RGB"), dtype=np.uint8)
    if rim.shape[:2] != cim.shape[:2]:
        raise pt.TrackError(f"header image size mismatch: {rim.shape[1]}x{rim.shape[0]} vs {cim.shape[1]}x{cim.shape[0]}")
    box = _validate_header_box(header_box, rim.shape)
    lvl = int(house_standards.get("qa_thresholds.face_keepout_diff_level")) if diff_level is None else int(diff_level)
    limit = int(house_standards.get("qa_thresholds.face_keepout_diff_px_max")) if diff_px_max is None else int(diff_px_max)
    diff_px = _pixel_pair_diff(rim, cim, box, diff_level=lvl)
    if diff_px > limit:
        return [{
            "kind": "header_pixel_intrusion",
            "rule": "header_pixel_overlap",
            "header_box": list(box),
            "diff_px": diff_px,
            "diff_level": lvl,
            "limit_px": limit,
        }]
    return []


def detect_header_chrome_intrusion(rendered_png, header_box, *, clean_header_png=None, diff_level=None, diff_px_max=None):
    """Detect rendered-frame intrusions painted over live app header pixels.

    Differential mode (when `clean_header_png` is supplied) is REQUIRED for non-uniform live headers
    containing real title text or icons. Single-image mode (no clean reference) is strictly for
    uniform-background headers and scans the full `[0, w) x [0, h)` region with zero blind spots.
    """
    if clean_header_png is not None:
        return check_header_frame_overlap(
            rendered_png,
            clean_header_png,
            header_box,
            diff_level=diff_level,
            diff_px_max=diff_px_max,
        )
    from PIL import Image
    rim = np.asarray(Image.open(rendered_png).convert("RGB"), dtype=np.uint8)
    x, y, w, h = _validate_header_box(header_box, rim.shape)
    roi = rim[y:y + h, x:x + w].astype(np.int32)
    bg_rgb = np.median(roi.reshape(-1, 3), axis=0)
    bg_luma = int((bg_rgb[0] * 299 + bg_rgb[1] * 587 + bg_rgb[2] * 114) // 1000)
    dark_lvl = int(house_standards.get("qa_thresholds.face_keepout_diff_level")) if diff_level is None else int(diff_level)
    limit = int(house_standards.get("qa_thresholds.face_keepout_diff_px_max")) if diff_px_max is None else int(diff_px_max)
    roi_luma = (roi[:, :, 0] * 299 + roi[:, :, 1] * 587 + roi[:, :, 2] * 114) // 1000

    findings = []

    # Full header scan [0, w) x [0, h) with adaptive dark-notch and symmetric luma/chroma thresholds (zero blind spots).
    dark_thr = min(dark_lvl * 2.0, max(12.0, bg_luma * 0.55))
    sym_thr = dark_lvl * 1.5
    full_mask = (
        ((bg_luma - roi_luma) > dark_thr)
        | (np.abs(roi_luma - bg_luma) > sym_thr)
        | (np.abs(roi - bg_rgb).max(axis=2) > sym_thr)
    )

    cx0 = int(w * 0.35)
    cx1 = max(cx0 + 1, int(w * 0.65))
    cy1 = max(2, int(h * 0.65))
    top_center_zone = np.zeros_like(full_mask, dtype=bool)
    top_center_zone[:cy1, cx0:cx1] = True

    notch_px = _opened_mask_count(full_mask & top_center_zone)
    if notch_px > limit:
        findings.append({
            "kind": "header_pixel_intrusion",
            "rule": "notch_pixel_over_app_header",
            "header_box": [x, y, w, h],
            "diff_px": notch_px,
            "bg_luma": bg_luma,
            "limit_px": limit,
        })

    other_px = _opened_mask_count(full_mask & ~top_center_zone)
    if other_px > limit:
        findings.append({
            "kind": "header_pixel_intrusion",
            "rule": "badge_pixel_over_app_header",
            "header_box": [x, y, w, h],
            "diff_px": other_px,
            "bg_luma": bg_luma,
            "limit_px": limit,
        })

    # Very dark headers (bg_luma < 18) cannot reliably distinguish a pure-black notch without a clean reference.
    if bg_luma < 18:
        findings.append({
            "kind": "header_clean_reference_required",
            "rule": "header_clean_reference_required",
            "header_box": [x, y, w, h],
            "bg_luma": bg_luma,
            "message": "Dark header (bg_luma < 18) cannot distinguish pure-black notch dots in single-image mode; pass --header-clean-image.",
        })

    return findings


def pixel(render, clean, kos, size):
    worst, bad, n = 0, [], 0
    for i, (a, b) in enumerate(zip(rgb_frames(render, size), rgb_frames(clean, size))):
        n += 1
        ko = kos[i] if i < len(kos) else None
        if ko is None:
            continue
        d = _pixel_pair_diff(a, b, ko)
        if d > worst:
            worst = d
        if d > int(house_standards.get("qa_thresholds.face_keepout_diff_px_max")):
            bad.append({"frame": i, "diff_px": d})
    if n == 0:
        raise pt.TrackError("no frames compared")
    return worst, bad[:20]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("overlays"); ap.add_argument("--alpha"); ap.add_argument("--render"); ap.add_argument("--clean")
    ap.add_argument("--track-json", help="cached presenter_track.py --out JSON to avoid re-decoding ALPHA_VIDEO")
    ap.add_argument("--alpha-image"); ap.add_argument("--image"); ap.add_argument("--clean-image")
    ap.add_argument("--header-image", help="rendered frame PNG to check for pixel intrusions inside --header-box")
    ap.add_argument("--header-clean-image", help="clean reference frame PNG without overlays for --header-image diff")
    ap.add_argument("--header-box", help="live app header box as x,y,w,h for pixel-level header overlap check")
    ap.add_argument("--header-only", action="store_true", help="Check declared overlay & live-UI header-chrome collisions without a presenter alpha")
    a = ap.parse_args(argv)
    try:
        items = load_items(a.overlays)
        col = collisions(items)
        hcol = header_chrome_collisions(items)
        hpix = None
        if a.header_image or a.header_clean_image or a.header_box:
            if not (a.header_image and a.header_box):
                raise ValueError("--header-image and --header-box are required together for header pixel checks")
            hbox = parse_box_arg(a.header_box)
            hpix = detect_header_chrome_intrusion(
                a.header_image,
                hbox,
                clean_header_png=a.header_clean_image,
            )
        if a.header_only:
            rep = {
                "overlay_collisions": col,
                "header_chrome_collisions": hcol,
                "max_overlap_px2": 0.0,
                "limit_px2": float(house_standards.get("qa_thresholds.face_keepout_overlap_px_max")),
                "offenders": [],
            }
            if hpix is not None:
                rep["header_pixel_intrusions"] = hpix
            print(json.dumps(rep))
            return 0 if not col and not hcol and not (hpix or []) else 1
        if a.alpha_image:
            from PIL import Image
            aim = np.asarray(Image.open(a.alpha_image).convert("L"), dtype=np.uint8)
            H, W = aim.shape[:2]
            fps = 30.0
            thr = int(house_standards.get("framing.face_keepout.alpha_thr"))
            kos = [pt.keepout(pt.head_box(aim, thr), W, H)]
        elif a.track_json:
            W, H, fps, boxes = pt.load_track_json(a.track_json)
            kos = [pt.keepout(b, W, H) for b in boxes]
        elif a.alpha:
            W, H, fps = pt.probe(a.alpha)
            kos = [pt.keepout(b, W, H) for b in pt.track(a.alpha)]
        else:
            raise ValueError("give --alpha, --track-json, --alpha-image, or --header-only")
        if not any(kos):
            raise ValueError("no presenter found in the alpha on any frame")
        worst, bad = declared(items, kos, fps)
        rep = {
            "overlay_collisions": col,
            "header_chrome_collisions": hcol,
            "max_overlap_px2": worst,
            "limit_px2": float(house_standards.get("qa_thresholds.face_keepout_overlap_px_max")),
            "offenders": bad[:20],
        }
        if hpix is not None:
            rep["header_pixel_intrusions"] = hpix
        if a.image or a.clean_image:
            if not (a.image and a.clean_image):
                raise ValueError("--image and --clean-image go together")
            from PIL import Image
            rim = np.asarray(Image.open(a.image).convert("RGB"), dtype=np.uint8)
            cim = np.asarray(Image.open(a.clean_image).convert("RGB"), dtype=np.uint8)
            if rim.shape[:2] != (H, W) or cim.shape[:2] != (H, W):
                raise pt.TrackError("image size mismatch")
            d = _pixel_pair_diff(rim, cim, kos[0]) if kos[0] is not None else 0
            pbad = [{"frame": 0, "diff_px": d}] if d > int(house_standards.get("qa_thresholds.face_keepout_diff_px_max")) else []
            rep.update({"pixel_diff_max_px": d, "pixel_offenders": pbad})
        elif a.render or a.clean:
            if not (a.render and a.clean):
                raise ValueError("--render and --clean go together")
            pw, pbad = pixel(a.render, a.clean, kos, (W, H))
            rep.update({"pixel_diff_max_px": pw, "pixel_offenders": pbad})
    except (ValueError, KeyError, OSError, pt.TrackError) as exc:
        print(f"error: {exc}", file=sys.stderr); return 2
    print(json.dumps(rep))
    return 0 if worst <= rep["limit_px2"] and not rep.get("pixel_offenders") and not rep["overlay_collisions"] and not rep["header_chrome_collisions"] and not (hpix or []) else 1


if __name__ == "__main__":
    sys.exit(main())
