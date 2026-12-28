#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shared helpers for the narration render recipe (stdlib plus numpy for audio decode).

Used by plan_chunks.py, render_chunks.py, asr_check.py, pick_takes.py and final_asr.py:
  - the pronunciation lexicon (pronunciation-lexicon.tsv): TTS-input respellings and ASR aliases
  - one text normaliser, so the script and the ASR hypothesis are compared the same way
  - edit distance and an ffmpeg-based 16 kHz decoder (PyAV is never used: its version clashed with faster-whisper on the GPU workstation)
"""
from __future__ import annotations

import csv
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_LEXICON = HERE / "pronunciation-lexicon.tsv"
# The approved best-of-6 seed set (skills/tts-best-of-n-take-selection). 9999 first: it is the chain default.
SEEDS = [9999, 1234, 2024, 3141, 4096, 7777]
APPLY_VALUES = ("always", "on_slip", "never")

_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty", 7: "seventy", 8: "eighty", 9: "ninety"}


def number_words(n: int) -> str:
    """0-99 as spoken words; larger numbers are returned as digits (write them as words in the script instead)."""
    if 0 <= n < 20:
        return _ONES[n]
    if 20 <= n < 100:
        t, o = divmod(n, 10)
        return _TENS[t] + ("" if o == 0 else " " + _ONES[o])
    return str(n)


def load_lexicon(path: str | Path | None = None) -> list[dict]:
    """Rows of the lexicon TSV (columns: term, tts_spelling, apply, asr_aliases, evidence, note). '#' lines are comments."""
    p = Path(path) if path else DEFAULT_LEXICON
    if not p.is_file():
        raise SystemExit(f"lexicon not found: {p}")
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    rows = list(csv.DictReader(lines, delimiter="\t"))
    for r in rows:
        r["apply"] = (r.get("apply") or "never").strip()
        if r["apply"] not in APPLY_VALUES:
            raise SystemExit(f"lexicon row {r.get('term')!r}: apply must be one of {APPLY_VALUES}, got {r['apply']!r}")
        for k in ("term", "tts_spelling", "asr_aliases", "evidence", "note"):
            r[k] = (r.get(k) or "").strip()
    return rows


CODE_EXT_SPOKEN: dict[str, str] = {
    "py": "dot pie",
    "json": "dot jay-son",
    "toml": "dot tommel",
    "yaml": "dot yammel",
    "yml": "dot yammel",
    "md": "dot M D",
    "sh": "dot S H",
    "ts": "dot T S",
    "tsx": "dot T S X",
    "js": "dot J S",
    "sql": "dot sequel",
}
_CODE_EXT_RE = re.compile(
    r"(?<![A-Za-z0-9_/])([A-Za-z0-9_-]+)\.(" + "|".join(sorted(CODE_EXT_SPOKEN, key=len, reverse=True)) + r")(?![A-Za-z0-9_])"
)
_CODE_EXT_ASR_FOLDS: tuple[tuple[str, str], ...] = (
    ("dot pie", "py"),
    ("dot jay son", "json"),
    ("dot jason", "json"),
    ("dot tommel", "toml"),
    ("dot yammel", "yaml"),
    ("dot m d", "md"),
    ("dot s h", "sh"),
    ("dot t s x", "tsx"),
    ("dot t s", "ts"),
    ("dot j s", "js"),
    ("dot sequel", "sql"),
)


def expand_code_extensions_for_tts(text: str) -> str:
    """Expand code filenames (<stem>.<ext>) to spoken forms for TTS input only (e.g. 'guard.py' -> 'guard dot pie')."""
    return _CODE_EXT_RE.sub(lambda m: f"{m.group(1)} {CODE_EXT_SPOKEN[m.group(2).lower()]}", text)


def find_tts_respelling_leaks(display_text: str, rows: list[dict] | None = None) -> list[str]:
    """Return any TTS-only phonetic respellings (e.g. 'dot pie', 'Auto-muh-test') that leaked into captions or SRTs."""
    leaks: list[str] = []
    low = display_text.lower()
    for spoken in dict.fromkeys(CODE_EXT_SPOKEN.values()):
        pat = r"(?<![a-z0-9])" + re.escape(spoken.lower()) + r"(?![a-z0-9])"
        if re.search(pat, low):
            leaks.append(spoken)
    for r in rows or []:
        sp = (r.get("tts_spelling") or "").strip()
        term = (r.get("term") or "").strip()
        if sp and sp.lower() != term.lower():
            pat = r"(?<![A-Za-z0-9])" + re.escape(sp) + r"(?![A-Za-z0-9])"
            if re.search(pat, display_text, flags=re.I):
                leaks.append(sp)
    return leaks


def apply_lexicon(text: str, rows: list[dict], modes: set[str], *, expand_extensions: bool = True) -> str:
    """Respell terms for the TTS INPUT only (never for the ASR reference, captions or the delivered script)."""
    if expand_extensions:
        text = expand_code_extensions_for_tts(text)
    for r in rows:
        if r["apply"] in modes and r["tts_spelling"] and r["tts_spelling"] != r["term"]:
            pat = r"(?<![A-Za-z0-9])" + re.escape(r["term"]) + r"(?![A-Za-z0-9])"
            text = re.sub(pat, r["tts_spelling"].replace("\\", "\\\\"), text)
    return text


def _basic(s: str) -> str:
    s = s.lower().replace("-", " ").replace("\u2019", "'")
    s = re.sub(r"\d+", lambda m: " " + number_words(int(m.group())) + " ", s)
    s = re.sub(r"[^a-z' ]", " ", s)
    return " ".join(s.split())


def norm_tokens(text: str, rows: list[dict] | None = None) -> list[str]:
    """Lowercase words with digits spelled out and lexicon/code-extension ASR aliases folded onto the canonical term."""
    s = _basic(text)
    for spoken, ext in _CODE_EXT_ASR_FOLDS:
        s = re.sub(r"(?<![a-z'])" + re.escape(spoken) + r"(?![a-z'])", ext, s)
    for r in rows or []:
        canon = _basic(r["term"])
        for alias in filter(None, (a.strip() for a in r["asr_aliases"].split("|"))):
            a = _basic(alias)
            if a and a != canon:
                s = re.sub(r"(?<![a-z'])" + re.escape(a) + r"(?![a-z'])", canon, s)
    return s.split()


def edit_distance(a: list[str], b: list[str]) -> int:
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] != b[j - 1]))
        prev = cur
    return prev[-1]


def load16(path: str):
    """Decode any audio file to 16 kHz mono float32 with ffmpeg (numpy array). Avoids PyAV entirely."""
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True, check=True, timeout=180).stdout
    return np.frombuffer(raw, dtype=np.float32)
