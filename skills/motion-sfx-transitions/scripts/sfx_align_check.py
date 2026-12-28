#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Frame-alignment proof on the RENDERED audio (stage 'render'): every cue's sound starts on its frame.
Needs ffmpeg and numpy. Each cue's own sound file is read too, so a sound with a slow attack is not blamed on placement.

  sfx_align_check.py RENDER.mp4 cues.json --sfx-root DIR [--fps 30] [--tolerance-frames 1] [--payoff-frames 90,180] [--still-spans 30-60] [--report out.json]

For each cue the sound file's own 1 ms loudness envelope is slid over the render's envelope within +-6 frames of the cue frame;
the lag with the best normalised correlation is the measured placement (offset in frames). A threshold onset was tried first and
failed on the GPU workstation demo (2026-12-12): slow-swell whooshes and a hit landing in the previous hit's tail read 3 frames early.
A match score under the provisional limit means the sound is not clearly there (masked, missing or replaced).
Also: two cues of the same sound closer than house sfx_mix.same_sample_min_gap_s, more cues per 10 s than
house sfx_mix.hits_per_10s_max, +-3-frame lockup/payoff collisions, and loud SFX transients on dead-still spans are reported.
Exit 0 pass (warnings allowed), 1 fail.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

RISE_DB = 18.0   # provisional (threshold onset helper, kept for quick looks)
MIN_SCORE = 0.6  # provisional: normalised envelope correlation needed to call a sound present
MAX_LAG_FRAMES = 6
PAYOFF_COLLISION_FRAMES = 3
STILL_LOUD_TRANSIENT_DB = -18.0  # provisional: 1 ms RMS peak dBFS warning threshold on dead-still spans


def _house_sr() -> int:
    for p in Path(__file__).resolve().parents:
        f = p / "shared" / "house-standards.json"
        if f.is_file():
            return int(json.loads(f.read_text(encoding="utf-8"))["qa_thresholds"]["audio_sample_rate_hz"])
    raise SystemExit("house-standards.json not found")


SR = _house_sr()


def pcm(path: str) -> np.ndarray:
    out = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-i", path, "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, check=True, timeout=180).stdout
    return np.frombuffer(out, np.float32)


def env_db(x: np.ndarray, block: int = SR // 1000) -> np.ndarray:
    n = len(x) // block
    if n == 0:
        return np.array([-120.0])
    b = x[: n * block].reshape(n, block)
    return 20 * np.log10(np.sqrt((b ** 2).mean(axis=1)) + 1e-9)


def own_onset_s(x: np.ndarray) -> float:
    e = env_db(x)
    peak = e.max()
    i = int(np.argmax(e > peak - 20))
    return i / 1000.0


def measured_onset_s(e: np.ndarray, t0: float, t1: float) -> float | None:
    a, b = max(0, int(t0 * 1000)), min(len(e), int(t1 * 1000))
    if b - a < 3:
        return None
    w = e[a:b]
    floor = np.percentile(e[max(0, a - 200): a + 1], 50) if a > 0 else w.min()
    idx = np.nonzero(w > floor + RISE_DB)[0]
    return (a + int(idx[0])) / 1000.0 if len(idx) else None


def env_lin(x: np.ndarray, block: int = SR // 1000) -> np.ndarray:
    n = len(x) // block
    if n == 0:
        return np.zeros(1)
    return np.sqrt((x[: n * block].reshape(n, block) ** 2).mean(axis=1))


def match_lag(render_env: np.ndarray, sound_env: np.ndarray, t_s: float, max_lag_s: float, max_len_ms: int = 400) -> tuple[float | None, float]:
    """Best lag (s) of the sound's envelope against the render around t_s, and its normalised correlation (0..1).
    max_len_ms stops the compared window before the next cue, so a later sound inside a long whoosh does not mask it."""
    L = max(50, min(len(sound_env), 400, max_len_ms))
    s = sound_env[:L]
    s = s - s.mean()
    best, score = None, -1.0
    for lag in range(-int(max_lag_s * 1000), int(max_lag_s * 1000) + 1):
        a = int(round(t_s * 1000)) + lag
        n = min(L, len(render_env) - a)
        if a < 0 or n < 50:
            continue
        w = render_env[a:a + n] - render_env[a:a + n].mean()
        sv = s[:n] - s[:n].mean()
        d = float(np.linalg.norm(w) * np.linalg.norm(sv))
        c = float(w @ sv) / d if d > 0 else 0.0
        if c > score:
            best, score = lag / 1000.0, c
    return best, score


def house() -> dict:
    for p in Path(__file__).resolve().parents:
        f = p / "shared" / "house-standards.json"
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))
    raise SystemExit("house-standards.json not found")


