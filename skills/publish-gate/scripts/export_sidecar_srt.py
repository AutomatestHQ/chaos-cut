#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Export a sidecar SRT (Arabic or English) from approved word timings or from approved cue text. Writes a file only; never uploads.

Usage:
  export_sidecar_srt.py --words words.snapped.json --lang ar --out renders/final.ar.srt
  export_sidecar_srt.py --cues cues.en.json --lang en --out renders/final.en.srt
Inputs: words JSON ({"words":[{"word","start","end"}]} or a plain list; keys word or text) or cues JSON ([{"start","end","text"}], for example
the approved English dub text). Cue rules come from house keys publish_gate.sidecar.* (reading speed, lines, line length, cue length, gaps).
Arabic lines that open with a Latin term or digit get a right-to-left mark. UTF-8 without BOM. Exit 1 when the result still breaks a cue rule.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import srtlib as S  # noqa: E402

SENT_END = tuple(".!?؟…")


def load_words(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    ws = d["words"] if isinstance(d, dict) else d
    out = []
    for w in ws:
        t = str(w.get("word", w.get("text", ""))).strip()
        if t:
            out.append({"t": t, "s": float(w["start"]), "e": float(w["end"])})
    return out


def group_words(words: list[dict]) -> list[S.Cue]:
    cpl = int(S.hs("publish_gate.sidecar.max_chars_per_line"))
    lines_max = int(S.hs("publish_gate.sidecar.max_lines"))
    dmin, dmax = (float(x) for x in S.hs("publish_gate.sidecar.cue_s_range"))
    cps = float(S.hs("publish_gate.sidecar.max_chars_per_s"))
    pause = float(S.hs("captions.break_on_pause_ms")) / 1000.0
    cap_chars = cpl * lines_max
    groups: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        if cur:
            txt = " ".join(x["t"] for x in cur + [w])
            gap = w["s"] - cur[-1]["e"]
            span = w["e"] - cur[0]["s"]
            reading = len(txt) / max(span, 1e-6)
            if (len(txt) > cap_chars or span > dmax or gap >= max(pause * 3, 0.5)
                    or (cur[-1]["t"].endswith(SENT_END) and span >= dmin) or (reading > cps and span >= dmin)):
                groups.append(cur)
                cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return [S.Cue(g[0]["s"], g[-1]["e"], " ".join(x["t"] for x in g)) for g in groups]


def split_dense_cues(cues: list[S.Cue], fps: float) -> list[S.Cue]:
    """Split over-dense or over-length cues (>= 2 words) into two timed cues instead of dropping spoken words."""
    cpl = int(S.hs("publish_gate.sidecar.max_chars_per_line"))
    lines_max = int(S.hs("publish_gate.sidecar.max_lines"))
    dmin, dmax = (float(x) for x in S.hs("publish_gate.sidecar.cue_s_range"))
    cps = float(S.hs("publish_gate.sidecar.max_chars_per_s"))
    gap = int(S.hs("publish_gate.sidecar.min_gap_frames")) / fps + 0.002
    cap_chars = cpl * lines_max

    queue = list(cues)
    out: list[S.Cue] = []
    while queue:
        c = queue.pop(0)
        words = c.text.replace("\n", " ").split()
        chars = len(S.strip_marks(" ".join(words)))
        dur = max(c.end - c.start, 1e-6)
        too_long = chars > cap_chars or dur > dmax
        too_dense = chars / dur > cps and dur >= 2 * 0.1 + gap
        if len(words) >= 2 and (too_long or too_dense):
            total_w = sum(max(1, len(w)) for w in words)
            best_k = 1
            best_diff = float("inf")
            acc = 0
            for k in range(1, len(words)):
                acc += max(1, len(words[k - 1]))
                diff = abs(acc - total_w / 2.0)
                if diff < best_diff:
                    best_diff = diff
                    best_k = k
            a_words = words[:best_k]
            b_words = words[best_k:]
            avail = c.end - c.start - gap
            if avail >= 0.2:
                len_a = max(1, len(S.strip_marks(" ".join(a_words))))
                len_b = max(1, len(S.strip_marks(" ".join(b_words))))
                frac = max(0.2, min(0.8, len_a / float(len_a + len_b)))
                dur_a = max(0.1, avail * frac)
                mid_end = round(c.start + dur_a, 3)
                mid_start = round(mid_end + gap, 3)
                if mid_start < c.end - 0.08:
                    c1 = S.Cue(c.start, mid_end, " ".join(a_words))
                    c2 = S.Cue(mid_start, c.end, " ".join(b_words))
                    queue.insert(0, c2)
                    queue.insert(0, c1)
                    continue
        out.append(c)
    return out


def enforce_timing(cues: list[S.Cue], fps: float) -> list[S.Cue]:
    """Stretch cues into the silence after them to meet minimum length and reading speed; keep the frame gap between cues."""
    dmin, dmax = (float(x) for x in S.hs("publish_gate.sidecar.cue_s_range"))
    cps = float(S.hs("publish_gate.sidecar.max_chars_per_s"))
    gap = int(S.hs("publish_gate.sidecar.min_gap_frames")) / fps + 0.002
    for i, c in enumerate(cues):
        nxt = cues[i + 1].start - gap if i + 1 < len(cues) else float("inf")
        chars = len(S.strip_marks(c.text.replace("\n", " ")))
        want = min(max(dmin, chars / cps + 0.01), dmax)
        if c.end - c.start < want:
            c.end = min(c.start + want, max(nxt, c.end))
        if i + 1 < len(cues) and cues[i + 1].start - c.end < gap:
            c.end = max(c.start + 0.1, cues[i + 1].start - gap)
    return cues


def build(cues: list[S.Cue], lang: str, fps: float) -> list[S.Cue]:
    cpl = int(S.hs("publish_gate.sidecar.max_chars_per_line"))
    cues = [S.Cue(c.start, c.end, S.normalize_display_acronyms(c.text)) for c in cues]
    cues = enforce_timing(cues, fps)
    cues = split_dense_cues(cues, fps)
    cues = enforce_timing(cues, fps)
    for c in cues:
        c.text = S.wrap_two_lines(c.text, cpl)
        if lang == "ar":
            c.text = S.rlm_prefix(c.text)
    return cues


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--words", type=Path)
    src.add_argument("--cues", type=Path)
    ap.add_argument("--lang", required=True, choices=["ar", "en"])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--fps", type=float, default=float(S.hs("delivery.short_fps")))
    ap.add_argument("--offset-s", type=float, default=0.0,
                    help="seconds added to every cue; words.json is on edited presenter time, so pass the cold-open length "
                         "(e.g. 2.933) to land cues on the final timeline")
    a = ap.parse_args(argv)
    if a.words:
        cues = group_words(load_words(a.words))
    else:
        raw = json.loads(a.cues.read_text(encoding="utf-8"))
        cues = [S.Cue(float(c["start"]), float(c["end"]), " ".join(str(c["text"]).split())) for c in raw]
    if a.offset_s:
        cues = [S.Cue(c.start + a.offset_s, c.end + a.offset_s, c.text) for c in cues]
    cues = build(cues, a.lang, a.fps)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    S.write_srt(cues, a.out)
    probs = S.cue_problems(S.parse_srt(a.out.read_text(encoding="utf-8")), None, a.fps)
    print(f"wrote {a.out} ({len(cues)} cues)")
    for p in probs:
        print("PROBLEM:", p, file=sys.stderr)
    return 1 if probs else 0


if __name__ == "__main__":
    raise SystemExit(main())
