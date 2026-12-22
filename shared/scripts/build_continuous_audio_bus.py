#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
Builds a single click-free, zero-gap continuous master audio bus (audio/master_mix_48k.wav)
spanning 0.00s -> totalDurationSec so Remotion mounts ONE <Audio> track from frame 0 with:
- 25ms raised-cosine micro-fades on speech cuts (zero splice clicks)
- Smooth 400ms BGM ducking envelope (-15 LUFS cold open -> speech pocket at the house BGM level -> -15 LUFS outro swell)
- Extended 2.1s outro chime + smooth 0.40s tail fadeout (ZERO dead silence holes at the end!)
- Two-pass linear mastering to the house loudness and true-peak targets + 192 kHz oversampled limiter (`pcm_s24le`)
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import wave
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from podcast_voice_isolator import build_oversampled_true_peak_limiter_tail
import house_standards  # noqa: E402

HOUSE_I = float(house_standards.get("loudness.integrated_lufs"))  # house loudness.integrated_lufs
HOUSE_TP = float(house_standards.get("loudness.true_peak_max_dbtp"))  # house loudness.true_peak_max_dbtp
CONSTANT_POWER_MONO_SCALE = 1.0 / math.sqrt(2.0)
# BGM vocal-pocket chain and the under-speech duck gain used by build_bus_filter_complex (tests import these).
BGM_POCKET_FILTER = "highpass=f=110,equalizer=f=2400:width_type=o:width=1.8:g=-4.5"
BGM_SPEECH_DUCK = 0.22


def constant_power_mono_scale(channels: int) -> float:
    """Return constant-power center-pan gain (-3.01 dB) for mono sources and 1.0 for stereo+."""
    if not isinstance(channels, int) or isinstance(channels, bool) or channels < 1:
        raise ValueError(f"channels must be an integer >= 1, got {channels!r}")
    return CONSTANT_POWER_MONO_SCALE if channels == 1 else 1.0


def build_stereo_layout_filter(channels: int) -> str:
    """Return an explicit stereo layout filter for amix inputs.

    Mono inputs are center-panned with G = 1/sqrt(2) (~0.707107) via ``pan=stereo`` so
    a mono stem calibrated to ``loudness.integrated_lufs`` lands at the same integrated
    LUFS on the stereo bus (ITU-R BS.1770 sums L+R energy: 2 * G^2 = 1). Stereo+ inputs
    pass through ``aformat=channel_layouts=stereo`` unchanged, preventing ``amix`` from
    negotiating mono from input 0 or libswresample from double-attenuating mono stems.
    """
    scale = constant_power_mono_scale(channels)
    if channels == 1:
        return f"pan=stereo|c0={scale:.6f}*c0|c1={scale:.6f}*c0"
    return "aformat=channel_layouts=stereo"


