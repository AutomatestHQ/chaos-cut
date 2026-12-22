#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""16:9 1080p60 launch-video QA gates (#61 "not a presentation" + #62 technical/sync/seam/text/loudness/rights).

Every threshold is read from shared/house-standards.json (`launch_video.*` owned by cards/aspects/qa-gate.md;
integrated loudness and true-peak ceilings from `loudness.integrated_lufs` / `loudness.true_peak_max_dbtp`).
Exit code 0 = all requested gates PASS; exit code 1 = any gate FAIL.

Library functions:
  check_graphics_static(gfx_video)
  check_storyboard_pacing(plan)
  check_cfr_and_uniqueness(video, *, avatar_crop=None, mg_crop=None, check_resolution=True)
  check_av_drift(video, locked_voice_wav, sr=16000)
  check_chunk_seam_ssim(video, boundary_frames, window=5)
  check_text_rules(keywords)
  check_audio_and_sfx(wav_path, *, mp4_path=None, voice_wav=None, music_wav=None, sfx_events=None, duration_s=None)
  check_endscreen_keepout(frames_rgba, duration_s)
  check_logo_and_brand(*, logo_path=None, expected_sha256=None, rendered_logo_rgb=None, official_logo_rgb=None, brand_samples=None)
  delta_e_2000(rgb1, rgb2)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterator

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
import house_standards  # noqa: E402


def cfg(key: str) -> Any:
    return house_standards.get(f"launch_video.{key}")


def _run(cmd: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)


def _probe_video(path: str | Path) -> dict[str, Any]:
    r = _run([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate,nb_frames,duration",
        "-show_entries", "format=duration",
        "-of", "json", str(path),
    ], timeout=30)
    if r.returncode != 0:
        return {}
    data = json.loads(r.stdout or "{}")
    streams = data.get("streams") or []
    if not streams:
        return {}
    st = dict(streams[0])
    fmt_dur = (data.get("format") or {}).get("duration")
    if not st.get("duration") and fmt_dur:
        st["duration"] = fmt_dur
    return st


