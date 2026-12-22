#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""BiDi word-level anchor firewall lint for ChaosCut motion compositing and joins.

Enforces word-level Arabic safety before rendering:
  PER_GLYPH_ARABIC_SPLIT     per-glyph split (split(''), Array.from, spread) on Arabic or unguarded text
  ARABIC_TRACKING_SPLIT      non-zero letterSpacing or tracking on Arabic or unguarded text
  ARABIC_SHARED_WORD_MORPH   non-whitespace-isolated Arabic SharedWord anchor or substring morph
  ARABIC_OPENING_ZOOM_THROUGH closed-counter opening() camera zoom-through on non-Latin/non-numeral glyphs

Whitespace-isolated Arabic/Latin word anchors (bidiRuns-safe) and Latin/numeral opening() glyphs pass.
Compatible with skills/motion-title-openers/scripts/opener_lint.py finding schema ({file, line, rule, message}).

Usage:
  python3 bidi_anchor_lint.py file.tsx [more .ts/.tsx ...] [--with-opener-lint] [--brand-kit path] [--json]
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
LATIN_NUM_RE = re.compile(r"^[A-Za-z0-9]+$")
ARABIC_IDENT_RE = re.compile(r"\b(arabic\w*|ar_(?:text|word|str|char|glyph|label|title)\w*|ar(?:Text|Word|Str|Char|Glyph|Label|Title)\w*)\b", re.I)

SPLIT_CALL_RE = re.compile(
    r"(?P<target>(?:[\"'`](?:\\.|[^\"'`])*[\"'`]|[\w.]+))\.split\(\s*(?:\"\"|'')\s*\)"
    r"|Array\.from\(\s*(?P<af>(?:[\"'`](?:\\.|[^\"'`])*[\"'`]|[\w.]+))\s*\)"
    r"|\[\s*\.\.\.\s*(?P<sp>(?:[\"'`](?:\\.|[^\"'`])*[\"'`]|[\w.]+))\s*\]"
)

LETTER_SPACING_RE = re.compile(
    r"(?:letterSpacing|letter-spacing)\s*[:=]\s*\{?\s*(?=\S)(?!0(?![\d.])|['\"]0(?:px|em|rem)?['\"]|['\"]normal['\"])(?P<val>[^,}\n>]+)"
)
TRACKING_PROP_RE = re.compile(
    r"\btracking\s*[:=]\s*\{?\s*(?=\S)(?!0(?![\d.])|['\"]0(?:px|em|rem)?['\"]|['\"]normal['\"])(?P<val>[^,}\n>]+)"
)
TRACKING_CLASS_RE = re.compile(r"\btracking-(?!normal\b|\[0(?:px|em|rem)?\])([a-z0-9._\-\[\]]+)")

SHARED_WORD_OPEN_RE = re.compile(r"<SharedWord\b|\bSharedWord\s*\(")
OPENING_CALL_RE = re.compile(r"\bopening\s*\(")

STR_PROP_RE = re.compile(r"\b(?P<k>text|phrase|line|source|anchor|word|token|match|morph|substring|glyph|char|letter|label)\s*[:=]\s*\{?\s*(?P<q>[\"'`])(?P<v>(?:\\.|(?!\2).)*)\2")
FIRST_STR_ARG_RE = re.compile(r"^\s*(?P<q>[\"'`])(?P<v>(?:\\.|(?!\1).)*)\1")
PARTIAL_FLAG_RE = re.compile(r"\b(?:partial|connected)\s*[:=]\s*\{?\s*true\b|\bkind\s*[:=]\s*['\"]substring['\"]")
SLICE_RE = re.compile(r"\.(?:slice|substring|substr)\s*\(")
LATIN_GUARD_RE = re.compile(r"""lang\s*===?\s*['"]en['"]|dir\s*===?\s*['"]ltr['"]|\bRTL-SAFE\b""")
JOINER_CHAR_RE = re.compile(r"[\u0640\u200D]")

OPENER_LINT_PATH = Path(__file__).resolve().parents[2] / "motion-title-openers" / "scripts" / "opener_lint.py"


def is_whitespace_isolated_arabic_token(text: str, token: str) -> bool:
    """Return True iff token is Arabic, single-word, present in text, and whitespace-isolated at every match."""
    if not token or any(ch.isspace() for ch in token) or not ARABIC_RE.search(token):
        return False
    found = False
    start = 0
    limit = len(text) - len(token)
    while start <= limit:
        idx = text.find(token, start)
        if idx == -1:
            break
        found = True
        left_ok = idx == 0 or text[idx - 1].isspace()
        end = idx + len(token)
        right_ok = end == len(text) or text[end].isspace()
        if not (left_ok and right_ok):
            return False
        start = idx + 1
    return found