def parse_payoff_frames(raw: str | None) -> list[int]:
    """Parse payoff/lockup frames from comma-separated ints or a JSON file path."""
    if not raw:
        return []
    p = Path(raw)
    if p.is_file():
        data = json.loads(p.read_text(encoding="utf-8"))
        out: list[int] = []
        for item in data:
            if isinstance(item, dict) and "frame" in item:
                out.append(int(item["frame"]))
            else:
                out.append(int(item))
        return sorted(set(out))
    return sorted({int(tok.strip()) for tok in raw.split(",") if tok.strip()})


def parse_still_spans(raw: str | None, fps: int = 30) -> list[tuple[int, int]]:
    """Parse dead-still frame spans from 'a-b,c-d' / 'a:b' or a JSON file."""
    if not raw:
        return []
    p = Path(raw)
    if p.is_file():
        return _normalize_still_spans(json.loads(p.read_text(encoding="utf-8")), fps=fps)
    spans: list[tuple[int, int]] = []
    for part in raw.split(","):
        tok = part.strip()
        if not tok:
            continue
        sep = "-" if "-" in tok else (":" if ":" in tok else "")
        if not sep:
            f = int(tok)
            spans.append((f, f))
        else:
            a_s, b_s = tok.split(sep, 1)
            a, b = int(a_s.strip()), int(b_s.strip())
            spans.append((min(a, b), max(a, b)))
    return spans


def _normalize_still_spans(raw_spans: list, fps: int = 30) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for item in raw_spans:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            a, b = int(item[0]), int(item[1])
            spans.append((min(a, b), max(a, b)))
        elif isinstance(item, dict):
            if "start_frame" in item or "end_frame" in item:
                a = int(item.get("start_frame", item.get("end_frame", 0)))
                b = int(item.get("end_frame", a))
            elif "start_s" in item or "end_s" in item:
                a = int(math.floor(float(item.get("start_s", 0.0)) * fps))
                b = int(math.floor(float(item.get("end_s", item.get("start_s", 0.0))) * fps))
            else:
                a = int(item.get("start", 0))
                b = int(item.get("end", a))
            spans.append((min(a, b), max(a, b)))
    return spans


def _extract_cues_and_meta(raw_data: list | dict, fps: int) -> tuple[list[dict], list[int], list[tuple[int, int]]]:
    payoffs: list[int] = []
    spans: list[tuple[int, int]] = []
    if isinstance(raw_data, dict):
        cues = list(raw_data.get("cues", []))
        for k in ("payoff_frames", "lockup_frames"):
            for v in raw_data.get(k, []) or []:
                payoffs.append(int(v["frame"] if isinstance(v, dict) else v))
        if raw_data.get("still_spans"):
            spans.extend(_normalize_still_spans(raw_data["still_spans"], fps=fps))
    else:
        cues = list(raw_data)
    for c in cues:
        for k in ("payoff_frame", "lockup_frame"):
            if c.get(k) is not None:
                payoffs.append(int(c[k]))
        for k in ("payoff_frames", "lockup_frames"):
            for v in c.get(k, []) or []:
                payoffs.append(int(v))
    return cues, sorted(set(payoffs)), spans


