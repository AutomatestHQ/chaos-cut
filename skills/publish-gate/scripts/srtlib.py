# SPDX-License-Identifier: Apache-2.0
"""Small SRT reader, writer and cue rules shared by export_sidecar_srt.py and publish_gate.py. Pure stdlib. House keys: publish_gate.sidecar.*"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "shared/scripts"))
import house_standards  # noqa: E402

RLM = "\u200f"
AR = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
TS_RE = re.compile(r"^(\d{2}):(\d{2}):(\d{2})[,.](\d{3}) --> (\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*$")


def hs(key: str):
    return house_standards.get(key)


@dataclass
class Cue:
    start: float
    end: float
    text: str  # lines joined with "\n"


def fmt_ts(t: float) -> str:
    ms = int(round(max(t, 0.0) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def parse_srt(text: str) -> list[Cue]:
    """Strict parser. Raises ValueError naming the cue block on any malformed block."""
    if text.startswith("\ufeff"):
        raise ValueError("file starts with a UTF-8 BOM")
    cues: list[Cue] = []
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip("\n"))
    for i, blk in enumerate(blocks, 1):
        lines = blk.split("\n")
        if len(lines) < 3:
            raise ValueError(f"cue block {i} has fewer than 3 lines")
        if not lines[0].strip().isdigit() or int(lines[0]) != i:
            raise ValueError(f"cue block {i}: index line is {lines[0]!r}, expected {i}")
        m = TS_RE.match(lines[1])
        if not m:
            raise ValueError(f"cue block {i}: bad time line {lines[1]!r}")
        g = [int(x) for x in m.groups()]
        a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        if b <= a:
            raise ValueError(f"cue block {i}: end is not after start")
        cues.append(Cue(a, b, "\n".join(lines[2:])))
    return cues


def strip_marks(s: str) -> str:
    return s.replace(RLM, "").replace("\u202b", "").replace("\u202c", "")


def cue_problems(cues: list[Cue], duration_s: float | None = None, fps: float | None = None) -> list[str]:
    """Rule violations against the house sidecar numbers (cards/aspects/subtitles.md)."""
    cps_max = float(hs("publish_gate.sidecar.max_chars_per_s"))
    lines_max = int(hs("publish_gate.sidecar.max_lines"))
    cpl_max = int(hs("publish_gate.sidecar.max_chars_per_line"))
    dmin, dmax = (float(x) for x in hs("publish_gate.sidecar.cue_s_range"))
    gap_frames = int(hs("publish_gate.sidecar.min_gap_frames"))
    fps = fps or float(hs("delivery.short_fps"))
    gap_min = gap_frames / fps - 0.0015  # SRT has millisecond resolution
    out: list[str] = []
    for i, c in enumerate(cues, 1):
        lines = c.text.split("\n")
        if len(lines) > lines_max:
            out.append(f"cue {i}: {len(lines)} lines, max {lines_max}")
        for ln in lines:
            if len(strip_marks(ln)) > cpl_max:
                out.append(f"cue {i}: line of {len(strip_marks(ln))} chars, max {cpl_max}")
        d = c.end - c.start
        if d < dmin - 0.0015 or d > dmax + 0.0015:
            out.append(f"cue {i}: duration {d:.2f}s outside {dmin}-{dmax}s")
        chars = len(strip_marks(c.text.replace("\n", " ")))
        if d > 0 and chars / d > cps_max + 0.01:
            out.append(f"cue {i}: {chars / d:.1f} chars/s, max {cps_max}")
        if i > 1:
            prev = cues[i - 2]
            if c.start < prev.end - 1e-6:
                out.append(f"cue {i}: overlaps cue {i - 1}")
            elif c.start - prev.end < gap_min:
                out.append(f"cue {i}: gap {1000 * (c.start - prev.end):.0f} ms to cue {i - 1}, min {gap_frames} frames")
    if duration_s is not None and cues and cues[-1].end > duration_s + 0.5:
        out.append(f"last cue ends at {cues[-1].end:.2f}s, after the video ({duration_s:.2f}s)")
    return out


def wrap_two_lines(text: str, cpl: int) -> str:
    """Balanced wrap of one cue text into at most two lines of cpl chars (logical order, spaces only)."""
    words = text.split()
    if len(" ".join(words)) <= cpl or len(words) < 2:
        return " ".join(words)
    best = None
    for k in range(1, len(words)):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        score = max(len(a), len(b))
        if best is None or score < best[0]:
            best = (score, a, b)
    return best[1] + "\n" + best[2]


def rlm_prefix(text: str) -> str:
    """Lines of an Arabic cue that open with a Latin letter or digit get an RLM so the line stays right-to-left."""
    out = []
    for ln in text.split("\n"):
        first = next((ch for ch in ln if not ch.isspace()), "")
        if first and first.isascii() and first.isalnum() and AR.search(text):
            ln = RLM + ln
        out.append(ln)
    return "\n".join(out)


def write_srt(cues: list[Cue], path: Path) -> None:
    body = [f"{i}\n{fmt_ts(c.start)} --> {fmt_ts(c.end)}\n{c.text}\n" for i, c in enumerate(cues, 1)]
    path.write_text("\n".join(body), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ck = sub.add_parser("check")
    ck.add_argument("srt_file", type=Path)
    ck.add_argument("--duration", type=float, default=None)
    ck.add_argument("--fps", type=float, default=None)
    ck.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        text = a.srt_file.read_text(encoding="utf-8")
        cues = parse_srt(text)
    except (OSError, ValueError) as exc:
        rep = {"ok": False, "cues": 0, "problems": [str(exc)]}
        print(json.dumps(rep) if a.json else f"FAIL {a.srt_file}: {exc}")
        return 1
    probs = cue_problems(cues, duration_s=a.duration, fps=a.fps)
    rep = {"ok": not probs, "cues": len(cues), "problems": probs}
    print(json.dumps(rep) if a.json else (f"PASS {a.srt_file}: {len(cues)} cues" if not probs else f"FAIL {a.srt_file}: {probs}"))
    return 0 if not probs else 1


if __name__ == "__main__":
    raise SystemExit(main())
