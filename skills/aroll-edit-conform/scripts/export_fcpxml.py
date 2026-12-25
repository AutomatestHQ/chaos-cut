#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Export an edit decision list (EDL) to FCPXML 1.9 / 1.10 / 1.11 with exact integer-frame timing.

Clean-room implementation inspired by cobanov/autocut v0.5.0 (MIT) FCPXML export rules:
- Unreduced canonical rational frame strings (frames * frame_num / frame_den, e.g. 1001/30000s, 1/30s).
- Record cursor accumulated strictly in integer frames (zero f64 rounding drift).
- Real probed width, height, audioChannels, audioSources, and sample rate via ffprobe.
- Percent-encoded UTF-8 file:// URIs and full XML escaping via ElementTree.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from typing import Any

_SHARED_SCRIPTS = Path(__file__).resolve().parents[3] / "shared" / "scripts"
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))
import xml_safe  # noqa: E402

SUPPORTED_VERSIONS = ("1.9", "1.10", "1.11")
_NTSC_RATES = (
    (24000 / 1001, (24000, 1001)),
    (30000 / 1001, (30000, 1001)),
    (60000 / 1001, (60000, 1001)),
)
_AUDIO_RATE_LABELS = {
    int(round(khz * 1000)): f"{khz:g}k"
    for khz in (32, 44.1, 48, 88.2, 96, 192)
}


def _nice_prefix() -> list[str]:
    return ["nice", "-n", "10"] if shutil.which("nice") else []


def parse_fps(fps: Any) -> tuple[int, int]:
    """Parse fps into an unreduced (fps_num, fps_den) integer pair."""
    if isinstance(fps, bool):
        raise TypeError("fps cannot be a bool")
    if isinstance(fps, (tuple, list)):
        if len(fps) != 2:
            raise ValueError(f"Expected (num, den) fps pair, got {fps!r}")
        num, den = int(fps[0]), int(fps[1])
        if num <= 0 or den <= 0:
            raise ValueError(f"fps numerator and denominator must be positive, got {fps!r}")
        return num, den
    if isinstance(fps, Fraction):
        if fps <= 0:
            raise ValueError(f"fps must be positive, got {fps!r}")
        return int(fps.numerator), int(fps.denominator)
    if isinstance(fps, str):
        text = fps.strip()
        if "/" in text:
            left, right = text.split("/", 1)
            num, den = int(left.strip()), int(right.strip())
            if num <= 0 or den <= 0:
                raise ValueError(f"Invalid rational fps string: {fps!r}")
            return num, den
        val = float(text)
    elif isinstance(fps, int):
        if fps <= 0:
            raise ValueError(f"fps must be positive, got {fps!r}")
        return fps, 1
    else:
        val = float(fps)

    if not math.isfinite(val) or val <= 0:
        raise ValueError(f"fps must be positive and finite, got {fps!r}")
    if abs(val - round(val)) < 1e-6:
        return int(round(val)), 1
    for approx, pair in _NTSC_RATES:
        if abs(val - approx) < 1e-3:
            return pair
    frac = Fraction(val).limit_denominator(1001)
    return int(frac.numerator), int(frac.denominator)


def format_rational_time(frames: int, fps_num: int, fps_den: int) -> str:
    """Format an integer frame count as an unreduced canonical FCPXML rational time string.

    Example: (1, 30000, 1001) -> '1001/30000s', (1, 30, 1) -> '1/30s', (0, ...) -> '0s'.
    """
    if not isinstance(frames, int) or isinstance(frames, bool):
        raise TypeError(f"frames must be an int, got {type(frames).__name__}")
    if frames < 0:
        raise ValueError(f"frames must be non-negative, got {frames}")
    if fps_num <= 0 or fps_den <= 0:
        raise ValueError(f"Invalid timebase ({fps_num}, {fps_den})")
    if frames == 0:
        return "0s"
    return f"{frames * fps_den}/{fps_num}s"


def path_to_file_uri(path: str | Path) -> str:
    """Convert a filesystem path (including UTF-8 Arabic characters) to a percent-encoded file:// URI."""
    return Path(path).expanduser().resolve().as_uri()


def _parse_int(val: Any) -> int | None:
    if val is None or val == "" or val == "N/A":
        return None
    return int(val)


def _parse_float(val: Any) -> float | None:
    if val is None or val == "" or val == "N/A":
        return None
    return float(val)


