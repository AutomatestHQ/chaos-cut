#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Block episode_pack redistribution of licences that forbid standalone raw-file sharing or commercial use."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_SHARED_SCRIPTS = str(Path(__file__).resolve().parents[3] / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
import verify_models  # noqa: E402

BLOCKED_REDISTRIBUTION = (
    "mixkit",
    "arphic",
    "clawd",
)

_FORBIDDEN_ALWAYS_RE = re.compile(
    r"(?i)(?:"
    r"cc[\s_-]*by[\s_-]*nc|cc[\s_-]*by[\s_-]*nd|"
    r"\b(?:nc|nd)\b|"
    r"\b(?:a?gpl|lgpl)(?:v?\d+(?:\.\d+)*)?(?:[-_a-z0-9.]*)?\b|"
    r"non[- ]?commercial|noncommercial|"
    r"proprietary|community|unverified|"
    r"all[- ]?rights[- ]?reserved|research[- ]?only|"
    r"dinov3|dino\s+license|prosperity|fish[- ]?audio|"
    r"wtfpl|sspl|bsd[- ]?4[- ]?clause"
    r")"
)
_CC_BY_RE = re.compile(r"(?i)\bcc[\s_-]*by(?:\b|[\s_-]*(?:sa|\d))")
_ALLOWED_SINGLE_TOKENS = frozenset({
    "mit", "apache-2.0", "bsd-2-clause", "bsd-3-clause", "isc",
    "cc0", "cc0-1.0", "ofl-1.1", "ufl-1.0", "unlicense", "zlib",
    "cc-by", "cc-by-1.0", "cc-by-2.0", "cc-by-2.5", "cc-by-3.0", "cc-by-4.0",
    "cc-by-sa", "cc-by-sa-1.0", "cc-by-sa-2.0", "cc-by-sa-2.5", "cc-by-sa-3.0", "cc-by-sa-4.0",
    "self-made", "self-synthesised", "self-synthesized", "own-recording",
    "owned", "original", "recorded", "fair-use", "public-domain",
    "royalty-free", "commercial-licensed", "ai-generated",
})
_PHRASE_NORM_RE = (
    (re.compile(r"(?i)\bcc\s+by\s+sa\s+([0-9.]+)\b"), r"cc-by-sa-\1"),
    (re.compile(r"(?i)\bcc\s+by\s+sa\b"), "cc-by-sa"),
    (re.compile(r"(?i)\bcc\s+by\s+([0-9.]+)\b"), r"cc-by-\1"),
    (re.compile(r"(?i)\bcc\s+by\b"), "cc-by"),
    (re.compile(r"(?i)\bpublic\s+domain\b"), "public-domain"),
    (re.compile(r"(?i)\bfair\s+use\b"), "fair-use"),
    (re.compile(r"(?i)\broyalty\s+free\b"), "royalty-free"),
    (re.compile(r"(?i)\bself\s+made\b"), "self-made"),
    (re.compile(r"(?i)\bself\s+synthesised\b"), "self-synthesised"),
    (re.compile(r"(?i)\bself\s+synthesized\b"), "self-synthesized"),
    (re.compile(r"(?i)\bown\s+recording\b"), "own-recording"),
    (re.compile(r"(?i)\bcommercial\s+licensed\b"), "commercial-licensed"),
    (re.compile(r"(?i)\bai\s+generated\b"), "ai-generated"),
)
_TOK_RE = re.compile(r"\(|\)|[^\s()]+")


def _norm(val: object) -> str:
    return verify_models.normalize_spdx(str(val or ""))


def _is_allowlisted_licence_expr(expr: str) -> bool:
    norm = _norm(expr)
    for pat, repl in _PHRASE_NORM_RE:
        norm = pat.sub(repl, norm)
    tokens = _TOK_RE.findall(norm)
    if not tokens:
        return False
    expect_operand = True
    depth = 0
    saw_id = False
    for tok in tokens:
        if tok == "(":
            if not expect_operand:
                return False
            depth += 1
            continue
        if tok == ")":
            if expect_operand or depth == 0:
                return False
            depth -= 1
            continue
        up = tok.upper()
        if up in ("OR", "AND"):
            if expect_operand:
                return False
            expect_operand = True
            continue
        if not expect_operand:
            return False
        if tok.lower() not in _ALLOWED_SINGLE_TOKENS:
            return False
        saw_id = True
        expect_operand = False
    return saw_id and not expect_operand and depth == 0


def _stringify_prov(val: object) -> str:
    if isinstance(val, dict):
        return json.dumps(val, ensure_ascii=False)
    return str(val or "")


