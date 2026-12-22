#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extract CFR B-roll frames and point the storyboard at those stills."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))
import frame_extract_cache as fec  # noqa: E402


def frame_at(seconds: float, fps: int) -> int:
    return int(math.floor(float(seconds) * fps + 1e-6))


def prepare(remotion_dir: Path) -> int:
    public = remotion_dir / "public"
    sb_path = public / "data" / "storyboard.json"
    if not sb_path.is_file():
        return 0
    storyboard = json.loads(sb_path.read_text(encoding="utf-8"))
    shots = [shot for shot in storyboard.get("shots") or [] if shot.get("broll")]
    if not shots:
        return 0
    kit_path = public / "brand" / "brand-kit.json"
    if not kit_path.is_file():
        raise FileNotFoundError(f"brand kit missing: {kit_path}")
    kit = json.loads(kit_path.read_text(encoding="utf-8"))
    fps = int((kit.get("video") or {}).get("fps") or 0)
    if fps not in (30, 60):
        raise ValueError("brand kit video.fps must be 30 or 60")
    cache = public / "broll-frames"
    cache.mkdir(parents=True, exist_ok=True)
    for shot in shots:
        src = public / str(shot["broll"])
        if not src.is_file():
            raise FileNotFoundError(f"B-roll clip missing: {src}")
        count = frame_at(shot["to"], fps) - frame_at(shot["from"], fps)
        if count <= 0:
            raise ValueError(f"B-roll shot has no frames: {shot}")
        dest = fec.extract_frames(src, cache, fps=fps, start_frame=0, end_frame=count)
        frames = sorted(dest.glob("f_*.png"))
        if len(frames) < count:
            raise RuntimeError(f"B-roll cache short: {src} has {len(frames)} frames, need {count}")
        shot["brollFrames"] = f"broll-frames/{dest.name}"
    sb_path.write_text(json.dumps(storyboard, indent=2) + "\n", encoding="utf-8")
    return len(shots)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--remotion-dir", type=Path, required=True)
    args = ap.parse_args(argv)
    prepared = prepare(args.remotion_dir)
    print(f"prepared_broll_shots={prepared}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
