#!/usr/bin/env python3
"""Place dubbed lines at NATURAL speed (atempo 1.0, never time-stretched) and pick, per line, the primary text or a shorter rephrase.
Picks the combination with the FEWEST rephrases that fits all slots; ties go to rephrases closest to the primary
(lower candidate index), then to the earliest-ending plan.
Input JSON:
 {"clip_s": 30.0, "gap_s": 0.12, "margin_s": 0.10, "max_early_s": 0.50,
  "lines": [{"id": 1, "start": 0.0, "slot_end": 3.4,            # slot_end defaults to the next line's start (or clip_s)
             "candidates": [{"text": "primary ...", "wav": "seg01_c0.wav"},          # wav = trimmed speech; or give "dur_s"
                            {"text": "shorter rephrase", "wav": "seg01_c1.wav"}]}]}   # candidate 0 = primary, 1.. = rephrases
Rules: a line starts at its source start, or up to max_early_s earlier into silence, never into the previous line;
it ends at least margin_s before its slot end; at least gap_s between lines.
Usage: place_lines.py in.json out.json"""
import json, sys
def dur(c):
    if 'dur_s' in c: return float(c['dur_s'])
    import soundfile as sf
    i = sf.info(c['wav']); return i.frames / i.samplerate
J = json.load(open(sys.argv[1])); L = J['lines']; CLIP = float(J.get('clip_s', 0) or 0)
GAP, MARGIN, EARLY = float(J.get('gap_s', 0.12)), float(J.get('margin_s', 0.10)), float(J.get('max_early_s', 0.50))
for i, l in enumerate(L):
    l.setdefault('slot_end', L[i + 1]['start'] if i + 1 < len(L) else CLIP)
    for c in l['candidates']: c['dur_s'] = round(dur(c), 3)
def place(l, d, prev_end, first):
    limit = l['slot_end'] - MARGIN
    lower = max(prev_end + (0 if first else GAP), l['start'] - EARLY, 0.0)
    t0 = max(min(l['start'], limit - d), lower)
    return None if t0 + d > limit + 1e-9 else t0
states = [((0, 0), 0.0, [])]  # ((rephrases, sum of candidate indexes), end, choices)
for i, l in enumerate(L):
    nxt = []
    for cost, end, ch in states:
        for k, c in enumerate(l['candidates']):
            t0 = place(l, c['dur_s'], end, i == 0)
            if t0 is not None: nxt.append(((cost[0] + (k > 0), cost[1] + k), t0 + c['dur_s'], ch + [(k, t0)]))
    nxt.sort(key=lambda s: (s[0], s[1])); states = []
    for s in nxt:  # keep the Pareto front (fewer rephrases, earlier end)
        if not any(o[0] <= s[0] and o[1] <= s[1] for o in states): states.append(s)
    if not states:
        sys.exit(f"line {l['id']}: no candidate fits even at natural speed. Write a shorter rephrase (do NOT speed up), or merge with a neighbour.")
cost, _, ch = states[0]; table = []
for i, (l, (k, t0)) in enumerate(zip(L, ch)):
    c = l['candidates'][k]
    table.append({'id': l['id'], 'version': 'primary' if k == 0 else f'rephrase {k}', 'text': c['text'], 'wav': c.get('wav'), 'rendered_s': c['dur_s'],
                  'place_start': round(t0, 3), 'place_end': round(t0 + c['dur_s'], 3), 'slot_s': round(l['slot_end'] - l['start'], 3),
                  'start_shift_ms': int(round((t0 - l['start']) * 1000)), 'atempo': 1.0})
for i, r in enumerate(table):
    r['gap_before_s'] = round(r['place_start'] - (table[i - 1]['place_end'] if i else 0), 3)
    r['gap_after_s'] = round((table[i + 1]['place_start'] if i + 1 < len(table) else CLIP) - r['place_end'], 3)
json.dump({'rules': {'gap_s': GAP, 'margin_s': MARGIN, 'max_early_s': EARLY, 'atempo': 1.0}, 'rephrases_used': cost[0], 'table': table}, open(sys.argv[2], 'w'), indent=1, ensure_ascii=False)
for r in table: print(r['id'], r['version'], r['place_start'], r['place_end'], r['text'])
