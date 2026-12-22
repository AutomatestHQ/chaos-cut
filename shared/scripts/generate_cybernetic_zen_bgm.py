#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Automatest Dual-Tier Cybernetic Zen-Automation BGM Composer & Two-Pass Linear Masterer.

Tier 1: `compile_lyria_prompt()` emits beat-timed narrative prompts with 1.2-3.8 kHz percussion bans.
Tier 2: `synthesize_cybernetic_zen()` generates offline 32-bit stereo audio (0 MB GPU VRAM) at the house
sample rate and applies two-pass linear EBU R128 mastering + vocal-pocket EQ + oversampled limiter
reading targets dynamically from `shared/house-standards.json`.

Supports all 4 canonical Automatest archetypes:
  1. `crystalline-pipeline` (default: 70 BPM, D Dorian)
  2. `neural-breath` (66 BPM, A Aeolian / E minor)
  3. `zero-flake-sanctuary` (72 BPM, D Dorian / F Lydian)
  4. `architects-horizon` (75 BPM, Cmaj9 / Am11)
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import check_bgm_stems  # noqa: E402
import house_standards  # noqa: E402


ARCHETYPE_META: Dict[str, Dict[str, Any]] = {
    "crystalline-pipeline": {
        "default_bpm": 70.0,
        "mode": "D Dorian",
        "use_case": "architecture & product launches",
        "palette": "singing-bowl harmonics + 5-voice analog poly-synth pad + glass-marimba pulse + felt-piano droplets",
    },
    "neural-breath": {
        "default_bpm": 66.0,
        "mode": "A Aeolian",
        "use_case": "AI-agent reasoning & debugging clinics",
        "palette": "deep sub-bass drone + airy choir pad + sparse kalimba harmonics",
    },
    "zero-flake-sanctuary": {
        "default_bpm": 72.0,
        "mode": "F Lydian / D Dorian",
        "use_case": "CI determinism & reliability episodes",
        "palette": "warm electric-piano voicings + muted pluck pulse + shimmer hall",
    },
    "architects-horizon": {
        "default_bpm": 75.0,
        "mode": "Cmaj9 / Am11",
        "use_case": "16:9 long-form masterclass chapters",
        "palette": "modular clock pulse + cello-warmth analog pad + crystalline bell overtones",
    },
}

ARCHETYPE_CHORDS: Dict[str, List[List[int]]] = {
    "crystalline-pipeline": [
        [38, 50, 57, 60, 64, 69],
        [36, 48, 55, 60, 64, 67],
        [34, 46, 53, 58, 62, 65],
        [33, 45, 52, 57, 60, 64],
    ],
    "neural-breath": [
        [40, 52, 59, 62, 66, 71],
        [36, 48, 55, 59, 64, 67],
        [38, 50, 57, 62, 66, 69],
        [33, 45, 52, 57, 60, 64],
    ],
    "zero-flake-sanctuary": [
        [38, 50, 53, 57, 60, 65],
        [31, 43, 50, 55, 59, 64],
        [36, 48, 52, 55, 59, 64],
        [33, 45, 52, 55, 60, 64],
    ],
    "architects-horizon": [
        [36, 48, 55, 59, 62, 64],
        [33, 45, 52, 55, 60, 62],
        [41, 53, 57, 60, 64, 67],
        [40, 52, 59, 62, 64, 69],
    ],
}


def sample_rate_hz() -> int:
    return int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))


def midi_to_hz(note: float) -> float:
    return 440.0 * (2.0 ** ((note - 69.0) / 12.0))