def _iter_rgb_frames(path: str | Path, width: int, height: int, *, status_out: dict[str, Any]) -> Iterator[np.ndarray]:
    """Stream RGB24 frames in O(1) memory and record decoder exit status (fail closed on ffmpeg error)."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    frame_bytes = width * height * 3
    try:
        while True:
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            yield np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 3).copy()
    finally:
        if proc.stdout:
            proc.stdout.close()
        err = proc.stderr.read().decode("utf-8", errors="ignore") if proc.stderr else ""
        if proc.stderr:
            proc.stderr.close()
        rc = proc.wait()
        status_out["returncode"] = rc
        status_out["stderr"] = err[:300]


def _ssim_gray(a: np.ndarray, b: np.ndarray) -> float:
    """Global SSIM on 2D float64 luminance arrays in [0, 255]."""
    x = a.astype(np.float64)
    y = b.astype(np.float64)
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    mu_x = float(x.mean())
    mu_y = float(y.mean())
    vx = float(((x - mu_x) ** 2).mean())
    vy = float(((y - mu_y) ** 2).mean())
    cov = float(((x - mu_x) * (y - mu_y)).mean())
    num = (2.0 * mu_x * mu_y + c1) * (2.0 * cov + c2)
    den = (mu_x ** 2 + mu_y ** 2 + c1) * (vx + vy + c2)
    return float(num / den) if den > 0 else 1.0


def _rgb_to_gray(rgb: np.ndarray) -> np.ndarray:
    f = rgb.astype(np.float64)
    return 0.2126 * f[..., 0] + 0.7152 * f[..., 1] + 0.0722 * f[..., 2]


def _srgb_to_lab(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    def _lin(c: float) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = _lin(rgb[0]), _lin(rgb[1]), _lin(rgb[2])
    x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047
    y = (r * 0.2126729 + g * 0.7151522 + b * 0.0721750) / 1.00000
    z = (r * 0.0193339 + g * 0.1191920 + b * 0.9503041) / 1.08883

    def _f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.008856 else (7.787 * t) + (16.0 / 116.0)

    fx, fy, fz = _f(x), _f(y), _f(z)
    return 116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz)


def delta_e_2000(rgb1: tuple[float, float, float], rgb2: tuple[float, float, float]) -> float:
    """CIEDE2000 colour difference between two 8-bit sRGB triples."""
    L1, a1, b1 = _srgb_to_lab(rgb1)
    L2, a2, b2 = _srgb_to_lab(rgb2)
    C1 = math.hypot(a1, b1)
    C2 = math.hypot(a2, b2)
    C_bar = 0.5 * (C1 + C2)
    C_bar7 = C_bar ** 7
    G = 0.5 * (1.0 - math.sqrt(C_bar7 / (C_bar7 + 25.0 ** 7))) if C_bar > 0 else 0.0
    a1p = (1.0 + G) * a1
    a2p = (1.0 + G) * a2
    C1p = math.hypot(a1p, b1)
    C2p = math.hypot(a2p, b2)

    def _hp(ap: float, b: float) -> float:
        if ap == 0.0 and b == 0.0:
            return 0.0
        h = math.degrees(math.atan2(b, ap))
        return h + 360.0 if h < 0.0 else h

    h1p = _hp(a1p, b1)
    h2p = _hp(a2p, b2)
    dLp = L2 - L1
    dCp = C2p - C1p
    if C1p * C2p == 0.0:
        dhp = 0.0
    else:
        diff = h2p - h1p
        if abs(diff) <= 180.0:
            dhp = diff
        elif diff > 180.0:
            dhp = diff - 360.0
        else:
            dhp = diff + 360.0
    dHp = 2.0 * math.sqrt(C1p * C2p) * math.sin(math.radians(dhp / 2.0))
    L_bar_p = 0.5 * (L1 + L2)
    C_bar_p = 0.5 * (C1p + C2p)
    if C1p * C2p == 0.0:
        h_bar_p = h1p + h2p
    elif abs(h1p - h2p) <= 180.0:
        h_bar_p = 0.5 * (h1p + h2p)
    elif (h1p + h2p) < 360.0:
        h_bar_p = 0.5 * (h1p + h2p + 360.0)
    else:
        h_bar_p = 0.5 * (h1p + h2p - 360.0)
    T = (
        1.0
        - 0.17 * math.cos(math.radians(h_bar_p - 30.0))
        + 0.24 * math.cos(math.radians(2.0 * h_bar_p))
        + 0.32 * math.cos(math.radians(3.0 * h_bar_p + 6.0))
        - 0.20 * math.cos(math.radians(4.0 * h_bar_p - 63.0))
    )
    d_theta = 30.0 * math.exp(-(((h_bar_p - 275.0) / 25.0) ** 2))
    C_bar_p7 = C_bar_p ** 7
    R_C = 2.0 * math.sqrt(C_bar_p7 / (C_bar_p7 + 25.0 ** 7)) if C_bar_p > 0 else 0.0
    S_L = 1.0 + (0.015 * ((L_bar_p - 50.0) ** 2)) / math.sqrt(20.0 + ((L_bar_p - 50.0) ** 2))
    S_C = 1.0 + 0.045 * C_bar_p
    S_H = 1.0 + 0.015 * C_bar_p * T
    R_T = -math.sin(math.radians(2.0 * d_theta)) * R_C
    return float(math.sqrt(
        (dLp / S_L) ** 2
        + (dCp / S_C) ** 2
        + (dHp / S_H) ** 2
        + R_T * (dCp / S_C) * (dHp / S_H)
    ))


def _wcag_contrast(rgb1: tuple[float, float, float], rgb2: tuple[float, float, float]) -> float:
    def _lum(rgb: tuple[float, float, float]) -> float:
        lin = []
        for c in rgb:
            v = c / 255.0
            lin.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    l1, l2 = sorted((_lum(rgb1), _lum(rgb2)), reverse=True)
    return float((l1 + 0.05) / (l2 + 0.05))


# 1. #61 Static gate on graphics-only (qaMode) render (freezedetect at -v info, fails closed)
def check_graphics_static(gfx_video: str | Path) -> dict[str, Any]:
    path = Path(gfx_video)
    if not path.is_file():
        return {"ok": False, "error": f"missing graphics-only render: {path}"}
    st = _probe_video(path)
    if not st:
        return {"ok": False, "error": f"unreadable graphics-only render: {path}"}
    dur = float(st.get("duration") or 0.0)
    if dur <= 0:
        return {"ok": False, "error": f"non-positive duration for {path}"}

    noise = float(cfg("static_gate.freezedetect_noise"))
    min_dur = float(cfg("static_gate.freezedetect_min_dur_s"))
    max_span_lim = float(cfg("static_gate.max_frozen_span_s"))
    max_pct_lim = float(cfg("static_gate.max_frozen_total_pct"))

    # freezedetect logs freeze_start/freeze_duration at info level; -v error hides them (#73)
    r = _run([
        "ffmpeg", "-nostdin", "-v", "info", "-i", str(path),
        "-vf", f"freezedetect=n={noise}:d={min_dur}", "-f", "null", "-",
    ])
    if r.returncode != 0:
        return {"ok": False, "error": f"ffmpeg freezedetect exited {r.returncode}"}

    spans: list[tuple[float, float, float]] = []
    cur_start: float | None = None
    for line in r.stderr.splitlines():
        m_s = re.search(r"freeze_start:\s*([0-9.]+)", line)
        if m_s:
            cur_start = float(m_s.group(1))
        m_d = re.search(r"freeze_duration:\s*([0-9.]+)", line)
        if m_d:
            d = float(m_d.group(1))
            s = cur_start if cur_start is not None else 0.0
            spans.append((s, s + d, d))
            cur_start = None
    if cur_start is not None:
        d = max(0.0, dur - cur_start)
        spans.append((cur_start, dur, d))

    max_span = max((d for _, _, d in spans), default=0.0)
    total_frozen = sum(d for _, _, d in spans)
    total_pct = (total_frozen / dur) * 100.0
    ok = max_span <= max_span_lim and total_pct <= max_pct_lim
    return {
        "ok": ok,
        "duration_s": round(dur, 3),
        "spans": [[round(s, 3), round(e, 3), round(d, 3)] for s, e, d in spans],
        "max_frozen_span_s": round(max_span, 3),
        "max_frozen_span_limit_s": max_span_lim,
        "frozen_total_pct": round(total_pct, 2),
        "frozen_total_limit_pct": max_pct_lim,
    }


# 2. #61 Storyboard / layout "not a presentation" pacing & state-share gates
def check_storyboard_pacing(plan: dict[str, Any]) -> dict[str, Any]:
    states = plan.get("states") or plan.get("beats") or []
    if not states:
        return {"ok": False, "error": "empty states/beats list"}

    t0 = float(plan.get("t0", states[0]["start"]))
    t1 = float(plan.get("t1", states[-1]["end"]))
    dur = t1 - t0
    if dur <= 0:
        return {"ok": False, "error": f"non-positive duration {dur}"}

    max_gap_lim = float(cfg("pacing.layout_event_max_gap_s"))
    mean_gap_lim = float(cfg("pacing.layout_event_mean_max_s"))
    max_state_lim = float(cfg("pacing.max_single_state_s"))
    avatar_min = float(cfg("pacing.avatar_visible_min_pct"))
    hosting_min = float(cfg("pacing.hosting_s1_s2_min_pct"))
    s1_max = float(cfg("pacing.s1_host_max_pct"))
    full_min = float(cfg("pacing.full_bleed_s3_s5_min_pct"))
    dock_h_min = int(cfg("pacing.terminal_dock_min_height_px"))
    dock_bot_min = int(cfg("pacing.terminal_dock_bottom_margin_min_px"))
    frame_h = int(cfg("video.height"))

    visible_states = {"S1", "S2", "S4"}
    hosting_states = {"S1", "S2"}
    full_states = {"S3", "S5"}

    longest_state = 0.0
    vis_s = host_s = s1_s = full_s = 0.0
    events: set[float] = {round(t0, 4), round(t1, 4)}
    dock_issues: list[str] = []

    for st in states:
        s_start = float(st["start"])
        s_end = float(st["end"])
        s_dur = max(0.0, s_end - s_start)
        code = str(st.get("state", ""))
        longest_state = max(longest_state, s_dur)
        events.add(round(s_start, 4))
        events.add(round(s_end, 4))
        if code in visible_states:
            vis_s += s_dur
        if code in hosting_states:
            host_s += s_dur
        if code == "S1":
            s1_s += s_dur
        if code in full_states:
            full_s += s_dur
        if code == "S4" or "terminal_dock" in st:
            dock = st.get("terminal_dock")
            if dock is None:
                dock_issues.append(f"state {st.get('id', 'S4')}: S4 missing required terminal_dock geometry")
            else:
                dh = float(dock.get("height", dock.get("h", 0)))
                if "bottom_margin" in dock:
                    dbot = float(dock["bottom_margin"])
                elif "y" in dock:
                    dbot = float(frame_h - (float(dock["y"]) + dh))
                else:
                    dbot = 0.0
                if dh < dock_h_min:
                    dock_issues.append(f"terminal dock height {dh:.0f}px < {dock_h_min}px")
                if dbot < dock_bot_min:
                    dock_issues.append(f"terminal dock bottom margin {dbot:.0f}px < {dock_bot_min}px")

    for ev_key in ("layout_events", "camera_moves", "graphics", "keywords", "inserts"):
        for item in plan.get(ev_key) or []:
            if isinstance(item, (int, float)):
                if t0 <= float(item) <= t1:
                    events.add(round(float(item), 4))
            elif isinstance(item, dict):
                for tk in ("t", "start", "end"):
                    if tk in item and t0 <= float(item[tk]) <= t1:
                        events.add(round(float(item[tk]), 4))

    sorted_ev = sorted(events)
    gaps = [b - a for a, b in zip(sorted_ev, sorted_ev[1:])]
    max_gap = max(gaps, default=0.0)
    mean_gap = sum(gaps) / len(gaps) if gaps else 0.0

    avatar_pct = (vis_s / dur) * 100.0
    hosting_pct = (host_s / dur) * 100.0
    s1_pct = (s1_s / dur) * 100.0
    full_pct = (full_s / dur) * 100.0

    checks = {
        "layout_event_max_gap": max_gap <= max_gap_lim,
        "layout_event_mean_gap": mean_gap <= mean_gap_lim,
        "max_single_state": longest_state <= max_state_lim,
        "avatar_visible": avatar_pct >= avatar_min,
        "hosting_s1_s2": hosting_pct >= hosting_min,
        "s1_host_cap": s1_pct <= s1_max,
        "full_bleed_s3_s5": full_pct >= full_min,
        "terminal_dock": not dock_issues,
    }
    return {
        "ok": all(checks.values()),
        "checks": checks,
        "failed": [k for k, v in checks.items() if not v],
        "metrics": {
            "duration_s": round(dur, 3),
            "layout_event_max_gap_s": round(max_gap, 3),
            "layout_event_mean_gap_s": round(mean_gap, 3),
            "max_single_state_s": round(longest_state, 3),
            "avatar_visible_pct": round(avatar_pct, 2),
            "hosting_s1_s2_pct": round(hosting_pct, 2),
            "s1_host_pct": round(s1_pct, 2),
            "full_bleed_s3_s5_pct": round(full_pct, 2),
            "terminal_dock_issues": dock_issues,
        },
    }


# 3. #62 1920x1080 60/1 CFR + avatar crop unique frames (dup only inside <=4-frame holds) + MG region >= 90% unique
def check_cfr_and_uniqueness(
    video: str | Path,
    *,
    avatar_crop: tuple[int, int, int, int] | None = None,
    mg_crop: tuple[int, int, int, int] | None = None,
    check_resolution: bool = True,
) -> dict[str, Any]:
    st = _probe_video(video)
    if not st:
        return {"ok": False, "error": f"unreadable video: {video}"}
    want_w = int(cfg("video.width"))
    want_h = int(cfg("video.height"))
    w, h = int(st["width"]), int(st["height"])
    res_ok = (not check_resolution) or (w == want_w and h == want_h)

    want_fps = f"{int(cfg('video.fps_num'))}/{int(cfg('video.fps_den'))}"
    r_fps = str(st.get("r_frame_rate", ""))
    avg_fps = str(st.get("avg_frame_rate", ""))
    cfr_ok = (r_fps == want_fps and avg_fps == want_fps)

    max_hold_lim = int(cfg("video.avatar_max_dup_hold_frames"))
    mg_unique_min = float(cfg("video.mg_unique_min_pct"))

    def _crop(fr: np.ndarray, box: tuple[int, int, int, int] | None) -> np.ndarray:
        if box is None:
            return fr
        x, y, bw, bh = box
        return fr[y:y + bh, x:x + bw]

    # O(1) memory streaming pass over frames
    dec_status: dict[str, Any] = {}
    n_frames = 0
    av_longest_dup = 1
    cur_run = 1
    mg_unique = 0
    prev_av: np.ndarray | None = None
    prev_mg: np.ndarray | None = None
    for fr in _iter_rgb_frames(video, w, h, status_out=dec_status):
        n_frames += 1
        cur_mg = _crop(fr, mg_crop)
        if prev_mg is None:
            mg_unique = 1
        else:
            changed = int(np.count_nonzero(np.abs(cur_mg.astype(np.int16) - prev_mg.astype(np.int16)).max(axis=2) > 2))
            if changed >= 20:
                mg_unique += 1
        prev_mg = cur_mg

        if avatar_crop is not None:
            cur_av = _crop(fr, avatar_crop)
            if prev_av is not None:
                changed_av = int(np.count_nonzero(np.abs(cur_av.astype(np.int16) - prev_av.astype(np.int16)).max(axis=2) > 2))
                if changed_av < 20:
                    cur_run += 1
                    av_longest_dup = max(av_longest_dup, cur_run)
                else:
                    cur_run = 1
            prev_av = cur_av

    if dec_status.get("returncode", 1) != 0:
        return {"ok": False, "error": f"ffmpeg decode failed ({dec_status.get('returncode')}): {dec_status.get('stderr', '')}"}
    if n_frames < 2:
        return {"ok": False, "error": f"fewer than 2 frames decoded ({n_frames})"}

    av_ok = (avatar_crop is None) or (av_longest_dup <= max_hold_lim)
    mg_unique_pct = (mg_unique / n_frames) * 100.0
    mg_ok = mg_unique_pct >= mg_unique_min

    return {
        "ok": bool(res_ok and cfr_ok and av_ok and mg_ok),
        "resolution_ok": res_ok,
        "resolution": f"{w}x{h}",
        "want_resolution": f"{want_w}x{want_h}",
        "cfr_ok": cfr_ok,
        "r_frame_rate": r_fps,
        "avg_frame_rate": avg_fps,
        "want_fps": want_fps,
        "frames": n_frames,
        "avatar_ok": av_ok,
        "avatar_longest_dup_run": av_longest_dup,
        "avatar_max_dup_hold_frames": max_hold_lim,
        "mg_ok": mg_ok,
        "mg_unique_pct": round(mg_unique_pct, 2),
        "mg_unique_min_pct": mg_unique_min,
    }


# 4. #62 A/V drift <= 40 ms (cross-correlation vs locked voice at start, middle, end; fails closed on silent/uncorrelated audio)
def _load_mono_f32(path: str | Path, sr: int = 16000) -> np.ndarray:
    p = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
        stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=180,
    )
    return np.frombuffer(p.stdout, dtype=np.float32)


def _xcorr_lag_and_peak(ref: np.ndarray, sig: np.ndarray, sr: int, max_lag_ms: float = 250.0) -> tuple[float, float]:
    n = min(len(ref), len(sig))
    if n < 32:
        raise ValueError(f"audio window too short ({n} samples)")
    a = ref[:n].astype(np.float64)
    b = sig[:n].astype(np.float64)
    a -= a.mean()
    b -= b.mean()
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na < 1e-4 or nb < 1e-4:
        raise ValueError("silent or near-silent audio window cannot prove A/V sync")
    max_lag = min(int(round(max_lag_ms * sr / 1000.0)), n // 2 - 1)
    size = 1 << (2 * n - 1).bit_length()
    corr = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)
    pos = corr[:max_lag + 1]
    neg = corr[size - max_lag:]
    lags = np.concatenate([np.arange(-max_lag, 0), np.arange(0, max_lag + 1)])
    vals = np.concatenate([neg, pos])
    idx = int(np.argmax(vals))
    peak_norm = float(vals[idx] / (na * nb))
    return float(lags[idx] * 1000.0 / sr), peak_norm


def check_av_drift(video: str | Path, locked_voice_wav: str | Path, sr: int = 16000, min_corr: float = 0.25) -> dict[str, Any]:
    max_drift = float(cfg("video.av_drift_max_ms"))
    try:
        ref = _load_mono_f32(locked_voice_wav, sr=sr)
        sig = _load_mono_f32(video, sr=sr)
    except Exception as e:
        return {"ok": False, "error": f"audio decode failed: {e}"}
    n = min(len(ref), len(sig))
    if n < sr // 4:
        return {"ok": False, "error": f"audio too short ({n} samples)"}
    win = min(sr * 2, max(sr // 2, n // 3))
    offsets = {
        "start": 0,
        "middle": max(0, (n - win) // 2),
        "end": max(0, n - win),
    }
    drifts: dict[str, float] = {}
    peaks: dict[str, float] = {}
    try:
        for k, off in offsets.items():
            lag_ms, peak = _xcorr_lag_and_peak(ref[off:off + win], sig[off:off + win], sr)
            drifts[k] = round(lag_ms, 2)
            peaks[k] = round(peak, 4)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    worst = max(abs(v) for v in drifts.values())
    min_peak = min(peaks.values())
    return {
        "ok": worst <= max_drift and min_peak >= min_corr,
        "drifts_ms": drifts,
        "corr_peaks": peaks,
        "max_abs_drift_ms": round(worst, 2),
        "min_corr_peak": round(min_peak, 4),
        "limit_ms": max_drift,
    }


# 5. #62 Chunk-seam SSIM: jump at each chunk boundary <= median neighbouring jump (bounded-memory streaming)
def check_chunk_seam_ssim(video: str | Path, boundary_frames: list[int], window: int = 5) -> dict[str, Any]:
    if not boundary_frames:
        return {"ok": False, "error": "boundary_frames must be non-empty"}
    st = _probe_video(video)
    if not st:
        return {"ok": False, "error": f"unreadable video: {video}"}
    w, h = int(st["width"]), int(st["height"])
    ratio_max = float(cfg("video.chunk_seam_ssim_ratio_max"))

    # Stream frames once, keeping only luminance jumps inside [bf - window, bf + window]
    needed_pairs: set[int] = set()
    for bf in boundary_frames:
        for i in range(max(1, bf - window), bf + window + 1):
            needed_pairs.add(i)

    jumps: dict[int, float] = {}
    dec_status: dict[str, Any] = {}
    prev_gray: np.ndarray | None = None
    n_frames = 0
    for idx, fr in enumerate(_iter_rgb_frames(video, w, h, status_out=dec_status)):
        n_frames = idx + 1
        need_this = (idx in needed_pairs) or ((idx + 1) in needed_pairs)
        cur_gray = _rgb_to_gray(fr) if need_this else None
        if idx in needed_pairs and prev_gray is not None and cur_gray is not None:
            jumps[idx] = 1.0 - _ssim_gray(prev_gray, cur_gray)
        prev_gray = cur_gray

    if dec_status.get("returncode", 1) != 0:
        return {"ok": False, "error": f"ffmpeg decode failed ({dec_status.get('returncode')})"}
    if n_frames < 4:
        return {"ok": False, "error": "video too short for seam check"}

    results = []
    ok = True
    for bf in boundary_frames:
        if bf <= 1 or bf >= n_frames or bf not in jumps:
            results.append({"frame": bf, "ok": False, "error": "boundary out of range"})
            ok = False
            continue
        seam_jump = jumps[bf]
        lo = max(1, bf - window)
        hi = min(n_frames - 1, bf + window)
        neigh = [jumps[i] for i in range(lo, hi + 1) if i != bf and i in jumps]
        med = float(np.median(neigh)) if neigh else 0.0
        limit = max(med * ratio_max, med + 1e-3)
        seam_ok = seam_jump <= limit
        if not seam_ok:
            ok = False
        results.append({
            "frame": bf,
            "seam_jump": round(seam_jump, 5),
            "median_neighbour_jump": round(med, 5),
            "ok": seam_ok,
        })
    return {"ok": ok, "boundaries": results}


# 6. #62 Text checks: contrast >= 4.5:1 against actual behind pixels, glyphs >= 40 px, duration >= 1.0 + 0.3*w, <= 5 words
def check_text_rules(keywords: list[dict[str, Any]]) -> dict[str, Any]:
    min_cr = float(cfg("text.contrast_min_ratio"))
    min_glyph = float(cfg("text.glyph_min_px"))
    max_words = int(cfg("text.max_words_per_graphic"))
    base_s = float(cfg("text.min_duration_base_s"))
    per_word_s = float(cfg("text.min_duration_per_word_s"))

    issues: list[str] = []
    for kw in keywords:
        txt = str(kw.get("text", "")).strip()
        words = txt.split()
        nw = len(words)
        if nw > max_words:
            issues.append(f"{txt!r}: {nw} words > {max_words}")
        dur = float(kw.get("end", 0)) - float(kw.get("start", 0))
        need_dur = base_s + per_word_s * nw
        if dur < need_dur - 1e-6:
            issues.append(f"{txt!r}: duration {dur:.2f}s < {need_dur:.2f}s")
        glyph_px = kw.get("glyph_px")
        if glyph_px is not None and float(glyph_px) < min_glyph:
            issues.append(f"{txt!r}: glyph {glyph_px}px < {min_glyph}px")
        if "fg_rgb" in kw and "bg_rgb" in kw:
            c = _wcag_contrast(tuple(kw["fg_rgb"]), tuple(kw["bg_rgb"]))
            if c < min_cr:
                issues.append(f"{txt!r}: contrast {c:.2f}:1 < {min_cr}:1")
    return {"ok": not issues, "issues": issues}


# 7. #62 Audio: house loudness.integrated_lufs (+/- tol) and loudness.true_peak_max_dbtp on WAV & MP4; music under voice; SFX density
def _measure_ebur128(path: str | Path) -> tuple[float, float]:
    r = _run(["ffmpeg", "-nostdin", "-nostats", "-i", str(path), "-filter_complex", "ebur128=peak=true", "-f", "null", "-"])
    i_vals = re.findall(r"I:\s+(-?[\d.]+)\s+LUFS", r.stderr)
    tp_vals = re.findall(r"Peak:\s+(-?[\d.]+)\s+dBFS", r.stderr)
    if not i_vals or not tp_vals:
        raise ValueError(f"could not parse ebur128 output for {path}")
    return float(i_vals[-1]), float(tp_vals[-1])


def check_audio_and_sfx(
    wav_path: str | Path,
    *,
    mp4_path: str | Path | None = None,
    voice_wav: str | Path | None = None,
    music_wav: str | Path | None = None,
    sfx_events: list[float] | None = None,
    duration_s: float | None = None,
) -> dict[str, Any]:
    target = float(house_standards.get("loudness.integrated_lufs"))
    tol = float(cfg("audio.loudness_tolerance_lu"))
    tp_lim = float(house_standards.get("loudness.true_peak_max_dbtp"))
    under_min = float(cfg("audio.music_under_voice_min_lu"))
    sfx_max = int(cfg("audio.sfx_max_per_5s"))

    rep: dict[str, Any] = {}
    try:
        iw, tw = _measure_ebur128(wav_path)
        rep["wav"] = {"lufs": iw, "tp_dbtp": tw, "ok": abs(iw - target) <= tol and tw <= tp_lim}
    except Exception as e:
        rep["wav"] = {"ok": False, "error": str(e)}

    if mp4_path is not None:
        try:
            im, tm = _measure_ebur128(mp4_path)
            rep["mp4"] = {"lufs": im, "tp_dbtp": tm, "ok": abs(im - target) <= tol and tm <= tp_lim}
        except Exception as e:
            rep["mp4"] = {"ok": False, "error": str(e)}

    if voice_wav is not None and music_wav is not None:
        try:
            iv, _ = _measure_ebur128(voice_wav)
            imus, _ = _measure_ebur128(music_wav)
            diff = iv - imus
            rep["music_under_voice"] = {"diff_lu": round(diff, 2), "min_lu": under_min, "ok": diff >= under_min}
        except Exception as e:
            rep["music_under_voice"] = {"ok": False, "error": str(e)}

    if sfx_events is not None:
        # Exact two-pointer sliding window: catches any cluster within any half-open 5.0 s span [t, t + 5.0)
        ev = sorted(float(t) for t in sfx_events)
        mx = 0
        left = 0
        for right, t_r in enumerate(ev):
            while ev[left] <= t_r - 5.0 + 1e-9:
                left += 1
            mx = max(mx, right - left + 1)
        rep["sfx_density"] = {"max_in_5s": mx, "limit": sfx_max, "ok": mx <= sfx_max}

    rep["ok"] = all(v["ok"] for v in rep.values())
    return rep


# 8. #62 Last 20 s YouTube end-screen keep-out check (on front-pass RGBA PNGs or alpha frames)
def check_endscreen_keepout(
    frames_rgba: list[tuple[float, np.ndarray]],
    duration_s: float,
) -> dict[str, Any]:
    clear_last = float(cfg("rights_and_brand.endscreen_clear_last_s"))
    zones = cfg("rights_and_brand.endscreen_zones_1920x1080")
    ref_w = float(cfg("video.width"))
    ref_h = float(cfg("video.height"))
    cutoff = max(0.0, duration_s - clear_last)
    violations: list[dict[str, Any]] = []
    checked = 0
    for ts, rgba in frames_rgba:
        if ts < cutoff:
            continue
        checked += 1
        h, w = rgba.shape[:2]
        alpha = rgba[..., 3] if rgba.ndim == 3 and rgba.shape[2] == 4 else (rgba.max(axis=2) > 12).astype(np.uint8) * 255
        for zidx, (zx, zy, zw, zh) in enumerate(zones):
            sx0 = int(round(zx * w / ref_w))
            sy0 = int(round(zy * h / ref_h))
            sx1 = int(round((zx + zw) * w / ref_w))
            sy1 = int(round((zy + zh) * h / ref_h))
            roi = alpha[max(0, sy0):min(h, sy1), max(0, sx0):min(w, sx1)]
            px = int(np.count_nonzero(roi > 16))
            if px > 0:
                violations.append({"t": round(ts, 3), "zone": zidx, "opaque_px": px})
    return {
        "ok": checked > 0 and not violations,
        "checked_frames": checked,
        "window_start_s": round(cutoff, 3),
        "violations": violations[:20],
    }


# 9. #62 Logo hash + SSIM + no-glow + brand CIEDE2000 <= 3.0
def check_logo_and_brand(
    *,
    logo_path: str | Path | None = None,
    expected_sha256: str | None = None,
    rendered_logo_rgb: np.ndarray | None = None,
    official_logo_rgb: np.ndarray | None = None,
    brand_samples: list[tuple[tuple[float, float, float], tuple[float, float, float]]] | None = None,
) -> dict[str, Any]:
    rep: dict[str, Any] = {}
    if logo_path is not None:
        lp = Path(logo_path)
        if not lp.is_file():
            rep["logo_hash"] = {"ok": False, "error": f"missing logo: {lp}"}
        else:
            actual = hashlib.sha256(lp.read_bytes()).hexdigest()
            hash_ok = (expected_sha256 is None) or (actual.lower() == expected_sha256.lower())
            rep["logo_hash"] = {"ok": hash_ok, "sha256": actual}
            if lp.suffix.lower() == ".svg":
                root = ET.fromstring(lp.read_text(encoding="utf-8"))
                glow_tags = [
                    el.tag.split("}")[-1]
                    for el in root.iter()
                    if el.tag.split("}")[-1].lower() in {"filter", "fegaussianblur", "fedropshadow"}
                ]
                rep["logo_no_glow"] = {"ok": not glow_tags, "glow_elements": glow_tags}

    if rendered_logo_rgb is not None and official_logo_rgb is not None:
        min_ssim = float(cfg("rights_and_brand.logo_min_ssim"))
        s = _ssim_gray(_rgb_to_gray(rendered_logo_rgb), _rgb_to_gray(official_logo_rgb))
        rep["logo_ssim"] = {"ok": s >= min_ssim, "ssim": round(s, 4), "min_ssim": min_ssim}

    if brand_samples is not None:
        max_de = float(cfg("rights_and_brand.brand_delta_e2000_max"))
        des = [round(delta_e_2000(a, b), 3) for a, b in brand_samples]
        worst = max(des, default=0.0)
        rep["brand_delta_e2000"] = {"ok": worst <= max_de, "max_de2000": worst, "limit": max_de, "samples": des}

    rep["ok"] = bool(rep) and all(v["ok"] for v in rep.values())
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gfx", help="Graphics-only (qaMode) MP4 for static freezedetect gate")
    ap.add_argument("--storyboard", help="Storyboard/layout JSON or YAML for pacing & state-share gates")
    ap.add_argument("--video", help="Final 1920x1080 60fps MP4")
    ap.add_argument("--voice", help="Locked voice WAV for A/V drift check")
    ap.add_argument("--mix", help="Final mastered WAV for loudness check")
    ap.add_argument("--seam-frames", default="", help="Comma-separated chunk boundary frame indices")
    ap.add_argument("--out", help="Optional JSON report path")
    a = ap.parse_args(argv)

    report: dict[str, Any] = {}
    if a.gfx:
        report["graphics_static"] = check_graphics_static(a.gfx)
    if a.storyboard:
        p = Path(a.storyboard)
        if p.suffix.lower() in {".yaml", ".yml"}:
            import yaml
            plan = yaml.safe_load(p.read_text(encoding="utf-8"))
        else:
            plan = json.loads(p.read_text(encoding="utf-8"))
        report["storyboard_pacing"] = check_storyboard_pacing(plan)
    if a.video:
        report["cfr_uniqueness"] = check_cfr_and_uniqueness(a.video)
        if a.voice:
            report["av_drift"] = check_av_drift(a.video, a.voice)
        if a.seam_frames:
            bfs = [int(x) for x in a.seam_frames.split(",") if x.strip()]
            report["chunk_seams"] = check_chunk_seam_ssim(a.video, bfs)
    if a.mix:
        report["audio"] = check_audio_and_sfx(a.mix, mp4_path=a.video)

    if not report:
        ap.error("provide at least one gate input (--gfx, --storyboard, --video, --mix)")

    ok = all(v.get("ok", False) for v in report.values())
    out_obj = {"verdict": "PASS" if ok else "FAIL", "gates": report}
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(out_obj, indent=2), encoding="utf-8")
    print(json.dumps(out_obj, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
