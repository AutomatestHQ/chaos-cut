#!/usr/bin/env python3
"""brand_isolation_check.py [--allow retro|automatest] [--strict-positive-manifests] KIT.json [PATH ...]: fail (exit 1) when a project carries branding that is not its own.
Default: an UNBRANDED project (neither retro nor Automatest). `--allow retro` / `--allow automatest` exempts that brand's own markers, so an
Automatest video is still checked for retro leaks (and the reverse). Covers render code too (.py, .sh): hard-coded badge text, default
brand strings and watermark names in a renderer count as leaks (agy anime-broadcast job: cold open, HUD, speaker plates, end card).

Strips negative-list keys (`forbidden_*`, `banned_*`, `disallowed_*`) from JSON/YAML manifests before content scanning so policy
negative lists never self-contaminate their own brand kit, while emitting a warning diagnostic (or failing with --strict-positive-manifests).
Signature colours are the brands' distinctive accents only (white/black are ignored)."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

MARKERS = {
    "retro": [r"one\s*more\s*game", r"\bOMG\b", r"pixel[\s_-]*presenter", r"retro[_-](studio|logo|intro|outro|stinger)", r"#?onemoregame"],
    "Automatest": [r"automatest", r"robo[\s_-]*owner", r"zen\s*shorts?"],
}
SIGNATURE_COLOURS = {"retro": {"#FFD54F", "#26C6DA", "#E52521", "#43B047", "#2D7B8E"}, "Automatest": {"#0060A8", "#00263F", "#FFB547", "#FFD08A"}}
TEXT_SUFFIXES = {".json", ".ts", ".tsx", ".js", ".md", ".txt", ".srt", ".vtt", ".yaml", ".yml", ".css", ".html", ".py", ".sh"}
NEGATIVE_KEY_RE = re.compile(r"^(forbidden|banned|disallowed)_", re.I)

ALLOW: set[str] = set()


def strip_negative_policy_keys(obj: Any, prefix: str = "") -> tuple[Any, list[str]]:
    """Recursively remove `forbidden_*`, `banned_*`, `disallowed_*` keys and return (cleaned, stripped_paths)."""
    stripped: list[str] = []
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            key_str = str(k)
            path = f"{prefix}.{key_str}" if prefix else key_str
            if NEGATIVE_KEY_RE.match(key_str):
                stripped.append(path)
                continue
            sub_val, sub_paths = strip_negative_policy_keys(v, path)
            cleaned[k] = sub_val
            stripped.extend(sub_paths)
        return cleaned, stripped
    if isinstance(obj, list):
        out_list: list[Any] = []
        for idx, item in enumerate(obj):
            sub_val, sub_paths = strip_negative_policy_keys(item, f"{prefix}[{idx}]")
            out_list.append(sub_val)
            stripped.extend(sub_paths)
        return out_list, stripped
    return obj, stripped


def scan_text(label: str, text: str, allow: set[str] | None = None) -> list[str]:
    exempt = ALLOW if allow is None else allow
    hits: list[str] = []
    for brand, pats in MARKERS.items():
        if brand.lower() in exempt:
            continue
        for p in pats:
            for m in re.finditer(p, text, re.I):
                hits.append(f"{label}: {brand} marker '{m.group(0)}'")
    for brand, cols in SIGNATURE_COLOURS.items():
        if brand.lower() in exempt:
            continue
        for c in re.findall(r"#[0-9A-Fa-f]{6}\b", text):
            if c.upper() in cols:
                hits.append(f"{label}: {brand} signature colour {c}")
    return hits


def _scan_manifest_text(label: str, path: Path, raw_text: str, allow: set[str]) -> tuple[list[str], list[str]]:
    """Strip negative-list keys on JSON/YAML files before scanning, returning (hits, stripped_key_paths)."""
    suf = path.suffix.lower()
    if suf == ".json":
        try:
            data = json.loads(raw_text)
        except ValueError:
            return scan_text(label, raw_text, allow), []
    elif suf in {".yaml", ".yml"}:
        try:
            data = yaml.safe_load(raw_text)
        except yaml.YAMLError:
            return scan_text(label, raw_text, allow), []
    else:
        return scan_text(label, raw_text, allow), []

    cleaned, neg_paths = strip_negative_policy_keys(data)
    if isinstance(cleaned, dict):
        cleaned.pop("_note", None)
        if isinstance(cleaned.get("colors"), dict):
            cleaned["colors"].pop("_note", None)
    serialized = json.dumps(cleaned, ensure_ascii=False)
    return scan_text(label, serialized, allow), neg_paths


def files_under(p: Path):
    if p.is_file():
        yield p
    elif p.is_dir():
        for f in sorted(p.rglob("*")):
            if f.is_file() and f.suffix.lower() in TEXT_SUFFIXES and "node_modules" not in f.parts:
                yield f


def main(argv) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    argv = list(argv)
    allow: set[str] = set()
    strict_positive = False
    while "--allow" in argv:
        i = argv.index("--allow")
        if i + 1 >= len(argv):
            print("error: --allow requires a brand name", file=sys.stderr)
            return 2
        allow.add(argv[i + 1].lower())
        del argv[i : i + 2]
    while "--strict-positive-manifests" in argv:
        strict_positive = True
        argv.remove("--strict-positive-manifests")
    if not argv:
        print("error: missing KIT.json argument", file=sys.stderr)
        return 2

    ALLOW.clear()
    ALLOW.update(allow)

    kit = Path(argv[0])
    kit_hits, kit_neg = _scan_manifest_text(kit.name, kit, kit.read_text(encoding="utf-8"), allow)
    hits = list(kit_hits)
    neg_warnings: list[tuple[str, str]] = [(kit.name, kp) for kp in kit_neg]

    for extra in argv[1:]:
        for f in files_under(Path(extra)):
            f_hits, f_neg = _scan_manifest_text(str(f), f, f.read_text(encoding="utf-8", errors="ignore"), allow)
            hits.extend(f_hits)
            neg_warnings.extend((str(f), kp) for kp in f_neg)

    for fname, kp in neg_warnings:
        msg = f"{fname}: negative-list key '{kp}' found in manifest; keep forbidden cross-brand lists in validator code only (positive-only manifests)"
        if strict_positive:
            hits.append(msg)
        else:
            print("WARN", msg)
    for h in hits:
        print("FAIL", h)
    print("PASS brand isolation" if not hits else f"{len(hits)} branding leak(s)")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