def compile_lyria_prompt(
    archetype: str = "crystalline-pipeline",
    *,
    bpm: float | None = None,
    duration_s: float,
    pivot_s: float | None = None,
    topic: str = "",
) -> Dict[str, Any]:
    """Tier 1: Compile a beat-timed Lyria / cloud BGM prompt with 1.2-3.8 kHz speech-consonant protection."""
    if archetype not in ARCHETYPE_META:
        raise ValueError(f"Unknown archetype {archetype!r}; choose from {sorted(ARCHETYPE_META)}")
    if duration_s <= 0:
        raise ValueError(f"duration_s must be positive, got {duration_s}")
    meta = ARCHETYPE_META[archetype]
    tempo = float(bpm if bpm is not None else meta["default_bpm"])
    pivot = float(pivot_s if pivot_s is not None else round(duration_s * 0.45, 2))
    topic_clause = f" for topic '{topic.strip()}'" if topic.strip() else ""
    prompt = (
        f"Futuristic Zen-Automation ambient architectural score{topic_clause}, {meta['mode']} modal harmony, "
        f"{tempo:.0f} BPM steady clockwork pulse, {meta['palette']}. "
        f"Sparse meditative singing-bowl intro 0-{pivot:.1f}s blossoming smoothly at {pivot:.1f}s "
        f"into subtle glass-marimba arpeggios and resolving cleanly by {duration_s:.1f}s. "
        "Zero snares, zero hi-hats, zero claps, zero vocals, zero harsh saw leads in 1.2-3.8 kHz consonant band."
    )
    sample_rate_hz = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    return {
        "schemaVersion": "1.0",
        "tier": "tier1-lyria-prompt",
        "model": "lyria-4",
        "retired_models": ["lyria-realtime-exp"],
        "sample_rate_hz": sample_rate_hz,
        "channels": 2,
        "instrumental_only": True,
        "audio_reference_policy": "instrumental-only",
        "archetype": archetype,
        "bpm": tempo,
        "mode": meta["mode"],
        "duration_s": round(float(duration_s), 2),
        "pivot_s": round(pivot, 2),
        "negative_constraints": ["snares", "hi-hats", "claps", "vocals", "1.2-3.8kHz-saw-leads", "lyria-realtime-exp"],
        "prompt": prompt,
    }


def stereo_fdn_reverb(stereo: np.ndarray, wet: float = 0.34, sr: int | None = None) -> np.ndarray:
    """Click-free 4-tap cross-feedback stereo hall diffuser for weightless zen space."""
    rate = int(sr or sample_rate_hz())
    delays = [int(0.0297 * rate), int(0.0371 * rate), int(0.0411 * rate), int(0.0437 * rate)]
    gains = [0.36, 0.31, 0.27, 0.23]
    out_l = stereo[:, 0].copy()
    out_r = stereo[:, 1].copy()
    n = stereo.shape[0]
    wet_l = np.zeros(n, dtype=np.float32)
    wet_r = np.zeros(n, dtype=np.float32)
    src_m = 0.5 * (out_l + out_r)
    for idx, (d, g) in enumerate(zip(delays, gains)):
        if d <= 0:
            continue
        for tap in range(1, 5):
            shift = d * tap
            if shift >= n:
                break
            att = g ** tap
            if (idx + tap) % 2 == 0:
                wet_l[shift:] += att * src_m[:-shift]
            else:
                wet_r[shift:] += att * src_m[:-shift]
    return np.stack([(1.0 - wet) * out_l + wet * wet_l, (1.0 - wet) * out_r + wet * wet_r], axis=-1)


