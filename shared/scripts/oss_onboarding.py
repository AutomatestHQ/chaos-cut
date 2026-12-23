#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Zero-asset open-source onboarding helpers: `chaos-cut demo` and `chaos-cut init-brand` (#23)."""
from __future__ import annotations

import json
import math
import re
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import house_standards  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
BRAND_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def init_brand(
    out_dir: Path,
    brand_id: str,
    name: str,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Scaffold a brand-neutral CHAOSCUT_BRAND_OVERLAY directory derived from shared/brand/brand.json."""
    root = (repo_root or REPO_ROOT).resolve()
    slug = brand_id.strip().lower()
    if not BRAND_ID_RE.match(slug):
        raise ValueError(f"Invalid brand id {brand_id!r}: must match {BRAND_ID_RE.pattern}")
    display = name.strip()
    if not display:
        raise ValueError("Brand display --name must be non-empty")

    base_path = root / "shared" / "brand" / "brand.json"
    kit = json.loads(base_path.read_text(encoding="utf-8"))
    if isinstance(kit.get("brand"), dict):
        kit["brand"]["id"] = slug
        kit["brand"]["name"] = display
        kit["brand"]["displayName"] = display
    else:
        kit["brand"] = {"id": slug, "name": display, "displayName": display}
    kit["id"] = slug
    kit["name"] = display
    kit["brandName"] = display
    kit["shortName"] = slug.upper()

    target = Path(out_dir).expanduser().resolve()
    (target / "logos").mkdir(parents=True, exist_ok=True)
    (target / "characters").mkdir(parents=True, exist_ok=True)
    (target / "skills").mkdir(parents=True, exist_ok=True)

    kit_path = target / "brand-kit.json"
    kit_path.write_text(json.dumps(kit, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    reg = {
        "schema": "chaoscut.brand_overlay_logos.v1",
        "brand_id": slug,
        "display_name": display,
        "first_party_brands": {},
        "mentioned_tools": {},
        "games": {},
    }
    (target / "logos" / "registry.json").write_text(json.dumps(reg, indent=2) + "\n", encoding="utf-8")
    (target / "characters" / "README.md").write_text(
        f"# {display} Characters\n\nPlace layered character packages or pixel companion sprites for `{slug}` here.\n",
        encoding="utf-8",
    )
    (target / "skills" / "README.md").write_text(
        f"# {display} Overlay Skills\n\nPlace optional brand-specific skill overrides for `{slug}` here.\n",
        encoding="utf-8",
    )
    export_cmd = f"export CHAOSCUT_BRAND_OVERLAY={target}"
    return {
        "ok": True,
        "brand_id": slug,
        "name": display,
        "out_dir": str(target),
        "brand_kit": str(kit_path),
        "export_command": export_cmd,
    }


def _write_demo_wav(wav_path: Path, duration_sec: float, sample_rate: int | None = None) -> None:
    """Synthesize a clean stereo voice-band + gentle BGM tone at the house loudness target with zero external assets."""
    sr = int(sample_rate) if sample_rate is not None else int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    n_samples = max(1, int(round(duration_sec * sr)))
    fade_samples = min(n_samples // 10, int(0.08 * sr))
    frames = bytearray()
    for i in range(n_samples):
        t = i / sr
        env = 1.0
        if fade_samples > 0:
            if i < fade_samples:
                env = i / fade_samples
            elif i > n_samples - fade_samples:
                env = max(0.0, (n_samples - i) / fade_samples)
        # Mild harmonic chord simulating speech + soft zen pad around house loudness RMS (~0.20 peak)
        s = (
            0.14 * math.sin(2.0 * math.pi * 220.0 * t)
            + 0.06 * math.sin(2.0 * math.pi * 330.0 * t)
            + 0.03 * math.sin(2.0 * math.pi * 440.0 * t)
        ) * env
        val = max(-32767, min(32767, int(round(s * 32767.0))))
        frames.extend(struct.pack("<hh", val, val))
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))


def run_demo(
    out_mp4: Path,
    duration_sec: float = 5.0,
    repo_root: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Synthesize a deterministic 1080x1920 30 fps Example Studio demo Short on pure CPU + ffmpeg."""
    dur = float(duration_sec)
    if not (1.0 <= dur <= 60.0):
        raise ValueError(f"duration_sec must be between 1.0 and 60.0 (got {dur})")
    root = (repo_root or REPO_ROOT).resolve()
    brand_path = root / "shared" / "brand" / "brand.json"
    kit = json.loads(brand_path.read_text(encoding="utf-8"))
    colors = kit.get("colors") or {}
    bg_hex = str(colors.get("bg") or colors.get("bgCanvas") or "#0D1117").lstrip("#")
    accent_hex = str(colors.get("primary") or colors.get("accent") or "#2563EB").lstrip("#")
    brand_name = str(kit.get("brandName") or (kit.get("brand") or {}).get("name") or kit.get("name") or "Example Studio")

    target = Path(out_mp4).expanduser().resolve()
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "out": str(target),
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "duration_sec": dur,
            "brand": brand_name,
        }

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("ffmpeg and ffprobe are required for `chaos-cut demo`")

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="chaoscut_demo_") as td:
        sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
        lufs = float(house_standards.get("loudness.integrated_lufs"))
        tp = float(house_standards.get("loudness.true_peak_max_dbtp"))
        audio_spec = str(house_standards.get("encode.final.audio")).split()
        a_codec = audio_spec[0] if audio_spec else "aac"
        a_bitrate = audio_spec[1] if len(audio_spec) > 1 else "160k"
        wav_p = Path(td) / "demo_audio.wav"
        _write_demo_wav(wav_p, dur, sample_rate=sr)

        vf = (
            f"color=c=0x{bg_hex}:s=1080x1920:r=30:d={dur:.3f},"
            f"drawbox=x=108:y=320:w=864:h=16:color=0x{accent_hex}@0.95:t=fill,"
            f"drawbox=x=108:y=1520:w=864:h=12:color=0x{accent_hex}@0.85:t=fill,"
            "format=yuv420p"
        )
        af = f"loudnorm=I={lufs}:TP={tp}:LRA=7"
        cmd = [
            ffmpeg, "-nostdin", "-v", "error", "-y",
            "-f", "lavfi", "-i", vf,
            "-i", str(wav_p),
            "-t", f"{dur:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-r", "30",
            "-c:a", a_codec, "-ar", str(sr), "-ac", "2", "-b:a", a_bitrate, "-af", af,
            "-movflags", "+faststart",
            str(target),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg demo render failed: {proc.stderr.strip()[:300]}")

        pr = subprocess.run(
            [
                ffprobe, "-v", "error",
                "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate:format=duration",
                "-of", "json", str(target),
            ],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, check=True, timeout=30,
        )
        info = json.loads(pr.stdout or "{}")
        streams = info.get("streams") or []
        v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
        a_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})
        ok = (
            v_stream.get("width") == 1080
            and v_stream.get("height") == 1920
            and v_stream.get("codec_name") == "h264"
            and a_stream.get("codec_name") == "aac"
        )
        return {
            "ok": ok,
            "out": str(target),
            "brand": brand_name,
            "width": v_stream.get("width"),
            "height": v_stream.get("height"),
            "video_codec": v_stream.get("codec_name"),
            "audio_codec": a_stream.get("codec_name"),
            "fps": v_stream.get("r_frame_rate"),
            "sample_rate": a_stream.get("sample_rate"),
            "duration_sec": round(float((info.get("format") or {}).get("duration") or 0.0), 3),
        }
