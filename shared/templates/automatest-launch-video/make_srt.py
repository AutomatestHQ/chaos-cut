#!/usr/bin/env python3
"""English SRT from word timings for a window (verbatim words, <= 42 chars/line, <= 2 lines, cue <= 6 s).
Usage: make_srt.py --words words.json --t0 58 --t1 68 --out x.srt [--offset 0]"""
import argparse, json
ap = argparse.ArgumentParser(); ap.add_argument('--words', required=True); ap.add_argument('--t0', type=float, required=True)
ap.add_argument('--t1', type=float, required=True); ap.add_argument('--out', required=True)
a = ap.parse_args()
ws = [w for s in json.load(open(a.words)) for w in s['words'] if w['s'] >= a.t0 - 0.02 and w['s'] < a.t1]
def ts(t):
    t = max(0.0, t); ms = int(round(t * 1000)); return f'{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d},{ms%1000:03d}'
cues, cur = [], []
for w in ws:
    txt = ' '.join(x['w'] for x in cur + [w]).replace(' -', '-')
    if cur and cur[-1]['w'].endswith(('.', '?', '!')):
        cues.append(cur); cur = []
    elif cur and (len(txt) > 84 or w['e'] - cur[0]['s'] > 6.0):
        # break at the last comma instead of orphaning the tail word(s) in their own cue
        k = max([i for i, x in enumerate(cur[:-1]) if x['w'].endswith(',')], default=None)
        if k is not None and k >= 1: cues.append(cur[:k + 1]); cur = cur[k + 1:]
        else: cues.append(cur); cur = []
    cur.append(w)
if cur: cues.append(cur)
out = []
for i, c in enumerate(cues, 1):
    txt = ' '.join(x['w'] for x in c).replace(' -', '-')
    if len(txt) > 42:
        words = txt.split(' '); best = min([k for k in range(1, len(words)) if len(' '.join(words[:k])) <= 42 and len(' '.join(words[k:])) <= 42] or list(range(1, len(words))), key=lambda k: abs(len(' '.join(words[:k])) - len(txt) / 2) - (8 if words[k - 1].endswith(',') else 0))
        txt = ' '.join(words[:best]) + '\n' + ' '.join(words[best:])
    end = min(c[-1]['e'], a.t1) - a.t0
    out.append(f"{i}\n{ts(c[0]['s'] - a.t0)} --> {ts(end)}\n{txt}\n")
open(a.out, 'w').write('\n'.join(out))
print('cues', len(cues))