def synthesize_cybernetic_zen(
    duration_s: float = 45.0,
    bpm: float | None = None,
    archetype: str = "crystalline-pipeline",
    sr: int | None = None,
) -> np.ndarray:
    """Tier 2: Synthesize stereo 32-bit float Cybernetic Zen-Automation instrumental (0 MB GPU VRAM)."""
    if archetype not in ARCHETYPE_CHORDS:
        raise ValueError(f"Unknown archetype {archetype!r}; choose from {sorted(ARCHETYPE_CHORDS)}")
    if duration_s <= 0:
        raise ValueError(f"duration_s must be positive, got {duration_s}")
    rate = int(sr or sample_rate_hz())
    tempo = float(bpm if bpm is not None else ARCHETYPE_META[archetype]["default_bpm"])
    if tempo <= 0:
        raise ValueError(f"bpm must be positive, got {tempo}")

    n = int(round(duration_s * rate))
    l_ch = np.zeros(n, dtype=np.float32)
    r_ch = np.zeros(n, dtype=np.float32)

    beat_s = 60.0 / tempo
    chord_s = 8.0 * beat_s
    chords = ARCHETYPE_CHORDS[archetype]
    num_chords = int(math.ceil(duration_s / chord_s))
    detunes_cents = [(-9.0, 0.8), (-3.5, 0.3), (0.0, 0.5), (3.5, 0.7), (9.0, 0.2)]

    for c_idx in range(num_chords):
        t0 = c_idx * chord_s
        i0 = int(t0 * rate)
        if i0 >= n:
            break
        seg_dur = min(chord_s + 1.4, duration_s - t0)
        seg_n = max(1, int(seg_dur * rate))
        t = np.arange(seg_n, dtype=np.float32) / rate
        chord = chords[c_idx % len(chords)]

        attack = np.minimum(1.0, t / 1.35)
        release = np.minimum(1.0, np.maximum(0.0, (seg_dur - t) / 1.45))
        pad_env = (0.5 - 0.5 * np.cos(np.pi * attack)) * (0.5 - 0.5 * np.cos(np.pi * release))
        arc_bright = 0.72 + 0.28 * math.sin(min(1.0, t0 / max(duration_s, 1.0)) * math.pi)

        seg_l = np.zeros(seg_n, dtype=np.float32)
        seg_r = np.zeros(seg_n, dtype=np.float32)
        for v_i, note in enumerate(chord):
            base_f = midi_to_hz(note)
            amp = 0.14 if v_i == 0 else (0.085 / (1.0 + 0.18 * v_i))
            for cents, pan in detunes_cents:
                f = base_f * (2.0 ** (cents / 1200.0))
                sig = (
                    np.sin(2.0 * np.pi * f * t)
                    + 0.28 * arc_bright * np.sin(2.0 * np.pi * 2.0 * f * t + 0.4)
                    + 0.09 * arc_bright * np.sin(2.0 * np.pi * 3.0 * f * t + 1.1)
                )
                seg_l += amp * (1.0 - pan) * sig
                seg_r += amp * pan * sig

        if c_idx % 2 == 0:
            bowl_f = midi_to_hz(chord[1] + 12)
            bowl_env = np.exp(-t * 0.55) * np.minimum(1.0, t / 0.035)
            bowl = (
                0.085 * np.sin(2.0 * np.pi * bowl_f * t)
                + 0.026 * np.sin(2.0 * np.pi * (bowl_f * 2.756) * t) * np.exp(-t * 1.1)
                + 0.008 * np.sin(2.0 * np.pi * (bowl_f * 5.404) * t) * np.exp(-t * 1.9)
            ) * bowl_env
            seg_l += bowl * 0.85
            seg_r += bowl * 1.0

        end_i = min(n, i0 + seg_n)
        actual = end_i - i0
        l_ch[i0:end_i] += seg_l[:actual] * pad_env[:actual]
        r_ch[i0:end_i] += seg_r[:actual] * pad_env[:actual]

    step_s = beat_s / 2.0
    arp_pattern = [2, 3, 4, 5, 4, 3, 2, 4]
    total_steps = int(duration_s / step_s)
    for s_idx in range(total_steps):
        ts = s_idx * step_s
        is0 = int(ts * rate)
        if is0 >= n:
            break
        c_idx = int(ts / chord_s)
        chord = chords[c_idx % len(chords)]
        note = chord[arp_pattern[s_idx % len(arp_pattern)]] + 12
        f = midi_to_hz(note)
        m_dur = min(0.85, duration_s - ts)
        mn = max(1, int(m_dur * rate))
        mt = np.arange(mn, dtype=np.float32) / rate
        m_env = np.exp(-mt * 6.8) * np.minimum(1.0, mt / 0.006)
        marimba = (
            0.055 * np.sin(2.0 * np.pi * f * mt)
            + 0.014 * np.sin(2.0 * np.pi * 4.0 * f * mt) * np.exp(-mt * 22.0)
        ) * m_env
        pan = 0.25 + 0.50 * (0.5 + 0.5 * math.sin(s_idx * 0.85))
        end_i = min(n, is0 + mn)
        act = end_i - is0
        l_ch[is0:end_i] += marimba[:act] * (1.0 - pan)
        r_ch[is0:end_i] += marimba[:act] * pan

        if s_idx % 8 in (0, 5):
            pf = midi_to_hz(chord[-1] + (12 if s_idx % 16 == 5 else 0))
            pdur = min(2.2, duration_s - ts)
            pn = max(1, int(pdur * rate))
            pt = np.arange(pn, dtype=np.float32) / rate
            penv = np.exp(-pt * 2.1) * np.minimum(1.0, pt / 0.014)
            felt = (
                0.052 * np.sin(2.0 * np.pi * pf * pt)
                + 0.016 * np.sin(2.0 * np.pi * 2.001 * pf * pt) * np.exp(-pt * 3.5)
            ) * penv
            pend = min(n, is0 + pn)
            pact = pend - is0
            l_ch[is0:pend] += felt[:pact] * 0.62
            r_ch[is0:pend] += felt[:pact] * 0.58

    stereo = np.stack([l_ch, r_ch], axis=-1)
    stereo = stereo_fdn_reverb(stereo, wet=0.36, sr=rate)
    peak = float(np.max(np.abs(stereo))) or 1.0
    return ((stereo / peak) * 0.72).astype(np.float32)


