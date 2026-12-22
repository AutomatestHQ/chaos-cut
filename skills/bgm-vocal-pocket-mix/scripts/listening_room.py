#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Offline Listening Room: two-pass linear audition normalization, mono phase check,
Hann FFT spectrum trace, optional SFX-only stem metadata, and zero-network HTML A/B switcher.

Reads loudness targets strictly from shared/house-standards.json (loudness.integrated_lufs, <= loudness.true_peak_max_dbtp).
Explicitly rejects -16 LUFS single-pass targets.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
if str(REPO_ROOT / "shared/scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import house_standards  # noqa: E402

MAX_MONO_COMB_DROP_DB = 3.5
FFMPEG_TIMEOUT_S = 180
DEFAULT_N_FFT = 4096
DEFAULT_FFT_BANDS = 48
_BAD_SCHEME_RE = re.compile(r"^\s*(?:https?:|//|javascript:|vbscript:|data:|ftp:)", re.I)


def _nice_prefix() -> list[str]:
    return ["nice", "-n", "10"] if shutil.which("nice") else []


def load_house_loudness() -> dict[str, Any]:
    """Load canonical loudness and sample-rate parameters from shared/house-standards.json."""
    return {
        "integrated_lufs": float(house_standards.get("loudness.integrated_lufs")),
        "true_peak_max_dbtp": float(house_standards.get("loudness.true_peak_max_dbtp")),
        "limiter_dbfs": float(house_standards.get("loudness.limiter_dbfs")),
        "limiter_oversample_hz": int(house_standards.get("loudness.limiter_oversample_hz")),
        "sample_rate_hz": int(house_standards.get("qa_thresholds.audio_sample_rate_hz")),
        "loudness_tol_lu": float(house_standards.get("qa_thresholds.loudness_tol_lu")),
    }


def validate_audition_target(
    target_lufs: float | None,
    house_target_lufs: float,
    *,
    single_pass: bool = False,
) -> float:
    """Validate target loudness against house standards and reject -16 LUFS single-pass targets."""
    if single_pass:
        raise ValueError(
            "Single-pass loudness normalization is rejected: use two-pass linear gain "
            f"to house target {house_target_lufs:.1f} LUFS (not -16.0 LUFS)."
        )
    eff = house_target_lufs if target_lufs is None else float(target_lufs)
    if not math.isfinite(eff):
        raise ValueError(f"Non-finite target_lufs: {eff!r}")
    if abs(eff - (-16.0)) <= 0.5:
        raise ValueError(
            f"Rejected target {eff:.1f} LUFS: -16 LUFS single-pass target is disallowed; "
            f"use house two-pass linear target {house_target_lufs:.1f} LUFS."
        )
    if abs(eff - house_target_lufs) > 1.0:
        raise ValueError(
            f"Target {eff:.1f} LUFS deviates from house target {house_target_lufs:.1f} LUFS "
            "beyond +/-1.0 LU."
        )
    return eff


def measure_ebur128(path: Path) -> tuple[float | None, float | None]:
    """Measure integrated LUFS and true peak (dBTP) using ffmpeg ebur128=peak=true."""
    cmd = [
        *_nice_prefix(),
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-threads",
        "4",
        "-filter_threads",
        "3",
        "-i",
        str(path),
        "-af",
        "ebur128=peak=true",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=FFMPEG_TIMEOUT_S)
    if proc.returncode != 0:
        raise RuntimeError(f"ebur128 failed for {path}: {(proc.stderr or '').strip()[-300:]}")
    txt = proc.stderr or ""
    idx = txt.rfind("Summary:")
    tail = txt[idx:] if idx >= 0 else txt
    m_i = re.search(r"\bI:\s+(-?[\d.]+|-inf)\s+LUFS", tail)
    m_tp = re.search(r"\bPeak:\s+(-?[\d.]+|-inf)\s+dBFS", tail)
    i_val = None if not m_i else (-120.0 if m_i.group(1) == "-inf" else float(m_i.group(1)))
    tp_val = None if not m_tp else (-120.0 if m_tp.group(1) == "-inf" else float(m_tp.group(1)))
    return i_val, tp_val


def normalize_two_pass_linear(
    in_path: Path,
    out_wav: Path,
    *,
    target_lufs: float | None = None,
    limit_dbfs: float | None = None,
    single_pass: bool = False,
) -> dict[str, Any]:
    """Normalize audio to house loudness using two-pass linear gain + oversampled limiter."""
    hs = load_house_loudness()
    eff_target = validate_audition_target(
        target_lufs,
        hs["integrated_lufs"],
        single_pass=single_pass,
    )
    eff_limit = hs["limiter_dbfs"] if limit_dbfs is None else float(limit_dbfs)
    if not (math.isfinite(eff_limit) and -12.0 <= eff_limit <= 0.0):
        raise ValueError(f"limit_dbfs={eff_limit} out of bounds [-12.0, 0.0]")

    sr = hs["sample_rate_hz"]
    osr = hs["limiter_oversample_hz"]
    input_i, input_tp = measure_ebur128(in_path)
    if input_i is None or not math.isfinite(input_i) or input_i <= -70.0:
        raise ValueError(f"Cannot normalize silent or unmeasurable audio ({input_i} LUFS): {in_path}")

    gain_db = round(max(-40.0, min(40.0, eff_target - input_i)), 2)
    limit_lin = round(10.0 ** (eff_limit / 20.0), 6)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = out_wav.with_name(f".{out_wav.stem}.part.wav")
    af = (
        f"volume={gain_db}dB,"
        f"aresample={osr},"
        f"alimiter=limit={limit_lin}:attack=1:release=40:level=disabled:asc=1,"
        f"aresample={sr}"
    )
    cmd = [
        *_nice_prefix(),
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-threads",
        "4",
        "-filter_threads",
        "3",
        "-i",
        str(in_path),
        "-af",
        af,
        "-ar",
        str(sr),
        "-c:a",
        "pcm_s24le",
        str(tmp_wav),
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=FFMPEG_TIMEOUT_S)
        os.replace(tmp_wav, out_wav)
    except Exception:
        tmp_wav.unlink(missing_ok=True)
        raise

    output_i, output_tp = measure_ebur128(out_wav)
    findings: list[dict[str, Any]] = []
    if output_i is None or abs(output_i - eff_target) > hs["loudness_tol_lu"]:
        findings.append({
            "check": "AUDITION_LOUDNESS",
            "severity": "FAIL",
            "output_lufs": output_i,
            "target_lufs": eff_target,
            "tolerance_lu": hs["loudness_tol_lu"],
            "message": f"Normalized integrated loudness {output_i} LUFS outside {eff_target} +- {hs['loudness_tol_lu']} LU",
        })
    if output_tp is None or output_tp > hs["true_peak_max_dbtp"]:
        findings.append({
            "check": "AUDITION_TRUE_PEAK",
            "severity": "FAIL",
            "output_true_peak_dbtp": output_tp,
            "max_true_peak_dbtp": hs["true_peak_max_dbtp"],
            "message": f"Normalized true peak {output_tp} dBTP exceeds house ceiling {hs['true_peak_max_dbtp']} dBTP",
        })
    return {
        "ok": not findings,
        "method": "two-pass-linear",
        "input": str(in_path),
        "output": str(out_wav),
        "sample_rate_hz": sr,
        "target_lufs": eff_target,
        "limiter_dbfs": eff_limit,
        "linear_gain_db": gain_db,
        "input_lufs": input_i,
        "input_true_peak_dbtp": input_tp,
        "output_lufs": output_i,
        "output_true_peak_dbtp": output_tp,
        "findings": findings,
    }


def decode_stereo_pcm(path: Path, sample_rate_hz: int | None = None) -> tuple[np.ndarray, int]:
    """Decode audio file to float32 stereo array shape (N, 2)."""
    sr = load_house_loudness()["sample_rate_hz"] if sample_rate_hz is None else int(sample_rate_hz)
    cmd = [
        *_nice_prefix(),
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-threads",
        "7",
        "-i",
        str(path),
        "-ac",
        "2",
        "-ar",
        str(sr),
        "-f",
        "f32le",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=True, timeout=FFMPEG_TIMEOUT_S)
    arr = np.frombuffer(proc.stdout, dtype=np.float32)
    usable = (arr.size // 2) * 2
    stereo = arr[:usable].reshape(-1, 2).copy()
    return stereo, sr


def check_mono_fold_down(
    audio: np.ndarray,
    *,
    sample_rate_hz: int | None = None,
    max_drop_db: float = MAX_MONO_COMB_DROP_DB,
    window_ms: float = 400.0,
) -> dict[str, Any]:
    """Measure mono (L+R)/2 fold-down RMS drop against stereo RMS; flag > max_drop_db comb drop."""
    if sample_rate_hz is None:
        sample_rate_hz = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    if audio.size == 0:
        return {
            "ok": True,
            "silent": True,
            "drop_db": 0.0,
            "max_drop_db": float(max_drop_db),
            "stereo_rms_dbfs": -120.0,
            "mono_rms_dbfs": -120.0,
            "lr_correlation": 1.0,
            "worst_window_drop_db": 0.0,
            "findings": [],
        }

    arr = np.asarray(audio, dtype=np.float64)
    if arr.ndim == 1:
        left = arr
        right = arr
    elif arr.ndim == 2 and arr.shape[1] >= 2:
        left = arr[:, 0]
        right = arr[:, 1]
    elif arr.ndim == 2 and arr.shape[1] == 1:
        left = arr[:, 0]
        right = arr[:, 0]
    else:
        raise ValueError(f"Expected 1D or 2D audio array, got shape {arr.shape}")

    stereo_power = 0.5 * (float(np.mean(left * left)) + float(np.mean(right * right)))
    stereo_rms = math.sqrt(max(stereo_power, 0.0))
    if stereo_rms < 1e-9:
        return {
            "ok": True,
            "silent": True,
            "drop_db": 0.0,
            "max_drop_db": float(max_drop_db),
            "stereo_rms_dbfs": -120.0,
            "mono_rms_dbfs": -120.0,
            "lr_correlation": 1.0,
            "worst_window_drop_db": 0.0,
            "findings": [],
        }

    mono = 0.5 * (left + right)
    mono_rms = math.sqrt(max(float(np.mean(mono * mono)), 0.0))
    stereo_dbfs = 20.0 * math.log10(stereo_rms + 1e-12)
    mono_dbfs = 20.0 * math.log10(max(mono_rms, 1e-12))
    drop_db = max(0.0, stereo_dbfs - mono_dbfs)
    denom = float(np.linalg.norm(left) * np.linalg.norm(right))
    corr = float(np.dot(left, right) / denom) if denom > 1e-18 else 0.0

    # Diagnostic worst-window comb drop across active 400 ms windows
    win_n = max(64, int(round(sample_rate_hz * (window_ms / 1000.0))))
    worst_win_drop = drop_db
    if left.size >= win_n:
        n_win = left.size // win_n
        l_w = left[: n_win * win_n].reshape(n_win, win_n)
        r_w = right[: n_win * win_n].reshape(n_win, win_n)
        m_w = 0.5 * (l_w + r_w)
        s_rms_w = np.sqrt(0.5 * (np.mean(l_w * l_w, axis=1) + np.mean(r_w * r_w, axis=1)))
        m_rms_w = np.sqrt(np.mean(m_w * m_w, axis=1))
        active = s_rms_w > (10.0 ** (-45.0 / 20.0))
        if np.any(active):
            s_db_w = 20.0 * np.log10(s_rms_w[active] + 1e-12)
            m_db_w = 20.0 * np.log10(np.maximum(m_rms_w[active], 1e-12))
            worst_win_drop = float(np.max(np.maximum(0.0, s_db_w - m_db_w)))

    findings: list[dict[str, Any]] = []
    if drop_db > float(max_drop_db):
        findings.append({
            "check": "MONO_COMB_DROP",
            "severity": "FAIL",
            "drop_db": round(drop_db, 3),
            "max_drop_db": float(max_drop_db),
            "stereo_rms_dbfs": round(stereo_dbfs, 2),
            "mono_rms_dbfs": round(mono_dbfs, 2),
            "lr_correlation": round(corr, 4),
            "message": (
                f"Mono (L+R)/2 fold-down RMS drop {drop_db:.2f} dB exceeds "
                f"{float(max_drop_db):.2f} dB limit (phase cancellation / comb risk)"
            ),
        })

    return {
        "ok": not findings,
        "silent": False,
        "drop_db": round(drop_db, 3),
        "max_drop_db": float(max_drop_db),
        "stereo_rms_dbfs": round(stereo_dbfs, 2),
        "mono_rms_dbfs": round(mono_dbfs, 2),
        "lr_correlation": round(corr, 4),
        "worst_window_drop_db": round(worst_win_drop, 3),
        "findings": findings,
    }


def compute_hann_spectrum_trace(
    audio: np.ndarray,
    sample_rate_hz: int,
    *,
    n_fft: int = DEFAULT_N_FFT,
    num_bands: int = DEFAULT_FFT_BANDS,
) -> dict[str, Any]:
    """Compute log-binned Hann-windowed FFT spectrum trace for stereo vs mono fold-down."""
    arr = np.asarray(audio, dtype=np.float64)
    if arr.ndim == 1:
        stereo = np.stack([arr, arr], axis=1)
    else:
        stereo = arr[:, :2] if arr.shape[1] >= 2 else np.repeat(arr[:, :1], 2, axis=1)

    n_samples = stereo.shape[0]
    eff_fft = int(n_fft)
    if n_samples == 0:
        freqs = np.geomspace(20.0, max(40.0, min(20000.0, sample_rate_hz / 2.0)), num_bands)
        zeros = [-120.0] * num_bands
        return {
            "window": "hann",
            "n_fft": eff_fft,
            "sample_rate_hz": int(sample_rate_hz),
            "freqs_hz": [round(float(f), 1) for f in freqs],
            "stereo_db": zeros,
            "mono_db": zeros,
            "comb_drop_db": [0.0] * num_bands,
        }

    win = np.hanning(eff_fft)
    win_norm = float(np.sum(win) / 2.0) + 1e-12
    hop = max(1, eff_fft // 2)
    if n_samples < eff_fft:
        pad = np.zeros((eff_fft - n_samples, 2), dtype=np.float64)
        stereo = np.vstack([stereo, pad])
        n_samples = eff_fft

    starts = list(range(0, n_samples - eff_fft + 1, hop))
    stereo_psd = np.zeros(eff_fft // 2 + 1, dtype=np.float64)
    mono_psd = np.zeros(eff_fft // 2 + 1, dtype=np.float64)
    for st in starts:
        seg_l = stereo[st : st + eff_fft, 0] * win
        seg_r = stereo[st : st + eff_fft, 1] * win
        seg_m = 0.5 * (seg_l + seg_r)
        mag_l = np.abs(np.fft.rfft(seg_l)) / win_norm
        mag_r = np.abs(np.fft.rfft(seg_r)) / win_norm
        mag_m = np.abs(np.fft.rfft(seg_m)) / win_norm
        stereo_psd += 0.5 * (mag_l * mag_l + mag_r * mag_r)
        mono_psd += mag_m * mag_m
    stereo_psd /= float(len(starts))
    mono_psd /= float(len(starts))

    bin_freqs = np.fft.rfftfreq(eff_fft, d=1.0 / float(sample_rate_hz))
    f_lo = 20.0
    f_hi = max(40.0, min(20000.0, float(sample_rate_hz) * 0.5))
    edges = np.geomspace(f_lo, f_hi, num_bands + 1)

    freqs_hz: list[float] = []
    stereo_db: list[float] = []
    mono_db: list[float] = []
    comb_drop_db: list[float] = []
    for i in range(num_bands):
        lo, hi = edges[i], edges[i + 1]
        mask = (bin_freqs >= lo) & (bin_freqs < hi)
        if not np.any(mask):
            idx = int(np.argmin(np.abs(bin_freqs - math.sqrt(lo * hi))))
            s_pow = float(stereo_psd[idx])
            m_pow = float(mono_psd[idx])
        else:
            s_pow = float(np.mean(stereo_psd[mask]))
            m_pow = float(np.mean(mono_psd[mask]))
        s_db = max(-120.0, 10.0 * math.log10(max(s_pow, 1e-24)))
        m_db = max(-120.0, 10.0 * math.log10(max(m_pow, 1e-24)))
        freqs_hz.append(round(float(math.sqrt(lo * hi)), 1))
        stereo_db.append(round(s_db, 2))
        mono_db.append(round(m_db, 2))
        comb_drop_db.append(round(max(0.0, s_db - m_db), 2))

    return {
        "window": "hann",
        "n_fft": eff_fft,
        "sample_rate_hz": int(sample_rate_hz),
        "frames_averaged": len(starts),
        "freqs_hz": freqs_hz,
        "stereo_db": stereo_db,
        "mono_db": mono_db,
        "comb_drop_db": comb_drop_db,
    }


def _safe_local_media_ref(path_str: str | None) -> str:
    if not path_str:
        return ""
    if _BAD_SCHEME_RE.match(re.sub(r"[\x00-\x20]+", "", path_str)):
        raise ValueError(f"External or unsafe media URL refused in offline HTML: {path_str!r}")
    return str(path_str)


def _safe_json_for_script(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=True, separators=(",", ":"))
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def build_offline_html_switcher(
    *,
    title: str,
    tracks: list[dict[str, Any]],
    video_src: str | None = None,
    markers: list[dict[str, Any]] | None = None,
    loudness_target_lufs: float | None = None,
    true_peak_max_dbtp: float | None = None,
) -> str:
    """Build a self-contained zero-network offline HTML A/B switcher with escaped content."""
    if loudness_target_lufs is None:
        loudness_target_lufs = float(house_standards.get("loudness.integrated_lufs"))
    if true_peak_max_dbtp is None:
        true_peak_max_dbtp = float(house_standards.get("loudness.true_peak_max_dbtp"))
    safe_title = html.escape(str(title), quote=True)
    safe_video = html.escape(_safe_local_media_ref(video_src), quote=True)
    sanitized_tracks: list[dict[str, Any]] = []
    buttons_html: list[str] = []
    audio_tags_html: list[str] = []

    for idx, tr in enumerate(tracks):
        tid = f"track-{idx}"
        label_raw = str(tr.get("label") or f"Track {idx + 1}")
        label_esc = html.escape(label_raw, quote=True)
        src_esc = html.escape(_safe_local_media_ref(str(tr.get("src") or "")), quote=True)
        role_esc = html.escape(str(tr.get("role") or "mix"), quote=True)
        lufs = tr.get("integrated_lufs")
        tp = tr.get("true_peak_dbtp")
        drop = tr.get("mono_drop_db")
        status_esc = html.escape("PASS" if tr.get("mono_ok", True) else "FAIL", quote=True)
        badge_parts = [role_esc]
        if lufs is not None:
            badge_parts.append(f"{float(lufs):.1f} LUFS")
        if tp is not None:
            badge_parts.append(f"{float(tp):.1f} dBTP")
        if drop is not None:
            badge_parts.append(f"mono -{float(drop):.2f} dB ({status_esc})")
        badge_esc = html.escape(" | ".join(badge_parts), quote=True)
        active_cls = " active" if idx == 0 else ""
        buttons_html.append(
            f'<button type="button" class="ab-btn{active_cls}" data-track="{tid}">'
            f'<span class="ab-label">{label_esc}</span>'
            f'<span class="ab-meta">{badge_esc}</span>'
            f"</button>"
        )
        audio_tags_html.append(
            f'<audio id="{tid}" src="{src_esc}" preload="auto"></audio>'
        )
        sanitized_tracks.append({
            "id": tid,
            "label": label_raw,
            "role": str(tr.get("role") or "mix"),
            "integrated_lufs": lufs,
            "true_peak_dbtp": tp,
            "mono_drop_db": drop,
            "mono_ok": bool(tr.get("mono_ok", True)),
            "spectrum": tr.get("spectrum"),
        })

    marker_buttons: list[str] = []
    for mk in (markers or []):
        t_s = float(mk.get("time_s", 0.0))
        mk_label = html.escape(str(mk.get("label") or f"{t_s:.2f}s"), quote=True)
        marker_buttons.append(
            f'<button type="button" class="mk-btn" data-time="{t_s:.3f}">'
            f"{t_s:.2f}s {mk_label}</button>"
        )

    video_block = (
        f'<video id="pic" src="{safe_video}" muted playsinline preload="auto"></video>'
        if safe_video
        else '<div id="pic-empty">Audio-only audition mode (no picture file supplied)</div>'
    )
    payload_json = _safe_json_for_script({
        "tracks": sanitized_tracks,
        "loudnessTargetLufs": float(loudness_target_lufs),
        "truePeakMaxDbtp": float(true_peak_max_dbtp),
    })

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}</title>
<style>
  :root {{ color-scheme: dark; font-family: system-ui, -apple-system, sans-serif; }}
  body {{ margin: 0; padding: 20px; background: #0d1321; color: #e8eef7; }}
  h1 {{ font-size: 18px; margin: 0 0 6px; }}
  .sub {{ font-size: 12px; color: #9fb0c8; margin-bottom: 14px; }}
  .grid {{ display: grid; grid-template-columns: minmax(0, 1fr) minmax(280px, 420px); gap: 16px; }}
  video, #pic-empty {{ width: 100%; background: #05080f; border: 1px solid #26324a; border-radius: 6px; }}
  #pic-empty {{ padding: 48px 16px; text-align: center; color: #8da0bd; font-size: 13px; }}
  .panel {{ background: #141c2f; border: 1px solid #26324a; border-radius: 6px; padding: 12px; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0; align-items: center; }}
  button {{ cursor: pointer; background: #1f2b46; color: #e8eef7; border: 1px solid #35476e; border-radius: 4px; padding: 8px 10px; font: inherit; }}
  button.active {{ background: #2c6bed; border-color: #6ea0ff; }}
  .ab-btn {{ display: flex; flex-direction: column; align-items: flex-start; text-align: left; width: 100%; margin-bottom: 8px; }}
  .ab-label {{ font-weight: 600; font-size: 13px; }}
  .ab-meta {{ font-size: 11px; color: #c7d5ea; margin-top: 2px; }}
  .markers {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }}
  .mk-btn {{ font-size: 11px; padding: 4px 8px; }}
  #scrub {{ flex: 1 1 200px; }}
  canvas {{ width: 100%; height: 150px; background: #080d18; border: 1px solid #26324a; border-radius: 4px; margin-top: 8px; }}
  #now-playing {{ font-size: 12px; color: #9fb0c8; margin-top: 6px; }}
</style>
</head>
<body>
  <h1>{safe_title}</h1>
  <div class="sub">Offline zero-network audition switcher | House target {loudness_target_lufs:.1f} LUFS / &lt;= {true_peak_max_dbtp:.1f} dBTP | Mono fold-down limit {MAX_MONO_COMB_DROP_DB:.1f} dB</div>
  <div class="grid">
    <div class="panel">
      {video_block}
      <div class="controls">
        <button type="button" id="play-toggle">Play / Pause</button>
        <input type="range" id="scrub" min="0" max="1" step="0.01" value="0">
        <span id="clock">0.00s</span>
      </div>
      <div class="markers">{''.join(marker_buttons)}</div>
      <div id="now-playing"></div>
    </div>
    <div class="panel">
      <div id="ab-list">{''.join(buttons_html)}</div>
      <canvas id="fft-canvas" width="420" height="150"></canvas>
    </div>
  </div>
  <div id="audio-bank">{''.join(audio_tags_html)}</div>
<script>
(() => {{
  const DATA = {payload_json};
  const tracks = DATA.tracks.map(t => ({{ ...t, el: document.getElementById(t.id) }}));
  const pic = document.getElementById("pic");
  const playBtn = document.getElementById("play-toggle");
  const scrub = document.getElementById("scrub");
  const clock = document.getElementById("clock");
  const nowPlaying = document.getElementById("now-playing");
  const canvas = document.getElementById("fft-canvas");
  const ctx = canvas.getContext("2d");
  let activeIdx = 0;

  function drawSpectrum(spec) {{
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (!spec || !Array.isArray(spec.stereo_db) || !spec.stereo_db.length) return;
    const w = canvas.width, h = canvas.height, n = spec.stereo_db.length;
    const drawCurve = (vals, color) => {{
      ctx.beginPath();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.6;
      vals.forEach((db, i) => {{
        const x = (i / Math.max(1, n - 1)) * w;
        const norm = Math.max(0, Math.min(1, (db + 90) / 90));
        const y = h - norm * (h - 14) - 7;
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }});
      ctx.stroke();
    }};
    drawCurve(spec.stereo_db, "#6ea0ff");
    drawCurve(spec.mono_db, "#f59e0b");
  }}

  function setActive(idx) {{
    if (!tracks.length) return;
    const prev = tracks[activeIdx].el;
    const t = (pic && !Number.isNaN(pic.currentTime)) ? pic.currentTime : (prev ? prev.currentTime : 0);
    const wasPlaying = prev ? !prev.paused : false;
    activeIdx = idx;
    tracks.forEach((tr, i) => {{
      if (tr.el) {{
        tr.el.muted = i !== idx;
        if (Math.abs(tr.el.currentTime - t) > 0.04) tr.el.currentTime = t;
        if (wasPlaying && tr.el.paused) tr.el.play().catch(() => {{}});
      }}
    }});
    document.querySelectorAll(".ab-btn").forEach((b, i) => b.classList.toggle("active", i === idx));
    nowPlaying.textContent = "Active: " + tracks[idx].label + " (" + tracks[idx].role + ")";
    drawSpectrum(tracks[idx].spectrum);
  }}

  function seekAll(t) {{
    const clamped = Math.max(0, Number(t) || 0);
    if (pic) pic.currentTime = clamped;
    tracks.forEach(tr => {{ if (tr.el) tr.el.currentTime = clamped; }});
    clock.textContent = clamped.toFixed(2) + "s";
  }}

  document.querySelectorAll(".ab-btn").forEach((b, i) => b.addEventListener("click", () => setActive(i)));
  document.querySelectorAll(".mk-btn").forEach(b => b.addEventListener("click", () => seekAll(b.dataset.time)));
  playBtn.addEventListener("click", () => {{
    const cur = tracks[activeIdx] && tracks[activeIdx].el;
    if (!cur) return;
    const goPlay = cur.paused;
    tracks.forEach(tr => {{ if (tr.el) goPlay ? tr.el.play().catch(() => {{}}) : tr.el.pause(); }});
    if (pic) goPlay ? pic.play().catch(() => {{}}) : pic.pause();
  }});
  scrub.addEventListener("input", () => seekAll(scrub.value));
  const ref = pic || (tracks[0] && tracks[0].el);
  if (ref) {{
    ref.addEventListener("loadedmetadata", () => {{
      if (Number.isFinite(ref.duration) && ref.duration > 0) scrub.max = ref.duration.toFixed(2);
    }});
    ref.addEventListener("timeupdate", () => {{
      const t = ref.currentTime || 0;
      scrub.value = t.toFixed(2);
      clock.textContent = t.toFixed(2) + "s";
    }});
  }}
  setActive(0);
}})();
</script>
</body>
</html>
"""


def _inspect_track(
    audio_path: Path,
    *,
    label: str,
    role: str,
    max_drop_db: float,
    normalize_out: Path | None = None,
    target_lufs: float | None = None,
    single_pass: bool = False,
) -> dict[str, Any]:
    norm_info: dict[str, Any] | None = None
    eff_path = audio_path
    if normalize_out is not None:
        norm_info = normalize_two_pass_linear(
            audio_path,
            normalize_out,
            target_lufs=target_lufs,
            single_pass=single_pass,
        )
        eff_path = normalize_out

    lufs, tp = measure_ebur128(eff_path)
    stereo, sr = decode_stereo_pcm(eff_path)
    duration_s = round(stereo.shape[0] / float(sr), 3) if sr > 0 else 0.0
    mono = check_mono_fold_down(stereo, sample_rate_hz=sr, max_drop_db=max_drop_db)
    spectrum = compute_hann_spectrum_trace(stereo, sr)
    findings = list(mono["findings"])
    if norm_info is not None:
        findings.extend(norm_info["findings"])
    return {
        "label": label,
        "role": role,
        "src": str(eff_path),
        "duration_s": duration_s,
        "sample_rate_hz": sr,
        "integrated_lufs": lufs,
        "true_peak_dbtp": tp,
        "mono_drop_db": mono["drop_db"],
        "mono_ok": mono["ok"],
        "mono_check": mono,
        "normalization": norm_info,
        "spectrum": spectrum,
        "findings": findings,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Offline listening room A/B audition tool.")
    ap.add_argument("--track-a", type=Path, required=True, help="Primary mix / reference A audio or video")
    ap.add_argument("--label-a", default="Mix A")
    ap.add_argument("--track-b", type=Path, default=None, help="Comparison mix B audio or video")
    ap.add_argument("--label-b", default="Mix B")
    ap.add_argument("--sfx-stem", type=Path, default=None, help="Optional SFX-only audition stem")
    ap.add_argument("--sfx-label", default="SFX Only")
    ap.add_argument("--video", type=Path, default=None, help="Optional picture MP4 for synced playback")
    ap.add_argument("--markers", type=Path, default=None, help="Optional JSON list of {time_s, label} markers")
    ap.add_argument("--title", default="ChaosCut Offline Listening Room")
    ap.add_argument("--target-lufs", type=float, default=None, help="Defaults to house loudness.integrated_lufs")
    ap.add_argument("--single-pass", action="store_true", help="Explicitly rejected flag")
    ap.add_argument("--normalize-dir", type=Path, default=None, help="Write two-pass linear audition WAVs here")
    ap.add_argument("--max-mono-drop-db", type=float, default=MAX_MONO_COMB_DROP_DB)
    ap.add_argument("--html-out", type=Path, default=None)
    ap.add_argument("--report", type=Path, default=None)
    args = ap.parse_args(argv)

    hs = load_house_loudness()
    try:
        eff_target = validate_audition_target(
            args.target_lufs,
            hs["integrated_lufs"],
            single_pass=args.single_pass,
        )
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2

    if not args.track_a.is_file():
        print(json.dumps({"ok": False, "error": f"track-a not found: {args.track_a}"}), file=sys.stderr)
        return 2
    if args.track_b is not None and not args.track_b.is_file():
        print(json.dumps({"ok": False, "error": f"track-b not found: {args.track_b}"}), file=sys.stderr)
        return 2
    if args.sfx_stem is not None and not args.sfx_stem.is_file():
        print(json.dumps({"ok": False, "error": f"sfx-stem not found: {args.sfx_stem}"}), file=sys.stderr)
        return 2

    norm_dir = args.normalize_dir
    if norm_dir is not None:
        norm_dir.mkdir(parents=True, exist_ok=True)

    tracks: list[dict[str, Any]] = [
        _inspect_track(
            args.track_a,
            label=args.label_a,
            role="mix_a",
            max_drop_db=args.max_mono_drop_db,
            normalize_out=(norm_dir / "track_a_norm.wav") if norm_dir else None,
            target_lufs=eff_target,
        )
    ]
    if args.track_b is not None:
        tracks.append(
            _inspect_track(
                args.track_b,
                label=args.label_b,
                role="mix_b",
                max_drop_db=args.max_mono_drop_db,
                normalize_out=(norm_dir / "track_b_norm.wav") if norm_dir else None,
                target_lufs=eff_target,
            )
        )
    sfx_meta: dict[str, Any] | None = None
    if args.sfx_stem is not None:
        sfx_info = _inspect_track(
            args.sfx_stem,
            label=args.sfx_label,
            role="sfx_only",
            max_drop_db=args.max_mono_drop_db,
            normalize_out=None,
            target_lufs=eff_target,
        )
        tracks.append(sfx_info)
        sfx_meta = {
            "path": str(args.sfx_stem),
            "label": args.sfx_label,
            "duration_s": sfx_info["duration_s"],
            "integrated_lufs": sfx_info["integrated_lufs"],
            "true_peak_dbtp": sfx_info["true_peak_dbtp"],
            "mono_drop_db": sfx_info["mono_drop_db"],
            "mono_ok": sfx_info["mono_ok"],
        }

    if args.video is not None and not args.video.is_file():
        print(f"FAIL video not found: {args.video}", file=sys.stderr)
        return 2
    markers: list[dict[str, Any]] = []
    if args.markers is not None:
        if not args.markers.is_file():
            print(f"FAIL markers file not found: {args.markers}", file=sys.stderr)
            return 2
        markers = json.loads(args.markers.read_text(encoding="utf-8"))

    all_findings: list[dict[str, Any]] = []
    for tr in tracks:
        for f in tr["findings"]:
            all_findings.append({"track": tr["label"], **f})

    html_path_str = ""
    if args.html_out is not None:
        try:
            page = build_offline_html_switcher(
                title=args.title,
                tracks=tracks,
                video_src=str(args.video) if args.video else None,
                markers=markers,
                loudness_target_lufs=eff_target,
                true_peak_max_dbtp=hs["true_peak_max_dbtp"],
            )
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
            return 2
        args.html_out.parent.mkdir(parents=True, exist_ok=True)
        args.html_out.write_text(page, encoding="utf-8")
        html_path_str = str(args.html_out)

    rep = {
        "ok": not all_findings,
        "house_loudness": hs,
        "target_lufs": eff_target,
        "max_mono_comb_drop_db": float(args.max_mono_drop_db),
        "sfx_only_stem": sfx_meta,
        "html_out": html_path_str,
        "tracks": tracks,
        "findings": all_findings,
    }
    text = json.dumps(rep, indent=2)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text, encoding="utf-8")
    print(text)
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
