#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Formula v9.3 Packaging-First Gate, 8-Gate Virality Verdict & Retention-to-EDL Correlator (YTS-CUT-E1).

Pure Python stdlib (+0 B L1 budget delta). Connects pre-production packaging & virality
checks upstream of brief_to_mp4_contract_gate.py / publish_gate.py and correlates 101-bin
YouTube retention cliffs against Remotion visual beat cadence and studio LUFS telemetry
into rehook_engine.py-compatible timestamped EDL rows.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

EM_DASH_RE = re.compile(r"(?:\u2014|&mdash;|&#0*8212;|&#[xX]0*2014;)", re.IGNORECASE)
HASH01_RE = re.compile(r"#01(?![0-9A-Za-z])")
STOPWORDS = frozenset(
    {
        "this", "that", "with", "from", "your", "into", "over", "under",
        "what", "when", "where", "which", "while", "about", "after", "before",
    }
)
_AR_CHAR_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_AR_STRIP_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
_WORD_RE = re.compile(r"[\w\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]+", flags=re.UNICODE)


def _is_finite_real(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _is_exact_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


@dataclass(frozen=True)
class ScoredPackagingPair:
    index: int
    title: str
    thumbnail_text: str
    click_score: int
    deliver_score: int
    composite_score: int
    passed: bool
    defects: tuple[str, ...]


@dataclass(frozen=True)
class PackagingGateReport:
    locked: bool
    winning_index: int | None
    pairs: tuple[ScoredPackagingPair, ...]
    gate_errors: tuple[str, ...]


@dataclass(frozen=True)
class ViralityGateVerdict:
    verdict: str  # "SHIP" | "FIX" | "KILL"
    passed_gates: int
    failed_gate_codes: tuple[str, ...]


@dataclass(frozen=True)
class EdlRecutRow:
    timestamp_s: float
    start_frame: int
    payoff_frame: int
    drop_pct: float
    trigger_source: str
    action: str
    visual_outcome: str


@dataclass(frozen=True)
class RetentionCorrelationReport:
    lag_deferred: bool
    shorts_2s_status: str
    clean_payoff_end: bool
    recut_rows: tuple[EdlRecutRow, ...]


def _normalize_ar_token(tok: str) -> str:
    cleaned = _AR_STRIP_RE.sub("", tok)
    return cleaned.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه"}))


def _content_words(text: str) -> set[str]:
    out: set[str] = set()
    for tok in _WORD_RE.findall(text or ""):
        low = tok.lower()
        if _AR_CHAR_RE.search(low):
            norm = _normalize_ar_token(low)
            if len(norm) >= 3:
                out.add(norm)
        elif len(low) >= 4 and low not in STOPWORDS:
            out.add(low)
    return out


def evaluate_packaging_first_pairs(
    pairs: Sequence[Mapping[str, Any]],
    *,
    max_title_chars: int = 55,
    max_thumb_words: int = 5,
    min_composite_bar: int = 16,
) -> PackagingGateReport:
    """Require >= 5 distinct non-empty scored (title, thumbnail_text) pairs before scripting or recording."""
    gate_errors: list[str] = []
    if len(pairs) < 5:
        gate_errors.append(f"INSUFFICIENT_PACKAGING_PAIRS:{len(pairs)}<5")

    scored: list[ScoredPackagingPair] = []
    seen_titles: set[str] = set()
    distinct_non_empty = 0
    for idx, raw in enumerate(pairs):
        title = str(raw.get("title") or "").strip()
        thumb = str(raw.get("thumbnail_text") or "").strip()
        norm_title = " ".join(title.lower().split())
        defects: list[str] = []

        click_raw = raw.get("click_score", 1)
        deliver_raw = raw.get("deliver_score", 1)
        if not (_is_finite_real(click_raw) and _is_finite_real(deliver_raw)):
            defects.append("INVALID_SCORE_NON_NUMERIC")
            click, deliver = 1, 1
        else:
            cf, df = float(click_raw), float(deliver_raw)
            if not (1.0 <= cf <= 5.0 and cf.is_integer() and 1.0 <= df <= 5.0 and df.is_integer()):
                defects.append("SCORE_OUT_OF_RANGE_1_TO_5")
            click = max(1, min(5, int(cf)))
            deliver = max(1, min(5, int(df)))

        is_empty = not title or not thumb
        if is_empty:
            defects.append("EMPTY_TITLE_OR_THUMBNAIL")
        is_dup = (not is_empty) and bool(norm_title) and norm_title in seen_titles
        if is_dup:
            defects.append("DUPLICATE_PAIR_TITLE")
        if (not is_empty) and norm_title:
            seen_titles.add(norm_title)
        if not is_empty and not is_dup:
            distinct_non_empty += 1

        if len(title) > max_title_chars:
            defects.append(f"TITLE_EXCEEDS_{max_title_chars}_CHARS")
        if EM_DASH_RE.search(title) or EM_DASH_RE.search(thumb):
            defects.append("HB5_EM_DASH_FORBIDDEN")
        if HASH01_RE.search(thumb):
            defects.append("HB4_HASH01_BADGE_FORBIDDEN")

        thumb_words = [w for w in thumb.split() if w]
        if len(thumb_words) > max_thumb_words:
            defects.append(f"THUMB_WORDS_EXCEED_{max_thumb_words}")

        shared = _content_words(title) & _content_words(thumb)
        if len(shared) > 1:
            defects.append("THUMBNAIL_REPEATS_TITLE_WORDS")

        comp = click * deliver
        if comp < min_composite_bar:
            defects.append(f"BELOW_TOP20_BAR:{comp}<{min_composite_bar}")

        scored.append(
            ScoredPackagingPair(
                index=idx,
                title=title,
                thumbnail_text=thumb,
                click_score=click,
                deliver_score=deliver,
                composite_score=comp,
                passed=(len(defects) == 0),
                defects=tuple(defects),
            )
        )

    if len(pairs) >= 5 and distinct_non_empty < 5:
        gate_errors.append(f"INSUFFICIENT_PACKAGING_PAIRS:{distinct_non_empty}<5")

    passing = [p for p in scored if p.passed]
    winner = max(passing, key=lambda p: (p.composite_score, p.deliver_score, -p.index)) if passing else None
    locked = (len(gate_errors) == 0) and (winner is not None)
    if winner is None:
        gate_errors.append("NO_PAIR_CLEARED_CLICK_X_DELIVER_BAR")

    return PackagingGateReport(
        locked=locked,
        winning_index=(winner.index if winner is not None else None),
        pairs=tuple(scored),
        gate_errors=tuple(dict.fromkeys(gate_errors)),
    )


def evaluate_eight_gate_virality(inp: Mapping[str, Any]) -> ViralityGateVerdict:
    """Run 8-gate pre-publish check returning deterministic SHIP, FIX, or KILL verdict."""
    failed: list[str] = []
    kill_triggered = False

    master_target = float(house_standards.get("loudness.integrated_lufs"))
    tp_ceiling = float(house_standards.get("loudness.true_peak_max_dbtp"))
    loudness_tol = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
    visual_hook_cap = float(house_standards.get("retention.visual_hook_by_s"))
    cold_open_cap = float(house_standards.get("cold_open.house_s"))
    dead_stretch_cap = float(house_standards.get("retention.dead_stretch_max_s"))
    vocal_target = master_target - 2.0

    # Gate 1: Verified >= 3x outlier OR verbatim viewer-comment demand proof (strict bool)
    if inp.get("demand_verified", False) is not True:
        failed.append("G1_MISSING_OUTLIER_OR_COMMENT_DEMAND")
        kill_triggered = True

    # Gate 2: Packaging-First 5-pair lock (strict bool)
    if inp.get("packaging_locked", False) is not True:
        failed.append("G2_PACKAGING_NOT_LOCKED")

    # Gate 3: Cold-open 0.5s visual + <= 3.2s promise & deliver integrity (strict bool)
    vh_raw = inp.get("visual_hook_s", 9.0)
    co_raw = inp.get("cold_open_s", 9.0)
    if inp.get("deliver_promise_intact", True) is not True:
        failed.append("G3_BAIT_WITHOUT_PAYOFF_DELIVERY")
        kill_triggered = True
    elif (
        not (_is_finite_real(vh_raw) and _is_finite_real(co_raw))
        or float(vh_raw) < 0.0
        or float(co_raw) < 0.0
        or float(vh_raw) > visual_hook_cap
        or float(co_raw) > cold_open_cap
    ):
        failed.append("G3_COLD_OPEN_TIMING_DRIFT")

    # Gate 4: Single-variable experimentation isolation (reject bool)
    iso_raw = inp.get("isolated_variables_count", 0)
    if not _is_exact_int(iso_raw) or iso_raw != 1:
        failed.append("G4_MULTI_VARIABLE_CONFOUND")

    # Gate 5: 168x94 mobile thumbnail WCAG squint contrast
    sq_raw = inp.get("squint_contrast_ratio", 0.0)
    if not _is_finite_real(sq_raw) or float(sq_raw) < 4.5:
        failed.append("G5_SQUINT_CONTRAST_BELOW_4_5")

    # Gate 6: Visual state-change cadence (<= 3.0s Shorts / <= 8.0s 16:9; <= 1 change in < 3s)
    fmt_raw = inp["format_kind"] if "format_kind" in inp else "shorts_9x16"
    fmt = fmt_raw.strip().lower() if isinstance(fmt_raw, str) else ""
    max_static_cap = dead_stretch_cap if fmt == "shorts_9x16" else (8.0 if fmt == "longform_16x9" else -1.0)
    span_raw = inp.get("max_static_span_s", 99.0)
    chg_raw = inp.get("changes_within_3s", 0)
    if (
        max_static_cap < 0.0
        or not _is_finite_real(span_raw)
        or float(span_raw) < 0.0
        or float(span_raw) > max_static_cap
        or not _is_exact_int(chg_raw)
        or chg_raw < 0
        or chg_raw > 1
    ):
        failed.append("G6_STATE_CHANGE_CADENCE_VIOLATION")

    # Gate 7: Broadcast loudness (-16 +/- 1 LUFS vocal, house master +/- tol, <= house true peak)
    vocal_raw = inp.get("vocal_lufs", -99.0)
    master_raw = inp.get("master_lufs", -99.0)
    tp_raw = inp.get("true_peak_dbtp", 0.0)
    if not (
        _is_finite_real(vocal_raw)
        and _is_finite_real(master_raw)
        and _is_finite_real(tp_raw)
        and (vocal_target - loudness_tol) <= float(vocal_raw) <= (vocal_target + loudness_tol)
        and (master_target - loudness_tol) <= float(master_raw) <= (master_target + loudness_tol)
        and float(tp_raw) <= tp_ceiling
    ):
        failed.append("G7_AUDIO_LUFS_OR_TRUE_PEAK_OUT_OF_SPEC")

    # Gate 8: ADR-008 draft-only publish ceiling (explicit None/"" fails closed)
    vis_raw = inp["visibility"] if "visibility" in inp else "private_draft"
    vis = vis_raw.strip().lower() if isinstance(vis_raw, str) else ""
    auto_pub = inp.get("auto_publish", False)
    if vis not in {"private_draft", "unlisted"} or auto_pub is not False:
        failed.append("G8_ADR008_DRAFT_CEILING_BREACH")
        kill_triggered = True

    passed_count = 8 - len(failed)
    if kill_triggered:
        verdict = "KILL"
    elif failed:
        verdict = "FIX"
    else:
        verdict = "SHIP"

    return ViralityGateVerdict(
        verdict=verdict,
        passed_gates=passed_count,
        failed_gate_codes=tuple(failed),
    )


def correlate_retention_cliffs_to_edl(
    *,
    duration_s: float,
    curve_101: Sequence[float] | None,
    published_age_hours: float,
    static_spans: Sequence[tuple[float, float]] = (),
    audio_anomaly_timestamps_s: Sequence[float] = (),
    stayed_to_watch_2s_pct: float | None = None,
    outro_logo_hold_s: float = 0.0,
    fps: int = 30,
    cliff_drop_threshold_pct: float = 5.0,
) -> RetentionCorrelationReport:
    """Join 101-point YouTube retention drops with Remotion static spans and LUFS anomalies."""
    if not _is_finite_real(duration_s) or float(duration_s) <= 0.0:
        raise ValueError("duration_s must be a finite positive number")
    if not _is_exact_int(fps) or fps <= 0:
        raise ValueError("fps must be a positive integer")
    if not _is_finite_real(published_age_hours) or float(published_age_hours) < 0.0:
        raise ValueError("published_age_hours must be finite and >= 0")
    if not _is_finite_real(outro_logo_hold_s) or float(outro_logo_hold_s) < 0.0:
        raise ValueError("outro_logo_hold_s must be finite and >= 0")
    if not _is_finite_real(cliff_drop_threshold_pct) or float(cliff_drop_threshold_pct) <= 0.0:
        raise ValueError("cliff_drop_threshold_pct must be finite and > 0")
    if stayed_to_watch_2s_pct is not None:
        if not _is_finite_real(stayed_to_watch_2s_pct) or not (0.0 <= float(stayed_to_watch_2s_pct) <= 100.0):
            raise ValueError("stayed_to_watch_2s_pct must be finite in 0..100")

    dur = float(duration_s)
    hold_s = float(outro_logo_hold_s)
    if hold_s > dur:
        raise ValueError("outro_logo_hold_s must not exceed duration_s")
    for s0, s1 in static_spans:
        if not (_is_finite_real(s0) and _is_finite_real(s1)) or float(s0) < 0.0 or float(s1) < float(s0):
            raise ValueError(f"Invalid static span: {(s0, s1)!r}")
    for a_ts in audio_anomaly_timestamps_s:
        if not _is_finite_real(a_ts) or float(a_ts) < 0.0:
            raise ValueError(f"Invalid audio anomaly timestamp: {a_ts!r}")

    if curve_101 is not None and isinstance(curve_101, (str, bytes, bytearray)):
        raise ValueError("curve_101 must be a numeric sequence, not str/bytes")

    if float(published_age_hours) < 48.0 and not curve_101:
        return RetentionCorrelationReport(
            lag_deferred=True,
            shorts_2s_status="NOT_RETURNED_48H_LAG",
            clean_payoff_end=(hold_s == 0.0),
            recut_rows=(),
        )

    if stayed_to_watch_2s_pct is None:
        s2_status = "UNSET"
    elif float(stayed_to_watch_2s_pct) >= 90.0:
        s2_status = "ELITE_90_PLUS"
    elif float(stayed_to_watch_2s_pct) >= 70.0:
        s2_status = "PASS_TIGHTEN_OPENING"
    else:
        s2_status = "FAIL_UNDER_70_SWIPE_AWAY"

    rows: list[EdlRecutRow] = []
    if stayed_to_watch_2s_pct is not None and float(stayed_to_watch_2s_pct) < 70.0:
        rows.append(
            EdlRecutRow(
                timestamp_s=0.0,
                start_frame=0,
                payoff_frame=min(int(dur * fps), fps * 2),
                drop_pct=round(100.0 - float(stayed_to_watch_2s_pct), 2),
                trigger_source="EMPIRICAL_2S_SWIPE_AWAY",
                action="REPLACE_0_TO_2S_COLD_OPEN",
                visual_outcome="Land visual payoff by 0.5s and contrast pivot by 1.5s",
            )
        )

    if curve_101 is not None:
        if isinstance(curve_101, (str, bytes, bytearray)):
            raise ValueError("curve_101 must be a numeric sequence, not str/bytes")
        pts = list(curve_101)
        if len(pts) != 101:
            raise ValueError(f"curve_101 must contain exactly 101 samples, got {len(pts)}")
        if not all(_is_finite_real(p) for p in pts):
            raise ValueError("curve_101 values must be finite numbers")
        total_frames = int(round(dur * fps))
        for idx in range(1, 101):
            drop = float(pts[idx - 1]) - float(pts[idx])
            if drop >= float(cliff_drop_threshold_pct):
                ts = round(((idx - 1) / 100.0) * dur, 2)
                start_f = max(0, min(total_frames, int(round(ts * fps))))
                payoff_f = max(start_f, min(total_frames, start_f + int(1.5 * fps)))

                in_static = any((s0 - 0.5) <= ts <= (s1 + 0.5) for s0, s1 in static_spans)
                near_audio = any(abs(ts - a_ts) <= 1.0 for a_ts in audio_anomaly_timestamps_s)

                if in_static and near_audio:
                    action = "CUT_DEAD_AIR_AND_INJECT_BROLL_STATE_CHANGE"
                    outcome = "Trim vocal pause/reverb tail and cut to moving B-roll card"
                elif near_audio:
                    action = "TRIM_AUDIO_DIP_AND_RELEVEL_16LUFS"
                    outcome = "Remove breath/room-echo pocket and restore -16.0 LUFS vocal presence"
                elif in_static:
                    action = "BREAK_STATIC_HOLD_WITH_REMOTION_REHOOK"
                    outcome = "Schedule RHK visual state change at exact retention cliff frame"
                else:
                    action = "COMPRESS_SETUP_TO_IMMEDIATE_PAYOFF"
                    outcome = "Cut explanatory tangent; retention cliff outranks static cadence rule"

                rows.append(
                    EdlRecutRow(
                        timestamp_s=ts,
                        start_frame=start_f,
                        payoff_frame=payoff_f,
                        drop_pct=round(drop, 2),
                        trigger_source="EMPIRICAL_RETENTION_CLIFF",
                        action=action,
                        visual_outcome=outcome,
                    )
                )

    clean_end = hold_s == 0.0
    if not clean_end:
        total_frames = int(round(dur * fps))
        end_ts = round(max(0.0, dur - hold_s), 2)
        end_f = max(0, min(total_frames, int(round(end_ts * fps))))
        rows.append(
            EdlRecutRow(
                timestamp_s=end_ts,
                start_frame=end_f,
                payoff_frame=total_frames,
                drop_pct=0.0,
                trigger_source="OUTRO_HOLD_TRIM",
                action="REMOVE_DEAD_OUTRO_HOLD_BEFORE_STINGER",
                visual_outcome="End spoken frame directly on payoff or next-episode pointer",
            )
        )

    rows.sort(key=lambda r: (r.timestamp_s, r.start_frame))
    return RetentionCorrelationReport(
        lag_deferred=False,
        shorts_2s_status=s2_status,
        clean_payoff_end=clean_end,
        recut_rows=tuple(rows),
    )
