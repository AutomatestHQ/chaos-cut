#!/usr/bin/env python3
"""sprite_motion_check.py PLAN.json [--overlays OVERLAYS.json --render FINAL.mp4 [--clean CLEAN.mp4]] [--brand-kit KIT.json]

Pixel presenter sprite rule (owner the owner 2026-12-12, house shorts_formula.sprite_motion), for every brand:
the sprite of the video's own presenter either pops in, holds ONE still pose and pops out (mode "pop"), or shows real
movement (mode "animated", >= animated.min_unique_frames distinct drawings). BANNED: alternating between 2 frames
(A-B-A-B) while on screen, because it looks bad.
Required or optional comes from the brand kit (plan.sprite.required, exported from assets.character.required, or
--brand-kit): retro requires pixel companion, Automatest and other projects treat the sprite as an optional add-on.

1. Plan check (PLAN.json exported by export_overlays.ts, key "sprite"):
   - required and no sprite appearance -> FAIL; optional and none -> pass.
   - a mode outside pop|animated, export problems (pop with more than one drawing, animated with too few distinct
     frames, cycle fps out of range, mixed modes) -> FAIL.
   - the per-video-frame drawing sequence alternates between exactly 2 drawings with >= returns_min returns -> FAIL.
   - a plan without the "sprite" block (exported before this rule) -> exit 2: re-export it.
2. Pixel check (--overlays + --render): the sprite boxes from OVERLAYS.json (kind sprite/mascot), merged when contiguous.
   Entrance and exit frames are skipped. Each frame is compared with the earlier ones, shift-tolerant within the bob
   (+-3 px), counting pixels that differ by more than pixel_tol. Runs of the same drawing are collapsed; exactly 2 distinct
   drawings with >= returns_min returns (A-B-A-B) -> FAIL. With --clean (overlay-free render) the difference
   FINAL vs CLEAN isolates the sprite from a moving background.
Exit 0 pass, 1 FAIL, 2 bad or missing input (never a silent pass)."""
import argparse, json, os, shutil, subprocess, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402


def runs_of(seq):
    runs = []
    for s in seq:
        if not runs or runs[-1] != s:
            runs.append(s)
    return runs


def returns(runs):
    """How often the sequence comes back to a drawing it had already left (A B A = 1, A B A B = 2)."""
    return sum(1 for i in range(2, len(runs)) if runs[i] == runs[i - 2])


def alternates_two(seq, uniq_banned, returns_min):
    runs = runs_of(seq)
    return len(set(runs)) == uniq_banned and returns(runs) >= returns_min, runs


def check_plan(plan, kit, sm):
    bad, notes = [], []
    sp = plan.get("sprite")
    if not isinstance(sp, dict):
        return None, ["plan has no 'sprite' block: re-export it with the current export_overlays.ts"]
    req = sp.get("required")
    if kit is not None:
        c = (kit.get("assets") or {}).get("character") or {}
        req = c["required"] if isinstance(c.get("required"), bool) else kit.get("style_pack") in sm["required_style_packs"]
    if not isinstance(req, bool):
        return None, ["sprite.required missing from the plan and no --brand-kit given"]
    apps = sp.get("appearances") or []
    who = sp.get("name") or sp.get("presenter") or "presenter sprite"
    if req and not apps:
        bad.append(f"no {who} appears, but the brand kit requires the sprite (style_pack {sp.get('style_pack')})")
    if not req and not apps:
        notes.append("no sprite: optional for this brand kit")
    ub, rmin = sm["banned_two_frame_alternation"]["unique_frames"], sm["banned_two_frame_alternation"]["returns_min"]
    for a in apps:
        tag = f"{a.get('id')} ({a.get('t0')}-{a.get('t1')} s, mode {a.get('mode')})"
        if a.get("mode") not in sm["modes"]:
            bad.append(f"{tag}: mode is not one of {'|'.join(sm['modes'])}")
        for p in a.get("problems") or []:
            bad.append(f"{tag}: {p}")
        seq = a.get("sequence") or []
        if not seq:
            bad.append(f"{tag}: empty frame sequence")
        alt, runs = alternates_two(seq, ub, rmin)
        if alt:
            bad.append(f"{tag}: 2-frame alternation {runs[:6]} is banned ({sm['banned_two_frame_alternation']['why']})")
        if a.get("mode") == "animated" and len(set(seq)) < sm["animated"]["min_unique_frames"]:
            bad.append(f"{tag}: animated with {len(set(seq))} distinct drawings < {sm['animated']['min_unique_frames']}")
        notes.append(f"{tag}: {len(set(seq))} distinct drawings, {len(runs_of(seq))} runs")
    return bad, notes


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate",
                          "-of", "json", path], capture_output=True, text=True, check=True, timeout=30).stdout
    s = json.loads(out)["streams"][0]
    n, d = s["r_frame_rate"].split("/")
    return int(s["width"]), int(s["height"]), float(n) / float(d or 1)


