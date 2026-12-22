#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""CPU-only cloud-media preflight for optional 0 MiB VRAM B-roll and ambient plates.

Enforces 3-10 s extend/transition caps, a 30 s cumulative extend cap, dynamic
`--start last` tail trim, even yuv420p geometry, 25 MiB auto-scale, 100 MiB
upload refusal, `--strip-audio`, identical first/last loop frames, task-field
omission when image refs accompany an extension, EEA/CH/UK upload refusal, and
7-class secret redaction. Never allocates GPU VRAM.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

MIN_DURATION_S = 3.0
MAX_DURATION_S = 10.0
MAX_CUMULATIVE_EXTEND_S = 30.0
MAX_VIDEO_REF_DURATION_S = 15.0
AUTO_SCALE_BYTES = 25 * 1024 * 1024
HARD_UPLOAD_BYTES = 100 * 1024 * 1024
LANDSCAPE = (1280, 720)
PORTRAIT = (720, 1280)

# ISO 3166-1 alpha-2: EU members + EEA EFTA + CH + UK.
RESTRICTED_UPLOAD_REGIONS = frozenset({
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU",
    "IE", "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES",
    "SE", "IS", "LI", "NO", "CH", "GB", "UK",
})

_API_KEY = re.compile(r"AIza[0-9A-Za-z_-]{35}")
_SESSION = re.compile(r"AQ\.[0-9A-Za-z._-]+")
_OAUTH = re.compile(r"ya29\.[0-9A-Za-z._-]+")
_AUTH = re.compile(r"(?i)(Bearer|Basic)\s+[A-Za-z0-9._~+/-]+=*")
_QUERY = re.compile(r"(?i)([?&](?:key|api_key|token|access_token|sig|signature)=)[^&\s\"']+")
_INTERNAL = re.compile(
    r"(?i)\b(?:(?:10|127)\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}"
    r"|[A-Za-z0-9.-]+\.(?:internal|corp))\b"
)
_HTML = re.compile(r"(?is)<!DOCTYPE html|<html[\s>]")
_TITLE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")


class PreflightError(ValueError):
    """Fail-closed preflight rejection with a scrubbed message."""


def scrub_sensitive_error(raw: str, max_chars: int = 600) -> str:
    """Redact 7 leak classes from subprocess or HTTP error text."""
    text = raw or ""
    if _HTML.search(text):
        title = _TITLE.search(text)
        summary = (title.group(1).strip() if title else "HTML error page")[:240]
        text = f"HTML error: {summary}"
    text = _API_KEY.sub("[api-key]", text)
    text = _SESSION.sub("[session-token]", text)
    text = _OAUTH.sub("[oauth-token]", text)
    text = _AUTH.sub(r"\1 [redacted]", text)
    text = _QUERY.sub(r"\1[redacted]", text)
    text = _INTERNAL.sub("[internal-host]", text)
    if len(text) > max_chars:
        text = text[: max_chars - 1] + "…"
    return text


def even_dim(value: int) -> int:
    value = int(value)
    return value if value % 2 == 0 else value - 1


def last_trim_start(total_dur: float, duration_s: float) -> float:
    """Tail window start for `--start last`, using the caller's duration."""
    return max(0.0, float(total_dur) - float(duration_s))


def target_geometry(width: int, height: int) -> tuple[int, int]:
    if height > width:
        return PORTRAIT
    return LANDSCAPE


def check_region(region: str | None, *, upload: bool) -> None:
    if not upload:
        return
    code = (region or "").strip().upper()
    if not code:
        raise PreflightError("video upload needs an explicit region code")
    if code in RESTRICTED_UPLOAD_REGIONS:
        raise PreflightError(f"video upload is blocked in region {code}")


