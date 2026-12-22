#!/usr/bin/env python3
"""split_headroom.py ALPHA.mkv --panel Y0:Y1 --size WxH [--source-alpha PLATE_ALPHA.mkv] [--beats S0:S1,...]

Top/bottom split (house framing.split_headroom, owner rule): the presenter's FULL head and hair stay inside the TOP panel.
FAIL (exit 1) on any frame of a split beat where: headroom (panel top Y0 -> top of hair, alpha >= framing.split_headroom.alpha_thr)
is below panel_pct_min of the panel height; the head touches the left or right frame edge; the chin/neck is not above the
divider Y1; or the presenter is missing. Exit 3 = SOURCE_CROPPED_HAIR reshoot flag (only when nothing else fails): opaque alpha on the SOURCE plate's top edge (hair cut by
the camera) - a reshoot, not an edit fix. Without --source-alpha the FINAL alpha is still checked for a flat, wide head top (a cut
hairline; framing.split_headroom.flat_top_*), which FAILs (exit 1). Exit 2 = bad input (decode error, size mismatch, no frames). There is no
"never tighter than the source" waiver."""
import argparse, json, math, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402
import presenter_track as pt  # noqa: E402


_INTRO_LABELS = {"cold_open", "cold-open", "intro", "title", "hook"}


def in_beats(t, beats):
    return not beats or any(a <= t < b for a, b in beats)


def is_absent(t, absent_windows):
    return bool(absent_windows) and any(a <= t < b for a, b in absent_windows)


def _load_plan(path):
    with open(path, encoding="utf-8") as fh:
        txt = fh.read()
    if str(path).lower().endswith((".yaml", ".yml")):
        import yaml
        data = yaml.safe_load(txt)
    else:
        data = json.loads(txt)
    if not isinstance(data, dict):
        raise ValueError("plan must be a JSON/YAML object")
    return data


def _span_of(obj):
    if isinstance(obj, (list, tuple)) and len(obj) == 2:
        try:
            a, b = float(obj[0]), float(obj[1])
        except (TypeError, ValueError):
            return None
        return (a, b) if math.isfinite(a) and math.isfinite(b) and b > a else None
    if not isinstance(obj, dict):
        return None
    for k0, k1 in (("t0", "t1"), ("start_s", "end_s"), ("start", "end"), ("from_s", "to_s")):
        if k0 in obj and k1 in obj:
            try:
                a, b = float(obj[k0]), float(obj[k1])
            except (TypeError, ValueError):
                return None
            return (a, b) if math.isfinite(a) and math.isfinite(b) and b > a else None
    return None


def absent_windows_from_plan(plan):
    """Return sorted [t0, t1) intervals explicitly marked presenter-absent by design (cold open / intro / presenter_absent / voice: false intro)."""
    if not isinstance(plan, dict):
        return []
    wins = []
    co_s = plan.get("cold_open_s")
    if co_s is not None and not isinstance(co_s, bool):
        try:
            v = float(co_s)
            if math.isfinite(v) and v > 0.0:
                wins.append((0.0, v))
        except (TypeError, ValueError):
            pass
    co = plan.get("cold_open")
    if isinstance(co, (list, tuple)):
        for item in co:
            sp = _span_of(item)
            if sp is not None:
                wins.append(sp)
    elif isinstance(co, dict):
        sp = _span_of(co)
        if sp is not None:
            wins.append(sp)
    elif co is not None and not isinstance(co, bool):
        try:
            v = float(co)
            if math.isfinite(v) and v > 0.0:
                wins.append((0.0, v))
        except (TypeError, ValueError):
            pass
    pa = plan.get("presenter_absent")
    if isinstance(pa, dict):
        sp = _span_of(pa)
        if sp is not None:
            wins.append(sp)
    elif isinstance(pa, (list, tuple)):
        for item in pa:
            sp = _span_of(item)
            if sp is not None:
                wins.append(sp)
    timed_shots = []
    presenter_wins = []
    intro_candidates = []
    for key in ("shots", "segments"):
        raw = plan.get(key)
        if not isinstance(raw, list):
            continue
        for s in raw:
            if not isinstance(s, dict):
                continue
            sp = _span_of(s)
            if sp is None:
                continue
            lay = str(s.get("layout", "")).strip().lower()
            kind = str(s.get("kind", "")).strip().lower()
            role = str(s.get("role", "")).strip().lower()
            name = str(s.get("name", "")).strip().lower()
            is_presenter_shot = lay.startswith("split") or lay == "presenter"
            if is_presenter_shot and s.get("presenter_absent") is not True and s.get("presenter") is not False:
                presenter_wins.append(sp)
            if s.get("presenter_absent") is True or s.get("presenter") is False:
                wins.append(sp)
            elif not is_presenter_shot and (lay in ("cold_open", "cold-open") or kind in ("cold_open", "cold-open")):
                wins.append(sp)
            elif s.get("voice") is False and not is_presenter_shot and (
                lay in _INTRO_LABELS or kind in _INTRO_LABELS or role in _INTRO_LABELS or name in _INTRO_LABELS
            ):
                intro_candidates.append(sp)
            timed_shots.append((sp, s, lay))
    inferred_wins = list(intro_candidates)
    cursor = 0.0
    for (s0, s1), s, lay in sorted(timed_shots, key=lambda x: x[0][0]):
        if s0 > cursor + 1e-6:
            break
        is_presenter_shot = lay.startswith("split") or lay == "presenter"
        if s.get("voice") is False and not is_presenter_shot:
            inferred_wins.append((s0, s1))
            cursor = max(cursor, s1)
        elif s1 > cursor:
            break
    # Subtract any overlapping split/presenter beat intervals from inferred voice:false windows.
    for a, b in inferred_wins:
        segs = [(a, b)]
        for pa, pb in presenter_wins:
            next_segs = []
            for sa, sb in segs:
                if pb <= sa + 1e-9 or pa >= sb - 1e-9:
                    next_segs.append((sa, sb))
                else:
                    if pa > sa + 1e-9:
                        next_segs.append((sa, pa))
                    if pb < sb - 1e-9:
                        next_segs.append((pb, sb))
            segs = next_segs
        wins.extend(segs)
    if not wins:
        return []
    merged = []
    for a, b in sorted(wins):
        if merged and a <= merged[-1][1] + 1e-9:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def source_cropped(path, thr):
    for i, fr in enumerate(pt.frames(path)):
        if (fr[0] >= thr).any():
            return i
    return None


