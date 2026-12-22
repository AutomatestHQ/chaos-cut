#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Every image in the film must have a licence row. Run it at the moment an image is added (shift-left stage 'broll'), not at the end.

  licence_log_check.py PROJECT [--write-credits]      # PROJECT/photos.json, files under PROJECT

A row needs: id, file (exists, sha256 matches when given), and ONE of
  source=wikimedia-commons|other-free  + source_url (https) + author + licence in the allow list (PD, CC0, CC BY, CC BY-SA)
                                       + retrieved date; CC BY and BY-SA rows also need the credit line
  owner_supplied=true                  + note naming who supplied it
  ai_generated=true                    + generator + provenance_note (see skills/ai-generated-asset-provenance); never evidence of a real event
Exit 0 pass, 1 fail. --write-credits writes PROJECT/credits.md from the rows.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ALLOWED = re.compile(r"^(public domain|pd[- ]|pdm|cc0|cc[ -]by[ -]\d|cc[ -]by[ -]sa[ -]\d)", re.I)   # CC BY-SA allowed with credit (owner, 2026-12-12)
REFUSED = re.compile(r"(^|[\s-])(nc|nd)([\s-]|$)", re.I)


def check(project: Path) -> list[str]:
    pj = project / "photos.json"
    if not pj.is_file():
        return ["photos.json missing"]
    errs: list[str] = []
    ids: set[str] = set()
    for i, r in enumerate(json.loads(pj.read_text(encoding="utf-8"))):
        rid = r.get("id") or f"#{i}"
        if rid in ids:
            errs.append(f"{rid}: duplicate id")
        ids.add(rid)
        f = project / r.get("file", "")
        if not r.get("file") or not f.is_file():
            errs.append(f"{rid}: file missing")
        elif r.get("sha256") and hashlib.sha256(f.read_bytes()).hexdigest() != r["sha256"]:
            errs.append(f"{rid}: sha256 differs from the log (file changed after logging)")
        if r.get("owner_supplied"):
            if not r.get("note"):
                errs.append(f"{rid}: owner_supplied needs a note saying who supplied it")
        elif r.get("ai_generated"):
            for k in ("generator", "provenance_note"):
                if not r.get(k):
                    errs.append(f"{rid}: ai_generated needs {k}")
        else:
            if not str(r.get("source_url", "")).startswith("https://"):
                errs.append(f"{rid}: source_url must be https")
            if not r.get("author"):
                errs.append(f"{rid}: author missing (no credit line possible)")
            lic = str(r.get("licence", ""))
            if REFUSED.search(lic) or not ALLOWED.match(lic):
                errs.append(f"{rid}: licence '{lic}' not allowed (public domain, CC0, CC BY, CC BY-SA; never NC or ND)")
            if re.match(r"^cc[ -]by", lic, re.I) and not r.get("credit"):
                errs.append(f"{rid}: CC BY / BY-SA row needs its credit line (fetch_commons.py writes it)")
            if not r.get("retrieved"):
                errs.append(f"{rid}: retrieved date missing")
    return errs


def credits(project: Path) -> str:
    rows = json.loads((project / "photos.json").read_text(encoding="utf-8"))
    out = ["# Image credits", ""]
    for r in rows:
        if r.get("owner_supplied"):
            out.append(f"- {r['id']}: supplied by the owner ({r.get('note','')})")
        elif r.get("ai_generated"):
            out.append(f"- {r['id']}: AI-generated illustration ({r.get('generator','')}); not evidence of a real event")
        else:
            out.append(f"- {r['id']}: " + (r.get("credit") or f"{r.get('title', r['id'])} by {r.get('author','')}, {r.get('licence','')} ({r.get('licence_url') or r.get('source_url','')}), via {r.get('source_url','')}"))
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 2
    errs = check(Path(args[0]))
    for e in errs:
        print("FAIL", e)
    if not errs and "--write-credits" in argv:
        (Path(args[0]) / "credits.md").write_text(credits(Path(args[0])), encoding="utf-8")
        print("credits.md written")
    print("licence_log_check: " + ("PASS" if not errs else f"FAIL ({len(errs)})"))
    return 0 if not errs else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