def placement_findings(
    cues: list[dict],
    fps: int,
    h: dict,
    *,
    payoff_frames: list[int] | None = None,
    payoff_window_frames: int = PAYOFF_COLLISION_FRAMES,
) -> list[dict]:
    """Pure, runs on the cue list before any render."""
    out: list[dict] = []
    gap = h["sfx_mix"]["same_sample_min_gap_s"]
    per10 = h["sfx_mix"]["hits_per_10s_max"]
    by_sound: dict[str, list[float]] = {}
    times = sorted(c["frame"] / fps for c in cues)
    eff_payoffs = sorted(set(int(f) for f in (payoff_frames or [])))
    window = max(0, int(payoff_window_frames))
    for c in cues:
        if c["frame"] < c.get("event_frame", c["frame"]):
            out.append({"check": "BEFORE_PICTURE", "event": c.get("event"), "message": "sound placed before its picture event"})
        by_sound.setdefault(c["sound"], []).append(c["frame"] / fps)
        for pf in eff_payoffs:
            delta = int(c["frame"]) - pf
            if abs(delta) <= window:
                out.append({
                    "check": "PAYOFF_COLLISION",
                    "severity": "FAIL",
                    "event": c.get("event"),
                    "frame": c["frame"],
                    "payoff_frame": pf,
                    "delta_frames": delta,
                    "message": f"SFX cue at frame {c['frame']} collides with payoff/lockup frame {pf} (delta {delta:+d}f, guard +-{window}f)",
                })
    for s, ts in by_sound.items():
        ts.sort()
        for a, b in zip(ts, ts[1:]):
            if b - a < gap:
                out.append({"check": "SAME_SAMPLE_GAP", "sound": s, "message": f"{b - a:.2f} s between repeats < {gap} s"})
    for t in times:
        if sum(1 for u in times if t <= u < t + 10) > per10:
            out.append({"check": "DENSITY", "message": f"more than {per10} hits in 10 s from {t:.2f} s"})
            break
    return out


def still_span_warnings(
    cues: list[dict],
    render_env: np.ndarray,
    sound_lengths_ms: list[int],
    fps: int,
    still_spans: list[tuple[int, int]],
    *,
    loud_db: float = STILL_LOUD_TRANSIENT_DB,
    tol_frames: float = 1.0,
) -> list[dict]:
    """Warn when a loud SFX transient lands inside a declared dead-still frame span."""
    if not still_spans:
        return []
    warnings: list[dict] = []
    for c, sl_ms in zip(cues, sound_lengths_ms):
        frame = int(c["frame"])
        hit_span = next(((a, b) for a, b in still_spans if a <= frame <= b), None)
        if hit_span is None:
            continue
        t0_ms = max(0, int(round((frame - tol_frames) / fps * 1000)))
        t1_ms = min(len(render_env), int(round(frame / fps * 1000)) + max(50, min(sl_ms, 400)))
        if t1_ms <= t0_ms:
            continue
        peak_lin = float(np.max(render_env[t0_ms:t1_ms]))
        peak_db = 20.0 * math.log10(peak_lin + 1e-9)
        if peak_db >= float(loud_db):
            warnings.append({
                "check": "STILL_FRAME_LOUD_SFX",
                "severity": "WARN",
                "event": c.get("event"),
                "frame": frame,
                "span": [hit_span[0], hit_span[1]],
                "peak_db": round(peak_db, 2),
                "threshold_db": float(loud_db),
                "message": f"Loud SFX transient ({peak_db:.1f} dBFS >= {float(loud_db):.1f} dBFS) lands on dead-still span {hit_span[0]}-{hit_span[1]} at frame {frame}",
            })
    return warnings


