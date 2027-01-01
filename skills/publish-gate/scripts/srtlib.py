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
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[.!?\u061f\u2026;,\u060c])[ \t]+")

# Phonetic TTS acronym spellings -> canonical display forms for burned-in captions and .srt sidecars.
# Uses inline horizontal separators ([ \t.-]) so normalization never collapses across line breaks.
DISPLAY_ACRONYM_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bC(?:[ \t.-]+H[ \t.-]+B|HB)[ \t.-]+(?:1|one)\b", re.IGNORECASE), "CHB1"),
    (
        re.compile(
            r"\bE(?:[ \t.-]+S|S)[ \t.-]+(?:2[ \t.-]+5[ \t.-]+6|256|two[ \t.-]+(?:five[ \t.-]+six|fifty[ \t.-]+six))\b",
            re.IGNORECASE,
        ),
        "ES256",
    ),
    (
        re.compile(
            r"\bA(?:[ \t.-]+G|G)(?:[ \t.-]+(?:dash|hyphen))?[ \t.-]+(?:U[ \t.-]+I|UI)\b",
            re.IGNORECASE,
        ),
        "AG-UI",
    ),
)


def normalize_display_acronyms(text: str, extra_map: dict[str, str] | None = None) -> str:
    """Normalize spaced phonetic TTS acronyms into canonical display forms (e.g. CHB1, ES256, AG-UI).

    Caller-supplied `extra_map` runs first so episode-specific overrides take precedence over defaults.
    """
    out = str(text)
    if extra_map:
        for spoken, canonical in sorted(extra_map.items(), key=lambda kv: len(kv[0]), reverse=True):
            if not spoken:
                continue
            pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(spoken) + r"(?![A-Za-z0-9])", re.IGNORECASE)
            out = pat.sub(lambda _m, c=str(canonical): c, out)
    for rx, canonical in DISPLAY_ACRONYM_PATTERNS:
        out = rx.sub(lambda _m, c=canonical: c, out)
    return out


def _fits_lines(words: list[str], cpl: int, max_lines: int) -> bool:
    if not words:
        return True
    if max_lines == 1:
        return len(" ".join(words)) <= cpl or len(words) == 1
    if max_lines == 2:
        wrapped = wrap_two_lines(" ".join(words), cpl).split("\n")
        return len(wrapped) <= 2 and all(len(ln) <= cpl or " " not in ln for ln in wrapped)
    lines = 1
    cur = 0
    for w in words:
        add = len(w) if cur == 0 else cur + 1 + len(w)
        if cur > 0 and add > cpl:
            lines += 1
            cur = len(w)
        else:
            cur = add
    return lines <= max_lines


