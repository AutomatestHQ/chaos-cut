#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Brief-to-MP4 contract gate."""
from __future__ import annotations

import argparse
import ipaddress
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

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

EXIT_PASS, EXIT_FAIL, EXIT_USAGE, EXIT_INCOMPLETE = 0, 1, 2, 3
MAX_JSON_BYTES = 2 * 1024 * 1024
_STAGE_X = house_standards.get("framing.screen_center_1080x1920.stage_x_bounds_px")
_BODY_Y = house_standards.get("framing.screen_center_1080x1920.body_y_bounds_px")
DEFAULT_STAGE = (int(_STAGE_X[0]), int(_BODY_Y[0]), int(_STAGE_X[1]), int(_BODY_Y[1]))
SILENCE_HIERARCHY_SEC = (0.30, 0.30, 0.45, 0.80, 1.80)
ALLOWED_LICENSES = frozenset({"cc0", "pdm", "by", "cc-by"})
BANNED_PACKAGES = (
    "f5-" + "tts", "music" + "gen", "audio" + "craft", "trel" + "lis", "nvdif" + "frast",
    "diff-gaussian-" + "rasterization", "hunyuan" + "3d-2", "ai-anime-" + "series",
    "gs" + "ap", "green" + "sock", "mcp-for-" + "blender", "blender-" + "mcp", "npx " + "--yes", "npx " + "-y",
)
HOME_PREFIX = "/" + "ho" + "me/"
PLACEHOLDER_RE = re.compile(r"\b(?:TODO|TBD|FIXME|PLACEHOLDER|LOREM IPSUM)\b|\[INSERT", re.I)
_CTRL_WS_RE = re.compile(r"[\x00-\x20\x7f]")
_WS_RUN_RE = re.compile(r"\s+")
_NUM_IPV4_LABEL_RE = re.compile(r"^(?:0x[0-9a-f]+|\d+)$", re.I)


def _finite_num(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    fval = float(val)
    return fval if math.isfinite(fval) else None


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
    if not isinstance(url, str) or not url.startswith("https://") or _CTRL_WS_RE.search(url):
        return False
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.username is not None or parsed.password is not None:
        return False
    try:
        _ = parsed.port
    except ValueError:
        return False
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host or host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            return False
        return ip.ipv4_mapped is None or ip.ipv4_mapped.is_global
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) < 2 or not all(lbl for lbl in labels):
        return False
    if all(_NUM_IPV4_LABEL_RE.match(lbl) for lbl in labels):
        return False
    return True


def evaluate_brief_contract(checks: dict[str, str | bool | None]) -> tuple[int, dict[str, Any]]:
    failed = [k for k, v in checks.items() if v is False or v == "FAIL"]
    inc = [k for k, v in checks.items() if v is None or v == "SKIPPED"]
    code, st = (EXIT_FAIL, "FAIL") if failed else (EXIT_INCOMPLETE, "INCOMPLETE") if inc else (EXIT_PASS, "PASS")
    return code, {"status": st, "exit_code": code, "failed": failed, "incomplete": inc, "checks": checks}


def render_evidence_report_md(res: dict[str, Any]) -> str:
    return "\n".join([f"# Contract: {res['status']} ({res['exit_code']})", ""] + [f"- `{k}`: {v}" for k, v in (res.get("checks") or {}).items()]) + "\n"


