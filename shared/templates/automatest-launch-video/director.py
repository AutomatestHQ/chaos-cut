#!/usr/bin/env python3
"""DirectorLayout generator: the ONLY place that decides where the presenter sits, per frame.

Reads a shot spec (window, states, keywords; all times anchored to spoken-word cues) + word timings and writes:
  <out>/cues.json   (consumed by the Motion Canvas scene: times relative to the shot start)
  <out>/layout.json (consumed by composite.py: per-frame presenter box, visibility, world)
  <out>/director_report.json (plan gates)
S1/S2 moves are springs over 15 frames; hard cuts only into/out of S3, S5, S0.

Word cue: {"word": "Chaos", "occurrence": 1, "offset": 0.0}  -> onset of the n-th matching word (+offset seconds)
          add "offset_end": x instead to anchor on that word's END (+x).
Every state start and keyword start/end is a cue (no hard-coded seconds). Hard cuts (into/out of S3, S5, S0) must land
within 1 frame of a word onset, otherwise the director fails. States must tile the shot without gaps or overlaps.
Exit code 1 if any plan gate fails.
"""
import argparse, json, math, os, sys
ap = argparse.ArgumentParser()
ap.add_argument('--spec', required=True); ap.add_argument('--words', required=True); ap.add_argument('--out', required=True)
ap.add_argument('--full-render', action='store_true', help='refuse pacing_gates=false or excerpt=true')
a = ap.parse_args(); os.makedirs(a.out, exist_ok=True)
spec = json.load(open(a.spec)); FPS = spec.get('fps', 60)
segs = json.load(open(a.words)); ALL = [w for s in segs for w in s['words']]
norm = lambda s: s.lower().strip('.,!?;:"\'()')
def cue(c):
    hits = [w for w in ALL if norm(w['w']) == norm(c['word']) or norm(w['w']).startswith(norm(c['word']))]
    n = c.get('occurrence', 1)
    if len(hits) < n: raise SystemExit(f'cue word not found: {c}')
    w = hits[n - 1]
    return (w['e'] + c['offset_end']) if 'offset_end' in c else (w['s'] + c.get('offset', 0.0))
def onset_dist(t):
    return min(abs(w['s'] - t) for w in ALL)
t0 = cue(spec['t0_cue']) if 't0_cue' in spec else spec['t0']
t1 = cue(spec['t1_cue']) if 't1_cue' in spec else spec['t1']
N = int(round((t1 - t0) * FPS)); DUR = N / FPS
states = []
for i, s in enumerate(spec['states']):
    st = dict(s); st['start'] = cue(s['start_cue']) if 'start_cue' in s else s['start']
    if 'end_cue' in s or 'end' in s:
        st['_explicit_end'] = cue(s['end_cue']) if 'end_cue' in s else s['end']
    states.append(st)
SNAP_DONE = True
kws = []
for k in spec.get('keywords', []):
    kk = dict(k); kk['start'] = cue(k['start_cue']) if 'start_cue' in k else k['start']; kk['end'] = cue(k['end_cue']) if 'end_cue' in k else k['end']
    kws.append(kk)
inserts = []
for idx, ins in enumerate(spec.get('inserts', [])):
    ii = dict(ins)
    ii.setdefault('id', f'insert_{idx}')
    ii['start'] = float(cue(ins['start_cue']) if 'start_cue' in ins else ins['start'])
    ii['end'] = float(cue(ins['end_cue']) if 'end_cue' in ins else ins['end'])
    ii['start_frame'] = int(round((ii['start'] - t0) * FPS))
    ii['end_frame'] = int(round((ii['end'] - t0) * FPS))
    ii['src_in'] = float(ins.get('src_in', 0.0))
    ii['radius'] = float(ins.get('radius', 0.0))
    ii['push'] = bool(ins.get('push', False))
    if ii.get('kind') == 'capture':
        ii['rate'] = float(ins.get('rate', 1.0))
    inserts.append(ii)
