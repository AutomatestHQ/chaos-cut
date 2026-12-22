#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reusable anime kuchipaku mouth-timing mapper and stats validator (schema: mouth-timing/v1, #66).

Implements:
  - lead_ms (show shapes before sound, never trailing);
  - minimum hold equal to on-2s (5 frames @ 60 fps = 83 ms);
  - protected shapes (A for M/B/P, G for F/V, F for OO/W) that never drop and steal frames from neighbours;
  - absorbing short non-protected cues into the more open neighbour;
  - C tween into D and E tween into F;
  - stats check asserting 0 holds < min_hold_frames and 0 protected cues dropped.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

DEFAULT_TIMING_CFG: dict[str, Any] = {
    "schema": "mouth-timing/v1",
    "fps": 60,
    "lead_ms": 50,
    "min_hold_frames": 5,
    "protected_shapes": ["A", "G", "F"],
    "protected_min_frames": 5,
    "absorb_short_into": "more_open_neighbour",
    "openness": {"X": 0, "A": 0, "B": 1, "G": 1, "F": 1.5, "E": 2, "C": 2, "H": 2.5, "D": 3},
    "tweens": [
        {"from": ["X", "A", "B", "G"], "to": "D", "insert": "C", "frames": 5, "min_target_frames": 10},
        {"from": ["D", "C"], "to": "F", "insert": "E", "frames": 5, "min_target_frames": 10},
    ],
    "rest_shape": "X",
    "rest_after_silence_ms": 250,
    "smile_rest_shape": "X_smile",
    "max_swaps_per_second": 12,
}