def lint_motion_and_commercial_firewall(m: dict[str, Any]) -> dict[str, Any]:
    v: list[str] = []
    if not isinstance(m, dict):
        return {"ok": False, "violations": ["invalid_manifest"]}
    raw_fps = m.get("fps")
    fps = 30.0 if raw_fps is None else _finite_num(raw_fps)
    if fps is None or fps <= 0.0:
        v.append("invalid_fps")
        fps = 30.0
    rs = None if m.get("root_duration_sec") is None else _finite_num(m.get("root_duration_sec"))
    tf = None if m.get("total_frames") is None else _finite_num(m.get("total_frames"))
    if m.get("root_duration_sec") is not None and (rs is None or rs < 0.0):
        v.append("invalid_root_duration_sec")
    if m.get("total_frames") is not None and (tf is None or tf < 0.0):
        v.append("invalid_total_frames")
    if rs is not None and tf is not None and rs > tf / fps + 1e-6:
        v.append("root_duration_exceeds_frames")
    arr = None if m.get("arrival_duration_sec") is None else _finite_num(m.get("arrival_duration_sec"))
    ext = None if m.get("exit_duration_sec") is None else _finite_num(m.get("exit_duration_sec"))
    if (m.get("arrival_duration_sec") is not None and (arr is None or arr < 0.0)) or (m.get("exit_duration_sec") is not None and (ext is None or ext < 0.0)):
        v.append("invalid_motion_duration")
    elif arr is not None and ext is not None and ext >= arr:
        v.append("exit_duration_must_be_shorter_than_arrival")
    ee = None if m.get("entrance_end_sec") is None else _finite_num(m.get("entrance_end_sec"))
    es = None if m.get("exit_start_sec") is None else _finite_num(m.get("exit_start_sec"))
    if (m.get("entrance_end_sec") is not None and (ee is None or ee < 0.0)) or (m.get("exit_start_sec") is not None and (es is None or es < 0.0)):
        v.append("invalid_entrance_exit_bounds")
    elif ee is not None and es is not None and ee > es:
        v.append("entrance_overlaps_exit_trap")
    raw_mh = m.get("mid_hold_ratio")
    mh = None if raw_mh is None else _finite_num(raw_mh)
    if raw_mh is not None and mh is None:
        v.append("invalid_mid_hold_ratio")
    elif mh is None and ee is not None and es is not None and rs is not None and rs > 0.0:
        mh = (es - ee) / rs
    if mh is not None and mh < 0.35:
        v.append("mid_hold_ratio_below_0_35")
    svg_lens = m.get("svg_path_lengths")
    if svg_lens is not None and not isinstance(svg_lens, list):
        v.append("invalid_svg_path_lengths")
    elif m.get("svg_path_length_one") or any(
        (_finite_num(x) is None) or abs(float(x) - 1.0) < 1e-9 for x in (svg_lens or [])
    ):
        v.append("svg_path_length_one_trap")
    if m.get("threejs_bloom"):
        msaa = _finite_num(m.get("msaa_samples"))
        if not (m.get("halffloat") is True and msaa is not None and msaa >= 4.0):
            v.append("threejs_bloom_requires_halffloat_msaa4")
    if m.get("uses_blender"):
        if not m.get("blender_persistent_data"):
            v.append("blender_persistent_data_required")
        if not m.get("blender_oidn_albedo_normal"):
            v.append("blender_oidn_albedo_normal_required")
    raw_c = m.get("blender_sample_clamp_indirect")
    if raw_c is not None:
        c = _finite_num(raw_c)
        if c is None or c <= 0.0 or c > 10.0:
            v.append("blender_sample_clamp_indirect_gt_10")
    raw_pkgs = m.get("packages")
    if raw_pkgs is not None and not isinstance(raw_pkgs, list):
        v.append("invalid_packages")
    else:
        pt = _WS_RUN_RE.sub(" ", " ".join(str(p).lower() for p in (raw_pkgs or [])))
        v.extend(f"banned_package:{p}" for p in BANNED_PACKAGES if p in pt)
    raw_assets = m.get("assets")
    if raw_assets is not None and not isinstance(raw_assets, list):
        v.append("invalid_assets")
    else:
        for a in raw_assets or []:
            if not isinstance(a, dict):
                v.append("invalid_asset_entry")
                continue
            lic = str(a.get("license") or "").lower()
            if lic not in ALLOWED_LICENSES:
                v.append(f"disallowed_license:{lic or 'missing'}")
            for k in ("initial_url", "final_url"):
                if a.get(k) is not None and not _is_https(a.get(k)):
                    v.append(f"non_https_url:{k}")
    return {"ok": not v, "violations": v}


