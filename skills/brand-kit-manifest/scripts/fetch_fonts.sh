#!/usr/bin/env bash
# fetch_fonts.sh [DEST]: verify the repo's bundled brand fonts (shared/fonts, see fonts-manifest.json) and, if a file is
# missing, download it from its recorded Google Fonts source and check its sha256. Exit 1 on a mismatch.
# The fonts are committed, so the repo is self-contained; this script only verifies or repairs them.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); ROOT="$HERE/../../.."; DEST=${1:-$ROOT/shared/fonts}
python3 - "$ROOT/shared/fonts/fonts-manifest.json" "$DEST" <<'PY'
import hashlib, json, os, subprocess, sys
man = json.load(open(sys.argv[1], encoding="utf-8")); dest = sys.argv[2]; bad = 0
os.makedirs(dest, exist_ok=True)
for f in man["files"]:
    p = os.path.join(dest, f["file"])
    if not os.path.exists(p):
        print("fetch", f["file"]); subprocess.run(["curl", "-fsSL", "-o", p, f["url"]], check=True)
    h = hashlib.sha256(open(p, "rb").read()).hexdigest()
    ok = h == f["sha256"]
    bad += not ok
    print(("OK  " if ok else "BAD ") + f["file"] + ("" if ok else f" sha256 {h} != {f['sha256']}"))
sys.exit(1 if bad else 0)
PY