words = [{'w': w['w'], 's': round(w['s'] - t0, 3), 'e': round(w['e'] - t0, 3)} for w in ALL if w['e'] > t0 and w['s'] < t1]
context = [{'w': w['w'], 's': round(w['s'] - t0, 3), 'e': round(w['e'] - t0, 3)} for w in ALL if t0 - 3.0 <= w['e'] <= t0]   # words spoken just before the shot (keyword facts may refer to them)
# presenter boxes (1920x1080): cx, bottom y, display height of the avatar track.
# The track is 1350x1080 (aspect 1.25) and the figure reaches its edges, so the box must keep >= 48 px side margins.
DEFAULT_BOX = {'S1': {'cx': 730, 'bottom': 1080, 'h': 770}, 'S2': {'cx': 1420, 'bottom': 1080, 'h': 650},
               'S4': {'cx': 1660, 'bottom': 984, 'h': 330}}
BOX = {k: dict(v) for k, v in DEFAULT_BOX.items()}
for k, v in spec.get('boxes', {}).items():
    BOX[k] = dict(v)
VISIBLE = {'S1', 'S2', 'S4'}; HOSTING = {'S1', 'S2'}; HARD = {'S0', 'S3', 'S5'}
G = {}
def gate(n, ok, v): G[n] = {'pass': bool(ok), 'value': v}
# --- plan gates
gaps = []
if t1 <= t0: gaps.append(('shot', f'non-positive duration {t1 - t0:.3f}s'))
if not states:
    gaps.append(('states', 'empty'))
else:
    if abs(states[0]['start'] - t0) > 1e-3: gaps.append(('shot start', states[0]['start']))
    for s1, s2 in zip(states, states[1:]):
        if s2['start'] <= s1['start']: gaps.append((s1['id'], 'overlap/unordered'))
hard_bad = []
for i in range(1, len(states)):
    if states[i]['state'] in HARD or states[i - 1]['state'] in HARD:
        if not ALL:
            hard_bad.append((states[i]['id'], 'no words'))
            continue
        near = min(ALL, key=lambda w: abs(w['s'] - states[i]['start']))['s']
        if abs(near - states[i]['start']) * FPS <= 3.0:      # snap the cut to the word onset (cuts lead the word by <= 3 frames)
            states[i]['start'] = near
        dfr = onset_dist(states[i]['start']) * FPS
        if dfr > 1.0 + 1e-6: hard_bad.append((states[i]['id'], round(dfr, 2)))
if states:
    for s1, s2 in zip(states, states[1:]):
        if s2['start'] <= s1['start'] and (s1['id'], 'overlap/unordered') not in gaps:
            gaps.append((s1['id'], 'overlap/unordered after snap'))
        if '_explicit_end' in s1:
            ee = s1['_explicit_end']
            if ee <= s1['start']: gaps.append((s1['id'], 'non-positive explicit duration'))
            elif s2['start'] > ee + 1e-3: gaps.append((s1['id'], f'gap to {s2["id"]} ({s2["start"] - ee:.3f}s)'))
            elif s2['start'] < ee - 1e-3: gaps.append((s1['id'], f'overlap with {s2["id"]} ({ee - s2["start"]:.3f}s)'))
    last = states[-1]
    if last['start'] >= t1 - 1e-3: gaps.append((last['id'], 'starts at/after shot end'))
    if '_explicit_end' in last:
        ee = last['_explicit_end']
        if ee <= last['start']: gaps.append((last['id'], 'non-positive explicit duration'))
        elif abs(ee - t1) > 1e-3: gaps.append((last['id'], f'end {ee:.3f} != shot end {t1:.3f}'))
for i, s in enumerate(states):
    s['end'] = s['_explicit_end'] if '_explicit_end' in s else (states[i + 1]['start'] if i + 1 < len(states) else t1)