def audit_script_provenance_and_retime(beats: list[dict[str, Any]], fps: int = 30) -> dict[str, Any]:
    fps_n = _finite_num(fps)
    if not isinstance(beats, list) or fps_n is None or fps_n <= 0.0:
        return {"ok": False, "errors": ["invalid_input"], "silence_hierarchy_sec": SILENCE_HIERARCHY_SEC, "beats": []}
    errs, out, cur = [], [], Fraction(0)
    for i, b in enumerate(beats):
        if not isinstance(b, dict):
            errs.append(f"beat_{i}_invalid_entry")
            continue
        if b.get("source") != "none" and not _is_https(b.get("source")):
            errs.append(f"beat_{i}_invalid_source")
        mb = max(2.0, len(str(b.get("text") or "").split()) / 3.0 + 0.5)
        raw_vs = b.get("voice_sec")
        vs = 0.0 if raw_vs is None else _finite_num(raw_vs)
        raw_dur = b.get("duration_sec")
        dur = 0.0 if raw_dur is None else _finite_num(raw_dur)
        raw_start = b.get("start_sec")
        start_n = None if raw_start is None else _finite_num(raw_start)
        if vs is None or vs < 0.0 or dur is None or dur < 0.0 or (raw_start is not None and (start_n is None or start_n < 0.0)):
            errs.append(f"beat_{i}_invalid_timing")
            continue
        s = cur if start_n is None else max(cur, Fraction(str(start_n)))
        e = s + Fraction(str(max(dur, mb, vs)))
        sf, ef = int(round(s * Fraction(str(fps_n)))), int(round(e * Fraction(str(fps_n))))
        cur = e
        out.append({"index": i, "start_frame": sf, "end_frame": max(sf + 1, ef), "min_beat_sec": round(mb, 4), "voice_sec": vs})
    return {"ok": not errs, "errors": errs, "silence_hierarchy_sec": SILENCE_HIERARCHY_SEC, "beats": out}