def read_frames(path, w, h):
    raw = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True, timeout=900).stdout
    a = np.frombuffer(raw, np.uint8)
    n = a.size // (w * h * 3)
    return a[: n * w * h * 3].reshape(n, h, w, 3).astype(np.int16)


def read_crop(path, x, y, cw, ch):
    """Decode only the sprite crop box to stay O(crop_area) in memory (avoids OOM on full 1080x1920 streams)."""
    raw = subprocess.run(
        [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-i", path, "-vf", f"crop={cw}:{ch}:{x}:{y}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True, timeout=900,
    ).stdout
    a = np.frombuffer(raw, np.uint8)
    n = a.size // (cw * ch * 3)
    return a[: n * cw * ch * 3].reshape(n, ch, cw, 3).astype(np.int16)


def differs(a, b, tol, shift, ma=None, mb=None, stop_below=None):
    """Changed-pixel count between two crops, tolerant to a small whole-sprite shift (bob)."""
    if shift < 0:
        raise ValueError(f"shift must be >= 0, got {shift}")
    best = None
    H, W = a.shape[:2]
    # Try (0, 0) first, then remaining shifts; stop immediately once a shift proves the crop matches (< stop_below).
    shifts = [(0, 0)] + [(dy, dx) for dy in range(-shift, shift + 1) for dx in range(-shift, shift + 1) if (dy, dx) != (0, 0)]
    for dy, dx in shifts:
        ya0, ya1 = max(0, dy), H + min(0, dy)
        xa0, xa1 = max(0, dx), W + min(0, dx)
        aa = a[ya0:ya1, xa0:xa1]
        bb = b[ya0 - dy:ya1 - dy, xa0 - dx:xa1 - dx]
        diff = (
            (np.abs(aa[..., 0] - bb[..., 0]) > tol)
            | (np.abs(aa[..., 1] - bb[..., 1]) > tol)
            | (np.abs(aa[..., 2] - bb[..., 2]) > tol)
        )
        if ma is not None and mb is not None:
            # Only count pixels where at least one frame differs from clean; avoids zero-fill holes when moving dark B-roll matches card bg.
            diff &= ma[ya0:ya1, xa0:xa1] | mb[ya0 - dy:ya1 - dy, xa0 - dx:xa1 - dx]
        c = int(diff.sum())
        if best is None or c < best:
            best = c
            if stop_below is not None and best < stop_below:
                return best
    return best


def check_pixels(render, overlays, clean, sm, fps_hint=None):
    bad, notes = [], []
    items = overlays if isinstance(overlays, list) else overlays.get("overlays")
    boxes = [o for o in (items or []) if o.get("kind") in ("sprite", "mascot")]
    if not boxes:
        notes.append("pixel check: no sprite boxes in OVERLAYS.json")
        return bad, notes
    w, h, fps = probe(render)
    ux0 = max(0, min(int(o["x"]) - 3 for o in boxes))
    uy0 = max(0, min(int(o["y"]) - 3 for o in boxes))
    ux1 = min(w, max(int(o["x"] + o["w"]) + 3 for o in boxes))
    uy1 = min(h, max(int(o["y"] + o["h"]) + 3 for o in boxes))
    cw, ch = max(1, ux1 - ux0), max(1, uy1 - uy0)
    fr = read_crop(render, ux0, uy0, cw, ch)
    cl = read_crop(clean, ux0, uy0, cw, ch) if clean else None
    b = sm["banned_two_frame_alternation"]
    max_reps = max(int(b["unique_frames"]) + 2, int(sm["animated"]["min_unique_frames"]) + 1)
    skip_in, skip_out = sm["pop"]["entrance_frames"], sm["pop"]["exit_frames"]
    # merge contiguous boxes (same place, touching in time)
    boxes.sort(key=lambda o: float(o["t0"]))
    groups = []
    for o in boxes:
        g = groups[-1] if groups else None
        if g and abs(float(o["t0"]) - float(g[-1]["t1"])) < 1.5 / fps and all(abs(float(o[k]) - float(g[-1][k])) < 1 for k in "xywh"):
            g.append(o)
        else:
            groups.append([o])
    for gi, g in enumerate(groups):
        o = g[0]
        x0 = max(0, int(o["x"]) - 3) - ux0
        y0 = max(0, int(o["y"]) - 3) - uy0
        x1 = min(w, int(o["x"] + o["w"]) + 3) - ux0
        y1 = min(h, int(o["y"] + o["h"]) + 3) - uy0
        f0, f1 = int(round(float(o["t0"]) * fps)), int(round(float(g[-1]["t1"]) * fps))
        f0s, f1s = f0 + skip_in, min(f1, len(fr)) - skip_out
        crops, masks = [], []
        for f in range(f0s, max(f0s, f1s)):
            c = fr[f, y0:y1, x0:x1]
            m = (np.abs(c - cl[f, y0:y1, x0:x1]).max(axis=2) > b["pixel_tol"]) if (cl is not None and f < len(cl)) else None
            crops.append(c); masks.append(m)
        labels, reps, rep_masks = [], [], []
        changed_min = b["changed_px_min"]
        tol = b["pixel_tol"]
        shift_px = b["shift_px"]
        for c, m in zip(crops, masks):
            # Keep deterministic index order (relation is non-transitive across tolerance balls).
            lab = next(
                (i for i, (rp, rm) in enumerate(zip(reps, rep_masks)) if differs(c, rp, tol, shift_px, m, rm, stop_below=changed_min) < changed_min),
                None,
            )
            if lab is None:
                if len(reps) < max_reps:
                    reps.append(c); rep_masks.append(m); lab = len(reps) - 1
                else:
                    # Keep scanning remaining frames (no early break); cap distinct rep labels at max_reps + 1 for alternation check.
                    lab = len(reps)
            labels.append(lab)
        runs = runs_of(labels)
        alt = len(set(labels)) == b["unique_frames"] and returns(runs) >= b["returns_min"]
        notes.append(f"pixel sprite{gi + 1} frames {f0}-{f1}: {len(set(labels))} distinct drawings, runs {runs[:8]}")
        if alt:
            bad.append(f"pixel sprite{gi + 1} ({o['t0']}-{g[-1]['t1']} s): rendered sprite alternates between 2 frames {runs[:6]} (banned: {b['why']})")
    return bad, notes


def _sprite_frame_stats(path):
    """Measure opaque mask, bbox, centroid, enclosed holes, disconnected islands, magenta fringe, and unique RGB count."""
    from collections import deque
    from PIL import Image

    arr = np.asarray(Image.open(path).convert("RGBA"), dtype=np.uint8)
    alpha = arr[..., 3]
    rgb = arr[..., :3]
    opaque = alpha >= 128
    h, w = opaque.shape
    if not opaque.any():
        return {"empty": True, "path": str(path)}

    ys, xs = np.nonzero(opaque)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    cx, cy = float(xs.mean()), float(ys.mean())

    # Connected opaque islands (4-connectivity via OpenCV when available, else BFS fallback)
    try:
        import cv2
        num_labels, _, comp_stats, _ = cv2.connectedComponentsWithStats(opaque.astype(np.uint8), connectivity=4)
        islands = sum(1 for i in range(1, num_labels) if comp_stats[i, cv2.CC_STAT_AREA] > 0)
    except Exception:  # noqa: BLE001
        visited = np.zeros_like(opaque, dtype=bool)
        islands = 0
        for sy, sx in zip(ys.tolist(), xs.tolist()):
            if visited[sy, sx]:
                continue
            islands += 1
            q = deque([(sy, sx)])
            visited[sy, sx] = True
            while q:
                py, px = q.popleft()
                for ny, nx in ((py - 1, px), (py + 1, px), (py, px - 1), (py, px + 1)):
                    if 0 <= ny < h and 0 <= nx < w and opaque[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        q.append((ny, nx))

    # Enclosed interior transparent holes (flood-fill exterior from image borders)
    trans = ~opaque
    ext = np.zeros_like(trans, dtype=bool)
    q = deque()
    for bx in range(w):
        if trans[0, bx] and not ext[0, bx]:
            ext[0, bx] = True; q.append((0, bx))
        if trans[h - 1, bx] and not ext[h - 1, bx]:
            ext[h - 1, bx] = True; q.append((h - 1, bx))
    for by in range(h):
        if trans[by, 0] and not ext[by, 0]:
            ext[by, 0] = True; q.append((by, 0))
        if trans[by, w - 1] and not ext[by, w - 1]:
            ext[by, w - 1] = True; q.append((by, w - 1))
    while q:
        py, px = q.popleft()
        for ny, nx in ((py - 1, px), (py + 1, px), (py, px - 1), (py, px + 1)):
            if 0 <= ny < h and 0 <= nx < w and trans[ny, nx] and not ext[ny, nx]:
                ext[ny, nx] = True
                q.append((ny, nx))
    holes_px = int((trans & ~ext).sum())

    # Boundary magenta chroma fringe (opaque pixels adjacent to exterior transparent pixels)
    adj_trans = np.zeros_like(opaque, dtype=bool)
    if h > 1:
        adj_trans[1:] |= trans[:-1]
        adj_trans[:-1] |= trans[1:]
    if w > 1:
        adj_trans[:, 1:] |= trans[:, :-1]
        adj_trans[:, :-1] |= trans[:, 1:]
    border_op = opaque & adj_trans
    r = rgb[..., 0].astype(np.int16)
    g = rgb[..., 1].astype(np.int16)
    b = rgb[..., 2].astype(np.int16)
    fringe_px = int((border_op & (r > 180) & (b > 180) & (g < 100) & (((r + b) // 2 - g) > 110)).sum())

    # Unique visible RGB color count
    vis_rgb = rgb[opaque]
    packed = (vis_rgb[:, 0].astype(np.uint32) << 16) | (vis_rgb[:, 1].astype(np.uint32) << 8) | vis_rgb[:, 2].astype(np.uint32)
    unique_colors = int(np.unique(packed).size)

    return {
        "empty": False,
        "path": str(path),
        "rgb": rgb,
        "opaque": opaque,
        "bbox": (x0, y0, x1, y1),
        "w": x1 - x0,
        "h": y1 - y0,
        "bottom": y1,
        "center": (cx, cy),
        "islands": islands,
        "holes_px": holes_px,
        "fringe_px": fringe_px,
        "unique_colors": unique_colors,
    }


def check_sprite_assets(
    asset_paths,
    *,
    iou_min=0.75,
    rgb_diff_max_pct=35.0,
    center_jump_max_px=12.0,
    bbox_delta_max_px=20,
    baseline_drift_max_px=2,
    fringe_max_px=0,
    palette_max=None,
):
    """Per-frame sprite cutout hygiene and consecutive-pair coherence check (#146)."""
    bad, notes = [], []
    if not asset_paths:
        return bad, notes
    if palette_max is None:
        palette_max = int(house_standards.get("ambient.retro_pixel.palette_max_colors"))
    stats = [_sprite_frame_stats(p) for p in asset_paths]
    valid = [s for s in stats if not s["empty"]]
    for s in stats:
        name = os.path.basename(s["path"])
        if s["empty"]:
            bad.append(f"sprite asset {name}: completely transparent/empty")
            continue
        if s["holes_px"] > 0:
            bad.append(f"sprite asset {name}: {s['holes_px']} enclosed transparent hole px")
        if s["islands"] > 1:
            bad.append(f"sprite asset {name}: {s['islands']} disconnected opaque islands (> 1)")
        if s["fringe_px"] > fringe_max_px:
            bad.append(f"sprite asset {name}: {s['fringe_px']} magenta chroma-fringe px (> {fringe_max_px})")
        if s["unique_colors"] > palette_max:
            bad.append(f"sprite asset {name}: {s['unique_colors']} unique RGB colors > palette_max ({palette_max})")
        notes.append(f"asset {name}: islands={s['islands']} holes={s['holes_px']} fringe={s['fringe_px']} colors={s['unique_colors']} bot={s['bottom']}")

    if len(valid) >= 2:
        bots = [s["bottom"] for s in valid]
        drift = max(bots) - min(bots)
        if drift > baseline_drift_max_px:
            bad.append(f"sprite baseline drift {drift}px > {baseline_drift_max_px}px (bottoms={bots})")
        for a, b in zip(valid, valid[1:]):
            na, nb = os.path.basename(a["path"]), os.path.basename(b["path"])
            if a["opaque"].shape != b["opaque"].shape:
                bad.append(f"sprite pair {na}->{nb}: canvas size mismatch {a['opaque'].shape} vs {b['opaque'].shape}")
                continue
            union = a["opaque"] | b["opaque"]
            u_sum = int(union.sum())
            iou = float((a["opaque"] & b["opaque"]).sum()) / float(max(1, u_sum))
            rgb_diff = np.abs(a["rgb"].astype(np.int16) - b["rgb"].astype(np.int16)).max(axis=2) > 24
            diff_pct = 100.0 * float((rgb_diff & union).sum()) / float(max(1, u_sum))
            dc = float(np.hypot(b["center"][0] - a["center"][0], b["center"][1] - a["center"][1]))
            dw, dh = abs(b["w"] - a["w"]), abs(b["h"] - a["h"])
            notes.append(f"pair {na}->{nb}: iou={iou:.3f} rgb_diff={diff_pct:.1f}% d_center={dc:.1f}px d_wh=({b['w']-a['w']:+d},{b['h']-a['h']:+d})")
            if iou < iou_min:
                bad.append(f"sprite pair {na}->{nb}: IoU {iou:.3f} < {iou_min:.2f}")
            if diff_pct > rgb_diff_max_pct:
                bad.append(f"sprite pair {na}->{nb}: RGB diff {diff_pct:.1f}% > {rgb_diff_max_pct:.1f}%")
            if dc > center_jump_max_px:
                bad.append(f"sprite pair {na}->{nb}: centroid jump {dc:.1f}px > {center_jump_max_px:.1f}px")
            if max(dw, dh) > bbox_delta_max_px:
                bad.append(f"sprite pair {na}->{nb}: bbox delta ({dw},{dh})px > {bbox_delta_max_px}px")
    return bad, notes


def _resolve_plan_asset_groups(plan, kit, public_dir):
    """Resolve animated sprite appearance frame PNG paths; return (groups, missing_errors)."""
    if not (kit and public_dir):
        return [], []
    sp = plan.get("sprite") or {}
    ch = (kit.get("assets") or {}).get("character") or {}
    cdir = ch.get("dir") or sp.get("dir")
    if not cdir:
        return [], []
    states = ch.get("states") or {}
    cycles = ch.get("cycles") or {}
    groups, missing = [], []
    for a in sp.get("appearances") or []:
        if a.get("mode") != "animated":
            continue
        paths = []
        for nm in a.get("drawings") or []:
            rel = cycles.get(nm) if isinstance(cycles.get(nm), str) else states.get(nm)
            if not rel:
                rel = nm
            p = os.path.join(public_dir, cdir, rel)
            if os.path.isfile(p):
                paths.append(p)
            else:
                missing.append(f"{a.get('id')}: missing animated sprite frame {p}")
        if paths:
            groups.append(paths)
    return groups, missing


def _plan_waiver_reason(plan: dict, check_id: str) -> str | None:
    """Return non-empty waiver reason when plan.waivers.<check_id>.reason is declared."""
    waivers = plan.get("waivers")
    if not isinstance(waivers, dict):
        return None
    entry = waivers.get(check_id)
    if not isinstance(entry, dict):
        return None
    reason = entry.get("reason")
    if isinstance(reason, str) and reason.strip():
        return reason.strip()
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("plan"); ap.add_argument("--overlays"); ap.add_argument("--render"); ap.add_argument("--clean")
    ap.add_argument("--brand-kit"); ap.add_argument("--public-dir"); ap.add_argument("--assets-dir")
    a = ap.parse_args(argv)
    try:
        sm = house_standards.get("shorts_formula.sprite_motion")
        with open(a.plan, encoding="utf-8") as fh:
            plan = json.load(fh)
        if a.brand_kit:
            with open(a.brand_kit, encoding="utf-8") as fh:
                kit = json.load(fh)
        else:
            kit = None
    except Exception as e:  # noqa: BLE001
        print(f"sprite_motion: bad input: {e}"); return 2
    bad, notes = check_plan(plan, kit, sm)
    if bad is None:
        print("sprite_motion: " + "; ".join(notes)); return 2
    if a.assets_dir:
        if not os.path.isdir(a.assets_dir):
            print(f"sprite_motion: --assets-dir is not a directory: {a.assets_dir}"); return 2
        try:
            pngs = sorted(os.path.join(a.assets_dir, fn) for fn in os.listdir(a.assets_dir) if fn.lower().endswith(".png"))
            if not pngs:
                print(f"sprite_motion: --assets-dir contains no PNG frames: {a.assets_dir}"); return 2
            ab, an = check_sprite_assets(pngs)
        except Exception as e:  # noqa: BLE001
            print(f"sprite_motion: asset check failed to run: {e}"); return 2
        bad += ab; notes += an
    if a.public_dir and kit:
        grps, missing = _resolve_plan_asset_groups(plan, kit, a.public_dir)
        bad += missing
        for grp in grps:
            try:
                ab, an = check_sprite_assets(grp)
            except Exception as e:  # noqa: BLE001
                print(f"sprite_motion: asset check failed to run: {e}"); return 2
            bad += ab; notes += an
    elif a.public_dir and not kit:
        waiver = _plan_waiver_reason(plan, "sprite_asset_check")
        if waiver:
            notes.append(f"WAIVED sprite_asset_check: {waiver}")
        else:
            bad.append(
                "sprite_asset_check: --public-dir given without --brand-kit "
                "(generate brand-kit.json or declare waivers.sprite_asset_check.reason in plan)"
            )
    if a.overlays or a.render:
        if not (a.overlays and a.render):
            print("sprite_motion: pixel check needs both --overlays and --render"); return 2
        try:
            with open(a.overlays, encoding="utf-8") as fh:
                ov_data = json.load(fh)
            pb, pn = check_pixels(a.render, ov_data, a.clean, sm)
        except Exception as e:  # noqa: BLE001
            print(f"sprite_motion: pixel check failed to run: {e}"); return 2
        bad += pb; notes += pn
    for n in notes:
        print("  " + n)
    for n in bad:
        print("FAIL " + n)
    print("sprite_motion: " + ("FAIL" if bad else "PASS"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