gate('states_tile_shot_no_gaps_overlaps', not gaps, gaps or 'ok')
gate('hard_cuts_on_word_onset_le_1_frame', not hard_bad, hard_bad or 'ok')
tol_boundary = (1.0 / FPS) + 1e-6
start_cut_words = [w for w in ALL if w['s'] + tol_boundary < t0 < w['e'] - tol_boundary]
end_cut_words = [w for w in ALL if w['s'] + tol_boundary < t1 < w['e'] - tol_boundary]
gate(
    'shot_starts_on_word_boundary',
    not start_cut_words,
    'ok' if not start_cut_words else [f"t0={t0:.3f} cuts '{w['w']}' ({w['s']:.3f}..{w['e']:.3f})" for w in start_cut_words],
)
gate(
    'shot_ends_on_word_boundary',
    not end_cut_words,
    'ok' if not end_cut_words else [f"t1={t1:.3f} cuts '{w['w']}' ({w['s']:.3f}..{w['e']:.3f})" for w in end_cut_words],
)
events = sorted(set([0.0, DUR]
                    + [round(s['start'] - t0, 3) for s in states if 0.0 <= s['start'] - t0 <= DUR]
                    + [round(k['start'] - t0, 3) for k in kws if 0.0 <= k['start'] - t0 <= DUR]
                    + [round(k['end'] - t0, 3) for k in kws if 0.0 <= k['end'] - t0 <= DUR]
                    + [round(ins['start'] - t0, 3) for ins in inserts if 0.0 <= ins['start'] - t0 <= DUR]
                    + [round(ins['end'] - t0, 3) for ins in inserts if 0.0 <= ins['end'] - t0 <= DUR]))
ev_gap = max((b - a_ for a_, b in zip(events, events[1:])), default=0.0)
gate('layout_event_gap_le_10s', ev_gap <= 10.0, f'max gap {ev_gap:.2f} s between layout events (state changes, keyword in/out, inserts in/out)')
st_gap = max((s['end'] - s['start'] for s in states), default=0.0)
spec_pacing_gates = bool(spec.get('pacing_gates', True))
spec_excerpt = bool(spec.get('excerpt', False))
if a.full_render:
    if not spec_pacing_gates or spec_excerpt:
        gate('pacing_override_only_for_excerpts', False, f'refused under --full-render (pacing_gates={spec_pacing_gates}, excerpt={spec_excerpt})')
    else:
        gate('pacing_override_only_for_excerpts', True, 'full-render: pacing gates active')
    PACING = True
else:
    if not spec_pacing_gates and not spec_excerpt:
        gate('pacing_override_only_for_excerpts', False, 'pacing_gates: false requires "excerpt": true')
        PACING = True
    elif not spec_pacing_gates and spec_excerpt:
        gate('pacing_override_only_for_excerpts', True, 'style-frame excerpt (pacing_gates: false, excerpt: true)')
        PACING = False
    else:
        gate('pacing_override_only_for_excerpts', True, 'pacing gates active')
        PACING = True
