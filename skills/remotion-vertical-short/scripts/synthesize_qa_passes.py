#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fast OpenCV/FFmpeg QA pass synthesizer & cached face-box reuse helper (ChaosCut v4.2).

Eliminates redundant Chrome rendering and duplicate YuNet video decodes during `render_short.sh` + `qa_gate.sh`:
  1. `synth-alpha`: Parity-gated synthesis of `ALPHA_RAW` from `vp.alpha_timeline.v1` via `alpha_compositor.py`
     without spinning up a 3rd headless Chrome render pass.
  2. `reuse-face-boxes`: Reuses an existing `work/source_face_boxes.json` when its length matches the probed
     frame count of `MATTE_SOURCE` (avoiding a full second decode of the presenter take in `render_short.sh`),
     falling back cleanly to `face_boxes.py` only on a cache miss or frame-count mismatch.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import alpha_compositor  # noqa: E402


def probe_frame_count(video_path: Path) -> int:
    """Probe exact frame count of `video_path` via ffprobe (`nb_frames` fast path, packet-count fallback)."""
    for entries in ("stream=nb_frames", "stream=nb_read_packets"):
        extra = ["-count_packets"] if "packets" in entries else []
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                *extra,
                "-show_entries",
                entries,
                "-of",
                "csv=p=0",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=60 if extra else 30,
        )
        raw = proc.stdout.strip().splitlines()[0].strip() if proc.stdout.strip() else ""
        if raw.isdigit() and int(raw) > 0:
            return int(raw)
    return 0


def reuse_or_compute_face_boxes(
    matte_source: Path,
    out_json: Path,
    cache_candidates: list[Path] | None = None,
    *,
    tolerance_frames: int = 1,
) -> dict[str, Any]:
    """Reuse cached `source_face_boxes.json` when frame count matches `matte_source`; otherwise run `face_boxes.py`."""
    if not matte_source.is_file():
        raise FileNotFoundError(f"MATTE_SOURCE not found: {matte_source}")
    expected_frames = probe_frame_count(matte_source)
    cands = list(cache_candidates or [])

    for cand in cands:
        if not cand.is_file():
            continue
        try:
            boxes = json.loads(cand.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if isinstance(boxes, list) and len(boxes) > 0:
            if expected_frames > 0 and abs(len(boxes) - expected_frames) <= tolerance_frames:
                out_json.parent.mkdir(parents=True, exist_ok=True)
                if cand.resolve() != out_json.resolve():
                    shutil.copy2(cand, out_json)
                return {
                    "ok": True,
                    "reused": True,
                    "sourceCache": str(cand),
                    "frames": len(boxes),
                    "expectedFrames": expected_frames,
                    "out": str(out_json),
                }

    face_boxes_script = REPO_ROOT / "skills/video-matting-flicker-free/scripts/face_boxes.py"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [sys.executable, str(face_boxes_script), str(matte_source), str(out_json)],
        capture_output=True,
        text=True,
        check=False,
        timeout=900,
    )
    if proc.returncode != 0 or not out_json.is_file():
        raise RuntimeError(f"face_boxes.py failed ({proc.returncode}): {(proc.stderr or proc.stdout).strip()[:240]}")
    boxes = json.loads(out_json.read_text(encoding="utf-8"))
    return {
        "ok": True,
        "reused": False,
        "sourceCache": None,
        "frames": len(boxes) if isinstance(boxes, list) else 0,
        "expectedFrames": expected_frames,
        "out": str(out_json),
    }


def synthesize_alpha_pass(
    timeline_json: Path,
    public_dir: Path,
    out_video: Path,
    *,
    remotion_dir: Path | None = None,
    crf: int = 16,
) -> dict[str, Any]:
    """Parity-gated synthesis of `ALPHA_RAW` from `alpha_timeline.json`."""
    if remotion_dir is not None:
        ok, reason = alpha_compositor.verify_alpha_templates(remotion_dir)
        if not ok:
            raise RuntimeError(f"alpha template parity check refused fast synthesis: {reason}")
    tl = json.loads(timeline_json.read_text(encoding="utf-8"))
    rep = alpha_compositor.synthesize_alpha_video(tl, public_dir, out_video, crf=crf)
    return {"ok": True, "synthesized": True, **rep}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Synthesize QA passes and reuse cached face boxes.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_al = sub.add_parser("synth-alpha")
    p_al.add_argument("--timeline", type=Path, required=True)
    p_al.add_argument("--public-dir", type=Path, required=True)
    p_al.add_argument("--out", type=Path, required=True)
    p_al.add_argument("--remotion-dir", type=Path, default=None)
    p_al.add_argument("--crf", type=int, default=16)

    p_fb = sub.add_parser("reuse-face-boxes")
    p_fb.add_argument("--matte-source", type=Path, required=True)
    p_fb.add_argument("--out", type=Path, required=True)
    p_fb.add_argument("--candidate", action="append", default=[], type=Path)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "synth-alpha":
            rep = synthesize_alpha_pass(
                args.timeline,
                args.public_dir,
                args.out,
                remotion_dir=args.remotion_dir,
                crf=args.crf,
            )
            print(json.dumps(rep, indent=2))
            return 0
        if args.cmd == "reuse-face-boxes":
            rep = reuse_or_compute_face_boxes(args.matte_source, args.out, cache_candidates=args.candidate)
            print(json.dumps(rep, indent=2))
            return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
