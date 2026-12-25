#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Plan ChaosCut lesson beats from ReadKnit CLI / ChaosBrain hydrated Markdown docs."""
from __future__ import annotations

import math
import re
from typing import Any

SCHEMA = "chaoscut-doc-beats/1"
MAX_MARKDOWN_BYTES = 16 * 1024 * 1024
ALLOWED_SPDX = frozenset({"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "CC-BY-4.0", "CC0-1.0"})
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
FENCE_RE = re.compile(r"^(`{3,}|~{3,})")
TABLE_DIV_RE = re.compile(r"^\|?\s*:?-{3,}:?(?:\s*\|\s*:?-{3,}:?)+\s*\|?$")


def validate_source_spdx(spdx: str) -> str:
    if not isinstance(spdx, str):
        raise ValueError(f"disallowed SPDX type: {type(spdx).__name__}")
    norm = spdx.strip()
    if norm not in ALLOWED_SPDX:
        raise ValueError(f"disallowed SPDX: {norm or '<empty>'}")
    return norm


def _tok(text: str) -> int:
    return len(re.findall(r"\S+", text))


def _is_row(line: str) -> bool:
    s = line.strip()
    return s.startswith("|") and s.endswith("|") and "|" in s[1:-1]


def _is_table_div(line: str) -> bool:
    return bool(TABLE_DIV_RE.match(line.strip()))


def _split_table(lines: list[str], cap: int) -> list[str]:
    if len(lines) < 3 or _tok("\n".join(lines)) <= cap:
        return ["\n".join(lines)]
    hdr = lines[:2]
    htok = _tok("\n".join(hdr))
    out, cur, ctok = [], list(hdr), htok
    for row in lines[2:]:
        rtok = _tok(row)
        if len(cur) > 2 and ctok + rtok > cap:
            out.append("\n".join(cur))
            cur, ctok = list(hdr) + [row], htok + rtok
        else:
            cur.append(row)
            ctok += rtok
    return out + (["\n".join(cur)] if len(cur) > 2 else [])


def _parse_blocks(md: str) -> list[tuple[str, str, list[str]]]:
    lines, blocks, stack, i = md.splitlines(), [], [], 0
    while i < len(lines):
        ln = lines[i]
        if not ln.strip():
            i += 1
            continue
        if m := HEADING_RE.match(ln):
            lvl = len(m.group(1))
            stack = [(l, t) for l, t in stack if l < lvl] + [(lvl, m.group(2).strip())]
            i += 1
            continue
        crumbs = [t for _, t in stack]
        if fm := FENCE_RE.match(ln.lstrip()):
            end_mk, buf, i = fm.group(1)[0] * len(fm.group(1)), [ln], i + 1
            while i < len(lines):
                buf.append(lines[i])
                i += 1
                if buf[-1].lstrip().startswith(end_mk):
                    break
            blocks.append(("code", "\n".join(buf), crumbs))
        elif ln.lstrip().startswith("$$"):
            buf, i = [ln], i + 1
            if not (ln.strip().endswith("$$") and len(ln.strip()) > 2):
                while i < len(lines):
                    buf.append(lines[i])
                    i += 1
                    if buf[-1].rstrip().endswith("$$"):
                        break
            blocks.append(("math", "\n".join(buf), crumbs))
        elif i + 1 < len(lines) and _is_row(ln) and _is_table_div(lines[i + 1]):
            buf, i = [ln, lines[i + 1]], i + 2
            while i < len(lines) and _is_row(lines[i]):
                buf.append(lines[i])
                i += 1
            blocks.append(("table", "\n".join(buf), crumbs))
        else:
            buf, i = [ln], i + 1
            while i < len(lines) and lines[i].strip():
                if HEADING_RE.match(lines[i]) or FENCE_RE.match(lines[i].lstrip()) or lines[i].lstrip().startswith("$$"):
                    break
                if i + 1 < len(lines) and _is_row(lines[i]) and _is_table_div(lines[i + 1]):
                    break
                buf.append(lines[i])
                i += 1
            blocks.append(("prose", "\n".join(buf), crumbs))
    return blocks


def plan_lesson_beats(
    markdown_text: str, *, spdx: str, source_id: str, max_beat_tokens: int = 180, wpm: int = 145
) -> dict[str, Any]:
    if not isinstance(markdown_text, str):
        raise ValueError("markdown_text must be a string")
    if len(markdown_text.encode("utf-8")) > MAX_MARKDOWN_BYTES:
        raise ValueError(f"markdown_text exceeds {MAX_MARKDOWN_BYTES} byte cap")
    checked = validate_source_spdx(spdx)
    if not isinstance(source_id, str):
        raise ValueError("source_id must be a string")
    sid = source_id.strip()
    if (
        not sid
        or isinstance(max_beat_tokens, bool)
        or isinstance(wpm, bool)
        or not isinstance(max_beat_tokens, int)
        or not isinstance(wpm, (int, float))
        or not math.isfinite(float(wpm))
        or max_beat_tokens < 1
        or wpm < 1
    ):
        raise ValueError("invalid source_id, max_beat_tokens, or wpm")
    units: list[tuple[str, str, list[str]]] = []
    for k, t, c in _parse_blocks(markdown_text):
        for p in (_split_table(t.splitlines(), max_beat_tokens) if k == "table" else [t]):
            units.append((k, p, c))
    beats, buf, bcrumbs, btok = [], [], [], 0

    def flush() -> None:
        if not buf:
            return
        body = "\n\n".join(t for _, t in buf)
        toks = _tok(body)
        beats.append({
            "index": len(beats), "hud_title": " > ".join(bcrumbs) or sid,
            "breadcrumbs": list(bcrumbs), "text": body, "tokens": toks,
            "est_seconds": round(toks / wpm * 60.0, 2),
            "has_code": any(k == "code" for k, _ in buf),
            "has_math": any(k == "math" for k, _ in buf),
            "has_table": any(k == "table" for k, _ in buf),
        })
        buf.clear()

    for k, t, c in units:
        ut = _tok(t)
        if buf and (c != bcrumbs or btok + ut > max_beat_tokens):
            flush()
            btok = 0
        if not buf:
            bcrumbs = c
        buf.append((k, t))
        btok += ut
        if k == "table" and ut > max_beat_tokens:
            flush()
            btok = 0
    flush()
    return {
        "schema": SCHEMA, "source_id": sid, "spdx": checked,
        "attribution": {"source_id": sid, "spdx": checked},
        "total_seconds": round(sum(b["est_seconds"] for b in beats), 2), "beats": beats,
    }