def _split_words_to_chunks(words: list[str], cpl: int, max_lines: int) -> list[str]:
    if not words:
        return []
    if _fits_lines(words, cpl, max_lines) or len(words) == 1:
        return [" ".join(words)]
    # Balanced split by character weight so every spoken word is preserved (never [:2] truncated).
    total = sum(len(w) + 1 for w in words) - 1
    best_k = max(1, len(words) // 2)
    best_diff = float("inf")
    acc = 0
    for k in range(1, len(words)):
        acc += len(words[k - 1]) + (1 if k > 1 else 0)
        diff = abs(acc - total / 2.0)
        if diff < best_diff:
            best_diff = diff
            best_k = k
    return _split_words_to_chunks(words[:best_k], cpl, max_lines) + _split_words_to_chunks(words[best_k:], cpl, max_lines)


def _wrap_lines(text: str, cpl: int, max_lines: int) -> str:
    if max_lines == 2:
        return wrap_two_lines(text, cpl)
    if max_lines == 1:
        return " ".join(text.split())
    lines: list[str] = []
    cur: list[str] = []
    for w in text.split():
        cand = " ".join(cur + [w])
        if cur and len(cand) > cpl and len(lines) + 1 < max_lines:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    return "\n".join(lines)


def chunk_caption_two_lines(
    text: str,
    start_s: float,
    end_s: float,
    *,
    max_chars_per_line: int | None = None,
    max_lines: int = 2,
    min_gap_s: float = 0.0,
    extra_acronyms: dict[str, str] | None = None,
) -> list[Cue]:
    """Proportionally chunk spoken text at sentence/clause boundaries so every word fits in <= max_lines (never [:2]).

    Defaults to `min_gap_s=0.0` for seamless burned-in captions; callers exporting sidecar `.srt`
    files should pass `min_gap_s >= publish_gate.sidecar.min_gap_frames / fps` (e.g. `0.08` at 30 fps).
    """
    if end_s <= start_s:
        raise ValueError(f"end_s ({end_s}) must exceed start_s ({start_s})")
    if max_lines < 1:
        raise ValueError(f"max_lines must be >= 1, got {max_lines}")
    if min_gap_s < 0:
        raise ValueError(f"min_gap_s must be >= 0, got {min_gap_s}")
    cpl = int(max_chars_per_line if max_chars_per_line is not None else hs("publish_gate.sidecar.max_chars_per_line"))
    clean = " ".join(normalize_display_acronyms(text, extra_acronyms).split())
    if not clean:
        return []
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(clean) if c.strip()]
    chunks: list[str] = []
    buf: list[str] = []
    for clause in clauses:
        c_words = clause.split()
        if buf and _fits_lines(buf + c_words, cpl, max_lines):
            buf.extend(c_words)
            continue
        if buf:
            chunks.extend(_split_words_to_chunks(buf, cpl, max_lines))
            buf = []
        if _fits_lines(c_words, cpl, max_lines):
            buf = list(c_words)
        else:
            chunks.extend(_split_words_to_chunks(c_words, cpl, max_lines))
    if buf:
        chunks.extend(_split_words_to_chunks(buf, cpl, max_lines))

    n = len(chunks)
    span = float(end_s - start_s)
    total_gap = min_gap_s * (n - 1) if n > 1 else 0.0
    usable = span - total_gap
    # SRT timestamps have 1 ms resolution; fail loudly if span cannot hold n non-empty cues plus requested gaps.
    if usable < n * 0.001 - 1e-9:
        raise ValueError(
            f"span {span:.3f}s too short for {n} cues with min_gap_s={min_gap_s:.3f}s"
        )
    weights = [max(1, len(ch)) for ch in chunks]
    total_w = float(sum(weights))
    cues: list[Cue] = []
    cum = 0.0
    prev_end = float(start_s)
    for idx, (ch, w) in enumerate(zip(chunks, weights)):
        raw_start = start_s + usable * (cum / total_w) + min_gap_s * idx
        c_start = round(raw_start, 3)
        if idx > 0:
            c_start = max(c_start, round(prev_end + min_gap_s, 3))
        cum += w
        raw_end = end_s if idx == n - 1 else start_s + usable * (cum / total_w) + min_gap_s * idx
        c_end = round(raw_end, 3)
        if c_end <= c_start:
            c_end = round(c_start + 0.001, 3)
        if idx == n - 1 and c_end > round(end_s, 3):
            c_end = round(end_s, 3)
        if c_end <= c_start:
            raise ValueError(f"cannot allocate positive duration for cue {idx + 1}/{n} inside [{start_s}, {end_s}]")
        cues.append(Cue(c_start, c_end, _wrap_lines(ch, cpl, max_lines)))
        prev_end = c_end
    return cues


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


def _norm_align_tok(tok: str) -> str:
    return re.sub(r"[^a-z0-9\u0621-\u064a\u0660-\u0669\u0671-\u06d3\u06f0-\u06f9]+", "", tok.lower())


def _ceil_ms(val: float) -> float:
    import math

    scaled = val * 1000.0
    if not math.isfinite(scaled):
        raise ValueError(f"timestamp overflow: {val!r}")
    return math.ceil(scaled - 1e-9) / 1000.0


def _to_finite_nonneg_float(raw: object, label: str) -> float:
    import math

    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"{label} must be a finite real number, got {raw!r}")
    try:
        val = float(raw)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{label} overflow or invalid number: {raw!r}") from None
    if not math.isfinite(val) or val < 0:
        raise ValueError(f"{label} must be finite and non-negative, got {raw!r}")
    return val


