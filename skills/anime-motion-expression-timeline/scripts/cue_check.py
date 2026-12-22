#!/usr/bin/env python3
"""cue_check.py EXPR.json WORDS.json DURATION_S [--write-glances]

Fail-fast gate for an expression-cue file against the ALIGNED words (CTC, see captions card):
  1. every cue phrase must resolve to consecutive words (case/punctuation-insensitive), else exit 1 naming the phrase;
  2. cue coverage (union of [start-lead, end+hold] windows / duration) must reach house `anime.cue_coverage_pct_min`;
  3. prints auto pause glances (from pauses >= `anime.pause_glance_min_gap_s`, at most `anime.pause_glances_per_beat_max`).
EXPR.json: {"cues": [{"text"|"start"+"end", "expr", "amount", "lead", "hold"}], ...}. Listening loops (no words) pass --listen."""
import argparse, json, os, re, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts"))
import house_standards  # noqa: E402

DIRS = [(0.38, -0.04), (-0.36, -0.02), (0.32, 0.04), (-0.34, 0.05), (0.40, -0.03), (-0.30, 0.03)]


def norm(w):
    return re.sub(r"[^\w']", "", w.lower(), flags=re.U)


def resolve(words, phrase):
    wn = [norm(w["w"]) for w in words]
    toks = [norm(t) for t in phrase.split() if norm(t)]
    if not toks:
        raise AssertionError(f"empty cue phrase {phrase!r}")
    for i in range(len(wn) - len(toks) + 1):
        if wn[i:i + len(toks)] == toks:
            return words[i]["s"], words[i + len(toks) - 1]["e"]
    raise AssertionError(f"cue phrase {phrase!r} not found in the aligned words")


def coverage(cues, words, dur):
    iv = []
    for c in cues:
        s, e = resolve(words, c["text"]) if "text" in c else (c["start"], c["end"])
        iv.append((max(0.0, s - c.get("lead", 0.2)), min(dur, e + c.get("hold", 0.25))))
    iv.sort(); merged = []
    for a, b in iv:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return 100.0 * sum(b - a for a, b in merged) / dur if dur > 0 else 0.0


def pause_glances(words, dur, min_gap, max_n, spacing=3.2):
    gaps = [(words[i + 1]["s"] - words[i]["e"], words[i]["e"] + 0.06, words[i + 1]["s"] - 0.04)
            for i in range(len(words) - 1) if words[i + 1]["s"] - words[i]["e"] >= min_gap]
    picked = []
    for g, ts, te in sorted(gaps, key=lambda x: -x[0]):
        if te >= dur - 0.6:
            continue
        if all(abs(ts - p[0]) >= spacing for p in picked):
            picked.append((ts, min(te, ts + min(0.85, g * 0.72))))
        if len(picked) >= max_n:
            break
    picked.sort(); seq = []
    for k, (ts, te) in enumerate(picked):
        gx, gy = DIRS[k % len(DIRS)]
        seq += [f"{ts:.2f}:{gx:.2f}:{gy:.2f}", f"{te:.2f}:0.00:0.00"]
    return ",".join(seq)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("expr"); ap.add_argument("words"); ap.add_argument("duration", type=float)
    ap.add_argument("--listen", action="store_true", help="listening loop: cues use start/end, no phrase or glance checks")
    a = ap.parse_args(argv)
    expr = json.load(open(a.expr, encoding="utf-8")); words = json.load(open(a.words, encoding="utf-8")) if not a.listen else []
    lo = float(house_standards.get("anime.cue_coverage_pct_min"))
    try:
        pct = coverage(expr["cues"], words, a.duration)
    except AssertionError as exc:
        print(f"FAIL {exc}", file=sys.stderr); return 1
    out = {"cue_coverage_pct": round(pct, 1), "min_pct": lo}
    if not a.listen:
        out["glances"] = pause_glances(words, a.duration, float(house_standards.get("anime.pause_glance_min_gap_s")),
                                       int(house_standards.get("anime.pause_glances_per_beat_max")))
    print(json.dumps(out))
    return 0 if pct >= lo else 1


if __name__ == "__main__":
    sys.exit(main())