gate('state_change_at_least_every_8s', st_gap <= 8.0 or not PACING, f'longest state {st_gap:.2f} s' + ('' if PACING else ' (style-frame excerpt: pacing gates not applied)'))
dur_s = max(t1 - t0, 1e-9)
pres = sum(max(s['end'] - s['start'], 0.0) for s in states if s['state'] in VISIBLE) / dur_s
gate('presenter_on_screen_ge_55pct', pres >= 0.55 or not PACING, f'{pres*100:.1f} %' + ('' if PACING else ' (style-frame excerpt)'))
hosting = sum(max(s['end'] - s['start'], 0.0) for s in states if s['state'] in HOSTING) / dur_s
gate('hosting_ge_40pct', hosting >= 0.40 or not PACING, f'{hosting*100:.1f} %' + ('' if PACING else ' (style-frame excerpt)'))
s1_share = sum(max(s['end'] - s['start'], 0.0) for s in states if s['state'] == 'S1') / dur_s
gate('s1_le_35pct', s1_share <= 0.35 or not PACING, f'{s1_share*100:.1f} %' + ('' if PACING else ' (style-frame excerpt)'))
full = sum(max(s['end'] - s['start'], 0.0) for s in states if s['state'] in HARD) / dur_s
gate('full_bleed_ge_25pct', full >= 0.25 or not PACING, f'{full*100:.1f} %' + ('' if PACING else ' (style-frame excerpt)'))
bad_box = []
boxes_to_check = list(BOX.items()) + [(f"{s['id']}:{s['state']}", s['box']) for s in states if s['state'] in VISIBLE and 'box' in s]
for st, b in boxes_to_check:
    w = b['h'] * 1350 / 1080
    if b['cx'] - w / 2 < 48 or b['cx'] + w / 2 > 1920 - 48: bad_box.append((st, round(b['cx'] - w / 2), round(b['cx'] + w / 2)))
gate('presenter_box_side_margins_ge_48px', not bad_box, bad_box or {k: [round(b['cx'] - b['h'] * 0.625), round(b['cx'] + b['h'] * 0.625)] for k, b in BOX.items()})
bad_ins_dur = []
bad_ins_rect = []
bad_ins_overlap = []
for ii in inserts:
    iid = ii['id']
    kind = ii.get('kind')
    dur_ins = ii['end'] - ii['start']
    nfr_ins = ii['end_frame'] - ii['start_frame']
    if kind not in ('footage', 'capture'):
        bad_ins_dur.append((iid, f'invalid kind {kind!r}'))
    elif dur_ins <= 0 or nfr_ins <= 0:
        bad_ins_dur.append((iid, f'non-positive duration {dur_ins:.3f}s'))
    elif ii['src_in'] < 0 or not math.isfinite(ii['src_in']):
        bad_ins_dur.append((iid, f'invalid src_in {ii["src_in"]}'))
    elif kind == 'footage' and (dur_ins > 3.0 + 1e-6 or nfr_ins > int(round(3.0 * FPS))):
        bad_ins_dur.append((iid, f'footage {dur_ins:.3f}s ({nfr_ins}f) > 3.0s'))
    elif kind == 'capture' and (not math.isfinite(ii['rate']) or ii['rate'] <= 0):
        bad_ins_dur.append((iid, f'invalid capture rate {ii["rate"]}'))
    rect = ii.get('rect')
    if not isinstance(rect, (list, tuple)) or len(rect) != 4 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in rect):
        bad_ins_rect.append((iid, f'invalid rect {rect!r}'))
    else:
        rx, ry, rw, rh = rect
        if rw <= 0 or rh <= 0 or rx < 0 or ry < 0 or rx + rw > 1920 or ry + rh > 1080:
            bad_ins_rect.append((iid, f'rect {list(rect)} outside 1920x1080'))
        if ii['radius'] < 0 or not math.isfinite(ii['radius']):
            bad_ins_rect.append((iid, f'invalid radius {ii["radius"]}'))
    if ii['start_frame'] < 0 or ii['end_frame'] > max(N, 0):
        bad_ins_overlap.append((iid, f'frames [{ii["start_frame"]}, {ii["end_frame"]}) outside shot [0, {N})'))
for a_ins, b_ins in zip(sorted(inserts, key=lambda x: (x['start_frame'], x['end_frame'])),
                        sorted(inserts, key=lambda x: (x['start_frame'], x['end_frame']))[1:]):
    if b_ins['start_frame'] < a_ins['end_frame']:
        bad_ins_overlap.append((a_ins['id'], f'overlaps {b_ins["id"]} ({b_ins["start_frame"]} < {a_ins["end_frame"]})'))
