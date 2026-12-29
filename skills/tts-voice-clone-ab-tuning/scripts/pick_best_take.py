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
    if isinstance(val, bool):
        return None
    try:
        x = float(val)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def asr_failure_reason(t):
    if not isinstance(t, dict):
        return 'take entry is not an object'
    if t.get('asr_failed') is True:
        return 'asr_failed'
    if t.get('asr_error'):
        return f'asr_error={t["asr_error"]!r}'
    if t.get('skipped') is True:
        return None
    wer = _finite_float(t.get('wer')) if 'wer' in t else None
    if wer is None:
        return f'invalid_wer={t.get("wer")!r}'
    if wer < 0.0:
        return f'negative_wer={wer!r}'
    return None


def eligible(t):
    if not isinstance(t, dict) or t.get('skipped') is True:
        return False
    if t.get('asr_failed') is True or t.get('asr_error'):
        return False
    dur = _finite_float(t.get('dur_s'))
    max_dur = _finite_float(t.get('max_dur_s'))
    wer = _finite_float(t.get('wer'))
    ecapa = _finite_float(t.get('ecapa'))
    cc_raw = t.get('contour_corr')
    if dur is None or dur < 0.0 or max_dur is None or max_dur <= 0.0 or wer is None or wer < 0.0 or ecapa is None:
        return False
    if cc_raw is not None and _finite_float(cc_raw) is None:
        return False
    sil = _finite_float(t.get('max_internal_silence_s', 0.0))
    if sil is None or sil < 0.0 or sil >= 1.00:
        return False
    ew = t.get('extra_words', 0)
    if isinstance(ew, bool) or not isinstance(ew, int) or ew < 0 or ew >= 3:
        return False
    return not t.get('clipped') and not t.get('gibberish_tail') and dur <= max_dur + 1e-9


def rank_key(t, median_dur_s):
    dur = _finite_float(t.get('dur_s'))
    wer = _finite_float(t.get('wer'))
    ecapa = _finite_float(t.get('ecapa'))
    cc_raw = t.get('contour_corr')
    cc = _finite_float(cc_raw) if cc_raw is not None else None
    dur_diff = round(abs(dur - float(median_dur_s)), 6) if dur is not None and math.isfinite(median_dur_s) else float('inf')
    return (
        not eligible(t),
        wer if wer is not None and wer >= 0.0 else float('inf'),
        -ecapa if ecapa is not None else float('inf'),
        -cc if cc is not None else 99.0,
        dur_diff,
    )


def pick_best_takes(takes):
    by = {}
    for t in takes:
        by.setdefault(t['id'], []).append(t)
    picks = []
    for i in sorted(by, key=lambda k: (type(k).__name__, str(k))):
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
    try:
        with open(args[0], encoding='utf-8') as fh:
            payload = json.load(fh)
        if not isinstance(payload, dict) or not isinstance(payload.get('takes'), list):
            raise ValueError('input JSON must be an object with a "takes" list')
        takes = payload['takes']
        for idx, t in enumerate(takes):
            reason = asr_failure_reason(t)
            if reason is not None:
                tid = t.get('id', f'#{idx}') if isinstance(t, dict) else f'#{idx}'
                seed = t.get('seed', '?') if isinstance(t, dict) else '?'
                print(f'ERROR: line {tid} seed {seed} failed ASR validation ({reason}); refusing to pick takes', file=sys.stderr)
                return 2
            for req in ('id', 'seed', 'wav'):
                if req not in t:
                    raise ValueError(f'take[{idx}] missing required key {req!r}')
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        print(f'ERROR: invalid takes input {args[0]}: {exc}', file=sys.stderr)
        return 2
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
