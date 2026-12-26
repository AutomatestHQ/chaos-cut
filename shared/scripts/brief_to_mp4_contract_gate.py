#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Brief-to-MP4 contract gate."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

EXIT_PASS, EXIT_FAIL, EXIT_USAGE, EXIT_INCOMPLETE = 0, 1, 2, 3
MAX_JSON_BYTES = 2 * 1024 * 1024
DEFAULT_STAGE, STAGE_CENTER = (72, 339, 1008, 1581), (540, 960)
SILENCE_HIERARCHY_SEC = (0.30, 0.30, 0.45, 0.80, 1.80)
ALLOWED_LICENSES = frozenset({"cc0", "pdm", "by", "cc-by"})
BANNED_PACKAGES = (
    "f5-" + "tts", "music" + "gen", "audio" + "craft", "trel" + "lis", "nvdif" + "frast",
    "diff-gaussian-" + "rasterization", "hunyuan" + "3d-2", "ai-anime-" + "series",
    "gs" + "ap", "green" + "sock", "mcp-for-" + "blender", "blender-" + "mcp", "npx " + "--yes",
)
HOME_PREFIX = "/" + "ho" + "me/"
PLACEHOLDER_RE = re.compile(r"\b(?:TODO|TBD|FIXME|PLACEHOLDER|LOREM IPSUM)\b|\[INSERT", re.I)