def check_scene_clutter(els: list[dict[str, Any]], stage: tuple[int, int, int, int] = DEFAULT_STAGE) -> dict[str, Any]:
    if not isinstance(stage, (list, tuple)) or len(stage) != 4:
        return {"ok": False, "issues": ["invalid_stage"], "group_count": 0}
    s_nums = [_finite_num(v) for v in stage]
    if (
        any(x is None for x in s_nums)
        or float(s_nums[0]) < 0.0  # type: ignore[arg-type]
        or float(s_nums[1]) < 0.0  # type: ignore[arg-type]
        or float(s_nums[2]) <= float(s_nums[0])  # type: ignore[arg-type]
        or float(s_nums[3]) <= float(s_nums[1])  # type: ignore[arg-type]
    ):
        return {"ok": False, "issues": ["invalid_stage"], "group_count": 0}
    if not isinstance(els, (list, tuple)):
        return {"ok": False, "issues": ["invalid_bbox"], "group_count": 0}
    sx0, sy0, sx1, sy1 = (float(s_nums[i]) for i in range(4))  # type: ignore[arg-type]
    n, par = len(els), list(range(len(els)))

    def find(x: int) -> int:
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    boxes: list[tuple[float, float, float, float]] = []
    iss: list[str] = []
    for el in els:
        if not isinstance(el, dict):
            return {"ok": False, "issues": ["invalid_bbox"], "group_count": 0}
        raw_box = el.get("bbox")
        if not isinstance(raw_box, (list, tuple)) or len(raw_box) != 4:
            return {"ok": False, "issues": ["invalid_bbox"], "group_count": 0}
        nums = [_finite_num(v) for v in raw_box]
        if any(x is None for x in nums) or float(nums[2]) <= float(nums[0]) or float(nums[3]) <= float(nums[1]):  # type: ignore[arg-type]
            return {"ok": False, "issues": ["invalid_bbox"], "group_count": 0}
        boxes.append((float(nums[0]), float(nums[1]), float(nums[2]), float(nums[3])))  # type: ignore[arg-type]
    for i in range(n):
        for j in range(i + 1, n):
            a, b = boxes[i], boxes[j]
            vg = max(b[1] - a[3], a[1] - b[3])
            if min(a[2], b[2]) > max(a[0], b[0]) and 0.0 <= vg < 0.25 * min(a[3] - a[1], b[3] - b[1]):
                par[find(j)] = find(i)
    grp: dict[int, list[int]] = {}
    for i in range(n):
        grp.setdefault(find(i), []).append(i)
    gs = []
    for ix in grp.values():
        g = (min(boxes[i][0] for i in ix), min(boxes[i][1] for i in ix), max(boxes[i][2] for i in ix), max(boxes[i][3] for i in ix))
        gs.append(g)
        if g[0] < sx0 or g[1] < sy0 or g[2] > sx1 or g[3] > sy1:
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
    iss: list[str] = []
    fps_n = _finite_num(fps)
    step_n = _finite_num(max_pcm_step)
    if fps_n is None or fps_n <= 0.0 or step_n is None or step_n < 0.0:
        return {"ok": False, "issues": ["invalid_numeric_input"]}
    norm_diffs: list[float] = []
    for x in diffs:
        dx = _finite_num(x)
        if dx is None or dx < 0.0:
            return {"ok": False, "issues": ["invalid_diff_value"]}
        norm_diffs.append(dx)
    ok_f, n = flash_ok_frames or set(), len(norm_diffs)
    for i in range(1, n):
        if norm_diffs[i] >= 12.0 and not any(abs(i - f) <= 2 for f in ok_f) and any(norm_diffs[j] >= 12.0 for j in range(i + 1, min(n, i + 4))):
            iss.append(f"flicker_frame:{i}")
            break
    mf, run, anc = math.ceil(1.5 * fps_n), 0, 0.0
    for d in norm_diffs:
        if 0.0 <= d <= 0.25 and abs(d - anc) <= 0.60:
            run += 1
            if run >= mf:
                iss.append("freeze_detected")
                break
        else:
            run, anc = 0, d
    for jf in join_frames or []:
        if isinstance(jf, bool) or not isinstance(jf, int):
            iss.append("invalid_join_frame")
            continue
        if 0 <= jf < n:
            nb = [norm_diffs[k] for k in (jf - 2, jf - 1, jf + 1, jf + 2) if 0 <= k < n]
            avg = sum(nb) / len(nb) if nb else 0.0
            if avg > 0 and norm_diffs[jf] >= 3.0 * avg:
                iss.append(f"join_spike:{jf}")
    pop_flagged = False
    for s in join_pcm_steps or []:
        sn = _finite_num(s)
        if sn is None:
            if "invalid_pcm_step" not in iss:
                iss.append("invalid_pcm_step")
        elif abs(sn) > step_n and not pop_flagged:
            iss.append("audio_pop_detected")
            pop_flagged = True
    return {"ok": not iss, "issues": iss}


def sweep_rendered_ocr_text(
    texts: list[str], *, tesseract_available: bool = True,
    frames_capped: bool = False, allowed_code_literals: set[str] | None = None,
) -> dict[str, Any]:
    if not tesseract_available or frames_capped:
        return {"status": "INCOMPLETE", "exit_code": EXIT_INCOMPLETE, "hits": []}
    safe_lits = sorted(
        (
            lit for lit in (allowed_code_literals or set())
            if lit and lit.lower() not in HOME_PREFIX and HOME_PREFIX not in lit.lower()
            and lit.upper() != "INSERT"
        ),
        key=len,
        reverse=True,
    )
    hits: list[str] = []
    for i, t in enumerate(texts):
        for lit in safe_lits:
            t = re.sub(rf"(?<![\w/.-]){re.escape(lit)}(?![\w/.-])", "", t)
        if PLACEHOLDER_RE.search(t):
            hits.append(f"placeholder_frame:{i}")
        if HOME_PREFIX in t.lower():
            hits.append(f"home_path_frame:{i}")
    return {"status": "FAIL" if hits else "PASS", "exit_code": EXIT_FAIL if hits else EXIT_PASS, "hits": hits}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Brief-to-MP4 contract gate.")
    p.add_argument("manifest")
    args = p.parse_args(argv)
    try:
        m = safe_read_regular_json(args.manifest)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE
    try:
        r = lint_motion_and_commercial_firewall(m)
    except (ValueError, TypeError, RecursionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE
    print(json.dumps(r, indent=2))
    return EXIT_PASS if r["ok"] else EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())
