#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""voiceqa.py [--check-studio] [--baseline WAV] [--telemetry JSON] [--require-dereverb-improve] [--allow-no-wpe] REF.wav [CAND.wav ...]:

Fast CPU-only isolated-stem voice QA (#144, #149):
  - Ungated 20-90 ms post-offset reverb-tail decay (160-1400 Hz room-mode & 300-4000 Hz speech bands),
    excluding hard-gated digital-zero frames (< -85 dBFS) so gating cannot fake -33 dB drops.
  - Anti-overprocessing & anti-chop guardrails vs raw take: digital-zero crushing, active-speech >=15 dB dropouts,
    soft-speech/word-tail loss, 6-16 Hz envelope modulation flutter ratio, abrupt -12 dB drops, crest collapse,
    active-to-gap contrast delta, LRA floor, and 2-4 kHz / 4-8 kHz vs 300-1 kHz spectral muffling.
  - Optional telemetry honesty check (--telemetry): rejects stale/lying flags and outputSha256 mismatches.
Supports mono/stereo 16-bit, 24-bit, float32 WAVs and video containers via ffmpeg decode.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import scipy.signal as s

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts"))
import house_standards  # noqa: E402


def _qa_cfg() -> dict[str, float]:
    return house_standards.get("qa_thresholds.studio_voice_qa")


def load_wav(p: str) -> tuple[int, np.ndarray]:
    try:
        import soundfile as sf

        x, sr = sf.read(p, dtype="float32")
    except Exception:
        try:
            import scipy.io.wavfile as w

            sr, raw = w.read(p)
            if np.issubdtype(raw.dtype, np.integer):
                info = np.iinfo(raw.dtype)
                x = raw.astype(np.float32) / float(max(abs(info.min), info.max))
            else:
                x = raw.astype(np.float32)
        except Exception:
            sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
            cmd = [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-i", str(p), "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
            try:
                r = subprocess.run(cmd, capture_output=True, check=False, timeout=120)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(f"timed out decoding audio from {p}") from exc
            if r.returncode != 0 or not r.stdout:
                raise RuntimeError(f"cannot decode audio from {p}: {r.stderr.decode(errors='replace')[:200]}")
            x = np.frombuffer(r.stdout, dtype=np.float32).copy()
    if x.ndim > 1:
        x = x.mean(axis=1)
    return int(sr), x


def measure_lag_ms(ref: np.ndarray, cand: np.ndarray, sr: int) -> tuple[float, int]:
    n = min(len(ref), len(cand), sr * 12)
    if n < sr // 4:
        return 0.0, 0
    corr = s.correlate(cand[:n], ref[:n], mode="full", method="fft")
    lag = int(np.argmax(corr) - (n - 1))
    return round(lag * 1000.0 / sr, 2), lag


def _stft_params(sr: int) -> tuple[int, int]:
    """Scale STFT window/hop to sample rate so ~10.67 ms hop matches 20-90 ms tail windows at 16 kHz or 48 kHz."""
    ref_sr = float(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    hop = max(1, int(round(sr * 512.0 / ref_sr)))
    nperseg = max(4, hop * 4)
    return nperseg, nperseg - hop


def bands(x: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    nperseg, noverlap = _stft_params(sr)
    if len(x) < nperseg:
        raise ValueError(f"audio too short ({len(x)} samples < {nperseg}) for STFT analysis at {sr} Hz")
    f, t, Z = s.stft(x, sr, nperseg=nperseg, noverlap=noverlap)
    P = np.abs(Z) ** 2
    return f, t, P, nperseg - noverlap


def _frame_rms_db(x: np.ndarray, sr: int, win_s: float = 0.010, hop_s: float = 0.005) -> np.ndarray:
    win = max(1, int(round(win_s * sr)))
    hop = max(1, int(round(hop_s * sr)))
    if len(x) < win:
        rms = float(np.sqrt(np.mean(x.astype(np.float64) ** 2) + 1e-30))
        return np.array([20.0 * math.log10(max(rms, 1e-12))], dtype=np.float64)
    n_fr = 1 + (len(x) - win) // hop
    x64 = np.ascontiguousarray(x, dtype=np.float64)
    strides = (x64.strides[0] * hop, x64.strides[0])
    frames = np.lib.stride_tricks.as_strided(x64, shape=(n_fr, win), strides=strides)
    ms = np.mean(frames * frames, axis=1)
    return 10.0 * np.log10(np.maximum(ms, 1e-24))


def _mod_power_6_16hz(rms_db: np.ndarray, hop_s: float = 0.005) -> float:
    if len(rms_db) < 32:
        return 0.0
    env = np.clip(rms_db, -70.0, 0.0)
    env = env - float(np.mean(env))
    hw = np.hanning(len(env))
    wp = float(np.sum(hw * hw)) or 1.0
    spec = np.abs(np.fft.rfft(env * hw)) ** 2 / (wp * float(len(env)))
    if len(spec) > 2:
        spec[1 : (-1 if len(env) % 2 == 0 else None)] *= 2.0
    freqs = np.fft.rfftfreq(len(env), d=hop_s)
    mask = (freqs >= 6.0) & (freqs <= 16.0)
    return float(np.sum(spec[mask])) if np.any(mask) else 0.0


def _lra_proxy_lu(x: np.ndarray, sr: int) -> float:
    blk = max(1, int(round(0.4 * sr)))
    hop = max(1, int(round(0.1 * sr)))
    if len(x) < blk * 2:
        return 0.0
    x64 = np.ascontiguousarray(x, dtype=np.float64)
    n_b = 1 + (len(x64) - blk) // hop
    strides = (x64.strides[0] * hop, x64.strides[0])
    blocks = np.lib.stride_tricks.as_strided(x64, shape=(n_b, blk), strides=strides)
    b_db = 10.0 * np.log10(np.maximum(np.mean(blocks * blocks, axis=1), 1e-24))
    live = b_db[b_db > -70.0]
    if len(live) < 3:
        return 0.0
    rel = live[live >= float(np.percentile(live, 50)) - 20.0]
    if len(rel) < 3:
        return 0.0
    return round(float(np.percentile(rel, 95) - np.percentile(rel, 10)), 2)


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _align_to_ref(ref: np.ndarray, x_orig: np.ndarray, sr: int) -> tuple[np.ndarray, float, int]:
    lag_ms, lag_samples = measure_lag_ms(ref, x_orig, sr)
    if lag_samples > 0:
        x = x_orig[lag_samples:]
    elif lag_samples < 0:
        x = np.pad(x_orig, (-lag_samples, 0))
    else:
        x = x_orig
    return x, lag_ms, lag_samples


def _compute_metrics(
    x: np.ndarray,
    ref: np.ndarray,
    sr: int,
    off_idx: list[int],
    spk_mask: np.ndarray,
    quiet_mask: np.ndarray,
    raw_rms_db: np.ndarray,
    raw_p90_db: float,
    cfg: dict[str, float],
    *,
    is_ref: bool,
    lag_ms: float,
) -> dict[str, Any]:
    n = min(len(x), len(ref))
    xs = x[:n]
    if not np.all(np.isfinite(xs)):
        raise ValueError("audio contains non-finite (NaN/Inf) samples")
    f, _, P, hop_stft = bands(xs, sr)
    m = min(P.shape[1], len(spk_mask))
    E = P.sum(0)[:m]
    sp = spk_mask[:m]
    q = quiet_mask[:m]
    half_win = hop_stft * 2
    stft_rms_db = np.array(
        [
            20.0 * math.log10(max(float(np.sqrt(np.mean(xs[max(0, i * hop_stft - half_win) : min(n, i * hop_stft + half_win)] ** 2))), 1e-12))
            for i in range(m)
        ],
        dtype=np.float64,
    )
    gate_floor = float(cfg["gate_zero_floor_dbfs"])
    dig_zero = float(cfg["digital_zero_dbfs"])

    # Ungated 20-90 ms post-offset reverb tail decay (excludes hard-gated < -85 dBFS frames)
    band_room = (f >= 160) & (f <= 1400)
    band_spk = (f >= 300) & (f <= 4000)
    E_room = P[band_room][:, :m].sum(0)
    E_spk = P[band_spk][:, :m].sum(0)

    tails_all: list[float] = []
    tails_room: list[float] = []
    tails_spk: list[float] = []
    gated_excluded = 0
    for i in off_idx:
        if i + 9 >= m or i < 3:
            continue
        seg = slice(i + 2, i + 9)  # ~21-96 ms post-offset
        valid_tail = stft_rms_db[seg] >= gate_floor
        gated_excluded += int(np.sum(~valid_tail))
        if not np.any(valid_tail):
            continue
        tails_all.append(10.0 * math.log10((float(E[seg][valid_tail].mean()) + 1e-12) / (float(E[i - 3]) + 1e-12)))
        tails_room.append(10.0 * math.log10((float(E_room[seg][valid_tail].mean()) + 1e-12) / (float(E_room[i - 3]) + 1e-12)))
        tails_spk.append(10.0 * math.log10((float(E_spk[seg][valid_tail].mean()) + 1e-12) / (float(E_spk[i - 3]) + 1e-12)))

    hop20 = max(1, int(0.02 * sr))
    frms20 = 10.0 * np.log10(np.mean(xs[: len(xs) // hop20 * hop20].reshape(-1, hop20) ** 2, axis=1) + 1e-12) if len(xs) >= hop20 else np.array([-120.0])
    nf_src = E[q] if np.any(q) else np.array([float(np.percentile(E, 10))])
    sp_src = E[sp] if np.any(sp) else E
    nf_db = float(10.0 * np.log10(nf_src.mean() + 1e-12))
    sp_db = float(10.0 * np.log10(sp_src.mean() + 1e-12))

    hf = (f >= 4000) & (f <= 8000)
    lf = (f >= 100) & (f <= 1000)
    mid = (f >= 300) & (f <= 1000)
    b24 = (f >= 2000) & (f <= 4000)
    hf_sp = P[hf][:, :m][:, sp] if np.any(sp) else P[hf][:, :m]
    lf_sp = P[lf][:, :m][:, sp] if np.any(sp) else P[lf][:, :m]
    mid_sp = P[mid][:, :m][:, sp] if np.any(sp) else P[mid][:, :m]
    b24_sp = P[b24][:, :m][:, sp] if np.any(sp) else P[b24][:, :m]

    mid_db = float(10.0 * np.log10((float(mid_sp.mean()) if mid_sp.size else 0.0) + 1e-12))
    b24_db = float(10.0 * np.log10((float(b24_sp.mean()) if b24_sp.size else 0.0) + 1e-12))
    b48_db = float(10.0 * np.log10((float(hf_sp.mean()) if hf_sp.size else 0.0) + 1e-12))
    hf24_vs_mid = float(10.0 * np.log10((float(b24_sp.sum()) if b24_sp.size else 0.0) + 1e-12) - 10.0 * np.log10((float(mid_sp.sum()) if mid_sp.size else 0.0) + 1e-12))
    hf48_vs_mid = float(10.0 * np.log10((float(hf_sp.sum()) if hf_sp.size else 0.0) + 1e-12) - 10.0 * np.log10((float(mid_sp.sum()) if mid_sp.size else 0.0) + 1e-12))

    # Fast 10 ms / 5 ms anti-chop & anti-overprocessing metrics
    cand_rms_db = _frame_rms_db(xs, sr, win_s=0.010, hop_s=0.005)
    L = min(len(cand_rms_db), len(raw_rms_db))
    cr = cand_rms_db[:L]
    rr = raw_rms_db[:L]
    nr = rr - raw_p90_db

    lt_neg85_pct = float(100.0 * np.mean(cr < gate_floor))
    lt_neg120_pct = float(100.0 * np.mean(cr < dig_zero))

    act_mask = nr > float(cfg["active_speech_rel_db"])
    soft_mask = (nr > float(cfg["soft_speech_min_rel_db"])) & (nr <= float(cfg["active_speech_rel_db"]))
    delta = cr - rr
    # Anchor global gain offset on upper-quartile (p75) active speech so severe chopping (>50% gated) cannot mask itself
    ref_act_delta = float(np.percentile(delta[act_mask], 75)) if np.any(act_mask) else 0.0
    rel_delta = delta - ref_act_delta
    active_drop15_pct = float(100.0 * np.mean(rel_delta[act_mask] <= -15.0)) if (not is_ref and np.any(act_mask)) else 0.0
    soft_med_delta = float(np.median(rel_delta[soft_mask])) if (not is_ref and np.any(soft_mask)) else 0.0

    # Abrupt <= -12 dB drops within 15 ms (3 hops) originating from active speech
    cand_p90 = float(np.percentile(cr, 90))
    d12_count = int(np.sum(((cr[3:] - cr[:-3]) <= -12.0) & (cr[:-3] >= cand_p90 - 20.0))) if len(cr) > 3 else 0
    dur_min = max(1e-6, (len(xs) / float(max(1, sr))) / 60.0)
    d12_per_min = float(d12_count / dur_min)

    mod_6_16 = _mod_power_6_16hz(cr, hop_s=0.005)
    peak_lin = float(np.max(np.abs(xs))) if len(xs) else 0.0
    rms_lin = float(np.sqrt(np.mean(xs.astype(np.float64) ** 2))) if len(xs) else 0.0
    crest_db = 20.0 * math.log10(peak_lin / max(rms_lin, 1e-12)) if rms_lin > 1e-12 else 0.0

    # Active-to-gap contrast (using non-zero gap band -35..-18 dB below raw p90)
    gap_mask = (nr >= -35.0) & (nr <= -18.0) & (cr >= gate_floor)
    act_med = float(np.median(cr[act_mask])) if np.any(act_mask) else cand_p90
    gap_med = float(np.median(cr[gap_mask])) if np.any(gap_mask) else act_med
    active_to_gap_db = act_med - gap_med if np.any(gap_mask) else None

    return {
        "noise_floor_db": round(nf_db, 1),
        "speech_db": round(sp_db, 1),
        "snr_proxy_db": round(sp_db - nf_db, 1),
        "snr_p90_p10_db": round(float(np.percentile(frms20, 90) - np.percentile(frms20, 10)), 1),
        "hf4_8k_vs_lf_db": round(float(10.0 * np.log10(((float(hf_sp.sum()) if hf_sp.size else 0.0) + 1e-12) / ((float(lf_sp.sum()) if lf_sp.size else 0.0) + 1e-12))), 1),
        "hf2_4k_vs_mid_db": round(hf24_vs_mid, 2),
        "hf4_8k_vs_mid_db": round(hf48_vs_mid, 2),
        "mid_300_1k_db": round(mid_db, 2),
        "b2_4k_db": round(b24_db, 2),
        "b4_8k_db": round(b48_db, 2),
        "offset_tail_db": round(float(np.median(tails_all)), 1) if tails_all else None,
        "offset_tail_160_1400hz_db": round(float(np.median(tails_room)), 2) if tails_room else None,
        "offset_tail_300_4000hz_db": round(float(np.median(tails_spk)), 2) if tails_spk else None,
        "gated_tail_frames_excluded": int(gated_excluded),
        "frac_lt_neg85_pct": round(lt_neg85_pct, 2),
        "frac_lt_neg120_pct": round(lt_neg120_pct, 2),
        "active_drop15_pct": round(active_drop15_pct, 2),
        "soft_median_delta_db": round(soft_med_delta, 2),
        "d12_count": int(d12_count),
        "d12_per_min": round(d12_per_min, 1),
        "mod_6_16hz_power": round(mod_6_16, 3),
        "crest_db": round(crest_db, 2),
        "stem_lra_lu": _lra_proxy_lu(xs, sr),
        "active_to_gap_contrast_db": round(active_to_gap_db, 2) if active_to_gap_db is not None else None,
        "lag_ms_vs_ref": lag_ms,
    }


def analyze(files: list[str], *, baseline: str | None = None) -> dict[str, dict[str, Any]]:
    cfg = _qa_cfg()
    sr, ref = load_wav(files[0])
    if len(ref) == 0 or not np.all(np.isfinite(ref)):
        raise ValueError(f"reference audio empty or contains non-finite samples: {files[0]}")
    _, _, Pr, _ = bands(ref, sr)
    fe = Pr.sum(0)
    spk = fe > np.percentile(fe, 50)
    quiet = fe < np.percentile(fe, 15)
    lfe = 10.0 * np.log10(fe + 1e-12)
    off_candidates = [
        i for i in range(6, len(lfe) - 9)
        if (spk[i - 3] and lfe[i - 3] - lfe[i] > 9) or (spk[i - 6] and lfe[i - 6] - lfe[i] > 7 and lfe[i] < lfe[i - 1])
    ]
    off_free = [i for i in off_candidates if spk[i - 3] and not np.any(spk[i + 1 : i + 9])]
    off = off_free if len(off_free) >= 5 else off_candidates
    raw_rms_db = _frame_rms_db(ref, sr, win_s=0.010, hop_s=0.005)
    raw_p90_db = float(np.percentile(raw_rms_db, 90))

    targets = list(files)
    if baseline and baseline not in targets:
        targets.append(baseline)

    out: dict[str, dict[str, Any]] = {}
    for p in targets:
        csr, x_orig = load_wav(p)
        if csr != sr and len(x_orig) > 0:
            g = math.gcd(sr, csr)
            x_orig = s.resample_poly(x_orig, sr // g, csr // g).astype(np.float32)
            csr = sr
        is_ref = p == files[0]
        if is_ref:
            x, lag_ms = x_orig, 0.0
        else:
            x, lag_ms, _ = _align_to_ref(ref, x_orig, csr)
        out[p] = _compute_metrics(
            x, ref, csr, off, spk, quiet, raw_rms_db, raw_p90_db, cfg, is_ref=is_ref, lag_ms=lag_ms
        )
    return out


def _finite_nonbool(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return None
    return fv if math.isfinite(fv) else None


def check_telemetry(telem: dict[str, Any], cand_path: str, *, allow_no_wpe: bool = False) -> list[str]:
    reasons: list[str] = []
    if not isinstance(telem, dict):
        return ["telemetry is not a JSON object"]
    stages = telem.get("stagesExecuted")
    if not isinstance(stages, dict):
        return ["telemetry missing stagesExecuted object"]
    norm_raw = telem.get("normalizationType")
    if not isinstance(norm_raw, str) or not norm_raw.strip():
        reasons.append(f"telemetry missing or invalid normalizationType={norm_raw!r}")
        norm_type = ""
    else:
        norm_type = norm_raw.strip()
    applied_norm = telem.get("appliedNormalizationMode")
    mp1 = telem.get("measuredPass1")
    mp1_norm = ""
    if mp1 is not None:
        if not isinstance(mp1, dict):
            reasons.append("telemetry measuredPass1 is not a JSON object")
        else:
            raw_mp1_norm = mp1.get("normalization_type")
            if isinstance(raw_mp1_norm, str):
                mp1_norm = raw_mp1_norm.strip()
    raw_meas_norm = telem.get("measuredNormalizationType")
    meas_norm_field = raw_meas_norm.strip() if isinstance(raw_meas_norm, str) else ""
    if mp1_norm and meas_norm_field and mp1_norm != meas_norm_field:
        reasons.append(f"lying telemetry: measuredPass1.normalization_type={mp1_norm!r} != measuredNormalizationType={meas_norm_field!r}")
    measured_norm = mp1_norm or meas_norm_field
    if stages.get("twoPassLinearLoudnorm192kTruePeak") is True:
        if norm_type != "linear" or measured_norm == "dynamic" or not isinstance(applied_norm, str) or applied_norm.strip() != "linear":
            reasons.append(
                f"lying telemetry: twoPassLinearLoudnorm192kTruePeak==true with normalizationType={norm_type!r}, "
                f"measured={measured_norm!r}, applied={applied_norm!r}"
            )
    atten_key = "dfnAttenLimDbUsed" if "dfnAttenLimDbUsed" in telem else ("active_atten_db" if "active_atten_db" in telem else None)
    if atten_key is None:
        reasons.append("telemetry missing dfnAttenLimDbUsed/active_atten_db")
    else:
        atten_f = _finite_nonbool(telem.get(atten_key))
        if atten_f is None:
            reasons.append(f"invalid dfnAttenLimDbUsed={telem.get(atten_key)!r}")
        elif stages.get("deepFilterNet3PostFilterPodcastAttenLim") is True:
            if stages.get("deepFilterNet3Active") is not True:
                reasons.append("lying telemetry: deepFilterNet3PostFilterPodcastAttenLim==true while deepFilterNet3Active is not true")
            podcast_atten = float(house_standards.get("denoise.podcast_atten_lim_db"))
            if abs(atten_f - podcast_atten) > 0.5:
                reasons.append(f"lying telemetry: deepFilterNet3PostFilterPodcastAttenLim==true while atten_db={atten_f} != {podcast_atten}")
    if telem.get("wpe_ran_true_stereo") is True and stages.get("naraWpeDereverb") is not True:
        reasons.append("lying telemetry: wpe_ran_true_stereo==true while stagesExecuted.naraWpeDereverb is not true")
    if telem.get("inputTrueStereo") is True and telem.get("zeroEchoStudioChain", True) is not False and not allow_no_wpe:
        if telem.get("wpe_ran_true_stereo") is not True or stages.get("naraWpeDereverb") is not True:
            reasons.append(f"wpe_ran_true_stereo/naraWpeDereverb not true on true-stereo take (reason: {telem.get('wpeSkipReason') or 'unknown'})")
    dsp_chain_present = "dsp_chain" in telem and telem.get("dsp_chain") is not None
    dsp_chain_txt = telem.get("dsp_chain")
    dsp_sha_raw = telem.get("dspChainSha256")
    dsp_sha = dsp_sha_raw.strip() if isinstance(dsp_sha_raw, str) else ""
    if dsp_chain_present or dsp_sha:
        if not isinstance(dsp_chain_txt, str) or not dsp_chain_txt:
            reasons.append("telemetry dspChainSha256/dsp_chain mismatch: missing non-empty dsp_chain string")
        else:
            if not dsp_sha:
                reasons.append("telemetry missing dspChainSha256 for dsp_chain")
            elif hashlib.sha256(dsp_chain_txt.encode("utf-8")).hexdigest() != dsp_sha:
                reasons.append("stale telemetry: dspChainSha256 does not match dsp_chain")
            if stages.get("agateClampingDisabled") is True and "agate=" in dsp_chain_txt:
                reasons.append("lying telemetry: agateClampingDisabled==true while dsp_chain contains agate=")
            if stages.get("dynamicEqActive") is True and "adynamicequalizer=" not in dsp_chain_txt:
                reasons.append("lying telemetry: dynamicEqActive==true while dsp_chain lacks adynamicequalizer=")
    expected_sha = str(telem.get("outputSha256") or "").strip()
    if not expected_sha:
        reasons.append("telemetry missing outputSha256")
    elif not cand_path or not os.path.isfile(cand_path):
        reasons.append(f"cannot verify outputSha256: candidate file missing ({cand_path!r})")
    elif _sha256_file(cand_path) != expected_sha:
        reasons.append("stale telemetry: outputSha256 does not match candidate WAV (out-of-band overwrite)")
    return reasons


def evaluate_studio(
    ref_metrics: dict[str, Any],
    cand_metrics: dict[str, Any],
    *,
    base_metrics: dict[str, Any] | None = None,
    max_tail_db: float | None = None,
    min_snr_db: float | None = None,
    max_lag_ms: float | None = None,
    require_dereverb_improve: bool = False,
    telemetry: dict[str, Any] | None = None,
    cand_path: str = "",
    allow_no_wpe: bool = False,
) -> tuple[bool, list[str]]:
    cfg = _qa_cfg()
    reasons: list[str] = []
    max_tail_db = float(cfg["max_tail_db"]) if max_tail_db is None else max_tail_db
    min_snr_db = float(cfg["min_snr_db"]) if min_snr_db is None else min_snr_db
    max_lag_ms = float(cfg["max_lag_ms"]) if max_lag_ms is None else max_lag_ms

    for tname, tval in (("max_tail_db", max_tail_db), ("min_snr_db", min_snr_db), ("max_lag_ms", max_lag_ms)):
        if _finite_nonbool(tval) is None:
            return False, [f"non_finite_threshold: {tname}={tval!r}"]

    # Fail closed on non-finite or bool-typed metrics (required + optional non-None + baseline spectral keys)
    req_keys = (
        "snr_proxy_db", "snr_p90_p10_db", "frac_lt_neg85_pct", "frac_lt_neg120_pct",
        "active_drop15_pct", "soft_median_delta_db", "mod_6_16hz_power", "d12_per_min",
        "crest_db", "stem_lra_lu", "lag_ms_vs_ref",
        "mid_300_1k_db", "b2_4k_db", "b4_8k_db", "hf2_4k_vs_mid_db", "hf4_8k_vs_mid_db",
    )
    opt_keys = ("offset_tail_db", "offset_tail_160_1400hz_db", "offset_tail_300_4000hz_db", "active_to_gap_contrast_db")
    for mlabel, mdict in (("ref", ref_metrics), ("cand", cand_metrics)):
        for k in req_keys:
            if _finite_nonbool(mdict.get(k)) is None:
                return False, [f"non_finite_metric: {mlabel}.{k}={mdict.get(k)!r}"]
        for k in opt_keys:
            if mdict.get(k) is not None and _finite_nonbool(mdict.get(k)) is None:
                return False, [f"non_finite_metric: {mlabel}.{k}={mdict.get(k)!r}"]
    if base_metrics is not None:
        for k in ("mid_300_1k_db", "b2_4k_db", "b4_8k_db", "hf2_4k_vs_mid_db", "hf4_8k_vs_mid_db"):
            if _finite_nonbool(base_metrics.get(k)) is None:
                return False, [f"non_finite_metric: baseline.{k}={base_metrics.get(k)!r}"]

    if cand_metrics["snr_proxy_db"] < min_snr_db and cand_metrics["snr_p90_p10_db"] < min_snr_db:
        reasons.append(f"snr {cand_metrics['snr_proxy_db']} < {min_snr_db}")
    if cand_metrics["offset_tail_db"] is None and ref_metrics["offset_tail_db"] is not None:
        reasons.append("tail_wiped_by_gating: all candidate post-offset tail frames fell below -85 dBFS")
    elif cand_metrics["offset_tail_db"] is not None and cand_metrics["offset_tail_db"] > max_tail_db:
        reasons.append(f"offset_tail_db {cand_metrics['offset_tail_db']} > {max_tail_db}")
    if abs(cand_metrics["lag_ms_vs_ref"]) > max_lag_ms:
        reasons.append(f"lag {cand_metrics['lag_ms_vs_ref']}ms > {max_lag_ms}ms")

    # Anti-overprocessing / anti-chop checks (#149)
    excess_n85 = cand_metrics["frac_lt_neg85_pct"] - ref_metrics["frac_lt_neg85_pct"]
    excess_n120 = cand_metrics["frac_lt_neg120_pct"] - ref_metrics["frac_lt_neg120_pct"]
    if excess_n85 > float(cfg["max_lt_neg85_excess_pct"]):
        reasons.append(f"digital_zero_crush: <-85 dBFS excess {excess_n85:.2f}% > {cfg['max_lt_neg85_excess_pct']}%")
    if excess_n120 > float(cfg["max_lt_neg120_excess_pct"]):
        reasons.append(f"digital_zero_crush: <-120 dBFS excess {excess_n120:.2f}% > {cfg['max_lt_neg120_excess_pct']}%")
    if cand_metrics["active_drop15_pct"] > float(cfg["active_drop15_pct_max"]):
        reasons.append(f"active_speech_dropout: {cand_metrics['active_drop15_pct']:.2f}% > {cfg['active_drop15_pct_max']}%")
    if cand_metrics["soft_median_delta_db"] < float(cfg["soft_speech_median_delta_min_db"]):
        reasons.append(f"soft_speech_chop: median delta {cand_metrics['soft_median_delta_db']:.2f} dB < {cfg['soft_speech_median_delta_min_db']} dB")

    raw_mod = float(ref_metrics["mod_6_16hz_power"])
    cand_mod = float(cand_metrics["mod_6_16hz_power"])
    mod_ratio_max = float(cfg["mod_6_16hz_ratio_max"])
    if raw_mod >= 1.0 and (cand_mod / raw_mod) > mod_ratio_max:
        reasons.append(f"mod_6_16hz_flutter: ratio {cand_mod / raw_mod:.2f}x > {mod_ratio_max}x")
    elif raw_mod < 1.0 and cand_mod > max(6.0, raw_mod * mod_ratio_max):
        reasons.append(f"mod_6_16hz_flutter: cand {cand_mod:.2f} exceeds quiet-raw floor (raw {raw_mod:.2f})")

    raw_d12 = float(ref_metrics["d12_per_min"])
    cand_d12 = float(cand_metrics["d12_per_min"])
    if cand_d12 > float(cfg["abrupt_drop12_abs_per_min_max"]) and (raw_d12 <= 0 or cand_d12 / raw_d12 > float(cfg["abrupt_drop12_ratio_max"])):
        reasons.append(f"abrupt_d12_chop: {cand_d12:.1f}/min (raw {raw_d12:.1f}/min)")

    crest_min = float(cfg["crest_min_db"])
    if ref_metrics["crest_db"] >= crest_min + 1.0 and cand_metrics["crest_db"] < crest_min:
        reasons.append(f"crest_collapse: {cand_metrics['crest_db']:.2f} dB < {crest_min} dB (raw {ref_metrics['crest_db']:.2f} dB)")

    lra_min = float(cfg["stem_lra_min_lu"])
    if ref_metrics["stem_lra_lu"] >= lra_min + 1.0 and cand_metrics["stem_lra_lu"] < lra_min:
        reasons.append(f"lra_collapse: {cand_metrics['stem_lra_lu']:.2f} LU < {lra_min} LU (raw {ref_metrics['stem_lra_lu']:.2f} LU)")

    raw_con = ref_metrics.get("active_to_gap_contrast_db")
    cand_con = cand_metrics.get("active_to_gap_contrast_db")
    if raw_con is not None and cand_con is None:
        reasons.append("gap_wiped_by_gating: all candidate gap-band frames fell below -85 dBFS")
    elif raw_con is not None and cand_con is not None:
        con_delta = float(cand_con) - float(raw_con)
        if con_delta < float(cfg["contrast_delta_min_db"]):
            reasons.append(f"tail_boost_contrast_loss: delta {con_delta:.2f} dB < {cfg['contrast_delta_min_db']} dB")

    # Spectral muffling guard vs raw and optional baseline
    for comp_name, comp_m in (("raw", ref_metrics), ("baseline", base_metrics)):
        if comp_m is None:
            continue
        if comp_m["mid_300_1k_db"] > -65.0 and comp_m["b2_4k_db"] > -65.0:
            d24 = cand_metrics["hf2_4k_vs_mid_db"] - comp_m["hf2_4k_vs_mid_db"]
            if d24 < float(cfg["hf_2_4k_vs_mid_delta_min_db"]):
                reasons.append(f"spectral_muffling_2_4k_vs_{comp_name}: {d24:.2f} dB < {cfg['hf_2_4k_vs_mid_delta_min_db']} dB")
        if comp_m["mid_300_1k_db"] > -65.0 and comp_m["b4_8k_db"] > -65.0:
            d48 = cand_metrics["hf4_8k_vs_mid_db"] - comp_m["hf4_8k_vs_mid_db"]
            if d48 < float(cfg["hf_4_8k_vs_mid_delta_min_db"]):
                reasons.append(f"spectral_muffling_4_8k_vs_{comp_name}: {d48:.2f} dB < {cfg['hf_4_8k_vs_mid_delta_min_db']} dB")

    if require_dereverb_improve:
        min_imp = float(cfg["tail_min_improve_db"])
        for key in ("offset_tail_160_1400hz_db", "offset_tail_300_4000hz_db"):
            rv, cv = ref_metrics.get(key), cand_metrics.get(key)
            if rv is None or cv is None:
                reasons.append(f"dereverb_unmeasurable_{key}: missing ungated post-offset tail frames")
            elif cv > rv - min_imp:
                reasons.append(f"dereverb_insufficient_{key}: cand {cv:.2f} dB > raw {rv:.2f} - {min_imp}")

    if telemetry is not None:
        reasons.extend(check_telemetry(telemetry, cand_path, allow_no_wpe=allow_no_wpe))

    return not reasons, reasons


def main(argv: list[str] | None = None) -> int:
    cfg = _qa_cfg()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--check-studio", action="store_true", help="gate last candidate for studio echo, chop, muffling, lag & telemetry")
    ap.add_argument("--baseline", default=None, help="optional approved baseline WAV (e.g. v1) for spectral balance comparison")
    ap.add_argument("--telemetry", default=None, help="optional voice_isolator JSON telemetry path for honesty & SHA check")
    ap.add_argument("--require-dereverb-improve", action="store_true", help="require ungated 20-90 ms tail improvement in 160-1400 & 300-4000 Hz")
    ap.add_argument("--allow-no-wpe", action="store_true", help="allow wpe_ran_true_stereo=false on true-stereo telemetry")
    ap.add_argument("--max-tail-db", type=float, default=float(cfg["max_tail_db"]))
    ap.add_argument("--min-snr-db", type=float, default=float(cfg["min_snr_db"]))
    ap.add_argument("--max-lag-ms", type=float, default=float(cfg["max_lag_ms"]))
    a = ap.parse_args(argv)
    if a.check_studio and len(a.files) < 2:
        print(json.dumps({"studio_voice_qa": "ERROR", "error": "--check-studio requires at least REF and CAND files"}), file=sys.stderr)
        return 2
    try:
        out = analyze(a.files, baseline=a.baseline)
        if a.telemetry is not None:
            with open(a.telemetry, encoding="utf-8") as fh:
                telem = json.load(fh)
            if not isinstance(telem, dict):
                raise ValueError(f"telemetry JSON must be an object, got {type(telem).__name__}")
        else:
            telem = None
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"studio_voice_qa": "ERROR", "error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(out, indent=1, default=float))
    if a.check_studio:
        cand_path = a.files[-1]
        base_m = out[a.baseline] if a.baseline else None
        ok, reasons = evaluate_studio(
            out[a.files[0]],
            out[cand_path],
            base_metrics=base_m,
            max_tail_db=a.max_tail_db,
            min_snr_db=a.min_snr_db,
            max_lag_ms=a.max_lag_ms,
            require_dereverb_improve=a.require_dereverb_improve,
            telemetry=telem,
            cand_path=cand_path,
            allow_no_wpe=a.allow_no_wpe,
        )
        if not ok:
            print(json.dumps({"studio_voice_qa": "FAIL", "reasons": reasons}), file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
