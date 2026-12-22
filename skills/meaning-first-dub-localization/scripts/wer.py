#!/usr/bin/env python3
"""Word error rate of an ASR read-back against the script that was meant to be spoken (per line and whole clip).
Normalises case and punctuation; contractions count as words ("what'll" vs "what will" = 2 errors, worth a listen, not always a defect).
Usage: wer.py ref.txt hyp.txt          (one line per dub line, same order)  -> prints per-line and total errors/words"""
import re, sys
def norm(s): return re.sub(r"[^a-z0-9' ]+", ' ', s.lower().replace('\u2019', "'")).split()
def edits(r, h):
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        p, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            p, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, p + (r[i - 1] != h[j - 1]))
    return d[len(h)]
R = [norm(l) for l in open(sys.argv[1], encoding='utf-8') if l.strip()]
H = [norm(l) for l in open(sys.argv[2], encoding='utf-8') if l.strip()]
te = tw = 0
for i, (r, h) in enumerate(zip(R, H), 1):
    e = edits(r, h); te += e; tw += len(r); print(f'line {i}: {e}/{len(r)}' + ('' if e == 0 else f"   ref: {' '.join(r)} | hyp: {' '.join(h)}"))
print(f'per-line total: {te}/{tw} = {100 * te / max(tw, 1):.1f}%')
rw, hw = sum(R, []), sum(H, []); e = edits(rw, hw); print(f'whole text: {e}/{len(rw)} = {100 * e / max(len(rw), 1):.1f}%')