def validate_config(cfg: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    if cfg.get("schema") != "mouth-timing/v1":
        errs.append(f"schema must be 'mouth-timing/v1', got {cfg.get('schema')!r}")
    for key in ("fps", "lead_ms", "min_hold_frames", "protected_shapes", "protected_min_frames", "openness", "tweens", "rest_shape"):
        if key not in cfg:
            errs.append(f"missing required key {key!r}")
    if int(cfg.get("min_hold_frames", 0)) < 1:
        errs.append("min_hold_frames must be >= 1")
    if int(cfg.get("fps", 0)) < 12:
        errs.append("fps must be >= 12")
    return errs


def _merge_equal(runs: list[list[Any]]) -> list[list[Any]]:
    out: list[list[Any]] = []
    for m, k in runs:
        if k <= 0:
            continue
        if out and out[-1][0] == m:
            out[-1][1] += k
        else:
            out.append([m, k])
    return out


def map_cues(cues: list[dict[str, Any]], n_frames: int, cfg: dict[str, Any] | None = None) -> list[str]:
    """Map Rhubarb cues [{start, end, value}] to a per-frame mouth shape list of length n_frames."""
    c = dict(DEFAULT_TIMING_CFG if cfg is None else cfg)
    errs = validate_config(c)
    if errs:
        raise ValueError("invalid mouth-timing/v1 config: " + "; ".join(errs))
    if n_frames <= 0:
        return []

    fps = float(c["fps"])
    lead = float(c["lead_ms"]) / 1000.0
    mh = int(c["min_hold_frames"])
    prot = set(c["protected_shapes"])
    pmin = max(mh, int(c["protected_min_frames"]))
    op = c["openness"]
    rest = str(c["rest_shape"])

    def cue_at(t: float) -> str:
        for item in cues:
            if float(item["start"]) <= t < float(item["end"]):
                return str(item["value"])
        return rest

    raw = [cue_at(f / fps + lead) for f in range(n_frames)]
    runs: list[list[Any]] = []
    for m in raw:
        if runs and runs[-1][0] == m:
            runs[-1][1] += 1
        else:
            runs.append([m, 1])

    # 0) Ensure protected cues present in the source cue list appear even if shorter than 1 frame at lead sampling
    if n_frames >= pmin:
        for item in cues:
            val = str(item["value"])
            if val not in prot:
                continue
            mid_f = int(round(((float(item["start"]) + float(item["end"])) * 0.5 - lead) * fps))
            if 0 <= mid_f < n_frames:
                pos = 0
                found = False
                for m, k in runs:
                    if pos <= mid_f < pos + k and m == val:
                        found = True
                        break
                    pos += k
                if not found:
                    # Insert 1 frame of the protected cue at mid_f before protection growth
                    expanded = [m for m, k in runs for _ in range(k)]
                    expanded[mid_f] = val
                    runs = []
                    for m in expanded:
                        if runs and runs[-1][0] == m:
                            runs[-1][1] += 1
                        else:
                            runs.append([m, 1])

    # 1) Protected shapes: grow to pmin by stealing from the longer neighbour(s)
    for i in range(len(runs)):
        m, k = runs[i]
        if m in prot and k < pmin:
            need = pmin - k
            # Prefer stealing from non-protected neighbours with spare frames above mh, then any neighbour with > 1 frame
            neighbours = [x for x in (i - 1, i + 1) if 0 <= x < len(runs)]
            neighbours.sort(key=lambda x: (runs[x][0] in prot, -runs[x][1]))
            for j in neighbours:
                floor = pmin if runs[j][0] in prot else 1
                give = min(need, max(0, runs[j][1] - floor))
                runs[j][1] -= give
                need -= give
                if need == 0:
                    break
            runs[i][1] = pmin - need
    runs = _merge_equal(runs)

    # 2) Absorb short non-protected runs into the more open neighbour
    changed = True
    while changed:
        changed = False
        for i, (m, k) in enumerate(runs):
            if k < mh and m not in prot and len(runs) > 1:
                nb = [x for x in (i - 1, i + 1) if 0 <= x < len(runs)]
                j = max(nb, key=lambda x: (float(op.get(runs[x][0], 1)), runs[x][1]))
                runs[j][1] += k
                runs.pop(i)
                runs = _merge_equal(runs)
                changed = True
                break

    # 2b) Second pass: if stealing left any protected run below pmin (e.g., at clip boundary), borrow from neighbours
    for i in range(len(runs)):
        m, k = runs[i]
        if m in prot and k < pmin and len(runs) > 1:
            need = pmin - k
            for j in sorted([x for x in (i - 1, i + 1) if 0 <= x < len(runs)], key=lambda x: -runs[x][1]):
                spare = max(0, runs[j][1] - mh)
                give = min(need, spare)
                runs[j][1] -= give
                need -= give
                if need == 0:
                    break
            runs[i][1] = pmin - need
    runs = _merge_equal(runs)

    # 3) Insert C/E tweens only when both tween and remaining target keep >= min_hold_frames
    res: list[list[Any]] = []
    for m, k in runs:
        prev = res[-1][0] if res else None
        for tw in c["tweens"]:
            tw_frames = int(tw["frames"])
            if (
                prev in tw["from"]
                and m == tw["to"]
                and k >= max(int(tw["min_target_frames"]), tw_frames + mh)
            ):
                res.append([str(tw["insert"]), tw_frames])
                k -= tw_frames
                break
        res.append([m, k])

    frames = [m for m, k in res for _ in range(k)]
    # Exact length guard
    if len(frames) > n_frames:
        frames = frames[:n_frames]
    elif len(frames) < n_frames:
        pad = frames[-1] if frames else rest
        frames.extend([pad] * (n_frames - len(frames)))
    return frames


def timing_stats(
    frames: list[str],
    cues: list[dict[str, Any]] | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    c = dict(DEFAULT_TIMING_CFG if cfg is None else cfg)
    fps = float(c["fps"])
    mh = int(c["min_hold_frames"])
    prot = set(c["protected_shapes"])
    lead = float(c["lead_ms"]) / 1000.0
    max_sps = float(c.get("max_swaps_per_second", 12))

    if not frames:
        return {"ok": False, "error": "empty frames"}
    runs: list[tuple[str, int]] = []
    for m in frames:
        if runs and runs[-1][0] == m:
            runs[-1] = (m, runs[-1][1] + 1)
        else:
            runs.append((m, 1))
    swaps = max(0, len(runs) - 1)
    dur_s = len(frames) / fps
    swaps_per_s = round(swaps / dur_s, 2) if dur_s > 0 else 0.0
    min_hold = min(k for _, k in runs)
    holds_under_min = sum(1 for _, k in runs if k < mh)

    protected_dropped: list[str] = []
    if cues is not None:
        in_window = [
            it for it in cues
            if str(it["value"]) in prot and 0.0 <= ((float(it["start"]) + float(it["end"])) * 0.5 - lead) < dur_s
        ]
        # Count distinct runs of each protected shape vs expected in-window source cues
        for sh in sorted(prot):
            src_cnt = sum(1 for it in in_window if str(it["value"]) == sh)
            out_cnt = sum(1 for m, _ in runs if m == sh)
            if out_cnt < src_cnt:
                protected_dropped.append(f"{sh}: {out_cnt}/{src_cnt}")

    ok = (holds_under_min == 0) and (not protected_dropped) and (swaps_per_s <= max_sps)
    return {
        "ok": ok,
        "frames": len(frames),
        "swaps": swaps,
        "swaps_per_s": swaps_per_s,
        "max_swaps_per_s": max_sps,
        "min_hold_frames": min_hold,
        "holds_under_min": holds_under_min,
        "protected_dropped": protected_dropped,
        "protected_counts": {sh: sum(1 for m, _ in runs if m == sh) for sh in sorted(prot)},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cues", required=True, help="Rhubarb JSON path")
    ap.add_argument("--cfg", default=None, help="mouth-timing/v1 JSON path")
    ap.add_argument("--dur", type=float, default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)

    cfg = json.loads(Path(a.cfg).read_text(encoding="utf-8")) if a.cfg else DEFAULT_TIMING_CFG
    d = json.loads(Path(a.cues).read_text(encoding="utf-8"))
    cues = d.get("mouthCues", d.get("cues", []))
    dur = float(a.dur if a.dur is not None else (cues[-1]["end"] if cues else 1.0))
    n = int(round(dur * float(cfg["fps"])))
    frames = map_cues(cues, n, cfg)
    st = timing_stats(frames, cues, cfg)
    if a.out:
        Path(a.out).write_text(json.dumps(frames), encoding="utf-8")
    print(json.dumps(st, indent=2))
    return 0 if st["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