def probe_media(media_path: str | Path, *, timeout: float = 30.0) -> dict[str, Any]:
    """Probe real dimensions, audio channel count, sample rate, fps, and duration with ffprobe."""
    src = Path(media_path)
    if not src.is_file():
        raise FileNotFoundError(f"Media file not found: {src}")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe binary not found in PATH")

    cmd = [
        *_nice_prefix(),
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,width,height,channels,sample_rate,r_frame_rate,avg_frame_rate,duration",
        "-of",
        "json",
        str(src),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe failed (exit {res.returncode}) on {src}: {res.stderr.strip()}")
    data = json.loads(res.stdout or "{}")
    streams = data.get("streams") or []
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not video_streams and not audio_streams:
        raise ValueError(f"No video or audio streams found in {src}")

    v0 = video_streams[0] if video_streams else None
    a0 = audio_streams[0] if audio_streams else None
    width = _parse_int(v0.get("width")) if v0 else None
    height = _parse_int(v0.get("height")) if v0 else None
    audio_channels = _parse_int(a0.get("channels")) if a0 else 0
    if audio_channels is None:
        raise ValueError(f"Audio stream present in {src} without probed channels metadata")
    sample_rate = _parse_int(a0.get("sample_rate")) if a0 else None

    fps_pair: tuple[int, int] | None = None
    if v0:
        for key in ("r_frame_rate", "avg_frame_rate"):
            raw = v0.get(key)
            if raw and raw != "0/0":
                fps_pair = parse_fps(raw)
                break

    dur_candidates = [
        _parse_float((data.get("format") or {}).get("duration")),
        _parse_float(v0.get("duration")) if v0 else None,
        _parse_float(a0.get("duration")) if a0 else None,
    ]
    duration_s = max((d for d in dur_candidates if d is not None and d > 0.0), default=0.0)
    return {
        "has_video": bool(v0),
        "has_audio": bool(a0),
        "width": width,
        "height": height,
        "audio_channels": int(audio_channels),
        "audio_sources": len(audio_streams),
        "sample_rate": sample_rate,
        "fps": fps_pair,
        "duration_s": duration_s,
    }


def _seconds_to_frames(seconds: float, fps_num: int, fps_den: int) -> int:
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"Segment timestamp must be finite and non-negative, got {seconds}")
    return int(round(float(seconds) * fps_num / fps_den))


def _audio_layout(channels: int) -> str | None:
    if channels == 1:
        return "mono"
    if channels == 2:
        return "stereo"
    if channels >= 6:
        return "surround"
    return None


_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _sanitize_xml_attr(val: str) -> str:
    return _XML_ILLEGAL_CTRL_RE.sub("", str(val))


def _serialize_fcpxml(root: ET.Element) -> str:
    for elem in root.iter():
        if elem.text:
            elem.text = _sanitize_xml_attr(elem.text)
        if elem.tail:
            elem.tail = _sanitize_xml_attr(elem.tail)
        for k, v in list(elem.attrib.items()):
            elem.attrib[k] = _sanitize_xml_attr(v)
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + ET.tostring(root, encoding="unicode") + "\n"


def parse_fcpxml_safe(xml_input: str | bytes | Path) -> ET.Element:
    """Round-trip FCPXML reader/validator using XXE-hardened xml_safe (refuses ENTITY and external DOCTYPE)."""
    return xml_safe.read_fcpxml_no_entities(xml_input)


