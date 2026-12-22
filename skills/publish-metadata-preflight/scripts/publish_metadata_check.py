#!/usr/bin/env python3
"""Lint a publish-metadata json BEFORE it is shown to the owner for a yes. Never publishes anything.
Usage: publish_metadata_check.py data/publish_metadata.json [--rtl] [--json]
Expected shape (any platform keys may be absent): {"youtubeShorts":{"title","description","pinnedComment"},"youtube":{"title","description","pinnedComment"},"tiktok":{"caption"}} or flat {"title","description","pinned_comment","tags"}
Checks: required fields present; YouTube title <= 100 chars (aim <= 70 so it is not cut on mobile); description <= 5000; TikTok caption <= 2200;
        hashtags: YouTube <= 15 (more than 15 are ignored by YouTube); zero #NN episode numbers in title/caption;
        --rtl: every non-blank line of Arabic-first copy starts with an Arabic letter.
Exit 1 on any FAIL, 2 on bad input/JSON. Read-only."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import unicodedata
from typing import Any

AR = re.compile(r"[\u0600-\u06FF]")
EPISODE_NUM_RE = re.compile(r"(?:^|\s)#\d{1,3}(?:\b|$)|\bep(?:isode)?\s*#?\d{1,3}\b", re.IGNORECASE)


def first_char_ok(line: str) -> bool:
    for ch in line.strip():
        if ch.isalpha() and unicodedata.category(ch) != "Lm":
            return bool(AR.match(ch))
    return True


def lines_ok(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip() and not first_char_ok(ln)]


def check_metadata(d: dict[str, Any], rtl: bool = False) -> tuple[int, list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    bad = 0

    def rep(ok: bool, msg: str) -> None:
        nonlocal bad
        checks.append({"status": "PASS" if ok else "FAIL", "message": msg})
        if not ok:
            bad += 1

    if not isinstance(d, dict):
        rep(False, "metadata JSON root must be an object")
        return 1, checks

    def _nonempty_str(v: Any) -> bool:
        return isinstance(v, str) and bool(v.strip())

    def _check_youtube(prefix: str, block: dict[str, Any]) -> None:
        for k in ("title", "description"):
            rep(_nonempty_str(block.get(k)), f"{prefix}{k} present")
        t = block.get("title") if isinstance(block.get("title"), str) else ""
        rep(len(t) <= 100, f"{prefix}title length {len(t)} <= 100 (aim <= 70)")
        rep(not EPISODE_NUM_RE.search(t), f"{prefix}title has zero #NN episode numbers")
        desc = block.get("description") if isinstance(block.get("description"), str) else ""
        rep(len(desc) <= 5000, f"{prefix}description <= 5000")
        tags = re.findall(r"#\S+", desc)
        rep(len(tags) <= 15, f"{prefix}{len(tags)} hashtags <= 15")
        for k in ("pinnedComment", "pinned_comment"):
            if k in block and block[k] is not None and not isinstance(block[k], str):
                rep(False, f"{prefix}{k} must be a string")
        if rtl:
            for k in ("title", "description", "pinnedComment", "pinned_comment"):
                if k in ("title", "description"):
                    b = lines_ok(block.get(k) if isinstance(block.get(k), str) else "")
                    rep(not b, f"{prefix}{k} Arabic-first lines" + (f": {b[:2]}" if b else ""))
                elif k in block and isinstance(block[k], str):
                    b = lines_ok(block[k])
                    rep(not b, f"{prefix}{k} Arabic-first lines" + (f": {b[:2]}" if b else ""))

    for key in ("youtubeShorts", "youtube"):
        if key in d:
            blk = d.get(key)
            if isinstance(blk, dict) and blk:
                _check_youtube(f"{key}.", blk)
            else:
                rep(False, f"{key} must be a non-empty object")
    if "tiktok" in d:
        tk = d.get("tiktok")
        if isinstance(tk, dict) and tk:
            c = tk.get("caption") if isinstance(tk.get("caption"), str) else ""
            rep(_nonempty_str(tk.get("caption")), "tiktok.caption present")
            rep(len(c) <= 2200, f"tiktok caption {len(c)} <= 2200")
            rep(not EPISODE_NUM_RE.search(c), "tiktok.caption has zero #NN episode numbers")
            if rtl:
                b = lines_ok(c)
                rep(not b, "tiktok caption Arabic-first" + (f": {b[:2]}" if b else ""))
        else:
            rep(False, "tiktok must be a non-empty object")
    if any(k in d for k in ("title", "description")):
        _check_youtube("", d)
    if not checks:
        rep(False, "metadata JSON has no recognised keys (expected youtubeShorts, youtube, tiktok, or flat title/description)")
    return (1 if bad else 0), checks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Lint publish_metadata.json before owner approval.")
    ap.add_argument("metadata_json", type=Path)
    ap.add_argument("--rtl", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        if not args.metadata_json.is_file():
            raise FileNotFoundError(f"Metadata file not found: {args.metadata_json}")
        data = json.loads(args.metadata_json.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Metadata root must be a JSON object.")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    rc, checks = check_metadata(data, rtl=args.rtl)
    if args.json:
        print(json.dumps({"ok": rc == 0, "checks": checks, "publishesNothing": True}, ensure_ascii=False, indent=2))
    else:
        for item in checks:
            print(f"{item['status']} {item['message']}")
        print("owner yes still required: channel + final text + visibility (default unlisted). This script publishes nothing.")
    return rc


if __name__ == "__main__":
    sys.exit(main())
