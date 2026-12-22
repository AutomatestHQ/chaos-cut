#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""motion_density_check.py PLAN.json --overlays OVERLAYS.json [--brand-kit KIT.json] [--profile short|generic]

Pure-JSON pre-render motion-density, safe-zone, caption-collision, and SFX dead-zone gate (#145).
Runs in < 0.1 s (zero FFmpeg/Chromium). Reads thresholds from shared/house-standards.json:
  - retention.dead_stretch_max_s (max bare presenter stretch without a non-caption motion beat)
  - retention.card_every_s[1] (max average interval between motion beats on >= 20 s Shorts)
  - retention.speaker_only_max_s (max SFX dead zone between merged hits on >= 20 s Shorts)
  - safe_zones_1080x1920 (non-caption overlay safe bounds)
  - sfx_mix.merge_within_ms, sfx_mix.hits_per_min_max
For >= 30 s omg-retro-8bit Shorts, requires >= 3 distinct non-caption overlay kinds.
Exit: 0 pass, 1 fail, 2 bad input."""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402

MOTION_KINDS = {"callout", "prop_pop", "stat_badge", "timeline_card", "divider", "cta", "stamp"}


def _merge_intervals(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not spans:
        return []
    ordered = sorted((min(a, b), max(a, b)) for a, b in spans if b > a)
    out = [ordered[0]]
    for a, b in ordered[1:]:
        pa, pb = out[-1]
        if a <= pb + 1e-6:
            out[-1] = (pa, max(pb, b))
        else:
            out.append((a, b))
    return out


def _boxes_overlap(a: dict, b: dict) -> bool:
    ax0, ay0, ax1, ay1 = float(a["x"]), float(a["y"]), float(a["x"]) + float(a["w"]), float(a["y"]) + float(a["h"])
    bx0, by0, bx1, by1 = float(b["x"]), float(b["y"]), float(b["x"]) + float(b["w"]), float(b["y"]) + float(b["h"])
    return (min(ax1, bx1) - max(ax0, bx0) > 1.0) and (min(ay1, by1) - max(ay0, by0) > 1.0)


def _finite_float(val, label: str) -> float:
    import math
    if isinstance(val, bool):
        raise ValueError(f"{label} must be numeric, not bool")
    f = float(val)
    if not math.isfinite(f):
        raise ValueError(f"{label} must be finite")
    return f


def _merge_sfx_times(sfx: list[dict], merge_s: float) -> list[float]:
    valid: list[float] = []
    for item in sfx:
        if not isinstance(item, dict) or "t" not in item:
            raise ValueError(f"malformed SFX entry: {item!r}")
        valid.append(_finite_float(item["t"], "sfx.t"))
    times: list[float] = []
    for t in sorted(valid):
        if not times or t - times[-1] > merge_s + 1e-9:
            times.append(t)
    return times


def check_motion_density(plan: dict, overlays: list[dict], *, brand_kit: dict | None = None, profile: str = "short") -> tuple[list[str], dict]:
    fails: list[str] = []
    dur = 0.0 if plan.get("duration_s") is None else _finite_float(plan["duration_s"], "duration_s")
    cold = 0.0 if plan.get("cold_open_s") is None else _finite_float(plan["cold_open_s"], "cold_open_s")
    last_cap = dur if plan.get("last_caption_t1") is None else _finite_float(plan["last_caption_t1"], "last_caption_t1")
    dead_max = float(house_standards.get("retention.dead_stretch_max_s"))
    card_every_max = float(house_standards.get("retention.card_every_s")[1])
    sfx_gap_max = float(house_standards.get("retention.speaker_only_max_s"))
    z = house_standards.get("safe_zones_1080x1920")
    W = int((brand_kit or {}).get("video", {}).get("width") or house_standards.get("delivery.short_width"))
    H = int((brand_kit or {}).get("video", {}).get("height") or house_standards.get("delivery.short_height"))
    sx, sy = W / 1080.0, H / 1920.0
    safe_l, safe_r = float(z.get("left", 0)) * sx, W - float(z["right"]) * sx
    safe_t, safe_b = float(z["top"]) * sy, H - float(z["bottom"]) * sy
    merge_s = float(house_standards.get("sfx_mix.merge_within_ms")) / 1000.0
    hits_cap = float(house_standards.get("sfx_mix.hits_per_min_max"))

    caps = []
    non_caps = []
    for o in overlays:
        if not isinstance(o, dict) or not all(k in o for k in ("x", "y", "w", "h", "t0", "t1")):
            fails.append(f"malformed overlay missing box/time: {o.get('id') if isinstance(o, dict) else o!r}")
            continue
        try:
            for k in ("x", "y", "w", "h", "t0", "t1"):
                _finite_float(o[k], k)
        except (TypeError, ValueError):
            fails.append(f"malformed overlay non-numeric box/time: {o.get('id')}")
            continue
        (caps if o.get("kind") == "caption" else non_caps).append(o)

    motion_ov = [o for o in non_caps if o.get("kind") in MOTION_KINDS]
    distinct_kinds = sorted({str(o.get("kind")) for o in non_caps if o.get("kind")})

    # 1. Safe-zone bounds on all non-caption overlays
    for o in non_caps:
        x, y, w, h = float(o["x"]), float(o["y"]), float(o["w"]), float(o["h"])
        if x < safe_l - 0.5 or x + w > safe_r + 0.5 or y < safe_t - 0.5 or y + h > safe_b + 0.5:
            fails.append(f"overlay {o.get('id')} ({o.get('kind')}) outside safe zones: x={x:g}..{x+w:g} y={y:g}..{y+h:g} (safe x={safe_l:g}..{safe_r:g} y={safe_t:g}..{safe_b:g})")

    # 2. Non-caption overlay vs caption collision
    for o in non_caps:
        if o.get("kind") == "sprite":
            continue
        ot0, ot1 = float(o["t0"]), float(o["t1"])
        for c in caps:
            ct0, ct1 = float(c["t0"]), float(c["t1"])
            if min(ot1, ct1) - max(ot0, ct0) > 0.05 and _boxes_overlap(o, c):
                fails.append(f"overlay {o.get('id')} ({o.get('kind')}) collides with {c.get('id')} at {max(ot0, ct0):.2f}-{min(ot1, ct1):.2f}s")
                break

    # 3. Bare presenter stretches (presenter shots with zero motion overlay coverage)
    motion_spans = _merge_intervals([(float(o["t0"]), float(o["t1"])) for o in motion_ov])
    max_bare = 0.0
    for s in plan.get("presenter") or []:
        if not isinstance(s, dict) or "t0" not in s or "t1" not in s:
            raise ValueError(f"malformed presenter span: {s!r}")
        st0, st1 = _finite_float(s["t0"], "presenter.t0"), _finite_float(s["t1"], "presenter.t1")
        if st1 <= st0:
            continue
        cur = st0
        for ma, mb in motion_spans:
            if mb <= cur:
                continue
            if ma >= st1:
                break
            if ma > cur:
                max_bare = max(max_bare, ma - cur)
            cur = max(cur, mb)
        if st1 > cur:
            max_bare = max(max_bare, st1 - cur)

    if profile == "short" and dur >= 15.0 and max_bare > dead_max + 1e-6:
        fails.append(f"bare presenter stretch {max_bare:.2f}s > retention.dead_stretch_max_s ({dead_max:g}s)")

    # 4. Distinct non-caption overlay kinds for >= 30 s omg-retro-8bit Shorts
    style_pack = (brand_kit or {}).get("style_pack") or (plan.get("sprite") or {}).get("style_pack")
    if profile == "short" and dur >= 30.0 and style_pack == "omg-retro-8bit" and len(distinct_kinds) < 3:
        fails.append(f"only {len(distinct_kinds)} distinct non-caption overlay kinds {distinct_kinds} (< 3 required for >=30s omg-retro-8bit Short)")

    # 5. Card cadence on >= 20 s Shorts
    speech_span = max(0.0, last_cap - cold)
    avg_card_gap = (speech_span / len(motion_ov)) if motion_ov else speech_span
    if profile == "short" and dur >= 20.0 and avg_card_gap > card_every_max + 1e-6:
        fails.append(f"average motion-beat spacing {avg_card_gap:.2f}s > retention.card_every_s max ({card_every_max:g}s)")

    # 6. SFX dead-zone gap while respecting sfx_mix.hits_per_min_max
    sfx_times = _merge_sfx_times(plan.get("sfx") or [], merge_s)
    sfx_rate = (len(sfx_times) * 60.0 / dur) if dur > 0 else 0.0
    max_sfx_gap = 0.0
    if sfx_times:
        anchors = [0.0, *sfx_times, max(dur, sfx_times[-1])]
        max_sfx_gap = max(b - a for a, b in zip(anchors, anchors[1:]))
    elif dur > 0:
        max_sfx_gap = dur
    if profile == "short" and dur >= 20.0 and max_sfx_gap > sfx_gap_max + 1e-6:
        fails.append(f"SFX dead zone {max_sfx_gap:.2f}s > retention.speaker_only_max_s ({sfx_gap_max:g}s) (rate {sfx_rate:.1f}/{hits_cap:g} hits/min)")
    if sfx_rate > hits_cap + 1e-6:
        fails.append(f"SFX rate {sfx_rate:.1f}/min > sfx_mix.hits_per_min_max ({hits_cap:g}/min)")

    stats = {
        "duration_s": round(dur, 3),
        "distinct_non_caption_kinds": distinct_kinds,
        "motion_beat_count": len(motion_ov),
        "max_bare_presenter_s": round(max_bare, 3),
        "avg_card_gap_s": round(avg_card_gap, 3),
        "max_sfx_gap_s": round(max_sfx_gap, 3),
        "sfx_hits_per_min": round(sfx_rate, 2),
        "style_pack": style_pack,
    }
    return fails, stats


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("plan")
    ap.add_argument("--overlays", required=True)
    ap.add_argument("--brand-kit")
    ap.add_argument("--profile", choices=("short", "generic"), default="short")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        with open(a.plan, encoding="utf-8") as fh:
            plan = json.load(fh)
        with open(a.overlays, encoding="utf-8") as fh:
            ov_raw = json.load(fh)
        overlays = ov_raw if isinstance(ov_raw, list) else ov_raw.get("overlays")
        if not isinstance(overlays, list):
            raise ValueError("overlays JSON must be a list or contain an 'overlays' list")
        if a.brand_kit:
            with open(a.brand_kit, encoding="utf-8") as fh:
                kit = json.load(fh)
        else:
            kit = None
    except (OSError, ValueError, TypeError) as exc:
        print(f"motion_density: bad input: {exc}")
        return 2
    try:
        fails, stats = check_motion_density(plan, overlays, brand_kit=kit, profile=a.profile)
    except (ValueError, TypeError, KeyError) as exc:
        print(f"motion_density: bad input: {exc}")
        return 2
    if a.json:
        print(json.dumps({"ok": not fails, "failures": fails, "stats": stats}))
    else:
        print(f"motion_density: kinds={stats['distinct_non_caption_kinds']} beats={stats['motion_beat_count']} max_bare={stats['max_bare_presenter_s']:.2f}s max_sfx_gap={stats['max_sfx_gap_s']:.2f}s")
        for f in fails:
            print("FAIL " + f)
        print("motion_density: " + ("FAIL" if fails else "PASS"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