def _strip_comments_preserve_lines(text: str) -> str:
    """Replace // and /* ... */ comments with spaces while keeping newlines and string literals intact."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str: str | None = None
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    out.append("  ")
                    i += 2
                    break
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_balanced(text: str, start: int, open_ch: str, close_ch: str) -> str:
    """Extract content from start (just after open_ch) up to the matching close_ch."""
    depth = 1
    i = start
    n = len(text)
    in_str: str | None = None
    while i < n and depth > 0:
        ch = text[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
            i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start:i]
        i += 1
    return text[start:]


def _extract_jsx_tag(text: str, start: int) -> str:
    """Extract body of a <SharedWord ...> tag starting right after '<SharedWord'."""
    i = start
    n = len(text)
    brace = 0
    in_str: str | None = None
    while i < n:
        ch = text[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
            i += 1
            continue
        if ch == "{":
            brace += 1
        elif ch == "}" and brace > 0:
            brace -= 1
        elif ch == ">" and brace == 0:
            return text[start:i]
        i += 1
    return text[start:]


def _has_guard(raw_lines: list[str], line_idx: int, lookback: int) -> bool:
    ctx = "\n".join(raw_lines[max(0, line_idx - lookback): line_idx + 1])
    return bool(LATIN_GUARD_RE.search(ctx))


def _line_no(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def lint_text(name: str, text: str) -> list[dict]:
    """Run the BiDi word-level anchor firewall on source text. Returns opener_lint-compatible findings."""
    raw_lines = text.splitlines()
    code = _strip_comments_preserve_lines(text)
    code_lines = code.splitlines()
    findings: list[dict] = []

    def add(rule: str, line: int, msg: str) -> None:
        findings.append({"file": name, "line": line, "rule": rule, "message": msg})

    for idx, line in enumerate(code_lines):
        # 1. Per-glyph Arabic splits
        for m in SPLIT_CALL_RE.finditer(line):
            expr = m.group("target") or m.group("af") or m.group("sp") or ""
            is_arabic_expr = bool(ARABIC_RE.search(expr) or ARABIC_IDENT_RE.search(expr))
            if is_arabic_expr or not _has_guard(raw_lines, idx, 6):
                add(
                    "PER_GLYPH_ARABIC_SPLIT",
                    idx + 1,
                    f"per-glyph split on '{expr.strip()}' breaks Arabic cursive shaping; use bidiRuns word-level tokens",
                )

        # 2. Arabic letter-spacing / tracking splits
        has_arabic_ctx = bool(
            ARABIC_RE.search("\n".join(code_lines[max(0, idx - 2): idx + 3]))
            or ARABIC_IDENT_RE.search("\n".join(code_lines[max(0, idx - 2): idx + 3]))
        )
        for rx in (LETTER_SPACING_RE, TRACKING_PROP_RE, TRACKING_CLASS_RE):
            if rx.search(line):
                if has_arabic_ctx or not _has_guard(raw_lines, idx, 1):
                    add(
                        "ARABIC_TRACKING_SPLIT",
                        idx + 1,
                        "non-zero letterSpacing/tracking breaks Arabic cursive joins; use 0 for Arabic runs",
                    )
                    break

    # 3. Connected-form Arabic SharedWord morphs
    for m in SHARED_WORD_OPEN_RE.finditer(code):
        ln = _line_no(code, m.start())
        token = m.group(0)
        if token.startswith("<"):
            body = _extract_jsx_tag(code, m.end())
        else:
            body = _extract_balanced(code, m.end(), "(", ")")

        props: dict[str, str] = {}
        for pm in STR_PROP_RE.finditer(body):
            props[pm.group("k")] = pm.group("v")

        if not token.startswith("<"):
            args: list[str] = []
            buf: list[str] = []
            quote: str | None = None
            esc = False
            depth = 0
            for ch in body:
                if esc:
                    buf.append(ch); esc = False; continue
                if ch == "\\" and quote is not None:
                    buf.append(ch); esc = True; continue
                if quote is not None:
                    buf.append(ch)
                    if ch == quote:
                        quote = None
                    continue
                if ch in ("'", '"', "`"):
                    quote = ch; buf.append(ch)
                elif ch in ("(", "[", "{"):
                    depth += 1; buf.append(ch)
                elif ch in (")", "]", "}"):
                    depth = max(0, depth - 1); buf.append(ch)
                elif ch == "," and depth == 0:
                    part = "".join(buf).strip()
                    if part:
                        args.append(part)
                    buf = []
                else:
                    buf.append(ch)
            tail = "".join(buf).strip()
            if tail:
                args.append(tail)
            if len(args) >= 2:
                m0 = FIRST_STR_ARG_RE.match(args[0])
                m1 = FIRST_STR_ARG_RE.match(args[1])
                if m0 and "text" not in props:
                    props["text"] = m0.group("v")
                if m1 and "anchor" not in props:
                    props["anchor"] = m1.group("v")
            elif len(args) == 1:
                m0 = FIRST_STR_ARG_RE.match(args[0])
                if m0 and "anchor" not in props:
                    props["anchor"] = m0.group("v")

        context_text = props.get("text") or props.get("phrase") or props.get("line") or props.get("source")
        anchor = props.get("anchor") or props.get("word") or props.get("token") or props.get("match") or props.get("morph")
        substring_val = props.get("substring")

        if substring_val is not None and ARABIC_RE.search(substring_val):
            add(
                "ARABIC_SHARED_WORD_MORPH",
                ln,
                f"Arabic substring morph '{substring_val}' in SharedWord breaks connected forms; anchor full whitespace-isolated words",
            )
            continue

        if (PARTIAL_FLAG_RE.search(body) or SLICE_RE.search(body)) and (
            ARABIC_RE.search(body) or ARABIC_IDENT_RE.search(body)
        ):
            add(
                "ARABIC_SHARED_WORD_MORPH",
                ln,
                "partial/sliced Arabic SharedWord morph breaks cursive joins; anchor full whitespace-isolated words",
            )
            continue

        if anchor and ARABIC_RE.search(anchor):
            if JOINER_CHAR_RE.search(anchor) or any(ch.isspace() for ch in anchor):
                add(
                    "ARABIC_SHARED_WORD_MORPH",
                    ln,
                    f"Arabic SharedWord anchor '{anchor}' must be a single whitespace-isolated word without tatweel/ZWJ",
                )
            elif context_text is not None and not is_whitespace_isolated_arabic_token(context_text, anchor):
                add(
                    "ARABIC_SHARED_WORD_MORPH",
                    ln,
                    f"connected-form Arabic SharedWord morph '{anchor}' is not whitespace-isolated in '{context_text}'",
                )

    # 4. Closed-counter opening() camera zoom-through restricted to Latin/numeral glyphs
    for m in OPENING_CALL_RE.finditer(code):
        ln = _line_no(code, m.start())
        body = _extract_balanced(code, m.end(), "(", ")")
        val: str | None = None
        first_str = FIRST_STR_ARG_RE.match(body)
        if first_str:
            val = first_str.group("v")
        else:
            for pm in STR_PROP_RE.finditer(body):
                if pm.group("k") in ("glyph", "char", "letter", "text", "word", "label"):
                    val = pm.group("v")
                    break
        if val is not None:
            if not val or not LATIN_NUM_RE.match(val):
                add(
                    "ARABIC_OPENING_ZOOM_THROUGH",
                    ln,
                    f"opening() camera zoom-through glyph '{val}' must be ASCII Latin or numeral only (Arabic forbidden)",
                )
        elif ARABIC_RE.search(body) or ARABIC_IDENT_RE.search(body):
            add(
                "ARABIC_OPENING_ZOOM_THROUGH",
                ln,
                "opening() camera zoom-through cannot target Arabic identifiers; restrict to Latin/numeral glyphs",
            )

    return findings


def _load_opener_lint():
    if not OPENER_LINT_PATH.is_file():
        return None
    spec = importlib.util.spec_from_file_location("opener_lint", OPENER_LINT_PATH)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def lint_with_opener(name: str, text: str, brand_kit: Path | None = None) -> list[dict]:
    """Run bidi_anchor_lint plus read-only opener_lint compatibility check if opener_lint.py exists."""
    findings = lint_text(name, text)
    opener = _load_opener_lint()
    if opener is not None:
        fam = opener.title_family(brand_kit) if brand_kit else opener.title_family()
        findings.extend(opener.lint_text(name, text, fam))
    return findings


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    with_opener = "--with-opener-lint" in argv
    kit: str | None = None
    if "--brand-kit" in argv:
        idx = argv.index("--brand-kit")
        if idx + 1 >= len(argv):
            print("missing value for --brand-kit", file=sys.stderr)
            return 2
        kit = argv[idx + 1]
    skip_idx = set()
    if kit is not None:
        i = argv.index("--brand-kit")
        skip_idx.update((i, i + 1))
    files = [a for i, a in enumerate(argv) if i not in skip_idx and not a.startswith("--")]
    if not files:
        print(__doc__)
        return 2
    findings: list[dict] = []
    kit_path = Path(kit) if kit else None
    for f in files:
        src = Path(f).read_text(encoding="utf-8")
        findings.extend(lint_with_opener(f, src, kit_path) if with_opener else lint_text(f, src))
    if as_json:
        print(json.dumps({"ok": not findings, "findings": findings}, indent=1))
    else:
        for x in findings:
            print(f"{x['file']}:{x['line']}: {x['rule']}: {x['message']}")
        print("bidi_anchor_lint: " + ("PASS" if not findings else f"FAIL ({len(findings)} finding(s))"))
    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