def _build_fcpxml_tree(
    edl: dict[str, Any],
    media_path: str | Path,
    *,
    version: str = "1.11",
    project_name: str = "ChaosCut",
    event_name: str = "ChaosCut",
    fps: Any = None,
    media_info: dict[str, Any] | None = None,
    drop_frame: bool = False,
) -> tuple[ET.Element, dict[str, Any]]:
    if version not in SUPPORTED_VERSIONS:
        raise ValueError(f"Unsupported FCPXML version {version!r}; expected one of {SUPPORTED_VERSIONS}")
    segments = edl.get("segments")
    if not isinstance(segments, list):
        raise ValueError("EDL must contain a 'segments' list")

    info = dict(media_info) if media_info is not None else probe_media(media_path)
    raw_fps = fps if fps is not None else (edl.get("fps") or info.get("fps"))
    if raw_fps is None:
        raise ValueError("fps must be provided via argument, EDL 'fps', or probed media")
    fps_num, fps_den = parse_fps(raw_fps)

    has_video = bool(info.get("has_video", False))
    has_audio = bool(info.get("has_audio", False))
    if not has_video and not has_audio:
        raise ValueError("media_info must indicate at least one video or audio stream")
    audio_channels = int(info.get("audio_channels", 0))
    if has_audio and audio_channels <= 0:
        raise ValueError(f"has_audio is True but audio_channels={audio_channels}")
    audio_sources = int(info.get("audio_sources", 1 if has_audio else 0))
    sample_rate = info.get("sample_rate")
    width = info.get("width")
    height = info.get("height")

    clip_specs: list[dict[str, Any]] = []
    max_src_end_frames = 0
    record_cursor_frames = 0
    for idx, seg in enumerate(segments):
        if not isinstance(seg, dict):
            raise ValueError(f"Segment {idx} must be a dict")
        if "srcStartFrame" in seg and "srcEndFrame" in seg:
            raw_s, raw_e = seg["srcStartFrame"], seg["srcEndFrame"]
            if (
                isinstance(raw_s, bool)
                or isinstance(raw_e, bool)
                or not isinstance(raw_s, int)
                or not isinstance(raw_e, int)
            ):
                raise ValueError(f"Segment {idx} srcStartFrame/srcEndFrame must be integers")
            src_start_f = raw_s
            src_end_f = raw_e
        else:
            src_start_f = _seconds_to_frames(float(seg["srcStart"]), fps_num, fps_den)
            src_end_f = _seconds_to_frames(float(seg["srcEnd"]), fps_num, fps_den)
        if src_start_f < 0 or src_end_f < src_start_f:
            raise ValueError(f"Invalid segment frame bounds at index {idx}: [{src_start_f}, {src_end_f}]")
        src_dur_f = src_end_f - src_start_f
        if src_dur_f == 0:
            continue
        speed = float(seg.get("speed", 1.0))
        if not math.isfinite(speed) or speed <= 0:
            raise ValueError(f"Segment {idx} speed must be finite and positive, got {speed}")
        out_dur_f = src_dur_f if abs(speed - 1.0) <= 1e-6 else max(1, int(round(src_dur_f / speed)))
        clip_specs.append({
            "name": str(seg.get("id") or f"S{idx:03d}"),
            "offset_frames": record_cursor_frames,
            "start_frames": src_start_f,
            "duration_frames": out_dur_f,
            "src_duration_frames": src_dur_f,
            "speed": speed,
        })
        record_cursor_frames += out_dur_f
        if src_end_f > max_src_end_frames:
            max_src_end_frames = src_end_f

    probed_dur_s = float(info.get("duration_s", 0.0) or 0.0)
    asset_dur_frames = max(max_src_end_frames, _seconds_to_frames(probed_dur_s, fps_num, fps_den) if probed_dur_s > 0 else 0)
    frame_dur_str = format_rational_time(1, fps_num, fps_den)
    uri = path_to_file_uri(media_path)
    media_name = Path(media_path).name

    root = ET.Element("fcpxml", {"version": version})
    resources = ET.SubElement(root, "resources")

    fmt_attrs = {
        "id": "r1",
        "name": "FFVideoFormatRateUndefined",
        "frameDuration": frame_dur_str,
    }
    if has_video and width and height:
        fmt_attrs["width"] = str(int(width))
        fmt_attrs["height"] = str(int(height))
    ET.SubElement(resources, "format", fmt_attrs)

    asset_attrs = {
        "id": "r2",
        "name": media_name,
        "start": "0s",
        "duration": format_rational_time(asset_dur_frames, fps_num, fps_den),
        "hasVideo": "1" if has_video else "0",
        "hasAudio": "1" if has_audio else "0",
    }
    if has_video:
        asset_attrs["format"] = "r1"
    if has_audio:
        asset_attrs["audioSources"] = str(max(1, audio_sources))
        asset_attrs["audioChannels"] = str(audio_channels)
        if sample_rate is not None:
            asset_attrs["audioRate"] = str(int(sample_rate))
    asset = ET.SubElement(resources, "asset", asset_attrs)
    ET.SubElement(asset, "media-rep", {"kind": "original-media", "src": uri})

    library = ET.SubElement(root, "library")
    event = ET.SubElement(library, "event", {"name": event_name})
    project = ET.SubElement(event, "project", {"name": project_name})

    if drop_frame and (fps_num, fps_den) not in ((30000, 1001), (60000, 1001)):
        raise ValueError(f"drop_frame=True is only valid for 29.97/59.94 fps NTSC, got {fps_num}/{fps_den}")
    seq_attrs = {
        "format": "r1",
        "duration": format_rational_time(record_cursor_frames, fps_num, fps_den),
        "tcStart": "0s",
        "tcFormat": "DF" if drop_frame else "NDF",
    }
    if has_audio:
        layout = _audio_layout(audio_channels)
        if layout:
            seq_attrs["audioLayout"] = layout
        if sample_rate in _AUDIO_RATE_LABELS:
            seq_attrs["audioRate"] = _AUDIO_RATE_LABELS[int(sample_rate)]
    sequence = ET.SubElement(project, "sequence", seq_attrs)
    spine = ET.SubElement(sequence, "spine")

    for spec in clip_specs:
        clip = ET.SubElement(
            spine,
            "asset-clip",
            {
                "ref": "r2",
                "offset": format_rational_time(spec["offset_frames"], fps_num, fps_den),
                "name": spec["name"],
                "start": format_rational_time(spec["start_frames"], fps_num, fps_den),
                "duration": format_rational_time(spec["duration_frames"], fps_num, fps_den),
            },
        )
        if abs(spec["speed"] - 1.0) > 1e-6:
            tmap = ET.SubElement(clip, "timeMap", {"frameSampling": "floor"})
            ET.SubElement(tmap, "timept", {"time": "0s", "value": "0s", "interp": "linear"})
            ET.SubElement(
                tmap,
                "timept",
                {
                    "time": format_rational_time(spec["duration_frames"], fps_num, fps_den),
                    "value": format_rational_time(spec["src_duration_frames"], fps_num, fps_den),
                    "interp": "linear",
                },
            )

    summary = {
        "version": version,
        "fps_num": fps_num,
        "fps_den": fps_den,
        "frame_duration": frame_dur_str,
        "total_frames": record_cursor_frames,
        "duration": format_rational_time(record_cursor_frames, fps_num, fps_den),
        "segments": len(clip_specs),
        "has_video": has_video,
        "has_audio": has_audio,
        "width": width,
        "height": height,
        "audio_channels": audio_channels,
        "audio_sources": audio_sources,
        "sample_rate": sample_rate,
        "media_uri": uri,
    }
    return root, summary