def check_duration(mode: str, duration_s: float, *, cumulative_extend_s: float = 0.0,
                   video_references: int = 0) -> None:
    duration_s = float(duration_s)
    if mode in {"extend", "transition"}:
        if duration_s < MIN_DURATION_S or duration_s > MAX_DURATION_S:
            raise PreflightError(
                f"{mode} duration {duration_s}s is outside {MIN_DURATION_S:.0f}-{MAX_DURATION_S:.0f}s"
            )
    elif mode == "generate":
        if duration_s < MIN_DURATION_S or duration_s > MAX_VIDEO_REF_DURATION_S:
            raise PreflightError(
                f"generate duration {duration_s}s is outside {MIN_DURATION_S:.0f}-{MAX_VIDEO_REF_DURATION_S:.0f}s"
            )
        if duration_s > MAX_DURATION_S and video_references > 1:
            raise PreflightError("at most one video reference is allowed when duration is 11-15s")
    else:
        raise PreflightError(f"unknown mode {mode!r}")
    if mode == "extend" and (cumulative_extend_s + duration_s) > MAX_CUMULATIVE_EXTEND_S:
        raise PreflightError(
            f"cumulative extend {cumulative_extend_s + duration_s}s exceeds {MAX_CUMULATIVE_EXTEND_S:.0f}s"
        )


def extension_request(*, duration_s: float, image_refs: list[str] | None = None,
                      task: str | None = None) -> dict[str, Any]:
    """Build an extension payload. Image style/character refs omit the task field."""
    payload: dict[str, Any] = {"duration_s": float(duration_s)}
    if image_refs:
        payload["image_refs"] = list(image_refs)
        return payload
    if task:
        payload["task"] = task
    return payload


