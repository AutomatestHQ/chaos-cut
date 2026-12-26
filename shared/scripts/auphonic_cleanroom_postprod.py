#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room local audio post-production engine for ChaosCut (0 copied upstream lines).

Implements:
1. 3-class Speech / Music / Noise-Breath segment classifier (`voice_cleaner_keep_music` vs `speech_isolation`).
2. Mobile-mic Voice AutoEQ + speech-gated harmonic Bandwidth Extension (BWE) + de-plosive protection.
3. Classifier-gated Adaptive Leveler with Editable Gain-Curve breakpoints + separate Dialogue-LRA metrics.
4. Multitrack Sync-Tracks offset + linear PPM clock-drift estimator (`confirmed` / `likely` / `possible`) & cross-bleed subtraction.
5. Non-destructive Cut-List planner exporting frame-accurate CMX3600 EDL.
6. Burn-in subtitle opaque-box `style_mode` x `word_highlight` compatibility matrix validator.
"""
from __future__ import annotations

import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
import house_standards  # noqa: E402

OPAQUE_BOX_UNSUPPORTED_HIGHLIGHTS: dict[str, frozenset[str]] = {
    "color_bg": frozenset({"reveal", "border", "glow"}),
    "white_bg": frozenset({"reveal", "border", "glow"}),
}


@dataclass(frozen=True, slots=True)
class AudioSegmentClass:
    start_s: float
    end_s: float
    kind: str  # "speech", "speech_over_music", "music", "noise_or_breath"
    rms_dbfs: float
    voiced_ratio: float


@dataclass(frozen=True, slots=True)
class CutRegion:
    start_s: float
    end_s: float
    reason: str  # "silence", "filler", "cough", "licensed_music"


def _require_finite(val: float, name: str) -> float:
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {val!r}")
    return fval


def _house_peak_ceiling() -> float:
    return math.pow(10.0, float(house_standards.get("loudness.true_peak_max_dbtp")) / 20.0)


def rms_dbfs(samples: Sequence[float], floor_db: float = -96.0) -> float:
    if not samples:
        return floor_db
    acc = 0.0
    for raw in samples:
        x = _require_finite(raw, "sample")
        acc += x * x
    acc /= len(samples)
    if acc <= 1e-12:
        return floor_db
    return max(floor_db, 10.0 * math.log10(acc))


def classify_frame_window(
    samples: Sequence[float],
    *,
    sample_rate: int | None = None,
    zcr_speech_max: float = 0.22,
    tonal_crest_music_max_db: float = 9.5,
) -> tuple[str, float, float]:
    """Classify a short PCM window [-1.0, 1.0] into speech, speech_over_music, music, or noise_or_breath."""
    ref_sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    sr = ref_sr if sample_rate is None else int(sample_rate)
    if not samples or sr <= 0:
        return "noise_or_breath", -96.0, 0.0
    level_db = rms_dbfs(samples)
    if level_db < -45.0:
        return "noise_or_breath", level_db, 0.0
    zc = 0
    peak = 0.0
    prev = _require_finite(samples[0], "sample")
    for val_raw in samples:
        val = _require_finite(val_raw, "sample")
        av = abs(val)
        if av > peak:
            peak = av
        if (val >= 0.0 > prev) or (val < 0.0 <= prev):
            zc += 1
        prev = val
    zcr = zc / max(1, len(samples) - 1)
    zcr_norm = zcr * (sr / float(ref_sr))
    peak_db = 20.0 * math.log10(max(peak, 1e-9))
    crest_db = peak_db - level_db
    voiced_ratio = max(0.0, min(1.0, 1.0 - (zcr_norm / 0.35)))
    if zcr_norm > 0.28 and level_db < -30.0:
        return "noise_or_breath", level_db, voiced_ratio
    if crest_db <= tonal_crest_music_max_db and zcr_norm <= 0.12:
        return "music", level_db, voiced_ratio
    if zcr_norm <= zcr_speech_max and crest_db <= 11.2:
        return "speech_over_music", level_db, voiced_ratio
    return "speech", level_db, voiced_ratio


def plan_denoise_routing(
    segments: Sequence[AudioSegmentClass],
    *,
    preset_mode: str = "voice_cleaner_keep_music",
    denoise_db: float = 18.0,
    dereverb_db: float = 12.0,
    debreath_db: float = 10.0,
) -> list[dict[str, object]]:
    """Route segments so `voice_cleaner_keep_music` never strips intentional BGM or jingles."""
    if preset_mode not in ("voice_cleaner_keep_music", "speech_isolation"):
        raise ValueError(f"Unsupported preset_mode {preset_mode!r}")
    plan: list[dict[str, object]] = []
    for seg in segments:
        if seg.kind == "music":
            keep = preset_mode == "voice_cleaner_keep_music"
            plan.append({
                "start_s": seg.start_s,
                "end_s": seg.end_s,
                "kind": seg.kind,
                "apply_deep_filter": not keep,
                "preserve_music_bed": keep,
                "denoise_db": 0.0 if keep else denoise_db,
                "dereverb_db": 0.0 if keep else dereverb_db,
                "debreath_db": 0.0,
            })
        elif seg.kind == "speech_over_music":
            keep = preset_mode == "voice_cleaner_keep_music"
            plan.append({
                "start_s": seg.start_s,
                "end_s": seg.end_s,
                "kind": seg.kind,
                "apply_deep_filter": not keep,
                "preserve_music_bed": keep,
                "denoise_db": min(denoise_db, 9.0) if keep else denoise_db,
                "dereverb_db": min(dereverb_db, 6.0) if keep else dereverb_db,
                "debreath_db": debreath_db,
            })
        else:
            plan.append({
                "start_s": seg.start_s,
                "end_s": seg.end_s,
                "kind": seg.kind,
                "apply_deep_filter": True,
                "preserve_music_bed": False,
                "denoise_db": denoise_db,
                "dereverb_db": dereverb_db,
                "debreath_db": debreath_db,
            })
    return plan


def apply_mobile_mic_autoeq_and_speech_bwe(
    samples: Sequence[float],
    *,
    voiced_speech: bool,
    boxiness_cut_db: float = -3.5,
    sibilance_cut_db: float = -2.5,
    bwe_air_gain_db: float = 3.0,
    plosive_guard: bool = True,
) -> tuple[list[float], dict[str, float | bool]]:
    """Apply clean-room mobile-mic AutoEQ + speech-gated harmonic BWE (0.0 dB air synthesis on unvoiced/noise frames)."""
    if not samples:
        return [], {"bwe_synthesized": False, "air_gain_applied_db": 0.0, "plosive_attenuated": False}
    low_ema = 0.0
    mid_ema = 0.0
    plosive_hit = False
    box_db = max(-60.0, min(24.0, _require_finite(boxiness_cut_db, "boxiness_cut_db")))
    sib_db = max(-60.0, min(24.0, _require_finite(sibilance_cut_db, "sibilance_cut_db")))
    bwe_db = max(-60.0, min(24.0, _require_finite(bwe_air_gain_db, "bwe_air_gain_db")))
    box_lin = math.pow(10.0, box_db / 20.0) - 1.0
    sib_lin = math.pow(10.0, sib_db / 20.0) - 1.0
    apply_bwe = bool(voiced_speech and bwe_db > 0.0)
    air_lin = (math.pow(10.0, bwe_db / 20.0) - 1.0) if apply_bwe else 0.0
    peak_ceiling = _house_peak_ceiling()

    out: list[float] = []
    prev_high_comp = 0.0
    for x_raw in samples:
        x = _require_finite(x_raw, "sample")
        low_ema = 0.96 * low_ema + 0.04 * x
        mid_ema = 0.72 * mid_ema + 0.28 * x
        high_comp = x - mid_ema
        box_band = mid_ema - low_ema

        if plosive_guard and abs(low_ema) > 0.35 and abs(high_comp) < 0.08:
            plosive_hit = True
            x = x - 0.65 * low_ema
            high_comp = x - mid_ema

        eq_sample = x + (box_lin * box_band) + (sib_lin * 0.35 * high_comp)
        if apply_bwe:
            # Soft odd-harmonic upper-band excitation strictly gated to voiced speech with positive air gain
            hc = max(-1.0, min(1.0, high_comp))
            harmonic_seed = hc - (hc * hc * hc) * 0.33
            slew = harmonic_seed - prev_high_comp
            eq_sample += air_lin * 0.18 * slew
        prev_high_comp = high_comp
        out.append(max(-peak_ceiling, min(peak_ceiling, eq_sample)))

    return out, {
        "bwe_synthesized": apply_bwe,
        "air_gain_applied_db": float(bwe_db if apply_bwe else 0.0),
        "plosive_attenuated": plosive_hit,
    }


def interpolate_gain_curve_db(breakpoints: Sequence[tuple[float, float]], t_s: float) -> float:
    if not breakpoints:
        return 0.0
    t_val = _require_finite(t_s, "t_s")
    pts = sorted((_require_finite(t, "breakpoint_t"), _require_finite(g, "breakpoint_g")) for t, g in breakpoints)
    if t_val <= pts[0][0]:
        return pts[0][1]
    if t_val >= pts[-1][0]:
        return pts[-1][1]
    for (t0, g0), (t1, g1) in zip(pts, pts[1:]):
        if t0 <= t_val <= t1:
            span = max(1e-9, t1 - t0)
            alpha = (t_val - t0) / span
            return g0 + alpha * (g1 - g0)
    return 0.0


def compute_dialogue_and_music_loudness(
    segments: Sequence[AudioSegmentClass],
    *,
    target_dialog_lufs: float = -16.0,
    comfort_plus_lu: float = 3.0,
    comfort_minus_lu: float = 5.0,
    gain_curve: Sequence[tuple[float, float]] = (),
) -> dict[str, object]:
    """Compute separate Dialogue-LRA vs Music loudness and level speech without amplifying breaths/noise."""
    target_db = _require_finite(target_dialog_lufs, "target_dialog_lufs")
    plus_lu = _require_finite(comfort_plus_lu, "comfort_plus_lu")
    minus_lu = _require_finite(comfort_minus_lu, "comfort_minus_lu")

    def _safe_seg_db(val: float) -> float:
        fv = float(val)
        if math.isnan(fv):
            raise ValueError("segment rms_dbfs must not be NaN")
        if fv == float("-inf"):
            return -96.0
        if not math.isfinite(fv):
            raise ValueError(f"segment rms_dbfs must be finite or -inf, got {val!r}")
        return max(-96.0, fv)

    def _weighted_lufs(items: list[tuple[float, float]]) -> float:
        if not items:
            return -70.0
        total_w = sum(w for _, w in items)
        if total_w <= 0.0:
            power = sum(math.pow(10.0, v / 10.0) for v, _ in items) / len(items)
        else:
            power = sum(w * math.pow(10.0, v / 10.0) for v, w in items) / total_w
        return 10.0 * math.log10(max(1e-12, power))

    speech_items = [
        (_safe_seg_db(s.rms_dbfs), max(0.0, _require_finite(s.end_s, "seg.end_s") - _require_finite(s.start_s, "seg.start_s")))
        for s in segments
        if s.kind in ("speech", "speech_over_music")
    ]
    music_items = [
        (_safe_seg_db(s.rms_dbfs), max(0.0, _require_finite(s.end_s, "seg.end_s") - _require_finite(s.start_s, "seg.start_s")))
        for s in segments
        if s.kind == "music"
    ]
    speech_levels = [v for v, _ in speech_items]

    def _percentile(vals: list[float], q: float) -> float:
        if not vals:
            return -70.0
        sv = sorted(vals)
        idx = min(len(sv) - 1, max(0, int(round(q * (len(sv) - 1)))))
        return sv[idx]

    dialog_lufs = _weighted_lufs(speech_items)
    dialog_lra = max(0.0, _percentile(speech_levels, 0.95) - _percentile(speech_levels, 0.10)) if speech_levels else 0.0
    music_lufs = _weighted_lufs(music_items)

    segment_gains_db: list[float] = []
    min_allowed = target_db - minus_lu
    max_allowed = target_db + plus_lu
    for seg in segments:
        seg_db = _safe_seg_db(seg.rms_dbfs)
        mid_t = 0.5 * (_require_finite(seg.start_s, "seg.start_s") + _require_finite(seg.end_s, "seg.end_s"))
        manual_db = interpolate_gain_curve_db(gain_curve, mid_t)
        if seg.kind == "noise_or_breath":
            # Never apply upward leveler gain to breaths or ambient room noise
            segment_gains_db.append(min(0.0, manual_db))
        elif seg.kind == "music":
            segment_gains_db.append(manual_db)
        else:
            delta = 0.0
            if seg_db < min_allowed:
                delta = min(10.0, target_db - seg_db)
            elif seg_db > max_allowed:
                delta = max(-10.0, max_allowed - seg_db)
            segment_gains_db.append(round(delta + manual_db, 3))

    return {
        "dialog_lufs": round(dialog_lufs, 2),
        "dialog_lra_lu": round(dialog_lra, 2),
        "music_lufs": round(music_lufs, 2),
        "segment_gains_db": segment_gains_db,
    }


def estimate_sync_offset_and_drift(
    ref_envelope: Sequence[float],
    target_envelope: Sequence[float],
    *,
    hop_s: float = 0.01,
    max_lag_hops: int = 100,
) -> dict[str, object]:
    """Estimate multitrack start offset + linear clock drift with confirmed / likely / possible confidence."""
    if max_lag_hops < 0:
        raise ValueError(f"max_lag_hops must be non-negative, got {max_lag_hops}")
    if len(ref_envelope) < 8 or len(target_envelope) < 8 or hop_s <= 0 or not math.isfinite(hop_s):
        return {"offset_s": 0.0, "drift_ppm": 0.0, "confidence": "possible", "peak_corr": 0.0}

    ref_vals = [_require_finite(v, "ref_envelope") for v in ref_envelope]
    tgt_vals = [_require_finite(v, "target_envelope") for v in target_envelope]

    def _best_lag(a_start: int, a_end: int) -> tuple[int, float]:
        a = ref_vals[a_start:a_end]
        if not a:
            return 0, 0.0
        min_overlap = max(8, len(a) // 2)
        n_tgt = len(tgt_vals)
        best_l = 0
        best_c: float | None = None
        for lag in range(-max_lag_hops, max_lag_hops + 1):
            overlap_a: list[float] = []
            overlap_b: list[float] = []
            for k, av in enumerate(a):
                j = a_start + k + lag
                if 0 <= j < n_tgt:
                    overlap_a.append(av)
                    overlap_b.append(tgt_vals[j])
            if len(overlap_a) < min_overlap:
                continue
            ma = sum(overlap_a) / len(overlap_a)
            mb = sum(overlap_b) / len(overlap_b)
            num = 0.0
            da = 0.0
            db = 0.0
            for av, bv in zip(overlap_a, overlap_b):
                xa = av - ma
                xb = bv - mb
                num += xa * xb
                da += xa * xa
                db += xb * xb
            denom = math.sqrt(da * db)
            if denom <= 1e-12:
                continue
            corr = num / denom
            if best_c is None or corr > best_c:
                best_c = corr
                best_l = lag
        return (best_l, best_c) if best_c is not None else (0, 0.0)

    full_lag, full_corr = _best_lag(0, len(ref_vals))
    half = len(ref_vals) // 2
    lag_head, head_corr = _best_lag(0, half)
    lag_tail, tail_corr = _best_lag(half, len(ref_vals))
    span_s = max(hop_s, (len(ref_vals) / 2.0) * hop_s)
    drift_ppm = (
        ((lag_tail - lag_head) * hop_s / span_s) * 1_000_000.0
        if (head_corr >= 0.55 and tail_corr >= 0.55)
        else 0.0
    )
    tier = "confirmed" if full_corr >= 0.80 else ("likely" if full_corr >= 0.55 else "possible")
    return {
        "offset_s": round(full_lag * hop_s, 4),
        "drift_ppm": round(drift_ppm, 2),
        "confidence": tier,
        "peak_corr": round(full_corr, 4),
    }


def subtract_multitrack_bleed(
    primary_track: Sequence[float],
    neighbor_track: Sequence[float],
    *,
    bleed_gain: float = 0.18,
) -> list[float]:
    """Session-aware cross-channel bleed subtraction preserving room ambience without hard-gating."""
    gain = max(0.0, min(1.0, _require_finite(bleed_gain, "bleed_gain")))
    n = min(len(primary_track), len(neighbor_track))
    if n == 0:
        return []
    p_rms = rms_dbfs(primary_track[:n])
    q_rms = rms_dbfs(neighbor_track[:n])
    # Suppress neighbor spill only when neighbor speaker dominates primary mic
    eff_gain = gain if (q_rms - p_rms) >= 4.0 else (gain * 0.25)
    return [
        max(-1.0, min(1.0, _require_finite(primary_track[i], "primary") - eff_gain * _require_finite(neighbor_track[i], "neighbor")))
        for i in range(n)
    ]


def export_cmx3600_edl(
    total_duration_s: float,
    cuts: Iterable[CutRegion],
    *,
    fps: int = 30,
    title: str = "CHAOSCUT_AUP_CLEANROOM",
) -> str:
    """Export KEEP intervals (complement of cut regions) as a frame-accurate CMX3600 DaVinci Resolve EDL."""
    dur_total = _require_finite(total_duration_s, "total_duration_s")
    if isinstance(fps, bool) or not isinstance(fps, int) or dur_total <= 0 or fps <= 0:
        raise ValueError("total_duration_s must be positive and fps must be a positive integer")
    safe_title = re.sub(r"[\x00-\x1f\x7f]+", " ", str(title or "")).strip() or "CHAOSCUT_AUP_CLEANROOM"
    validated_cuts: list[tuple[float, float, str]] = []
    for c in cuts:
        cs = _require_finite(c.start_s, "cut.start_s")
        ce = _require_finite(c.end_s, "cut.end_s")
        if ce > cs:
            cs_c = max(0.0, min(dur_total, cs))
            ce_c = max(0.0, min(dur_total, ce))
            if ce_c > cs_c:
                validated_cuts.append((cs_c, ce_c, c.reason))
    sorted_cuts = sorted(validated_cuts)
    merged: list[tuple[float, float, str]] = []
    for s, e, r in sorted_cuts:
        if merged and s <= merged[-1][1] + 1e-4:
            ps, pe, pr = merged[-1]
            merged[-1] = (ps, max(pe, e), pr)
        else:
            merged.append((s, e, r))

    raw_keeps: list[tuple[float, float]] = []
    cursor = 0.0
    for s, e, _ in merged:
        if s > cursor:
            raw_keeps.append((cursor, s))
        cursor = max(cursor, e)
    if dur_total > cursor:
        raw_keeps.append((cursor, dur_total))

    def _tc_frames(total_frames: int) -> str:
        ff = total_frames % fps
        total_sec = total_frames // fps
        ss = total_sec % 60
        mm = (total_sec // 60) % 60
        hh = total_sec // 3600
        return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"

    lines = [f"TITLE: {safe_title}", "FCM: NON-DROP FRAME", ""]
    rec_frame = 0
    idx = 0
    for ks, ke in raw_keeps:
        kf_s = int(round(ks * fps))
        kf_e = int(round(ke * fps))
        dur_f = kf_e - kf_s
        if dur_f <= 0:
            continue
        idx += 1
        lines.append(
            f"{idx:03d}  AX       AA/V  C        {_tc_frames(kf_s)} {_tc_frames(kf_e)} {_tc_frames(rec_frame)} {_tc_frames(rec_frame + dur_f)}"
        )
        rec_frame += dur_f
    return "\n".join(lines) + "\n"


def validate_burn_in_subtitle_style(style_mode: str, word_highlight: str) -> dict[str, object]:
    sm = (style_mode or "color_bg").strip().lower()
    wh = (word_highlight or "highlight").strip().lower()
    banned = OPAQUE_BOX_UNSUPPORTED_HIGHLIGHTS.get(sm, frozenset())
    if wh in banned:
        return {
            "ok": False,
            "error_code": "SUBTITLE_HIGHLIGHT_INCOMPATIBLE",
            "detail": f"style_mode={sm!r} rejects word_highlight={wh!r}",
        }
    return {"ok": True, "style_mode": sm, "word_highlight": wh}