def build_fcpxml(
    edl: dict[str, Any],
    media_path: str | Path,
    *,
    version: str = "1.11",
    project_name: str = "ChaosCut",
    event_name: str = "ChaosCut",
    fps: Any = None,
    media_info: dict[str, Any] | None = None,
    drop_frame: bool = False,
) -> str:
    """Render an EDL dict to a UTF-8 FCPXML string."""
    root, _ = _build_fcpxml_tree(
        edl,
        media_path,
        version=version,
        project_name=project_name,
        event_name=event_name,
        fps=fps,
        media_info=media_info,
        drop_frame=drop_frame,
    )
    return _serialize_fcpxml(root)


def export_fcpxml(
    edl: dict[str, Any],
    media_path: str | Path,
    out_path: str | Path,
    *,
    version: str = "1.11",
    project_name: str = "ChaosCut",
    event_name: str = "ChaosCut",
    fps: Any = None,
    media_info: dict[str, Any] | None = None,
    drop_frame: bool = False,
) -> dict[str, Any]:
    """Atomically write FCPXML to out_path and return export metadata summary."""
    root, summary = _build_fcpxml_tree(
        edl,
        media_path,
        version=version,
        project_name=project_name,
        event_name=event_name,
        fps=fps,
        media_info=media_info,
        drop_frame=drop_frame,
    )
    xml_bytes = _serialize_fcpxml(root).encode("utf-8")
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(xml_bytes)
        os.replace(tmp_name, dest)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    summary["out_path"] = str(dest)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export ChaosCut EDL JSON to FCPXML 1.9 / 1.10 / 1.11.")
    ap.add_argument("--edl", required=True, help="Input EDL JSON path")
    ap.add_argument("--media", required=True, help="Source media file path (probed via ffprobe)")
    ap.add_argument("--out", required=True, help="Output .fcpxml path")
    ap.add_argument("--version", choices=SUPPORTED_VERSIONS, default="1.11", help="FCPXML version")
    ap.add_argument("--fps", help="Override fps (e.g. 30000/1001, 30, 29.97)")
    ap.add_argument("--project-name", default="ChaosCut", help="FCPXML project name")
    ap.add_argument("--event-name", default="ChaosCut", help="FCPXML event name")
    ap.add_argument("--drop-frame", action="store_true", help="Emit tcFormat='DF'")
    args = ap.parse_args(argv)

    edl = json.loads(Path(args.edl).read_text(encoding="utf-8"))
    summary = export_fcpxml(
        edl,
        args.media,
        args.out,
        version=args.version,
        project_name=args.project_name,
        event_name=args.event_name,
        fps=args.fps,
        drop_frame=args.drop_frame,
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