def safe_read_regular_json(path: str | Path) -> dict[str, Any]:
    """Read regular JSON safely (CWE-59)."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_JSON_BYTES:
            raise ValueError(f"Invalid file: {path}")
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as fh:
        raw = fh.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError(f"Oversized file: {path}")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Root must be object")
    return data


def _is_https(url: Any) -> bool:
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    h = (urlparse(url).hostname or "").strip(".")
    return "." in h and len(h) >= 3


def evaluate_brief_contract(checks: dict[str, str | bool | None]) -> tuple[int, dict[str, Any]]:
    failed = [k for k, v in checks.items() if v is False or v == "FAIL"]
    inc = [k for k, v in checks.items() if v is None or v == "SKIPPED"]
    code, st = (EXIT_FAIL, "FAIL") if failed else (EXIT_INCOMPLETE, "INCOMPLETE") if inc else (EXIT_PASS, "PASS")
    return code, {"status": st, "exit_code": code, "failed": failed, "incomplete": inc, "checks": checks}


def render_evidence_report_md(res: dict[str, Any]) -> str:
    return "\n".join([f"# Contract: {res['status']} ({res['exit_code']})", ""] + [f"- `{k}`: {v}" for k, v in (res.get("checks") or {}).items()]) + "\n"


def lint_motion_and_commercial_firewall(m: dict[str, Any]) -> dict[str, Any]:
    v: list[str] = []
    rs, tf, fps = m.get("root_duration_sec"), m.get("total_frames"), float(m.get("fps") or 30.0)
    if rs is not None and tf is not None and fps > 0 and float(rs) > float(tf) / fps + 1e-6:
        v.append("root_duration_exceeds_frames")
    arr, ext = m.get("arrival_duration_sec"), m.get("exit_duration_sec")
    if arr is not None and ext is not None and float(ext) >= float(arr):
        v.append("exit_duration_must_be_shorter_than_arrival")
    ee, es = m.get("entrance_end_sec"), m.get("exit_start_sec")
    if ee is not None and es is not None and float(ee) > float(es):
        v.append("entrance_overlaps_exit_trap")
    mh = m.get("mid_hold_ratio")
    if mh is None and ee is not None and es is not None and rs:
        mh = (float(es) - float(ee)) / float(rs)
    if mh is not None and float(mh) < 0.35:
        v.append("mid_hold_ratio_below_0_35")
    if m.get("svg_path_length_one") or any(abs(float(x) - 1.0) < 1e-9 for x in (m.get("svg_path_lengths") or [])):
        v.append("svg_path_length_one_trap")
    if m.get("threejs_bloom") and not (m.get("halffloat") and int(m.get("msaa_samples") or 0) >= 4):
        v.append("threejs_bloom_requires_halffloat_msaa4")
    if m.get("uses_blender"):
        if not m.get("blender_persistent_data"):
            v.append("blender_persistent_data_required")
        if not m.get("blender_oidn_albedo_normal"):
            v.append("blender_oidn_albedo_normal_required")
    c = m.get("blender_sample_clamp_indirect")
    if c is not None and float(c) > 10.0:
        v.append("blender_sample_clamp_indirect_gt_10")
    pt = " ".join(str(p).lower() for p in (m.get("packages") or []))
    v.extend(f"banned_package:{p}" for p in BANNED_PACKAGES if p in pt)
    for a in m.get("assets") or []:
        lic = str(a.get("license") or "").lower()
        if lic not in ALLOWED_LICENSES:
            v.append(f"disallowed_license:{lic or 'missing'}")
        for k in ("initial_url", "final_url"):
            if a.get(k) is not None and not _is_https(a.get(k)):
                v.append(f"non_https_url:{k}")
    return {"ok": not v, "violations": v}


def audit_script_provenance_and_retime(beats: list[dict[str, Any]], fps: int = 30) -> dict[str, Any]:
    errs, out, cur = [], [], Fraction(0)
    for i, b in enumerate(beats):
        if b.get("source") != "none" and not _is_https(b.get("source")):
            errs.append(f"beat_{i}_invalid_source")
        mb = max(2.0, len(str(b.get("text") or "").split()) / 3.0 + 0.5)
        vs = float(b.get("voice_sec") or 0.0)
        raw_start = b.get("start_sec")
        s = cur if raw_start is None else max(cur, Fraction(str(raw_start)))
        e = s + Fraction(str(max(float(b.get("duration_sec") or 0.0), mb, vs)))
        sf, ef = int(round(s * fps)), int(round(e * fps))
        cur = e
        out.append({"index": i, "start_frame": sf, "end_frame": max(sf + 1, ef), "min_beat_sec": round(mb, 4), "voice_sec": vs})
    return {"ok": not errs, "errors": errs, "silence_hierarchy_sec": SILENCE_HIERARCHY_SEC, "beats": out}


def check_scene_clutter(els: list[dict[str, Any]], stage: tuple[int, int, int, int] = DEFAULT_STAGE) -> dict[str, Any]:
    n, par = len(els), list(range(len(els)))

    def find(x: int) -> int:
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    boxes = [tuple(float(v) for v in el["bbox"]) for el in els]
    for i in range(n):
        for j in range(i + 1, n):
            a, b = boxes[i], boxes[j]
            vg = max(b[1] - a[3], a[1] - b[3])
            if min(a[2], b[2]) > max(a[0], b[0]) and 0.0 <= vg < 0.25 * min(a[3] - a[1], b[3] - b[1]):
                par[find(j)] = find(i)
    grp: dict[int, list[int]] = {}
    for i in range(n):
        grp.setdefault(find(i), []).append(i)
    gs, iss = [], []
    for ix in grp.values():
        g = (min(boxes[i][0] for i in ix), min(boxes[i][1] for i in ix), max(boxes[i][2] for i in ix), max(boxes[i][3] for i in ix))
        gs.append(g)
        if g[0] < stage[0] or g[1] < stage[1] or g[2] > stage[2] or g[3] > stage[3]:
            iss.append("stage_straddle")
        if sum(len(str(els[i].get("text") or "").split()) for i in ix) > 7:
            iss.append("card_exceeds_7_words")
    if len(gs) > 4:
        iss.append("too_many_groups")
    for i in range(len(gs)):
        for j in range(i + 1, len(gs)):
            a, b = gs[i], gs[j]
            d = math.hypot(max(b[0] - a[2], a[0] - b[2], 0.0), max(b[1] - a[3], a[1] - b[3], 0.0))
            if d == 0.0:
                iss.append("card_overlap")
            elif d < 24.0:
                iss.append("group_clearance_below_24px")
    return {"ok": not iss, "issues": sorted(set(iss)), "group_count": len(gs)}


def check_seams_and_join_audio(
    diffs: list[float], fps: float = 30.0, *, flash_ok_frames: set[int] | None = None,
    join_frames: list[int] | None = None, join_pcm_steps: list[float] | None = None, max_pcm_step: float = 0.15,
) -> dict[str, Any]:
    iss, ok_f, n = [], flash_ok_frames or set(), len(diffs)
    for i in range(1, n):
        if diffs[i] >= 12.0 and not any(abs(i - f) <= 2 for f in ok_f) and any(diffs[j] >= 12.0 for j in range(i + 1, min(n, i + 4))):
            iss.append(f"flicker_frame:{i}")
            break
    mf, run, anc = math.ceil(1.5 * fps), 0, 0.0
    for d in diffs:
        if d <= 0.25 and abs(d - anc) <= 0.60:
            run += 1
            if run >= mf:
                iss.append("freeze_detected")
                break
        else:
            run, anc = 0, d
    for jf in join_frames or []:
        if 0 <= jf < n:
            nb = [diffs[k] for k in (jf - 2, jf - 1, jf + 1, jf + 2) if 0 <= k < n]
            avg = sum(nb) / len(nb) if nb else 0.0
            if avg > 0 and diffs[jf] >= 3.0 * avg:
                iss.append(f"join_spike:{jf}")
    if any(float(s) > max_pcm_step for s in (join_pcm_steps or [])):
        iss.append("audio_pop_detected")
    return {"ok": not iss, "issues": iss}


def sweep_rendered_ocr_text(
    texts: list[str], *, tesseract_available: bool = True,
    frames_capped: bool = False, allowed_code_literals: set[str] | None = None,
) -> dict[str, Any]:
    if not tesseract_available or frames_capped:
        return {"status": "INCOMPLETE", "exit_code": EXIT_INCOMPLETE, "hits": []}
    hits: list[str] = []
    for i, t in enumerate(texts):
        for lit in allowed_code_literals or set():
            t = t.replace(lit, "")
        if PLACEHOLDER_RE.search(t):
            hits.append(f"placeholder_frame:{i}")
        if HOME_PREFIX in t:
            hits.append(f"home_path_frame:{i}")
    return {"status": "FAIL" if hits else "PASS", "exit_code": EXIT_FAIL if hits else EXIT_PASS, "hits": hits}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Brief-to-MP4 contract gate.")
    p.add_argument("manifest")
    args = p.parse_args(argv)
    try:
        m = safe_read_regular_json(args.manifest)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE
    r = lint_motion_and_commercial_firewall(m)
    print(json.dumps(r, indent=2))
    return EXIT_PASS if r["ok"] else EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())
