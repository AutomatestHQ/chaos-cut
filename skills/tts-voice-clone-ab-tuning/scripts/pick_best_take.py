#!/usr/bin/env python3
"""Best-of-N auto-pick: render each line N times (different seeds), score every take, keep one per line.
Input JSON: {"takes": [{"id": 1, "seed": 1234, "wav": "...", "dur_s": 2.1, "max_dur_s": 2.3,
                        "wer": 0.0, "extra_words": 0, "ecapa": 0.71, "contour_corr": 0.1,
                        "clipped": false, "max_internal_silence_s": 0.6, "gibberish_tail": false}]}
 max_dur_s: the longest take that still fits the line's slot at natural speed (see meaning-first-dub-localization).
Ranking per line, lexicographic:
 1 hard filters: no clipping, no internal silence >= 1.00 s (shorter teaching-style comma pauses are fine), no gibberish tail,
   fits the slot at natural speed, fewer than 3 extra ASR words;
 2 lower WER (exact match first); 3 higher speaker similarity (ECAPA vs held-out REAL clips); 4 higher F0-contour correlation.
Usage: pick_best_take.py takes.json picks.json"""
import json, sys
T = json.load(open(sys.argv[1]))['takes']
def eligible(t):
    return (not t.get('clipped') and t.get('max_internal_silence_s', 0) < 1.00 and not t.get('gibberish_tail')
            and t['dur_s'] <= t['max_dur_s'] + 1e-9 and t.get('extra_words', 0) < 3)
def key(t): return (not eligible(t), t['wer'], -t['ecapa'], -(t.get('contour_corr') if t.get('contour_corr') is not None else -99))
by = {}
for t in T: by.setdefault(t['id'], []).append(t)
picks = []
for i in sorted(by):
    ranked = sorted(by[i], key=key); best = ranked[0]
    picks.append({'id': i, 'seed': best['seed'], 'wav': best['wav'], 'eligible': eligible(best), 'rank_key': list(map(float, key(best))),
                  'runner_up_seed': ranked[1]['seed'] if len(ranked) > 1 else None})
    if not eligible(best): print(f'line {i}: no eligible take; best available is seed {best["seed"]} - rephrase shorter or render more seeds', file=sys.stderr)
json.dump({'picks': picks}, open(sys.argv[2], 'w'), indent=1)
for p in picks: print(p['id'], 'seed', p['seed'], 'eligible', p['eligible'])