def _run(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PreflightError(scrub_sensitive_error(str(exc))) from exc


def _run_bytes(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PreflightError(scrub_sensitive_error(str(exc))) from exc


def probe_media(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise PreflightError(f"missing media file: {path}")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise PreflightError("ffprobe is required for cloud-media preflight")
    done = _run([
        ffprobe, "-v", "error", "-show_entries",
        "format=duration,size:stream=codec_type,codec_name,width,height,pix_fmt",
        "-of", "json", str(path),
    ])
    if done.returncode != 0:
        raise PreflightError(scrub_sensitive_error(done.stderr or done.stdout or "ffprobe failed"))
    data = json.loads(done.stdout or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format") or {}
    if not video:
        raise PreflightError(f"no video stream in {path}")
    return {
        "duration_s": float(fmt.get("duration") or 0.0),
        "size_bytes": int(fmt.get("size") or path.stat().st_size),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "pix_fmt": video.get("pix_fmt") or "",
        "has_audio": audio is not None,
    }


def _ffmpeg() -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise PreflightError("ffmpeg is required for cloud-media preflight")
    return ffmpeg


def strip_audio(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    done = _run([_ffmpeg(), "-nostdin", "-y", "-i", str(src), "-c:v", "copy", "-an", str(dst)])
    if done.returncode != 0:
        raise PreflightError(scrub_sensitive_error(done.stderr or "strip-audio failed"))
    return dst


def trim_last(src: Path, dst: Path, duration_s: float) -> Path:
    info = probe_media(src)
    start = last_trim_start(info["duration_s"], duration_s)
    dst.parent.mkdir(parents=True, exist_ok=True)
    done = _run([
        _ffmpeg(), "-nostdin", "-y", "-ss", f"{start:.3f}", "-i", str(src),
        "-t", f"{float(duration_s):.3f}", "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-an", str(dst),
    ])
    if done.returncode != 0:
        raise PreflightError(scrub_sensitive_error(done.stderr or "last trim failed"))
    return dst


def prepare_upload(src: Path, dst: Path) -> dict[str, Any]:
    info = probe_media(src)
    size = info["size_bytes"]
    if size > HARD_UPLOAD_BYTES:
        raise PreflightError(f"unprepped upload {size} bytes exceeds {HARD_UPLOAD_BYTES} bytes")
    width, height = even_dim(info["width"]), even_dim(info["height"])
    scale = size > AUTO_SCALE_BYTES
    if scale:
        width, height = target_geometry(info["width"], info["height"])
    needs_rewrite = scale or width != info["width"] or height != info["height"] or info["pix_fmt"] != "yuv420p"
    out = src
    if needs_rewrite:
        dst.parent.mkdir(parents=True, exist_ok=True)
        vf = f"scale={width}:{height},format=yuv420p"
        done = _run([
            _ffmpeg(), "-nostdin", "-y", "-i", str(src), "-vf", vf,
            "-c:v", "libx264", "-an", str(dst),
        ])
        if done.returncode != 0:
            raise PreflightError(scrub_sensitive_error(done.stderr or "prep rewrite failed"))
        out = dst
        info = probe_media(out)
        if info["size_bytes"] > HARD_UPLOAD_BYTES:
            raise PreflightError("prepped upload still exceeds the 100 MiB cap")
    return {"path": str(out), **info, "scaled": scale}


def frames_match(path: Path) -> bool:
    """True when the first and last decoded frames are identical (loop plate)."""
    info = probe_media(path)
    if info["duration_s"] <= 0:
        return False
    ffmpeg = _ffmpeg()
    first = _run_bytes([
        ffmpeg, "-nostdin", "-v", "error", "-i", str(path), "-frames:v", "1",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ], timeout=60)
    last = _run_bytes([
        ffmpeg, "-nostdin", "-v", "error", "-i", str(path), "-vf", "reverse",
        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ], timeout=60)
    if first.returncode != 0 or last.returncode != 0:
        err = (first.stderr or last.stderr or b"frame extract failed").decode("utf-8", "replace")
        raise PreflightError(scrub_sensitive_error(err))
    return first.stdout == last.stdout and bool(first.stdout)


def preflight(args: argparse.Namespace) -> dict[str, Any]:
    check_region(args.region, upload=bool(args.upload))
    refs = list(args.video_reference or [])
    check_duration(
        args.mode,
        args.duration,
        cumulative_extend_s=float(args.cumulative_extend_s or 0.0),
        video_references=len(refs),
    )
    report: dict[str, Any] = {
        "ok": True,
        "mode": args.mode,
        "duration_s": float(args.duration),
        "vram_mib": 0,
        "request": extension_request(
            duration_s=args.duration,
            image_refs=list(args.image or []),
            task=args.task,
        ),
    }
    src = Path(args.input) if args.input else None
    work = Path(args.out_dir) if args.out_dir else None
    if src is not None:
        info = probe_media(src)
        report["source"] = info
        current = src
        if args.start == "last":
            if work is None:
                raise PreflightError("--out-dir is required for --start last")
            current = trim_last(current, work / "last_trim.mp4", args.duration)
            report["last_trim_start_s"] = last_trim_start(info["duration_s"], args.duration)
        if args.strip_audio:
            if work is None:
                raise PreflightError("--out-dir is required for --strip-audio")
            current = strip_audio(current, work / "strip_audio.mp4")
            stripped = probe_media(current)
            if stripped["has_audio"]:
                raise PreflightError("strip-audio left an audio stream")
            report["stripped_audio"] = True
        if args.loop_check and not frames_match(current):
            raise PreflightError("first and last frames differ; loop plate rejected")
        if args.upload:
            if work is None:
                raise PreflightError("--out-dir is required for --upload prep")
            report["upload"] = prepare_upload(current, work / "prepped.mp4")
        report["output"] = str(current)
    return report


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=("extend", "transition", "generate"), required=True)
    ap.add_argument("--duration", type=float, required=True)
    ap.add_argument("--input")
    ap.add_argument("--out-dir")
    ap.add_argument("--start", choices=("first", "last"), default="first")
    ap.add_argument("--strip-audio", action="store_true")
    ap.add_argument("--loop-check", action="store_true")
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--region", default=os.environ.get("CLOUD_MEDIA_REGION", ""))
    ap.add_argument("--cumulative-extend-s", type=float, default=0.0)
    ap.add_argument("--video-reference", action="append", default=[])
    ap.add_argument("--image", action="append", default=[])
    ap.add_argument("--task")
    ap.add_argument("--json", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = preflight(args)
    except PreflightError as exc:
        msg = scrub_sensitive_error(str(exc))
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
        else:
            print(msg, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("cloud-media preflight PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
