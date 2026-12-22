#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Search and download sound effects from Openverse (https://api.openverse.org, anonymous, no key) with the licence checked at
fetch time and the credit line written automatically. Shift-left stage 'rights': a sound that fails here never reaches the timeline.

  openverse_fetch.py search "whoosh transition" [--limit 8]          # candidates with verdict, nothing downloaded
  openverse_fetch.py get <openverse-id> --id whoosh1 --project DIR    # download + append DIR/sfx.json (licence, credit, sha256)

Policy (owner, 2026-12-12): ALLOW cc0, pdm (public domain mark) and by (credit required). REFUSE nc, nd and sa variants
(by-nc, by-nd, by-sa, by-nc-sa, by-nc-nd, sampling+, nc-sampling+) and anything else, unless the owner says otherwise.
Requests: a descriptive User-Agent, one at a time, at most one a second (anonymous Openverse is rate-limited).
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

API = "https://api.openverse.org/v1/audio/"
UA = "video-producer-motiongen/1.0 (https://github.com/MohabMohie/video-producer; owner-run, low volume)"
ALLOWED = {"cc0", "pdm", "by"}
MAX_S = 6.0   # an SFX longer than this is a bed or a song, not a transition sound


def classify(licence: str) -> tuple[str, str]:
    lic = (licence or "").strip().lower()
    if lic in ALLOWED:
        return "ALLOW", "credit required" if lic == "by" else "public domain / CC0"
    return "REFUSE", f"licence '{lic or 'none'}' not in the allow list (cc0, pdm, by)"


def credit_line(r: dict) -> str:
    lic = (r.get("license") or "").upper()
    ver = r.get("license_version") or ""
    name = "Public Domain Mark" if lic == "PDM" else ("CC0" if lic == "CC0" else f"CC {lic} {ver}".strip())
    return f"\u201c{r.get('title') or 'Untitled'}\u201d by {r.get('creator') or 'unknown'}, {name} ({r.get('license_url', '')}), via {r.get('source') or r.get('provider')} ({r.get('foreign_landing_url', '')})"


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.load(resp)
    time.sleep(1.1)
    return data


def search(q: str, limit: int) -> list[dict]:
    qs = urllib.parse.urlencode({"q": q, "license": ",".join(sorted(ALLOWED)), "page_size": str(limit)})
    return _get(API + "?" + qs).get("results", [])


def get(oid: str, sid: str, project: Path) -> dict:
    r = _get(API + urllib.parse.quote(oid) + "/")
    verdict, why = classify(r.get("license", ""))
    if verdict != "ALLOW":
        raise SystemExit(f"REFUSE {oid}: {why}")
    if not r.get("creator"):
        raise SystemExit(f"REFUSE {oid}: no creator, a credit line cannot be written")
    dur = (r.get("duration") or 0) / 1000.0
    if dur and dur > MAX_S:
        raise SystemExit(f"REFUSE {oid}: {dur:.1f} s is not a transition sound (max {MAX_S} s)")
    url = r["url"]
    ext = "." + (r.get("filetype") or url.rsplit(".", 1)[-1]).lower().strip(".")
    dest = project / "sfx" / f"{sid}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as resp:
        dest.write_bytes(resp.read())
    time.sleep(1.1)
    row = {"id": sid, "file": str(dest.relative_to(project)), "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(), "source": "openverse",
           "openverse_id": oid, "source_url": r.get("foreign_landing_url", ""), "author": r.get("creator", ""), "licence": r.get("license", ""),
           "licence_version": r.get("license_version", ""), "licence_url": r.get("license_url", ""), "provider": r.get("provider", ""),
           "retrieved": date.today().isoformat(), "title": r.get("title", ""), "credit": credit_line(r)}
    pj = project / "sfx.json"
    rows = json.loads(pj.read_text(encoding="utf-8")) if pj.exists() else []
    rows = [x for x in rows if x.get("id") != sid] + [row]
    pj.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    return row


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("search", "get"):
        print(__doc__)
        return 2
    if argv[0] == "search":
        lim = int(argv[argv.index("--limit") + 1]) if "--limit" in argv else 8
        for r in search(argv[1], lim):
            v, _ = classify(r.get("license", ""))
            print(f"{v:6} {r.get('license',''):4} {(r.get('duration') or 0)/1000:5.1f}s {r['id']}  {r.get('title','')[:40]} | {r.get('creator','')[:24]} | {r.get('foreign_landing_url','')}")
        return 0
    row = get(argv[1], argv[argv.index("--id") + 1], Path(argv[argv.index("--project") + 1]))
    print(json.dumps(row, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
