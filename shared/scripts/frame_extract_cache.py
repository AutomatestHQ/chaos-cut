#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""SHA-256 addressed CFR frame cache for beat renders."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def cache_key(src: Path, fps: int, start_frame: int, end_frame: int) -> str:
    blob = f"{sha256_file(src)}|{fps}|{start_frame}|{end_frame}|cfr".encode()
    return hashlib.sha256(blob).hexdigest()


def extract_frames(src: Path, cache_root: Path, *, fps: int, start_frame: int, end_frame: int) -> Path:
    if fps not in (30, 60):
        raise ValueError("fps must be 30 or 60")
    if end_frame <= start_frame:
        raise ValueError("end_frame must be > start_frame")
    key = cache_key(src, fps, start_frame, end_frame)
    dest = cache_root / key
    marker = dest / "manifest.json"
    if marker.is_file():
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    pattern = dest / "f_%06d.png"
    vf = f"fps={fps},select=between(n\\,{start_frame}\\,{end_frame - 1})"
    cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-i", str(src), "-vf", vf, "-vsync", "0", "-fps_mode", "cfr",
        str(pattern),
    ]
    subprocess.run(cmd, check=True, timeout=120)
    frames = sorted(dest.glob("f_*.png"))
    marker.write_text(json.dumps({"key": key, "frames": len(frames), "fps": fps}, indent=2) + "\n", encoding="utf-8")
    return dest


def evict_if_needed(cache_root: Path, *, max_bytes: int) -> int:
    entries = []
    total = 0
    for d in cache_root.iterdir() if cache_root.is_dir() else []:
        if not d.is_dir():
            continue
        size = sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
        entries.append((d.stat().st_mtime, size, d))
        total += size
    removed = 0
    for _mtime, size, d in sorted(entries):
        if total <= max_bytes:
            break
        for p in sorted(d.rglob("*"), reverse=True):
            if p.is_file():
                p.unlink()
            elif p.is_dir():
                p.rmdir()
        if d.exists():
            d.rmdir()
        total -= size
        removed += 1
    return removed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, required=True)
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--start-frame", type=int, default=0)
    ap.add_argument("--end-frame", type=int, required=True)
    a = ap.parse_args(argv)
    print(extract_frames(a.src, a.cache, fps=a.fps, start_frame=a.start_frame, end_frame=a.end_frame))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