def flat_tops(path, thr, rows, ratio_max, keep):
    """Frames whose head top is flat and wide (hair cut before the edit), checked on the FINAL alpha itself. Head width = first width peak (skull).
    Caveat: a shallow cut (a few px) on a rounded head is not reliably caught here; SOURCE_ALPHA and the headroom minimum remain the primary checks."""
    import numpy as np
    out = []
    for i, fr in enumerate(pt.frames(path)):
        if not keep(i):
            continue
        m = fr >= thr
        ys = np.flatnonzero(m.any(axis=1))
        if ys.size == 0:
            continue
        top, widths = ys[0], m.sum(axis=1)
        # head width = the first width peak below the top (the skull), NOT the widest row within 40 % of the figure:
        # shoulders inside that window kept the ratio under the limit for deep cuts (Orchestrator round 9 P1-6)
        prof = widths[top:].astype(float)
        k = max(1, rows)
        sm = np.convolve(prof, np.ones(k) / k, mode="same") if prof.size >= k else prof
        peak = len(sm) - 1
        for j in range(1, len(sm)):
            narrowed = sm[j] < sm[j - 1] * 0.98
            # shoulders wider than the head start here: a jump AFTER the skull stopped widening (not the fast widening of a round crown)
            # compare across the smoothing window so a jump spread by smoothing still counts
            plateau = j - 1 - k >= 0 and sm[j - 1] <= sm[j - 1 - k] * 1.05
            ahead = sm[min(len(sm) - 1, j + k)]
            shoulder_jump = ahead > sm[j - 1] * 1.25 and plateau
            if (narrowed or shoulder_jump) and sm[j - 1] >= 0.5 * sm[:j].max():
                peak = j - 1; break
        widest = prof[: peak + 1].max()
        r = float(widths[top: top + rows].mean()) / float(widest) if widest else 0.0
        if r > ratio_max:
            out.append({"frame": i, "why": f"flat top edge (width ratio {r:.2f} > {ratio_max:g}): hair cut before the edit"})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("alpha"); ap.add_argument("--panel", required=True); ap.add_argument("--size", required=True)
    ap.add_argument("--source-alpha"); ap.add_argument("--beats", default="")
    ap.add_argument("--track-json", help="cached presenter_track.py --out JSON to avoid re-decoding ALPHA_VIDEO")
    ap.add_argument("--source-feasibility", help="optional source_feasibility.py report JSON for unzoomed inlim parity")
    ap.add_argument("--plan", help="optional plan JSON for --source-feasibility check")
    a = ap.parse_args(argv)
    thr = int(house_standards.get("framing.split_headroom.alpha_thr"))
    pct_min = float(house_standards.get("framing.headroom.split.min_pct_of_panel_h"))  # = split_headroom.panel_pct_min (4)
    y0, y1 = (int(v) for v in a.panel.split(":"))
    W, H = (int(v) for v in a.size.lower().split("x"))
    beats = [tuple(float(x) for x in s.split(":")) for s in a.beats.split(",") if s]
    plan_rep = None
    if a.plan:
        try:
            plan_rep = _load_plan(a.plan)
        except Exception as e:  # noqa: BLE001
            print(json.dumps({"error": f"plan: {e}"})); return 2
    absent_windows = absent_windows_from_plan(plan_rep)
    try:
        src_top = None
        if a.source_alpha:   # per frame: source-cut hair is a RESHOOT flag, not an edit FAIL (house framing.headroom.source_cropped_hair)
            src_top = [bool((fr[0] >= thr).any()) for fr in pt.frames(a.source_alpha)]
        if a.track_json:
            _, _, fps, boxes = pt.load_track_json(a.track_json, (W, H))
        else:
            _, _, fps = pt.probe(a.alpha)
            boxes = pt.track(a.alpha, (W, H), thr)
    except (pt.TrackError, ValueError) as e:
        print(json.dumps({"error": str(e)})); return 2
    if not boxes:
        print(json.dumps({"error": "no frames"})); return 2
    panel_h = y1 - y0; floor_px = pct_min / 100.0 * panel_h
    fails, mn, worst, cropped, excluded_absent = [], None, None, [], 0
    for i, b in enumerate(boxes):
        t = i / fps
        if not in_beats(t, beats):
            continue
        if is_absent(t, absent_windows):
            excluded_absent += 1
            continue
        if b is None:
            fails.append({"frame": i, "why": "presenter missing in a split beat"}); continue
        x, y, w, h = b; head = y - y0
        if mn is None or head < mn:
            mn, worst = head, i
        is_crop = bool(src_top is not None and i < len(src_top) and src_top[i])
        if is_crop:
            cropped.append(i)
        if head < floor_px and not is_crop:
            fails.append({"frame": i, "why": f"headroom {head}px < {pct_min:g}% of the panel ({floor_px:.0f}px)", "headroom_px": head, "min_px": round(floor_px, 1)})
        if x <= 0 or x + w >= W:
            fails.append({"frame": i, "why": "head touches the left/right frame edge"})
        if y + h >= y1:
            fails.append({"frame": i, "why": "chin/neck not above the divider"})
    rows = int(house_standards.get("framing.split_headroom.flat_top_rows")); rmax = float(house_standards.get("framing.split_headroom.flat_top_width_ratio_max"))
    try:
        flats = flat_tops(a.alpha, thr, rows, rmax, lambda i: in_beats(i / fps, beats) and not is_absent(i / fps, absent_windows))
    except pt.TrackError as e:
        print(json.dumps({"error": str(e)})); return 2
    if src_top is not None:
        flats = [f for f in flats if not (f["frame"] < len(src_top) and src_top[f["frame"]])]
    fails += flats
    rep = {"frames": len(boxes), "flat_top_frames": len(flats), "min_headroom_px": mn, "min_headroom_pct": None if mn is None else round(100.0 * mn / panel_h, 2),
           "worst_frame": worst, "fail_line_pct": pct_min, "failures": fails[:20], "failed_frames": len({f["frame"] for f in fails}),
           "excluded_absent_frames": excluded_absent, "presenter_absent_windows": [[round(x, 3), round(y, 3)] for x, y in absent_windows]}
    rep["source_checked"] = src_top is not None
    rep["source_cropped_frames"] = len(cropped); rep["source_cropped_sample"] = cropped[:20]
    if cropped:
        rep["reshoot_flag"] = "SOURCE_CROPPED_HAIR: hair cut by the camera on the source plate; reshoot with headroom (not an edit FAIL)"
    if src_top is None:
        rep["source_note"] = "SOURCE_ALPHA not given: source-cropped hair could not be checked"
    print(json.dumps(rep))
    if fails and a.source_feasibility:
        import input_limited as il
        sf_rep = json.load(open(a.source_feasibility, encoding="utf-8"))
        ok_il, why_il = il.decide("split_headroom", sf_rep, plan_rep, json.dumps(rep))
        if ok_il:
            print(f"WARN INPUT-LIMITED split_headroom: {why_il}", file=sys.stderr)
            return 4
    if fails or mn is None:
        return 1
    return 3 if cropped else 0


if __name__ == "__main__":
    sys.exit(main())