gate('inserts_footage_le_3s', not bad_ins_dur, bad_ins_dur or ('ok' if inserts else 'none'))
gate('inserts_rect_in_frame', not bad_ins_rect, bad_ins_rect or ('ok' if inserts else 'none'))
gate('inserts_no_overlap', not bad_ins_overlap, bad_ins_overlap or ('ok' if inserts else 'none'))
def state_at(t):
    for s in states:
        if s['start'] - t0 - 1e-6 <= t < s['end'] - t0 - 1e-6: return s
    return states[-1]
frames = []; prev = None; move_from = None; move_f0 = 0
for f in range(max(N, 0)):
    if not states: break
    t = f / FPS; s = state_at(t); st = s['state']
    vis = st in VISIBLE
    tgt = s.get('box') or BOX.get(st)
    prev_box = (prev.get('box') or BOX.get(prev['state'])) if prev else None
    if prev and prev['state'] in VISIBLE and vis and (prev['state'] != st or prev_box != tgt):
        move_from = dict(prev_box); move_f0 = f
    box = dict(tgt) if tgt else None
    if vis and move_from is not None and f - move_f0 < 15:
        k = (f - move_f0 + 1) / 15.0
        e = 1 - (1 + 6 * k) * pow(2.718281828, -6 * k)
        box = {key: move_from[key] + (tgt[key] - move_from[key]) * min(e / 0.983, 1.0) for key in tgt}
    elif move_from is not None and f - move_f0 >= 15:
        move_from = None
    frames.append({'f': f, 'state': st, 'state_id': s['id'], 'world': s.get('world', 'automatest'), 'visible': vis, 'box': box})
    prev = s
strip = lambda d: {k: v for k, v in d.items() if not k.endswith('_cue') and not k.startswith('_')}
layout_inserts = []
for ii in inserts:
    entry = strip(ii)
    entry['start'] = round(ii['start'] - t0, 6)
    entry['end'] = round(ii['end'] - t0, 6)
    entry['start_frame'] = ii['start_frame']
    entry['end_frame'] = ii['end_frame']
    entry['src_in'] = ii['src_in']
    entry['radius'] = ii['radius']
    entry['push'] = ii['push']
    if ii.get('kind') == 'capture':
        entry['rate'] = ii['rate']
    else:
        entry.pop('rate', None)
    layout_inserts.append(entry)
json.dump({'t0': t0, 't1': t1, 'fps': FPS, 'frames': frames, 'inserts': layout_inserts}, open(os.path.join(a.out, 'layout.json'), 'w'))
json.dump({'t0': t0, 't1': t1, 'fps': FPS, 'words': words, 'context_words': context,
           'states': [{**strip(s), 'start': round(max(s['start'] - t0, 0), 3), 'end': round(min(s['end'] - t0, t1 - t0), 3)} for s in states],
           'keywords': [{**strip(k), 'start': round(k['start'] - t0, 3), 'end': round(k['end'] - t0, 3)} for k in kws],
           'inserts': [{**strip(ii), 'start': round(ii['start'] - t0, 3), 'end': round(ii['end'] - t0, 3)} for ii in inserts],
           'pacing_gates': spec_pacing_gates,
           'excerpt': spec_excerpt,
           'boxes': BOX}, open(os.path.join(a.out, 'cues.json'), 'w'), indent=1)
ok = all(g['pass'] for g in G.values())
json.dump({'gates': G, 'pacing_gates': spec_pacing_gates, 'excerpt': spec_excerpt, 'full_render': bool(a.full_render), 'verdict': 'PASS' if ok else 'FAIL'}, open(os.path.join(a.out, 'director_report.json'), 'w'), indent=1)
print('frames', N, 'states', [(s['id'], s['state'], round(s['start'], 2)) for s in states], 'keywords', [(k['text'], round(k['start'], 2)) for k in kws])
for n, g in G.items(): print(('PASS ' if g['pass'] else 'FAIL ') + n, g['value'])
sys.exit(0 if ok else 1)
