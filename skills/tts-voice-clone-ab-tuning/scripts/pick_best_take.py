#!/usr/bin/env python3
"""Best-of-N auto-pick: render each line N times (different seeds), score every take, keep one per line.
Input JSON: {"takes": [{"id": 1, "seed": 1234, "wav": "...", "dur_s": 2.1, "max_dur_s": 2.3,
                        "wer": 0.0, "extra_words": 0, "ecapa": 0.71, "contour_corr": 0.1,
                        "clipped": false, "max_internal_silence_s": 0.6, "gibberish_tail": false}]}
 max_dur_s: the longest take that still fits the line's slot at natural speed (see meaning-first-dub-localization).
Ranking per line, lexicographic:
 1 hard filters: no clipping, no internal silence >= 1.00 s (shorter teaching-style comma pauses are fine), no gibberish tail,
   fits the slot at natural speed, fewer than 3 extra ASR words;
 2 lower WER (exact match first); 3 higher speaker similarity (ECAPA vs held-out REAL clips);
 4 higher F0-contour correlation; 5 closest duration to the median duration across all N candidate takes.
Usage: pick_best_take.py takes.json picks.json"""
import json, math, statistics, sys


def _finite_float(val):
    try:
        x = float(val)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def eligible(t):
    dur = _finite_float(t.get('dur_s'))
    max_dur = _finite_float(t.get('max_dur_s'))
    if dur is None or max_dur is None:
        return False
    return (not t.get('clipped') and t.get('max_internal_silence_s', 0) < 1.00 and not t.get('gibberish_tail')
            and dur <= max_dur + 1e-9 and t.get('extra_words', 0) < 3)


def rank_key(t, median_dur_s):
    dur = _finite_float(t.get('dur_s'))
    dur_diff = round(abs(dur - float(median_dur_s)), 6) if dur is not None and math.isfinite(median_dur_s) else float('inf')
    return (
        not eligible(t),
        t['wer'],
        -t['ecapa'],
        -(t.get('contour_corr') if t.get('contour_corr') is not None else -99),
        dur_diff,
    )


def pick_best_takes(takes):
    by = {}
    for t in takes:
        by.setdefault(t['id'], []).append(t)
    picks = []
    for i in sorted(by):
        cands = by[i]
        finite_durs = [d for c in cands if (d := _finite_float(c.get('dur_s'))) is not None]
        med_dur = float(statistics.median(finite_durs)) if finite_durs else 0.0
        ranked = sorted(cands, key=lambda t: (*rank_key(t, med_dur), str(t.get('seed', ''))))
        best = ranked[0]
        picks.append({
            'id': i,
            'seed': best['seed'],
            'wav': best['wav'],
            'eligible': eligible(best),
            'median_dur_s': round(med_dur, 6),
            'rank_key': list(map(float, rank_key(best, med_dur))),
            'runner_up_seed': ranked[1]['seed'] if len(ranked) > 1 else None,
        })
    return picks


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print('Usage: pick_best_take.py takes.json picks.json', file=sys.stderr)
        return 2
    with open(args[0], encoding='utf-8') as fh:
        takes = json.load(fh)['takes']
    picks = pick_best_takes(takes)
    for p in picks:
        if not p['eligible']:
            print(f'line {p["id"]}: no eligible take; best available is seed {p["seed"]} - rephrase shorter or render more seeds', file=sys.stderr)
    with open(args[1], 'w', encoding='utf-8') as fh:
        json.dump({'picks': picks}, fh, indent=1)
    for p in picks:
        print(p['id'], 'seed', p['seed'], 'eligible', p['eligible'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