def main(argv: list[str]) -> int:
    opts: dict[str, str] = {}
    args: list[str] = []
    val_flags = {
        "--sfx-root",
        "--fps",
        "--tolerance-frames",
        "--report",
        "--payoff-frames",
        "--payoff-window-frames",
        "--still-spans",
        "--still-loud-db",
    }
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in val_flags and i + 1 < len(argv):
            opts[tok] = argv[i + 1]
            i += 2
            continue
        if tok.startswith("--"):
            print(f"unknown option: {tok}", file=sys.stderr)
            return 2
        args.append(tok)
        i += 1
    if len(args) < 2:
        print(__doc__)
        return 2
    fps = int(opts.get("--fps", "30"))
    tol = float(opts.get("--tolerance-frames", "1"))
    payoff_win = int(opts.get("--payoff-window-frames", str(PAYOFF_COLLISION_FRAMES)))
    still_loud_db = float(opts.get("--still-loud-db", str(STILL_LOUD_TRANSIENT_DB)))
    raw_cues = json.loads(Path(args[1]).read_text(encoding="utf-8"))
    cues, cue_payoffs, cue_spans = _extract_cues_and_meta(raw_cues, fps=fps)
    cli_payoffs = parse_payoff_frames(opts.get("--payoff-frames"))
    cli_spans = parse_still_spans(opts.get("--still-spans"), fps=fps)
    all_payoffs = sorted(set(cue_payoffs) | set(cli_payoffs))
    all_spans = [*cue_spans, *cli_spans]
    root = Path(opts.get("--sfx-root", "."))
    e = env_lin(pcm(args[0]))
    findings = placement_findings(
        cues,
        fps,
        house(),
        payoff_frames=all_payoffs,
        payoff_window_frames=payoff_win,
    )
    rows = []
    sound_lengths_ms: list[int] = []
    starts = sorted(c["frame"] / fps for c in cues)
    for c in cues:
        se = env_lin(pcm(str(root / c["sound"])))
        sound_lengths_ms.append(len(se))
        exp = c["frame"] / fps
        nxt = min([s for s in starts if s > exp] or [exp + 1.0])
        lag, score = match_lag(e, se, exp, MAX_LAG_FRAMES / fps, int((nxt - exp) * 1000) - 2 * int(MAX_LAG_FRAMES / fps * 1000) // 3)
        off = None if lag is None else round(lag * fps, 2)
        rows.append({"event": c.get("event"), "frame": c["frame"], "expected_s": round(exp, 3), "offset_frames": off, "match": round(score, 3)})
        if exp + len(se) / 1000.0 > len(e) / 1000.0 + 0.02:
            findings.append({"check": "TRUNCATED", "event": c.get("event"), "message": f"sound runs {exp + len(se) / 1000.0 - len(e) / 1000.0:.2f} s past the end of the render: move it earlier or use a shorter sound"})
        if off is None or abs(off) > tol or score < MIN_SCORE:
            findings.append({"check": "ALIGN", "event": c.get("event"), "message": f"offset {off} frames (tolerance {tol}), match {score:.2f} (min {MIN_SCORE})"})
    warnings = still_span_warnings(cues, e, sound_lengths_ms, fps, all_spans, loud_db=still_loud_db, tol_frames=tol)
    all_findings = [*findings, *warnings]
    blocking = [f for f in all_findings if f.get("severity", "FAIL") != "WARN"]
    rep = {
        "ok": not blocking,
        "findings": all_findings,
        "warnings": warnings,
        "cues": rows,
        "limits_provisional": {
            "min_match": MIN_SCORE,
            "max_lag_frames": MAX_LAG_FRAMES,
            "tolerance_frames": tol,
            "payoff_collision_frames": payoff_win,
            "still_loud_transient_db": still_loud_db,
        },
    }
    text = json.dumps(rep, indent=1)
    if opts.get("--report"):
        Path(opts["--report"]).write_text(text, encoding="utf-8")
    print(text)
    print("sfx_align_check: " + ("PASS" if rep["ok"] else "FAIL"))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
