#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Find and download images from Wikimedia Commons with their licence recorded (own implementation; Wikimedia API terms: a
descriptive User-Agent, serial requests, at most one per second). Refuses anything that is not free to reuse.

  fetch_commons.py search "first flight 1903 photograph" [--limit 8]            # candidates with licence verdict, nothing downloaded
  fetch_commons.py get "File:Wright Flyer.jpg" --id flyer --project DIR         # download one + append to DIR/photos.json

Licence verdicts (policy, not legal advice; the owner decides the REVIEW rows):
  ALLOW   public domain, CC0, CC BY and CC BY-SA (any version; SA allowed by the owner, the owner, 2026-12-12): the credit line is
          built automatically (credit_line) and stored on the row, then printed in credits.md
  REFUSE  NC, ND, GFDL-only, fair use / non-free, unknown, or a licence string we cannot classify
Never run as a loop over many files; one image at a time, looked at before it goes into the film.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

API = "https://commons.wikimedia.org/w/api.php"
UA = "video-producer-motiongen/1.0 (https://github.com/the upstream repository; owner-run research tool)"
MAX_WIDTH = 2160   # request a scaled rendition, not the multi-megabyte original


def classify(licence_short: str, copyrighted: str = "", non_free: str = "") -> tuple[str, str]:
    """Pure: (verdict, reason) from the extmetadata fields."""
    s = (licence_short or "").strip().lower()
    if str(non_free).lower() in ("true", "1") or "fair use" in s or "non-free" in s:
        return "REFUSE", "non-free / fair use file"
    if not s:
        return "REFUSE", "no licence string"
    if re.search(r"(^|[\s-])(nc|nd)([\s-]|$)|noncommercial|no derivatives", s):
        return "REFUSE", "NC or ND licence"
    if s.startswith("gfdl") and "cc" not in s:
        return "REFUSE", "GFDL-only"
    if s.startswith("cc0") or "public domain" in s or s.startswith("pd") or str(copyrighted).lower() == "false":
        return "ALLOW", "public domain / CC0"
    if "cc by-sa" in s or "cc-by-sa" in s:
        return "ALLOW", "CC BY-SA: credit and licence link required; adaptations of the image stay BY-SA"
    if re.match(r"^cc[ -]by([ -]\d|$)", s):
        return "ALLOW", "CC BY: credit required"
    return "REFUSE", f"unrecognised licence '{licence_short}'"


def credit_line(title: str, author: str, licence: str, licence_url: str, source_url: str, via: str = "Wikimedia Commons") -> str:
    """Pure: the attribution line for a row (TASL: title, author, source, licence). Public domain and CC0 still get a courtesy line."""
    name = re.sub(r"^File:", "", title or "").rsplit(".", 1)[0] or "Untitled"
    lic = licence or "unknown licence"
    lic_part = f"{lic} ({licence_url})" if licence_url else lic
    who = author or "unknown author"
    return f"\u201c{name}\u201d by {who}, {lic_part}, via {via} ({source_url})"


def _get(params: dict) -> dict:
    url = API + "?" + urllib.parse.urlencode({**params, "format": "json", "formatversion": "2"})
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    time.sleep(1.1)
    return data


def _strip(v: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", v or "")).strip()


def info(title: str) -> dict:
    d = _get({"action": "query", "titles": title, "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": MAX_WIDTH})
    page = d["query"]["pages"][0]
    ii = page["imageinfo"][0]
    m = ii.get("extmetadata", {})
    g = lambda k: _strip((m.get(k) or {}).get("value", ""))
    verdict, why = classify(g("LicenseShortName"), g("Copyrighted"), g("NonFree"))
    return {"title": page["title"], "page_url": ii.get("descriptionurl", ""), "file_url": ii.get("thumburl") or ii["url"], "mime": ii.get("mime", ""),
            "width": ii.get("thumbwidth") or ii.get("width"), "licence": g("LicenseShortName"), "licence_url": g("LicenseUrl"),
            "author": g("Artist"), "credit": g("Credit"), "verdict": verdict, "reason": why}


def search(q: str, limit: int) -> list[dict]:
    d = _get({"action": "query", "list": "search", "srsearch": q, "srnamespace": "6", "srlimit": str(limit)})
    return [info(h["title"]) for h in d["query"]["search"]]


def get(title: str, pid: str, project: Path, allow_sa: bool) -> dict:
    meta = info(title)
    if meta["verdict"] != "ALLOW":
        raise SystemExit(f"{meta['verdict']}: {meta['title']}: {meta['reason']}")
    if not meta["author"]:
        raise SystemExit(f"REFUSE: {meta['title']}: no author recorded, a credit line cannot be written")
    ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(meta["mime"])
    if not ext:
        raise SystemExit(f"REFUSE: unsupported type {meta['mime']}")
    (project / "assets" / "photos").mkdir(parents=True, exist_ok=True)
    dest = project / "assets" / "photos" / f"{pid}{ext}"
    req = urllib.request.Request(meta["file_url"], headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        dest.write_bytes(r.read())
    time.sleep(1.1)
    entry = {"id": pid, "file": str(dest.relative_to(project)), "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(), "source": "wikimedia-commons",
             "source_url": meta["page_url"], "author": meta["author"], "licence": meta["licence"], "licence_url": meta["licence_url"],
             "verdict": meta["verdict"], "retrieved": date.today().isoformat(), "title": meta["title"],
             "credit": credit_line(meta["title"], meta["author"], meta["licence"], meta["licence_url"], meta["page_url"])}
    pj = project / "photos.json"
    rows = json.loads(pj.read_text(encoding="utf-8")) if pj.exists() else []
    rows = [r for r in rows if r.get("id") != pid] + [entry]
    pj.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    return entry


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("search", "get"):
        print(__doc__)
        return 2
    if argv[0] == "search":
        lim = int(argv[argv.index("--limit") + 1]) if "--limit" in argv else 8
        for m in search(argv[1], lim):
            print(f"{m['verdict']:6} {m['licence'] or '-':14} {m['title']}  | {m['author'][:40]}  | {m['page_url']}")
        return 0
    pid = argv[argv.index("--id") + 1]
    project = Path(argv[argv.index("--project") + 1])
    print(json.dumps(get(argv[1], pid, project, True), indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
