#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Detect digital-silence holes inside pauses after denoising (report-only by default; #144 hold).

Usage:
  detect_pause_holes.py --audio voice_clean.wav [--words words.json] [--edl edl.json]
                        [--floor-db DB] [--hole-below-db DB] [--min-hole-s S]
                        [--out-report holes.json] [--fail-on-holes]
                        [--refill-pause-holes --out-audio voice_refilled.wav]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trimlib as T  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--audio", required=True)
    ap.add_argument("--words")
    ap.add_argument("--edl")
    ap.add_argument("--floor-db", type=float)
    ap.add_argument("--hole-below-db", type=float)
    ap.add_argument("--min-hole-s", type=float, default=0.01)
    ap.add_argument("--out-report")
    ap.add_argument("--fail-on-holes", action="store_true", help="Exit 1 if any digital pause holes are found")
    ap.add_argument(
        "--refill-pause-holes",
        action="store_true",
        help="Opt-in: refill pause holes using looped real room tone (#144 hold: off by default)",
    )
    ap.add_argument("--out-audio", help="Output WAV path (required with --refill-pause-holes)")
    a = ap.parse_args(argv)

    if a.refill_pause_holes and not a.out_audio:
        ap.error("--refill-pause-holes requires --out-audio")
    if a.refill_pause_holes and Path(a.out_audio).resolve() == Path(a.audio).resolve():
        ap.error("--out-audio must differ from --audio (originals are read-only)")

    try:
        x, sr = sf.read(a.audio, always_2d=False)
    except Exception as exc:
        print(f"error reading audio: {exc}", file=sys.stderr)
        return 2

    edl = json.loads(Path(a.edl).read_text(encoding="utf-8")) if a.edl else None
    words = T.load_words(a.words) if a.words else (edl.get("words") if edl else None)
    floor_db = a.floor_db if a.floor_db is not None else (edl.get("noise_floor_db") if edl else None)

    before = T.detect_pause_holes(
        x,
        sr,
        floor_db=floor_db,
        hole_below_floor_db=a.hole_below_db,
        words=words,
        min_hole_s=a.min_hole_s,
    )
    report: dict = {**before, "refilled": False, "filled_s": 0.0}

    if a.refill_pause_holes:
        H = T.house()
        ctx = {
            "words": words or [],
            "noise_floor_db": before["floor_db"],
            "params": edl["params"] if (edl and "params" in edl) else H["common"],
        }
        rt = T.room_tone(x, sr, ctx, ctx["params"]["room_tone_min_s"])
        y, fill_info = T.refill_pause_holes(
            x,
            sr,
            rt,
            hole_db=ctx["params"]["room_tone_hole_db"],
            fade_s=ctx["params"]["room_tone_fade_s"],
            words=words,
        )
        peak = float(np.max(np.abs(y))) if y.size else 0.0
        if peak > 0.999:
            y = y * (0.999 / peak)
        sf.write(a.out_audio, y, sr, subtype="PCM_24")
        after = T.detect_pause_holes(
            y,
            sr,
            floor_db=before["floor_db"],
            hole_below_floor_db=a.hole_below_db,
            words=words,
            min_hole_s=a.min_hole_s,
        )
        report.update({
            "refilled": fill_info["filled_s"] > 0,
            "filled_s": fill_info["filled_s"],
            "before": before,
            "after": after,
            "holes_s": after["holes_s"],
            "worst_jump_db": after["worst_jump_db"],
            "holes": after["holes"],
            "out_audio": a.out_audio,
        })
        if "room_tone_db" in fill_info:
            report["room_tone_db"] = fill_info["room_tone_db"]

    txt = json.dumps(report, ensure_ascii=False, indent=1)
    if a.out_report:
        Path(a.out_report).write_text(txt + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    if a.fail_on_holes and report["holes_s"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