def _expr_requires_attribution(expr: str) -> bool:
    """Return True if an allowlisted SPDX expression requires attribution (AND propagates, only OR waives)."""
    norm = _norm(expr)
    for pat, repl in _PHRASE_NORM_RE:
        norm = pat.sub(repl, norm)
    tokens = _TOK_RE.findall(norm)
    pos = 0

    def _parse_or() -> bool:
        nonlocal pos
        val = _parse_and()
        while pos < len(tokens) and tokens[pos].upper() == "OR":
            pos += 1
            rhs = _parse_and()
            val = val and rhs
        return val

    def _parse_and() -> bool:
        nonlocal pos
        val = _parse_atom()
        while pos < len(tokens) and tokens[pos].upper() == "AND":
            pos += 1
            rhs = _parse_atom()
            val = val or rhs
        return val

    def _parse_atom() -> bool:
        nonlocal pos
        tok = tokens[pos]
        if tok == "(":
            pos += 1
            val = _parse_or()
            pos += 1  # ")"
            return val
        pos += 1
        tl = tok.lower()
        return bool(_CC_BY_RE.search(tl)) and tl not in ("cc0", "cc0-1.0", "public-domain")

    return _parse_or() if tokens else True


def audit(rows: list[dict]) -> list[str]:
    fails: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            fails.append("invalid asset row: expected object")
            continue
        label = str(row.get("id") or row.get("name") or row.get("file") or "unnamed")
        lic_fields = [
            _norm(row.get(k))
            for k in ("licence", "license", "weights_licence", "code_licence", "backbone_licence")
        ]
        lic_parts = [p for p in lic_fields if p]
        lic_raw = " ".join(lic_parts).strip()
        primary_lic = _norm(row.get("licence") or row.get("license"))
        if not lic_raw:
            fails.append(f"{label}: missing or empty licence")
            continue
        ds_prov = _norm(_stringify_prov(row.get("dataset_provenance")))
        full_check = f"{lic_raw} {ds_prov}".strip()
        meta_blob = " ".join(
            _norm(_stringify_prov(row.get(k)))
            for k in ("licence", "license", "weights_licence", "code_licence", "backbone_licence", "dataset_provenance", "source", "source_url", "name", "id")
        ).lower()

        # 1. Always reject non-commercial / copyleft / ND / proprietary / unverified FIRST (before any CC-BY attribution allowance)
        m_forb = _FORBIDDEN_ALWAYS_RE.search(full_check)
        if m_forb:
            fails.append(f"{label}: licence forbidden for commercial use ({lic_raw!r}, matched {m_forb.group(0)!r})")
            continue

        # 2. Enforce allowlist on every declared licence axis (unknown tokens like WTFPL/SSPL-1.0/CUSTOM fail closed)
        axis_vals = [
            (k, _norm(row.get(k)))
            for k in ("licence", "license", "weights_licence", "code_licence", "backbone_licence")
            if _norm(row.get(k))
        ]
        bad_axis = next(((k, v) for k, v in axis_vals if not _is_allowlisted_licence_expr(v)), None)
        if bad_axis is not None:
            fails.append(f"{label}: unapproved or unknown {bad_axis[0]} ({bad_axis[1]!r})")
            continue
        if not axis_vals and not _is_allowlisted_licence_expr(primary_lic):
            fails.append(f"{label}: unapproved or unknown licence ({lic_raw!r})")
            continue

        # 3. CC-BY / CC-BY-SA attribution required whenever ANY declared axis requires it, independent of redistribute_raw
        needs_attr = any(_expr_requires_attribution(v) for _, v in axis_vals) if axis_vals else _expr_requires_attribution(primary_lic)
        if needs_attr:
            attr = str(row.get("attribution") or row.get("attribution_text") or "").strip()
            if not attr:
                fails.append(f"{label}: CC-BY asset lacks attribution")
                continue

        redistribute = bool(row.get("redistribute_raw", True))
        if not redistribute:
            continue

        # 4. Block standalone-redistribution-restricted sources/licences (CC0/public domain do NOT rescue these)
        if any(token in meta_blob for token in BLOCKED_REDISTRIBUTION):
            fails.append(f"{label}: licence/source forbids standalone redistribution ({lic_raw})")
            continue
    return fails


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest", type=Path)
    args = ap.parse_args(argv)
    try:
        payload = json.loads(args.manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"FAIL unreadable manifest: {exc}", file=sys.stderr)
        return 2
    rows = payload["assets"] if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        print("FAIL manifest assets must be a list", file=sys.stderr)
        return 2
    fails = audit(rows)
    for line in fails:
        print("FAIL " + line)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