def write_stereo_wav(path: Path, stereo: np.ndarray, sr: int | None = None) -> None:
    rate = int(sr or sample_rate_hz())
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(stereo * 32767.0, -32767, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())


def final_audio_codec_args() -> List[str]:
    """Return ffmpeg audio codec and bitrate flags from house key encode.final.audio."""
    tokens = str(house_standards.get("encode.final.audio")).split()
    if len(tokens) < 2:
        raise ValueError(f"Unexpected encode.final.audio value: {tokens!r}")
    codec_name = tokens[0]
    bitrate = next((tok for tok in tokens[1:] if tok.endswith("k")), tokens[1])
    return ["-c:a", codec_name, "-b:a", bitrate]


def _extract_duration_from_mapping(data: Dict[str, Any]) -> float | None:
    for key in ("duration_s", "total_duration_s", "voice_duration_s", "episode_duration_s", "durationSec"):
        val = data.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return float(val)
    for nested_key in ("episode", "voice", "audio", "timeline"):
        nested = data.get(nested_key)
        if isinstance(nested, dict):
            found = _extract_duration_from_mapping(nested)
            if found is not None:
                return found
    for seq_key in ("beats", "segments", "words"):
        seq = data.get(seq_key)
        if isinstance(seq, list) and seq:
            ends = [
                float(item["end"])
                for item in seq
                if isinstance(item, dict) and isinstance(item.get("end"), (int, float))
            ]
            if ends and max(ends) > 0:
                return max(ends)
            durs = [
                float(item.get("duration_s", item.get("durationSec")))
                for item in seq
                if isinstance(item, dict)
                and isinstance(item.get("duration_s", item.get("durationSec")), (int, float))
            ]
            if durs and sum(durs) > 0:
                return sum(durs)
    return None


