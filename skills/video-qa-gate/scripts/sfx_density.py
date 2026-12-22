#!/usr/bin/env python3
"""sfx_density.py PLAN.json: SFX density from the exported plan (house sfx_mix, decided 2026-12-12).
Every placed SFX counts; instances within merge_within_ms of the previous kept hit count as one hit. Limits:
overall hits_per_min_max (long_form_hits_per_min_max when the video is longer than long_form_min_s), hits_per_10s_max in any
rolling 10 s window, dialogue_beat_hits_per_min_max on talking beats (presenter layout), transition_broll_beat_hits_per_min_max
on B-roll, split, transition and cold-open beats. The same sample sooner than same_sample_min_gap_s is a WARN.
Exit 0 pass, 1 FAIL, 2 bad input."""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402


def merge(sfx, gap):
    hits = []
    for s in sorted(sfx, key=lambda s: float(s["t"])):
        t = float(s["t"])
        if hits and t - hits[-1]["last"] <= gap + 1e-9:
            hits[-1]["last"] = t; hits[-1]["names"].append(str(s.get("name", "")))
        else:
            hits.append({"t": t, "last": t, "names": [str(s.get("name", ""))]})
    return hits


def burst(times, win=10.0):
    best = 0
    for i, t in enumerate(times):
        best = max(best, sum(1 for u in times[i:] if u < t + win))
    return best


def main(argv):
    if len(argv) != 2:
        print(__doc__.strip()); return 2
    try:
        p = json.load(open(argv[1], encoding="utf-8")); dur = float(p["duration_s"])
        sfx = p.get("sfx", [])
        for s in sfx:
            float(s["t"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(json.dumps({"error": f"bad plan: {e}"})); return 2
    k = house_standards.get("sfx_mix")
    hits = merge(sfx, float(k["merge_within_ms"]) / 1000.0)
    times = [h["t"] for h in hits]
    long_form = dur > float(k["long_form_min_s"])
    cap = float(k["long_form_hits_per_min_max"] if long_form else k["hits_per_min_max"])
    rate = len(hits) * 60.0 / dur if dur > 0 else 0.0
    fails = []
    if rate > cap + 1e-9:
        fails.append(f"{rate:.1f}/min > {cap:g}/min" + (" (long form)" if long_form else ""))
    b = burst(times)
    if b > int(k["hits_per_10s_max"]):
        fails.append(f"{b} hits in a 10 s window > {k['hits_per_10s_max']}")
    beats = {"dialogue": [], "transition": []}
    cold = float(p.get("cold_open_s", 0) or 0)
    if cold > 0:
        beats["transition"].append((0.0, cold))
    for s in p.get("shots", []):
        lay = s.get("layout")
        if lay == "presenter":
            beats["dialogue"].append((float(s["t0"]), float(s["t1"])))
        elif lay in ("split", "broll"):
            beats["transition"].append((float(s["t0"]), float(s["t1"])))
    beat_rates = {}
    for kind, lim_key in (("dialogue", "dialogue_beat_hits_per_min_max"), ("transition", "transition_broll_beat_hits_per_min_max")):
        span = sum(max(0.0, y - x) for x, y in beats[kind])
        if span <= 0:
            continue
        n = sum(1 for t in times if any(x <= t < y for x, y in beats[kind]))
        r = n * 60.0 / span; beat_rates[kind] = round(r, 1)
        if r > float(k[lim_key]) + 1e-9:
            fails.append(f"{kind} beats {r:.1f}/min > {k[lim_key]}/min")
    gap = float(k["same_sample_min_gap_s"]); warns = []
    last = {}
    for s in sorted(sfx, key=lambda s: float(s["t"])):
        n = str(s.get("name", "")); t = float(s["t"])
        if n and n in last and t - last[n] < gap - 1e-9:
            warns.append(f"sample {n} repeats after {t - last[n]:.2f}s < {gap:g}s")
        last[n] = t
    print(json.dumps({"placed": len(sfx), "hits": len(hits), "hits_per_min": round(rate, 1), "cap_per_min": cap, "max_in_10s": b,
                      "beat_rates": beat_rates, "beat_labels": bool(p.get("shots")), "failures": fails, "warnings": warns[:10]}))
    for w in warns[:10]:
        print("WARN sfx_repeat: " + w)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