def align_asr_words_to_script(
    asr_words: list[dict],
    script_text: str,
    *,
    min_word_dur_s: float = 0.040,
    max_chunk_words: int = 8,
) -> list[dict]:
    """Map Whisper word timestamps onto canonical authored script tokens with zero-duration guard."""
    import difflib
    import math

    if isinstance(min_word_dur_s, bool) or not isinstance(min_word_dur_s, (int, float)):
        raise ValueError(f"min_word_dur_s must be a finite positive number, got {min_word_dur_s!r}")
    try:
        min_dur = float(min_word_dur_s)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"min_word_dur_s must be a finite positive number, got {min_word_dur_s!r}") from None
    if not math.isfinite(min_dur) or min_dur <= 0:
        raise ValueError(f"min_word_dur_s must be a finite positive number, got {min_word_dur_s!r}")
    if isinstance(max_chunk_words, bool) or not isinstance(max_chunk_words, int) or max_chunk_words < 0:
        raise ValueError(f"max_chunk_words must be a non-negative int, got {max_chunk_words!r}")

    script_tokens = [t for t in str(script_text or "").split() if t.strip()]
    if not script_tokens:
        return []
    cleaned_asr: list[dict] = []
    for w in asr_words or []:
        if not isinstance(w, dict):
            continue
        wt = str(w.get("word") or w.get("text") or "").strip()
        if not wt:
            continue
        s = _to_finite_nonneg_float(w.get("start", 0.0), "start")
        e = _to_finite_nonneg_float(w.get("end", s), "end")
        s_r = round(s, 3)
        e_r = round(e, 3)
        if e_r - s_r < min_dur:
            e_r = _ceil_ms(s_r + min_dur)
            if e_r <= s_r:
                raise ValueError(f"timestamp precision loss prevents non-zero duration: start={s!r}")
        cleaned_asr.append({"word": wt, "start": s_r, "end": e_r})
    if not cleaned_asr:
        return []

    ref_norm = [_norm_align_tok(t) for t in script_tokens]
    hyp_norm = [_norm_align_tok(w["word"]) for w in cleaned_asr]
    sm = difflib.SequenceMatcher(None, ref_norm, hyp_norm, autojunk=False)
    aligned: list[dict] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                hw = cleaned_asr[j1 + offset]
                aligned.append({"word": script_tokens[i1 + offset], "start": hw["start"], "end": hw["end"]})
        elif tag in ("replace", "delete"):
            if j2 > j1:
                span_s = cleaned_asr[j1]["start"]
                span_e = max(cleaned_asr[j2 - 1]["end"], span_s + min_dur * (i2 - i1))
            else:
                span_s = aligned[-1]["end"] if aligned else cleaned_asr[min(j1, len(cleaned_asr) - 1)]["start"]
                span_e = span_s + min_dur * (i2 - i1)
            step = (span_e - span_s) / max(1, i2 - i1)
            for k in range(i2 - i1):
                ws = round(span_s + k * step, 3)
                we = round(span_s + (k + 1) * step, 3)
                if we - ws < min_dur:
                    we = _ceil_ms(ws + min_dur)
                aligned.append({"word": script_tokens[i1 + k], "start": ws, "end": we})
    # Enforce monotonic non-overlapping durations >= min_dur
    for idx in range(len(aligned)):
        if idx > 0 and aligned[idx]["start"] < aligned[idx - 1]["end"]:
            aligned[idx]["start"] = aligned[idx - 1]["end"]
        if aligned[idx]["end"] - aligned[idx]["start"] < min_dur:
            aligned[idx]["end"] = _ceil_ms(aligned[idx]["start"] + min_dur)
    # Attach entity-preserving chunk_id strictly <= max_chunk_words
    if max_chunk_words > 0:
        cid = 0
        count = 0
        for idx, item in enumerate(aligned):
            # If this is the last slot in the chunk and current/next words form a hyphen/slash/extension join,
            # break early (when count > 0) so we stay strictly <= max_chunk_words without splitting the entity
            # or orphaning sentence-ending punctuation onto the next cue.
            if (
                max_chunk_words >= 2
                and count == max_chunk_words - 1
                and idx + 1 < len(aligned)
                and (
                    item["word"].endswith(("-", "/"))
                    or aligned[idx + 1]["word"].startswith((".", "-", "/"))
                )
            ):
                cid += 1
                count = 0
            item["chunk"] = cid
            count += 1
            if count >= max_chunk_words:
                cid += 1
                count = 0
    return aligned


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