def load_timeline_durations(timeline_path: Path) -> tuple[float | None, float | None]:
    """Read (short_duration_s, full_duration_s) from an episode timeline/plan JSON."""
    if not timeline_path.is_file():
        raise FileNotFoundError(f"Timeline file not found: {timeline_path}")
    data = json.loads(timeline_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Timeline JSON must be an object: {timeline_path}")
    generic = _extract_duration_from_mapping(data)
    short_raw = data.get("short_duration_s")
    full_raw = data.get("full_duration_s")
    short_dur = float(short_raw) if isinstance(short_raw, (int, float)) and short_raw > 0 else generic
    full_dur = float(full_raw) if isinstance(full_raw, (int, float)) and full_raw > 0 else generic
    return short_dur, full_dur


def build_master_filter(pre_af: str, gain_db: float) -> str:
    rate = sample_rate_hz()
    over = int(house_standards.get("loudness.limiter_oversample_hz"))
    limit = float(house_standards.get("loudness.limiter_dbfs"))
    return f"{pre_af},volume={gain_db:.3f}dB,aresample={over},alimiter=limit={limit:.1f}dB:level=0:asc=0,aresample={rate}"


def master_two_pass_linear(
    in_path: Path,
    out_path: Path,
    target_lufs: float,
    pre_af: str,
    *,
    dry_run: bool = False,
) -> Dict[str, Any]:
    if dry_run:
        return {
            "dry_run": True,
            "in_path": str(in_path),
            "out_path": str(out_path),
            "target_lufs": target_lufs,
            "pre_af": pre_af,
            "filter_example": build_master_filter(pre_af, 0.0),
        }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Pass 1: measure integrated loudness after pre_af; fail loudly if ebur128 I: is unparseable.
    p1 = subprocess.run(
        ["nice", "-n", "10", "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-threads", "7", "-i", str(in_path), "-vn", "-af", f"{pre_af},ebur128=peak=true", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
        timeout=180,
    )
    pre_measured = check_bgm_stems.parse_ebur128_integrated(p1.stderr)
    gain_db = target_lufs - pre_measured
    af2 = build_master_filter(pre_af, gain_db)
    codec = ["-c:a", "pcm_s16le"] if out_path.suffix.lower() == ".wav" else final_audio_codec_args()
    # Pass 2: apply linear gain and oversampled limiter, writing out_path.
    subprocess.run(
        ["nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-hide_banner", "-threads", "7", "-i", str(in_path), "-vn", "-threads", "7", "-af", af2, *codec, str(out_path)],
        check=True,
        capture_output=True,
        timeout=900,
    )
    # Pass 3: re-measure written file and verify LUFS tolerance and true-peak ceiling.
    p3 = subprocess.run(
        ["nice", "-n", "10", "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-threads", "7", "-i", str(out_path), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
        timeout=180,
    )
    post_lufs, post_tp_dbtp = check_bgm_stems.parse_ebur128_summary(p3.stderr)
    tol_lu = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
    tp_max = float(house_standards.get("loudness.true_peak_max_dbtp"))
    failures: List[str] = []
    if abs(post_lufs - target_lufs) > tol_lu:
        failures.append(
            f"measured I={post_lufs:.2f} LUFS outside target {target_lufs:.2f} +/- {tol_lu:.2f} LU"
        )
    if post_tp_dbtp > tp_max:
        failures.append(
            f"measured TP={post_tp_dbtp:.2f} dBTP exceeds loudness.true_peak_max_dbtp ({tp_max:.2f} dBTP)"
        )
    if failures:
        raise RuntimeError(f"Pass 3 verification failed for {out_path}: {'; '.join(failures)}")
    return {
        "dry_run": False,
        "pre_measured_lufs": pre_measured,
        "measured_lufs": post_lufs,
        "true_peak_dbtp": post_tp_dbtp,
        "gain_db": round(gain_db, 3),
        "target_lufs": target_lufs,
        "tolerance_lu": tol_lu,
        "true_peak_max_dbtp": tp_max,
        "verified": True,
    }


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Synthesize & master Automatest Cybernetic Zen BGM.")
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--archetype", choices=sorted(ARCHETYPE_CHORDS), default="crystalline-pipeline")
    ap.add_argument("--bpm", type=float, default=None)
    ap.add_argument("--timeline", type=Path, default=None, help="Episode timeline/plan JSON supplying voice/short/full durations.")
    ap.add_argument("--short-duration-s", type=float, default=None)
    ap.add_argument("--full-duration-s", type=float, default=None)
    ap.add_argument("--topic", default="")
    ap.add_argument("--skip-mp4", action="store_true")
    ap.add_argument("--print-lyria-prompt", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    tl_short: float | None = None
    tl_full: float | None = None
    if args.timeline is not None:
        try:
            tl_short, tl_full = load_timeline_durations(args.timeline)
        except (OSError, ValueError) as exc:
            ap.error(str(exc))

    short_dur = args.short_duration_s if args.short_duration_s is not None else tl_short
    full_dur = args.full_duration_s if args.full_duration_s is not None else tl_full

    if args.print_lyria_prompt:
        if short_dur is None or short_dur <= 0:
            ap.error("--short-duration-s (or --timeline with duration) is required")
        print(json.dumps(compile_lyria_prompt(args.archetype, bpm=args.bpm, duration_s=short_dur, topic=args.topic), indent=2))
        if not args.out_dir:
            return 0
    if not args.out_dir:
        ap.error("--out-dir is required unless --print-lyria-prompt is used alone")
    if short_dur is None or short_dur <= 0:
        ap.error("--short-duration-s is required unless --timeline provides a positive duration")
    if full_dur is None or full_dur <= 0:
        ap.error("--full-duration-s is required unless --timeline provides a positive duration")

    short_lufs = float(house_standards.get("bgm.under_voice_lufs"))
    short_hpf = int(house_standards.get("bgm.highpass_hz"))
    short_pocket = str(house_standards.get("bgm.vocal_pocket_eq"))
    long_lufs = float(house_standards.get("bgm.long_dialogue.bgm_stem_lufs"))
    long_af = str(house_standards.get("bgm.long_dialogue.vocal_pocket_af"))

    short_fade_offset = float(house_standards.get("bgm.fade_out.short_start_offset_s"))
    short_fade_dur = float(house_standards.get("bgm.fade_out.short_duration_s"))
    full_fade_offset = float(house_standards.get("bgm.fade_out.full_start_offset_s"))
    full_fade_dur = float(house_standards.get("bgm.fade_out.full_duration_s"))
    tail_pad_s = float(house_standards.get("bgm.fade_out.tail_pad_s"))

    short_fade = max(0.0, short_dur - short_fade_offset)
    full_fade = max(0.0, full_dur - full_fade_offset)
    short_pre = f"atrim=0:{short_dur:.2f},afade=t=out:st={short_fade:.2f}:d={short_fade_dur:.2f},highpass=f={short_hpf},{short_pocket}"
    long_pre = f"atrim=0:{full_dur:.2f},afade=t=out:st={full_fade:.2f}:d={full_fade_dur:.2f},{long_af}"

    raw_wav = args.out_dir / "glass_and_gravity.wav"
    if args.dry_run:
        summary = {
            "ok": True,
            "dry_run": True,
            "lyria": compile_lyria_prompt(args.archetype, bpm=args.bpm, duration_s=short_dur, topic=args.topic),
            "short_master": master_two_pass_linear(raw_wav, args.out_dir / "bgm_short_pocket_48k.wav", short_lufs, short_pre, dry_run=True),
            "long_master": master_two_pass_linear(raw_wav, args.out_dir / "bgm_full_pocket_48k.wav", long_lufs, long_pre, dry_run=True),
        }
        print(json.dumps(summary, indent=2))
        return 0

    try:
        total_s = max(short_dur, full_dur) + tail_pad_s
        stereo = synthesize_cybernetic_zen(duration_s=total_s, bpm=args.bpm, archetype=args.archetype)
        write_stereo_wav(raw_wav, stereo)

        if not args.skip_mp4:
            subprocess.run(
                ["nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-hide_banner", "-threads", "7", "-i", str(raw_wav), "-threads", "7", *final_audio_codec_args(), str(args.out_dir / "glass_and_gravity.mp4")],
                check=True,
                capture_output=True,
                timeout=900,
            )

        master_two_pass_linear(raw_wav, args.out_dir / "bgm_short_pocket_48k.wav", short_lufs, short_pre)
        master_two_pass_linear(raw_wav, args.out_dir / "bgm_full_pocket_48k.wav", long_lufs, long_pre)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
