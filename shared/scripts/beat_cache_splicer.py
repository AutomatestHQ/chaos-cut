#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Content-addressed beat chunks and closed-GOP concat splice."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path


def beat_sha256(props: dict, plate_sha: str, caption_slice: str, font_lock_sha: str, encoder_profile: str = "encoder_profile_v1") -> str:
    blob = json.dumps(props, sort_keys=True, separators=(",", ":")).encode()
    h = hashlib.sha256()
    h.update(blob)
    h.update(plate_sha.encode())
    h.update(caption_slice.encode())
    h.update(font_lock_sha.encode())
    h.update(encoder_profile.encode())
    return h.hexdigest()


def _cpu_ok() -> bool:
    return os.environ.get("CHAOSCUT_ALLOW_CPU_TESTS") == "1"


def _house_cq() -> str:
    root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, str(root / "shared" / "scripts" / "house_standards.py"), "get", "encode.final.cq"],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return proc.stdout.strip()


def encode_closed_gop(src: Path, dst: Path, *, fps: int = 30) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if _cpu_ok():
        vcodec = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
    else:
        vcodec = ["-c:v", "h264_nvenc", "-preset", "p7", "-cq", _house_cq()]
    cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src),
        *vcodec, "-pix_fmt", "yuv420p", "-profile:v", "high",
        "-g", str(fps * 2), "-keyint_min", str(fps * 2), "-sc_threshold", "0",
        "-flags", "+cgop", "-bf", "0", "-fps_mode", "cfr", "-r", str(fps),
        "-an", str(dst),
    ]
    subprocess.run(cmd, check=True, timeout=120)


def packet_hashes(path: Path) -> list[str]:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_packets", "-show_entries", "packet=pts_time,size", "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    packets = json.loads(proc.stdout).get("packets") or []
    rows = []
    for pkt in packets:
        pts = float(pkt.get("pts_time") or 0.0)
        rows.append((pts, int(pkt.get("size") or 0)))
    rows.sort()
    prev = None
    out = []
    for pts, size in rows:
        if prev is not None and pts + 1e-6 < prev:
            raise ValueError("non-monotonic PTS")
        prev = pts
        out.append(hashlib.sha256(f"{pts:.6f}|{size}".encode()).hexdigest())
    return out


def dirty_beats(manifest: dict) -> list[str]:
    return [str(b["id"]) for b in manifest.get("beats") or [] if b.get("dirty")]


def _house_float(key: str) -> float:
    root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, str(root / "shared" / "scripts" / "house_standards.py"), "get", key],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return float(proc.stdout.strip())


def measure_loudness(path: Path) -> dict:
    """Read integrated loudness and true peak. Does not change the house master target."""
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "info", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, timeout=60,
    )
    text = proc.stderr or ""
    integrated = None
    true_peak = None
    for line in text.splitlines():
        if "I:" in line and "LUFS" in line:
            try:
                integrated = float(line.split("I:")[1].split("LUFS")[0].strip())
            except (IndexError, ValueError):
                continue
        if "Peak:" in line and "dBFS" in line:
            try:
                true_peak = float(line.split("Peak:")[1].split("dBFS")[0].strip())
            except (IndexError, ValueError):
                continue
    return {"integrated_lufs": integrated, "true_peak_dbtp": true_peak, "ok": integrated is not None}


def master_spliced(src: Path, dst: Path, report: Path) -> dict:
    root = Path(__file__).resolve().parents[2]
    script = root / "skills" / "loudness-mastering" / "scripts" / "master_linear.sh"
    subprocess.run(["bash", str(script), str(src), str(dst), str(report)], check=True, timeout=120)
    measured = measure_loudness(dst)
    target = _house_float("loudness.integrated_lufs")
    peak_max = _house_float("loudness.true_peak_max_dbtp")
    if measured["integrated_lufs"] is None or abs(measured["integrated_lufs"] - target) > 0.2:
        raise RuntimeError(f"master loudness {measured['integrated_lufs']} is outside house integrated target")
    if measured["true_peak_dbtp"] is None or measured["true_peak_dbtp"] > peak_max:
        raise RuntimeError(f"master true peak {measured['true_peak_dbtp']} exceeds house ceiling")
    return measured


def splice_copy(chunks: list[Path], dst: Path) -> None:
    lst = dst.with_suffix(".concat.txt")
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in chunks), encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c:v", "copy", str(dst)],
        check=True, timeout=60,
    )
    lst.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks", nargs="+", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    splice_copy(a.chunks, a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
