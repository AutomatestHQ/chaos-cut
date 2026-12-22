#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build a blind A/B (or A/B/C...) pack for the owner to judge, following the decision protocol in OPEN_DECISIONS.md.

Candidates are copied under neutral letters in a shuffled order. The key (letter -> candidate) and the seed go to a hidden
key file that is never handed to the judge. After the owner picks, the reveal command maps the picked letter back to the candidate.

Usage:
  blind_ab_pack.py build --out DIR --candidate "label=path" --candidate "label=path" [--seed N] [--question TEXT]
  blind_ab_pack.py reveal --out DIR --pick LETTER [--by NAME] [--note TEXT]
  blind_ab_pack.py key --out DIR          (only after the owner has picked)

Rules: at least two candidates, same file type family (all images or all clips), labels must not appear in the pack file names.
The seed is recorded: without --seed a random seed is drawn and written to the key, so the shuffle can be reproduced.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import random
import secrets
import shutil
import string
import sys
from pathlib import Path

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
CLIP_EXT = {".mp4", ".mov", ".mkv", ".webm", ".wav", ".m4a"}
KEY_NAME = ".key-do-not-share.json"
LETTERS = string.ascii_uppercase


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_candidate(s: str) -> tuple[str, Path]:
    if "=" not in s:
        raise SystemExit(f"candidate must be label=path, got {s!r}")
    label, path = s.split("=", 1)
    return label.strip(), Path(path)


def build(out: Path, candidates: list[tuple[str, Path]], seed: int | None, question: str) -> dict:
    if len(candidates) < 2:
        raise SystemExit("need at least two candidates")
    if len(candidates) > len(LETTERS):
        raise SystemExit("too many candidates")
    labels = [c[0] for c in candidates]
    if len(set(labels)) != len(labels):
        raise SystemExit("candidate labels must be unique")
    for _, p in candidates:
        if not p.is_file():
            raise SystemExit(f"candidate file not found: {p}")
    exts = {p.suffix.lower() for _, p in candidates}
    fams = {"image" if e in IMAGE_EXT else "clip" if e in CLIP_EXT else "other" for e in exts}
    if len(fams) != 1 or "other" in fams:
        raise SystemExit(f"candidates must all be images or all be clips, got {sorted(exts)}")
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty: use a fresh folder so no earlier pack leaks the order")
    out.mkdir(parents=True, exist_ok=True)
    if seed is None:
        seed = secrets.randbits(32)
    order = list(range(len(candidates)))
    random.Random(seed).shuffle(order)
    key = {"schema": "blind-ab-key/v1", "seed": seed, "question": question, "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
           "family": fams.pop(), "letters": {}}
    shown = []
    for k, idx in enumerate(order):
        letter = LETTERS[k]
        label, src = candidates[idx]
        dst = out / f"{letter}{src.suffix.lower()}"
        shutil.copyfile(src, dst)
        key["letters"][letter] = {"label": label, "source": src.name, "sha256": sha256(src)}
        shown.append(dst.name)
    (out / KEY_NAME).write_text(json.dumps(key, indent=2), encoding="utf-8")
    sheet = ["# Blind comparison", "", question or "(question not given)", "",
             "Judge the files below without knowing which candidate is which. Pick one letter (or say they are equal).", ""]
    sheet += [f"- {n}" for n in shown]
    sheet += ["", "Do not open any hidden file in this folder."]
    (out / "README.md").write_text("\n".join(sheet) + "\n", encoding="utf-8")
    return {"pack": shown, "seed": seed, "key_file": str(out / KEY_NAME)}


def reveal(out: Path, pick: str, by: str, note: str) -> dict:
    key = json.loads((out / KEY_NAME).read_text(encoding="utf-8"))
    pick = pick.strip().upper()
    if pick not in key["letters"] and pick not in ("EQUAL", "TIE"):
        raise SystemExit(f"pick {pick!r} is not one of {sorted(key['letters'])} (or EQUAL)")
    res = {"schema": "blind-ab-result/v1", "question": key["question"], "seed": key["seed"], "pick_letter": pick,
           "pick_label": key["letters"][pick]["label"] if pick in key["letters"] else "equal",
           "candidates": sorted(v["label"] for v in key["letters"].values()), "judged_by": by, "note": note,
           "revealed": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "key": key["letters"]}
    (out / "RESULT.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--out", required=True)
    b.add_argument("--candidate", action="append", required=True)
    b.add_argument("--seed", type=int)
    b.add_argument("--question", default="")
    r = sub.add_parser("reveal")
    r.add_argument("--out", required=True)
    r.add_argument("--pick", required=True)
    r.add_argument("--by", default="owner")
    r.add_argument("--note", default="")
    k = sub.add_parser("key")
    k.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        print(json.dumps(build(Path(a.out), [parse_candidate(c) for c in a.candidate], a.seed, a.question), indent=1))
    elif a.cmd == "reveal":
        print(json.dumps(reveal(Path(a.out), a.pick, a.by, a.note), indent=1))
    else:
        print((Path(a.out) / KEY_NAME).read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