def probe_audio_channels(path: str) -> int:
    """Return channel count (>= 1) via WAV header or ffprobe; raise on missing or unreadable files."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Audio file not found: {path}")
    if p.suffix.lower() == ".wav":
        try:
            with wave.open(str(p), "rb") as wf:
                ch = wf.getnchannels()
                if ch >= 1:
                    return int(ch)
        except (wave.Error, OSError, EOFError):
            pass
    detail = ""
    try:
        res = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "a:0",
                "-show_entries", "stream=channels", "-of", "default=nw=1:nk=1", str(p),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        txt = res.stdout.strip()
        if res.returncode == 0 and txt.isdigit() and int(txt) >= 1:
            return int(txt)
        detail = (res.stderr or res.stdout).strip()
    except OSError as exc:
        detail = str(exc)
    msg = f"Could not probe audio channels for unreadable file: {path}"
    if detail:
        msg = f"{msg} ({detail})"
    raise ValueError(msg)


def validate_bus_timings(cold_open_sec: float, speech_end_sec: float, total_sec: float) -> None:
    vals = (cold_open_sec, speech_end_sec, total_sec)
    if not all(math.isfinite(v) for v in vals):
        raise ValueError("Bus timing values must be finite numbers.")
    if cold_open_sec < 0.25:
        raise ValueError(f"cold_open_sec ({cold_open_sec}) must be >= 0.25s.")
    if speech_end_sec <= cold_open_sec:
        raise ValueError(f"speech_end_sec ({speech_end_sec}) must be > cold_open_sec ({cold_open_sec}).")
    if total_sec - 0.42 < speech_end_sec:
        raise ValueError(f"total_sec ({total_sec}) must leave >= 0.42s tail after speech_end_sec ({speech_end_sec}).")


def build_bus_filter_complex(
    cold_open_sec: float = 3.10,
    speech_end_sec: float = 42.80,
    total_sec: float = 44.90,
    *,
    voice_channels: int = 2,
    chime_channels: int = 2,
    bgm_channels: int = 2,
) -> str:
    validate_bus_timings(cold_open_sec, speech_end_sec, total_sec)
    v_layout = build_stereo_layout_filter(voice_channels)
    b_layout = build_stereo_layout_filter(bgm_channels)
    c_layout = build_stereo_layout_filter(chime_channels)

    voice_delay_ms = int(round(cold_open_sec * 1000))
    chime_delay_ms = int(round(speech_end_sec * 1000))
    fade_out_start = round(total_sec - 0.42, 2)

    vol_expr = (
        f"if(lt(t,{cold_open_sec - 0.25}), 0.85, "
        f"if(lt(t,{cold_open_sec + 0.20}), 0.85 - (t-{cold_open_sec - 0.25})/0.45*0.63, "
        f"if(lt(t,{speech_end_sec - 0.20}), {BGM_SPEECH_DUCK}, "
        f"if(lt(t,{speech_end_sec + 0.30}), {BGM_SPEECH_DUCK} + (t-{speech_end_sec - 0.20})/0.50*0.58, 0.80))))"
    )
    speech_dur = max(0.1, speech_end_sec - cold_open_sec - 0.04)
    return (
        f"[0:a]{v_layout},afade=t=in:st=0:d=0.03,afade=t=out:st={speech_dur:.3f}:d=0.04,"
        f"adelay={voice_delay_ms}|{voice_delay_ms}[v];"
        f"[1:a]{b_layout},atrim=0:{total_sec},asetpts=PTS-STARTPTS,"
        f"{BGM_POCKET_FILTER},"
        f"volume='{vol_expr}':eval=frame,"
        f"afade=t=in:st=0:d=0.15,afade=t=out:st={fade_out_start}:d=0.42[bgm];"
        f"[2:a]{c_layout},afade=t=in:st=0:d=0.015,adelay={chime_delay_ms}|{chime_delay_ms}[ch];"
        f"[v][bgm][ch]amix=inputs=3:duration=longest:dropout_transition=0:normalize=0[out]"
    )


def build_master_bus(
    voice_wav: str,
    bgm_full_wav: str,
    outro_chime_wav: str,
    out_wav: str,
    cold_open_sec: float = 3.10,
    speech_end_sec: float = 42.80,
    total_sec: float = 44.90,
    dry_run: bool = False,
    voice_channels: int | None = None,
    chime_channels: int | None = None,
    bgm_channels: int | None = None,
) -> dict[str, Any]:
    if not dry_run:
        for inp in (voice_wav, bgm_full_wav, outro_chime_wav):
            if not Path(inp).is_file():
                raise FileNotFoundError(f"Audio bus input not found: {inp}")

    v_ch = voice_channels if voice_channels is not None else (2 if dry_run else probe_audio_channels(voice_wav))
    b_ch = bgm_channels if bgm_channels is not None else (2 if dry_run else probe_audio_channels(bgm_full_wav))
    c_ch = chime_channels if chime_channels is not None else (2 if dry_run else probe_audio_channels(outro_chime_wav))
    v_scale = constant_power_mono_scale(v_ch)
    filter_complex = build_bus_filter_complex(
        cold_open_sec,
        speech_end_sec,
        total_sec,
        voice_channels=v_ch,
        chime_channels=c_ch,
        bgm_channels=b_ch,
    )
    if dry_run:
        return {
            "ok": True,
            "dryRun": True,
            "outWav": out_wav,
            "sampleRate": int(house_standards.get("qa_thresholds.audio_sample_rate_hz")),
            "codec": "pcm_s24le",
            "voiceChannels": v_ch,
            "bgmChannels": b_ch,
            "chimeChannels": c_ch,
            "voicePanScale": round(v_scale, 6),
            "filterComplex": filter_complex,
            "limiterTail": build_oversampled_true_peak_limiter_tail(),
        }

    out_path = Path(out_wav)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="audio_bus_") as tmp:
        pre_wav = Path(tmp) / "premix_48k_f32.wav"
        subprocess.run([
            "nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-filter_complex_threads", "7",
            "-threads", "7", "-i", voice_wav,
            "-threads", "7", "-i", bgm_full_wav,
            "-threads", "7", "-i", outro_chime_wav,
            "-filter_complex", filter_complex,
            "-map", "[out]", "-threads", "7", "-t", str(total_sec),
            "-ar", str(int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))), "-ac", "2", "-acodec", "pcm_f32le", str(pre_wav),
        ], check=True, capture_output=True, timeout=900)

        p1 = subprocess.run(
            [
                "nice", "-n", "10", "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-threads", "7", "-filter_threads", "7", "-i", str(pre_wav),
                "-af", f"loudnorm=I={HOUSE_I}:TP={HOUSE_TP}:LRA=6:print_format=json",
                "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=1800,
        )
        m = re.search(r"\{\s*\"input_i\"[\s\S]*?\}", p1.stderr)
        stats = json.loads(m.group(0)) if m else {}
        norm_type = str(stats.get("normalization_type", ""))
        if norm_type == "linear" and stats.get("input_i"):
            master_af = (
                f"loudnorm=I={HOUSE_I}:TP={HOUSE_TP}:LRA=6:linear=true:"
                f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
                f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:offset={stats['target_offset']},"
                f"{build_oversampled_true_peak_limiter_tail()}"
            )
            mode_used = "two-pass-linear-loudnorm"
        else:
            gain_db = HOUSE_I - float(stats.get("input_i", HOUSE_I))
            gain_db = max(-24.0, min(24.0, gain_db))
            master_af = f"volume={gain_db:.2f}dB,{build_oversampled_true_peak_limiter_tail()}"
            mode_used = "linear-gain-oversampled-limiter"

        subprocess.run([
            "nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-threads", "7", "-i", str(pre_wav),
            "-threads", "7", "-filter_threads", "7", "-af", master_af,
            "-ar", str(int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))), "-ac", "2", "-acodec", "pcm_s24le", str(out_path),
        ], check=True, capture_output=True, timeout=1800)

    print(f"Built continuous zero-gap master audio bus ({mode_used}) -> {out_wav}")
    return {
        "ok": True,
        "dryRun": False,
        "outWav": out_wav,
        "mode": mode_used,
        "codec": "pcm_s24le",
        "voiceChannels": v_ch,
        "bgmChannels": b_ch,
        "chimeChannels": c_ch,
        "voicePanScale": round(v_scale, 6),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build click-free continuous 48 kHz master audio bus (house loudness and true-peak targets).")
    ap.add_argument("voice_wav")
    ap.add_argument("bgm_full_wav")
    ap.add_argument("outro_chime_wav")
    ap.add_argument("out_wav")
    ap.add_argument("cold_open_sec", nargs="?", type=float, default=3.10)
    ap.add_argument("speech_end_sec", nargs="?", type=float, default=42.80)
    ap.add_argument("total_sec", nargs="?", type=float, default=44.90)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        rep = build_master_bus(
            args.voice_wav,
            args.bgm_full_wav,
            args.outro_chime_wav,
            args.out_wav,
            cold_open_sec=args.cold_open_sec,
            speech_end_sec=args.speech_end_sec,
            total_sec=args.total_sec,
            dry_run=args.dry_run,
        )
        if args.dry_run:
            print(json.dumps(rep, indent=2))
        return 0
    except (ValueError, FileNotFoundError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "errorType": type(exc).__name__}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
