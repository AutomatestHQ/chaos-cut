#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the 60 fps acting timeline for a character package from voice, mouth cues and spoken words.

Usage: build_anime_timeline.py --package PKG --audio voice.wav --words words.json (--cues mouth.json | --dialog dialog.txt)
                               [--beats beats.json] --out timeline.json

--cues is Rhubarb Lip Sync JSON. With --dialog the script runs rhubarb itself (English: pocketSphinx with the dialog text;
Arabic or mixed: --recognizer phonetic is added from the manifest voice.phoneme_route). words.json is what was SPOKEN, aligned
(CTC or Whisper words), as [{"word","start","end"}] or the repo's [{"w","s","e"}].
Exits 1 when the built timeline fails check_anime_timeline's rules (it still writes the file so you can inspect it).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import anime_acting as aa  # noqa: E402
from package_media import load_manifest  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--package", required=True)
    ap.add_argument("--audio", required=True)
    ap.add_argument("--words", required=True)
    ap.add_argument("--cues")
    ap.add_argument("--dialog")
    ap.add_argument("--beats")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    manifest = load_manifest(Path(a.package))
    cues_path = a.cues
    if not cues_path:
        if not a.dialog:
            print("give --cues (Rhubarb JSON) or --dialog (text file for rhubarb)", file=sys.stderr)
            return 2
        cues_path = str(Path(a.out).with_suffix(".mouth.json"))
        cmd = ["rhubarb", "-q", "-f", "json", "-d", a.dialog, "--extendedShapes", "GHX", "-o", cues_path, a.audio]
        if manifest["voice"].get("phoneme_route", "rhubarb-english") in ("rhubarb-phonetic", "text-driven-arabic") or manifest["voice"]["language"].startswith(("ar", "mixed")):
            cmd[1:1] = ["--recognizer", "phonetic"]
        subprocess.run(cmd, check=True, timeout=900)
    wav, sr = aa.load_audio(a.audio)
    beats = json.loads(Path(a.beats).read_text(encoding="utf-8"))["beats"] if a.beats else None
    tl = aa.build_timeline(manifest, wav, sr, aa.load_cues(cues_path), aa.load_words(a.words), beats)
    Path(a.out).write_text(json.dumps(tl, ensure_ascii=False), encoding="utf-8")
    issues = aa.check_timeline(tl, manifest)
    for lv, msg in issues:
        print(lv.upper(), msg)
    print(f"timeline: {tl['n']} frames at {tl['fps']} fps, {len(tl['blinks'])} blinks, nods on {tl['nod_words']} -> {a.out}")
    return 1 if any(lv == "error" for lv, _ in issues) else 0


if __name__ == "__main__":
    raise SystemExit(main())
