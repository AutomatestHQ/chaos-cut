#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shift-left pre-render QA gate before Pass 1 (Issues #35 & #38).

Runs fast (~15-30s) before the full 3-pass Remotion render:
  1. Plan & static geometry checks: safe_zones, split_caption_seam, sprite_motion, brand typography + border-ink collision.
  2. Representative paired 1-frame still checks (`full`, `clean`, `alpha`):
     caption_contrast.py, text_alignment.py, and overlay_face_overlap.py on 1-frame lossless muxes.
  3. Animated-plate micro-clip smoke (`no_static_plate`) on 10-frame ColdOpen / EndCard slices (Issue #38).
  4. 2-second peak-complexity VBV conform probe against house rate caps & video_bitrate_bps_max_* (Issue #38).

Usage:
  preflight_render.py --remotion-dir remotion --comp COMP --out-dir DIR [--fps 30] [--json]
  preflight_render.py --prefix PREFIX [--paired-json PAIRED.json] [--micro-clip NAME=PATH ...] [--vbv-clip PATH] [--json]
Exit 0 pass, 1 FAIL, 2 bad input."""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "shared/scripts"))
sys.path.insert(0, str(ROOT / "skills/remotion-vertical-short/scripts"))
import house_standards  # noqa: E402
import lint_remotion_templates  # noqa: E402


def resolve_layout_face_boxes(
    remotion_dir: Path,
    face_boxes_json: Path | None = None,
) -> Path | None:
    """Pick layout boxes. MATTE_FACE_BOXES is the inset matte-gate file and is never used here."""
    if face_boxes_json is not None:
        return Path(face_boxes_json)
    layout_env = (os.environ.get("LAYOUT_FACE_BOXES") or "").strip()
    if layout_env:
        return Path(layout_env)
    work = remotion_dir.parent / "work"
    full = work / "source_face_boxes_full.json"
    if full.is_file():
        return full
    legacy = work / "source_face_boxes.json"
    if legacy.is_file():
        return legacy
    return None


def _python_bin() -> str:
    venv_py = ROOT / ".venv/bin/python3"
    if venv_py.is_file():
        return str(venv_py)
    return sys.executable


def _node_export_script(remotion_dir: Path) -> Path:
    local = remotion_dir / "src/export_overlays.ts"
    return local if local.is_file() else ROOT / "skills/remotion-vertical-short/templates/export_overlays.ts"


def _detect_chrome(remotion_dir: Path | None = None) -> str | None:
    env = os.environ.get("REMOTION_BROWSER_EXECUTABLE")
    if env:
        return env
    # Prefer Remotion's bundled chrome-headless-shell on Linux (avoids host /usr/bin/google-chrome SIGTRAP under --gl=angle-egl, matching render_short.sh)
    if sys.platform.startswith("linux") and remotion_dir is not None:
        chs_root = (remotion_dir / "node_modules/.remotion/chrome-headless-shell").resolve()
        if chs_root.is_dir():
            cands = [p for p in sorted(chs_root.rglob("chrome-headless-shell")) if p.is_file()]
            if cands:
                return str(cands[0])
        return None
    for cand in ("/usr/bin/google-chrome", shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chromium-browser")):
        if cand and Path(cand).exists():
            return cand
    return None


def quantize_frame_boundary_s(frames: int, fps: float = 30.0) -> float:
    """Ceiling-quantize a frame index to 4 decimal places so Math.floor(t * fps) never truncates below `frames` (#27)."""
    import math

    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")
    if frames <= 0:
        return 0.0
    return math.ceil((frames / float(fps)) * 10000.0) / 10000.0


_MAX_FFMPEG_THREADS = 7


def _nice_prefix() -> list[str]:
    return ["nice", "-n", "10"] if shutil.which("nice") else []


def _summarize_check_output(out: str, err: str, check_name: str, ok: bool, limit: int = 1200) -> tuple[list[str], str]:
    """Extract non-empty structured error/FAIL lines without truncating mid-line or emitting blank FAILs."""
    raw_lines = [ln.strip() for ln in f"{out or ''}\n{err or ''}".splitlines() if ln.strip()]
    fail_lines: list[str] = []
    for ln in raw_lines:
        if ln == "FAIL" or ln == "FAIL:":
            fail_lines.append(f"FAIL {check_name}: check failed (no detail emitted)")
        elif ln.startswith("FAIL "):
            body = ln[5:].strip()
            if not body or body.endswith(":"):
                fail_lines.append(f"FAIL {check_name}: {body or 'check failed (no detail emitted)'}")
            else:
                fail_lines.append(ln)
    if not ok and not fail_lines:
        fallback = " | ".join(raw_lines[:3]) if raw_lines else "check failed (no detail emitted)"
        fail_lines.append(f"FAIL {check_name}: {fallback}")
    selected = fail_lines if (not ok and fail_lines) else raw_lines
    detail = "\n".join(selected)
    if len(detail) > limit:
        detail = detail[: max(0, limit - 3)].rstrip() + "..."
    return fail_lines, detail


def _run_py(script: Path, args: list[str], cwd: Path | None = None) -> tuple[int, str, str]:
    proc = subprocess.run([_python_bin(), str(script), *args], capture_output=True, text=True, cwd=cwd, timeout=120)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def select_representative_frames(overlays: list[dict[str, Any]], plan: dict[str, Any], fps: int = 30) -> list[dict[str, Any]]:
    """Select deterministic representative frame indices covering Cold Open, presenter caption, split B-roll caption, mascot/callout, and End Card."""
    dur_s = float(plan.get("duration_s") or 0.0)
    total_frames = max(1, int(round(dur_s * fps)))
    samples: list[dict[str, Any]] = []
    seen_frames: set[int] = set()

    def add(kind: str, label: str, t_s: float, overlay_ids: list[str] | None = None) -> None:
        fr = max(0, min(total_frames - 1, int(round(t_s * fps))))
        if fr in seen_frames:
            return
        seen_frames.add(fr)
        samples.append({"kind": kind, "label": label, "t_s": round(fr / fps, 3), "frame": fr, "overlay_ids": overlay_ids or []})

    co = float(plan.get("cold_open_s") or 0.0)
    if co > 0:
        add("cold_open", "cold_open_frame0", 0.0)
        add("cold_open", "cold_open_mid", min(co * 0.5, max(0.2, co - 0.2)))

    beats = []
    for tok in str(plan.get("split_beats") or "").split(","):
        if ":" in tok:
            a, b = tok.split(":", 1)
            beats.append((float(a), float(b)))

    captions = [o for o in overlays if o.get("kind") == "caption" and "t0" in o and "t1" in o]
    split_caps = [c for c in captions if any(min(float(c["t1"]), b1) - max(float(c["t0"]), b0) > 0.05 for b0, b1 in beats)]
    pres_caps = [c for c in captions if c not in split_caps]

    if pres_caps:
        c = pres_caps[len(pres_caps) // 2]
        add("caption_presenter", f"presenter_{c['id']}", (float(c["t0"]) + float(c["t1"])) / 2.0, [c["id"]])
    if split_caps:
        c = split_caps[len(split_caps) // 2]
        add("caption_split", f"split_{c['id']}", (float(c["t0"]) + float(c["t1"])) / 2.0, [c["id"]])

    sprites = [o for o in overlays if o.get("kind") in ("sprite", "mascot", "callout") and "t0" in o and "t1" in o]
    if sprites:
        sp = sprites[0]
        add("overlay_extra", f"overlay_{sp['id']}", (float(sp["t0"]) + float(sp["t1"])) / 2.0, [sp["id"]])

    for idx, ec in enumerate(plan.get("end_card") or []):
        t0, t1 = float(ec["t0"]), float(ec["t1"])
        if t1 > t0:
            add("end_card", f"end_card_{idx}", (t0 + t1) / 2.0)

    if not samples:
        add("fallback", "mid_frame", dur_s * 0.5)
    return samples


def select_full_cue_frames(overlays: list[dict[str, Any]], plan: dict[str, Any], fps: int = 30) -> list[dict[str, Any]]:
    """Select full-cue sweep frames: ColdOpen, EndCard, sprites/callouts, split-beat boundaries, and 100% of caption midpoints."""
    dur_s = float(plan.get("duration_s") or 0.0)
    total_frames = max(1, int(round(dur_s * fps)))
    samples: list[dict[str, Any]] = []
    seen_frames: set[int] = set()

    def add(kind: str, label: str, t_s: float, overlay_ids: list[str] | None = None) -> None:
        fr = max(0, min(total_frames - 1, int(round(t_s * fps))))
        if fr in seen_frames:
            return
        seen_frames.add(fr)
        samples.append({"kind": kind, "label": label, "t_s": round(fr / fps, 3), "frame": fr, "overlay_ids": overlay_ids or []})

    co = float(plan.get("cold_open_s") or 0.0)
    if co > 0:
        add("cold_open", "cold_open_frame0", 0.0)
        add("cold_open", "cold_open_mid", min(co * 0.5, max(0.2, co - 0.2)))

    beats = []
    for tok in str(plan.get("split_beats") or "").split(","):
        if ":" in tok:
            a, b = tok.split(":", 1)
            beats.append((float(a), float(b)))

    captions = [o for o in overlays if o.get("kind") == "caption" and "t0" in o and "t1" in o]
    for c in captions:
        t0, t1 = float(c["t0"]), float(c["t1"])
        is_split = any(min(t1, b1) - max(t0, b0) > 0.05 for b0, b1 in beats)
        kind = "caption_split" if is_split else "caption_presenter"
        add(kind, f"{'split' if is_split else 'pres'}_{c['id']}", (t0 + t1) / 2.0, [c["id"]])

    for b_idx, (b0, b1) in enumerate(beats):
        if b1 > b0 + 2.0 / fps:
            add("split_boundary", f"split_b{b_idx}_start", b0 + 1.0 / fps)
            add("split_boundary", f"split_b{b_idx}_end", b1 - 1.0 / fps)

    for sp in [o for o in overlays if o.get("kind") in ("sprite", "mascot", "callout") and "t0" in o and "t1" in o]:
        add("overlay_extra", f"overlay_{sp['id']}", (float(sp["t0"]) + float(sp["t1"])) / 2.0, [sp["id"]])

    for idx, ec in enumerate(plan.get("end_card") or []):
        t0, t1 = float(ec["t0"]), float(ec["t1"])
        if t1 > t0:
            add("end_card", f"end_card_{idx}", (t0 + t1) / 2.0)

    if not samples:
        add("fallback", "mid_frame", dur_s * 0.5)
    return samples


def check_safe_zones(overlays: list[dict[str, Any]], w: int = 1080, h: int = 1920) -> dict[str, Any]:
    z = house_standards.get("safe_zones_1920x1080" if w > h else "safe_zones_1080x1920")
    sx, sy = (w / 1920.0, h / 1080.0) if w > h else (w / 1080.0, h / 1920.0)
    bad = []
    for o in overlays:
        b = o.get("box", o)
        x, y, bw, bh = float(b["x"]), float(b["y"]), float(b["w"]), float(b["h"])
        if y < z["top"] * sy or y + bh > h - z["bottom"] * sy or x + bw > w - z["right"] * sx or x < z.get("left", 0) * sx:
            bad.append({"id": o.get("id"), "kind": o.get("kind"), "box": {"x": x, "y": y, "w": bw, "h": bh}})
    return {"ok": not bad, "checked": len(overlays), "outside": bad[:10]}


def check_split_caption_seam(captions: list[dict[str, Any]], plan: dict[str, Any], h: int = 1920) -> dict[str, Any]:
    beats_s = plan.get("split_beats") or ""
    panel_s = plan.get("split_panel") or ""
    if not beats_s or ":" not in str(panel_s):
        return {"ok": True, "checked": 0, "split_beats": 0, "bad": []}
    sc = h / 1920.0
    seam_y = float(str(panel_s).split(":")[-1]) * sc
    tol = float(house_standards.get("captions.split_seam_clearance_px_max")) * sc
    beats = []
    for tok in str(beats_s).split(","):
        if ":" in tok:
            a, b = tok.split(":", 1)
            beats.append((float(a), float(b)))
    bad = []
    for c in captions:
        b = c.get("box", c)
        t0, t1 = float(c.get("t0", 0.0)), float(c.get("t1", 0.0))
        if any(min(t1, s1) - max(t0, s0) > 0.05 for s0, s1 in beats):
            cy = float(b["y"]) + float(b["h"]) / 2.0
            if abs(cy - seam_y) > tol:
                bad.append({"id": c.get("id"), "cy": round(cy, 1), "seam_y": round(seam_y, 1), "tol": round(tol, 1)})
    return {"ok": not bad, "checked": len(captions), "split_beats": len(beats), "bad": bad[:10]}


def check_plan_and_geometry(prefix: Path, remotion_dir: Path | None = None, export: bool = True, w: int = 1080, h: int = 1920) -> dict[str, Any]:
    if export and remotion_dir is not None:
        exp = _node_export_script(remotion_dir)
        proc = subprocess.run(["node", "--experimental-strip-types", str(exp), str(remotion_dir), str(prefix)], capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            return {"ok": False, "error": f"export_overlays failed: {proc.stderr.strip() or proc.stdout.strip()}"}

    ov_path = Path(f"{prefix}.overlays.json")
    cap_path = Path(f"{prefix}.captions.json")
    plan_path = Path(f"{prefix}.plan.json")
    reg_path = Path(f"{prefix}.text_regions.json")
    for p in (ov_path, cap_path, plan_path):
        if not p.is_file():
            return {"ok": False, "error": f"missing exported file: {p}"}

    overlays = json.loads(ov_path.read_text(encoding="utf-8"))
    captions = json.loads(cap_path.read_text(encoding="utf-8"))
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    if not overlays:
        return {"ok": False, "error": "overlays.json is empty"}

    sz = check_safe_zones(overlays, w=w, h=h)
    seam = check_split_caption_seam(captions, plan, h=h)

    checks: dict[str, Any] = {"safe_zones": sz, "split_caption_seam": seam}

    kit_path = (remotion_dir / "public/brand/brand-kit.json") if remotion_dir else None
    if kit_path and kit_path.is_file():
        rc, out, err = _run_py(ROOT / "skills/brand-kit-manifest/scripts/brand_typography_check.py", [str(kit_path), "--root", str(ROOT)])
        bt_errs, bt_detail = _summarize_check_output(out, err, "brand_typography", rc == 0)
        checks["brand_typography"] = {"ok": rc == 0, "rc": rc, "detail": bt_detail, "errors": bt_errs}

    if isinstance(plan.get("sprite"), dict):
        sp_args = [str(plan_path)]
        if kit_path and kit_path.is_file():
            sp_args += ["--brand-kit", str(kit_path)]
        rc, out, err = _run_py(HERE / "sprite_motion_check.py", sp_args)
        sp_errs, sp_detail = _summarize_check_output(out, err, "sprite_motion_plan", rc == 0)
        checks["sprite_motion_plan"] = {"ok": rc == 0, "rc": rc, "detail": sp_detail, "errors": sp_errs}

    # Zero-freeze presenter contract & >= 720p uncropped B-roll quality preflight
    freeze_errs: list[str] = []
    alpha_tl_path = Path(f"{prefix}.alpha_timeline.json")
    if alpha_tl_path.is_file():
        tl_doc = json.loads(alpha_tl_path.read_text(encoding="utf-8"))
        for idx, sh in enumerate(tl_doc.get("shots") or []):
            if isinstance(sh, dict) and (sh.get("freeze_at_frame") is not None or sh.get("freeze_alpha") is not None):
                freeze_errs.append(f"alpha_timeline shot {idx} declares presenter freeze")
    if remotion_dir and (remotion_dir / "public/data/storyboard.json").is_file():
        sb_doc = json.loads((remotion_dir / "public/data/storyboard.json").read_text(encoding="utf-8"))
        for idx, sh in enumerate(sb_doc.get("shots") or []):
            if isinstance(sh, dict) and (sh.get("freezeStill") is not None or sh.get("freezeAlpha") is not None or sh.get("freezeAtFrame") is not None):
                freeze_errs.append(f"storyboard shot {idx} declares presenter freeze")
        fps_sb = 30
        if kit_path and kit_path.is_file():
            try:
                fps_sb = int((json.loads(kit_path.read_text(encoding="utf-8")).get("video") or {}).get("fps") or 30)
            except (OSError, ValueError):
                fps_sb = 30
        aroll_frames: dict[str, int] = {}
        for sh in sb_doc.get("shots") or []:
            src = sh.get("src") if isinstance(sh, dict) else None
            if src and str(src) not in aroll_frames and (remotion_dir / "public" / str(src)).is_file() and shutil.which("ffprobe"):
                pr = subprocess.run(
                    [
                        "ffprobe", "-v", "error", "-select_streams", "v:0",
                        "-count_packets", "-show_entries", "stream=nb_read_packets",
                        "-of", "csv=p=0", str(remotion_dir / "public" / str(src)),
                    ],
                    capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False, timeout=60,
                )
                tok = (pr.stdout or "").strip().splitlines()[0].strip() if pr.stdout.strip() else ""
                if tok.isdigit():
                    aroll_frames[str(src)] = int(tok)
        fb_errs = lint_remotion_templates.check_storyboard_frame_boundaries(
            sb_doc, fps=fps_sb, aroll_frames=aroll_frames or None
        )
        checks["storyboard_frame_boundaries"] = {"ok": not fb_errs, "errors": fb_errs}
    checks["presenter_zero_freeze"] = {"ok": not freeze_errs, "errors": freeze_errs}

    broll_items = [b.get("src") if isinstance(b, dict) else b for b in (plan.get("broll") or [])]
    broll_items.extend(s for s in (plan.get("split_broll") or []) if s)
    broll_paths: list[str] = []
    missing_broll: list[str] = []
    seen_b: set[str] = set()
    for src in broll_items:
        if not src or str(src) in seen_b:
            continue
        seen_b.add(str(src))
        cand_p = Path(str(src))
        if cand_p.is_file():
            broll_paths.append(str(cand_p))
        elif remotion_dir and (remotion_dir / "public" / str(src)).is_file():
            broll_paths.append(str(remotion_dir / "public" / str(src)))
        else:
            missing_broll.append(str(src))
    if missing_broll:
        checks["broll_quality"] = {"ok": False, "missing": missing_broll}
    elif broll_paths:
        rc_b, out_b, err_b = _run_py(
            ROOT / "shared/scripts/broll_fetch/broll_frame_check.py",
            [*broll_paths, "--check-quality", "--check-freeze", "--json"],
        )
        bq_errs, bq_detail = _summarize_check_output(out_b, err_b, "broll_quality", rc_b == 0)
        checks["broll_quality"] = {"ok": rc_b == 0, "rc": rc_b, "checked": len(broll_paths), "detail": bq_detail, "errors": bq_errs}

    if not reg_path.is_file():
        checks["text_regions"] = {"ok": True, "note": "not present"}
    else:
        checks["text_regions"] = {"ok": True, "count": len(json.loads(reg_path.read_text(encoding="utf-8")).get("regions", []))}

    all_ok = all(bool(v.get("ok")) for v in checks.values())
    return {"ok": all_ok, "checks": checks}


def _mux_one_frame_lossless(png_path: Path, out_path: Path, fps: int = 30, pix_fmt: str = "rgb24") -> None:
    """Wrap one PNG image into a 1-frame lossless FFV1 MKV (~20 ms) for video QA gate reuse."""
    cmd = [
        *_nice_prefix(), "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-threads", str(_MAX_FFMPEG_THREADS), "-filter_threads", str(_MAX_FFMPEG_THREADS),
        "-r", str(fps), "-i", str(png_path), "-frames:v", "1",
        "-threads", str(_MAX_FFMPEG_THREADS), "-c:v", "ffv1", "-pix_fmt", pix_fmt, str(out_path),
    ]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
    if proc.returncode != 0 or not out_path.is_file():
        raise RuntimeError(f"ffmpeg 1-frame mux failed for {png_path}: {proc.stderr.strip()}")


def check_paired_stills(
    samples: list[dict[str, Any]],
    overlays_path: Path,
    captions_path: Path,
    text_regions_path: Path | None = None,
    fps: int = 30,
) -> dict[str, Any]:
    """Run caption_contrast, text_alignment, and overlay_face_overlap directly on paired PNG stills (full, clean, alpha)."""
    overlays = json.loads(overlays_path.read_text(encoding="utf-8"))
    captions = json.loads(captions_path.read_text(encoding="utf-8"))
    regions_doc = json.loads(text_regions_path.read_text(encoding="utf-8")) if text_regions_path and text_regions_path.is_file() else {"regions": []}
    regions = regions_doc.get("regions", [])

    results: list[dict[str, Any]] = []
    all_ok = True
    with tempfile.TemporaryDirectory(prefix="preflight_1f_") as td:
        tdir = Path(td)
        for idx, s in enumerate(samples):
            t_s = float(s["t_s"])
            label = s.get("label", f"sample_{idx}")
            full_png, clean_png, alpha_png = Path(s["full"]), Path(s["clean"]), Path(s["alpha"])
            for req in (full_png, clean_png, alpha_png):
                if not req.is_file():
                    return {"ok": False, "error": f"missing paired still for {label}: {req}"}

            stem = tdir / f"s{idx}"
            sample_res: dict[str, Any] = {"label": label, "t_s": t_s, "checks": {}}
            t_end = round(1.0 / fps, 4)

            active_ov = [dict(o, t0=0.0, t1=t_end) for o in overlays if float(o.get("t0", 0)) <= t_s < float(o.get("t1", 1e9))]
            if active_ov:
                ov_1f = Path(f"{stem}_overlays.json")
                ov_1f.write_text(json.dumps(active_ov), encoding="utf-8")
                rc, out, err = _run_py(
                    HERE / "overlay_face_overlap.py",
                    [str(ov_1f), "--alpha-image", str(alpha_png), "--image", str(full_png), "--clean-image", str(clean_png)],
                )
                ov_errs, ov_detail = _summarize_check_output(out, err, "overlay_face_overlap", rc == 0)
                sample_res["checks"]["overlay_face_overlap"] = {"ok": rc == 0, "rc": rc, "detail": ov_detail, "errors": ov_errs}
                if rc != 0:
                    all_ok = False

            active_caps = [dict(c, t0=0.0, t1=t_end) for c in captions if float(c.get("t0", 0)) <= t_s < float(c.get("t1", 1e9))]
            if active_caps:
                cap_1f = Path(f"{stem}_captions.json")
                cap_1f.write_text(json.dumps(active_caps), encoding="utf-8")
                rc, out, err = _run_py(
                    HERE / "caption_contrast.py",
                    ["--image", str(full_png), "--clean-image", str(clean_png), str(cap_1f)],
                )
                cc_errs, cc_detail = _summarize_check_output(out, err, "caption_contrast", rc == 0)
                sample_res["checks"]["caption_contrast"] = {"ok": rc == 0, "rc": rc, "detail": cc_detail, "errors": cc_errs}
                if rc != 0:
                    all_ok = False

            active_regs = [dict(r, t=0.0, **{k: v for k, v in r.items() if k not in ("t0", "t1", "checks")}, checks=["baseline", "centre", "pad_lr", "safe"])
                           for r in regions if float(r.get("t0", 0)) <= t_s < float(r.get("t1", 1e9))]
            if active_regs:
                reg_1f = Path(f"{stem}_regions.json")
                reg_1f.write_text(json.dumps({"regions": active_regs}), encoding="utf-8")
                rc, out, err = _run_py(HERE / "text_alignment.py", ["check", str(reg_1f), "--image", str(full_png)])
                ta_errs, ta_detail = _summarize_check_output(out, err, "text_alignment", rc == 0)
                sample_res["checks"]["text_alignment"] = {"ok": rc == 0, "rc": rc, "detail": ta_detail, "errors": ta_errs}
                if rc != 0:
                    all_ok = False

            results.append(sample_res)
    return {"ok": all_ok, "samples": results}


def check_motion_micro_clip(clip_path: Path, label: str, min_diff: float | None = None) -> dict[str, Any]:
    """Measure consecutive-frame mean absolute luma difference (`no_static_plate`, Issue #38)."""
    if min_diff is None:
        min_diff = float(house_standards.get("qa_thresholds.background_motion_min_mean_abs_diff"))
    if not Path(clip_path).is_file():
        return {"ok": False, "label": label, "error": f"missing clip {clip_path}"}
    w, h = 270, 480
    raw = subprocess.run(
        [
            *_nice_prefix(), "ffmpeg", "-nostdin", "-v", "error",
            "-threads", str(_MAX_FFMPEG_THREADS), "-filter_threads", str(_MAX_FFMPEG_THREADS),
            "-i", str(clip_path), "-vf", f"scale={w}:{h}:flags=area",
            "-threads", str(_MAX_FFMPEG_THREADS), "-f", "rawvideo", "-pix_fmt", "gray", "-",
        ],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=180,
    )
    if raw.returncode != 0:
        return {"ok": False, "label": label, "error": f"ffmpeg decode failed: {raw.stderr.decode(errors='replace')[:200]}"}
    fsz = w * h
    n = len(raw.stdout) // fsz
    if n < 2:
        return {"ok": False, "label": label, "error": f"too few frames ({n})"}
    arr = np.frombuffer(raw.stdout[: n * fsz], np.uint8).reshape(n, h, w).astype(np.float32)
    md = float(np.abs(arr[1:] - arr[:-1]).mean())
    ok = md >= min_diff
    return {"ok": ok, "label": label, "frames": n, "mean_abs_diff": round(md, 4), "min_required": min_diff}


def check_vbv_conform_probe(
    raw_clip: Path,
    fps: float = 30.0,
    warn_frac: float = 0.90,
    allow_cpu_fallback: bool = False,
    cq_override: str | int | None = None,
) -> dict[str, Any]:
    """Conform a 2s peak-complexity clip with house encode.final + VBV cap and verify bitrate stays within house max (Issue #38)."""
    if not Path(raw_clip).is_file():
        return {"ok": False, "error": f"missing raw clip {raw_clip}"}
    k = "60fps" if float(fps) >= 50 else "30fps"
    vmax = int(house_standards.get(f"qa_thresholds.video_bitrate_bps_max_{k}"))
    eff_cq = cq_override if cq_override is not None else os.environ.get("CQ")
    enc_args = house_standards.resolve_final_encode_args(fps, allow_cpu_fallback=allow_cpu_fallback, cq_override=eff_cq)
    hwaccel_args = house_standards.hwaccel_decode_args(allow_cpu_fallback=allow_cpu_fallback)
    with tempfile.TemporaryDirectory(prefix="vbv_probe_") as td:
        out_mp4 = Path(td) / "probe.mp4"
        cmd = [
            *_nice_prefix(), "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-threads", str(_MAX_FFMPEG_THREADS), "-filter_threads", str(_MAX_FFMPEG_THREADS),
            *hwaccel_args, "-i", str(raw_clip), "-t", "2.0",
            "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-threads", str(_MAX_FFMPEG_THREADS), *enc_args, "-an", str(out_mp4),
        ]
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
        if proc.returncode != 0 or not out_mp4.is_file():
            return {"ok": False, "error": f"VBV conform probe failed: {proc.stderr.strip()[:240]}"}
        pr = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=bit_rate:format=duration", "-of", "json", str(out_mp4)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, check=True, timeout=30,
        )
        info = json.loads(pr.stdout or "{}")
        streams = info.get("streams") or [{}]
        dur = float((info.get("format") or {}).get("duration") or 0.0)
        raw_br = streams[0].get("bit_rate")
        if raw_br and str(raw_br).isdigit():
            bps = int(raw_br)
        else:
            bps = int(out_mp4.stat().st_size * 8 / dur) if dur > 0 else 0
        ok = 0 < bps <= vmax
        near_limit = bps >= int(vmax * warn_frac)
        return {
            "ok": ok,
            "near_limit": near_limit,
            "bitrate_bps": bps,
            "limit_bps": vmax,
            "margin_pct": round(100.0 * (vmax - bps) / vmax, 2),
            "duration_s": round(dur, 3),
        }


def run_remotion_preflight(
    remotion_dir: Path,
    comp_id: str,
    out_dir: Path,
    fps: int = 30,
    full_cue: bool = True,
    face_boxes_json: Path | None = None,
    allow_swangle: bool = False,
    allow_cpu_fallback: bool = False,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    auto_fit_rep: dict[str, Any] | None = None
    sb_p = remotion_dir / "public/data/storyboard.json"
    bk_p = remotion_dir / "public/brand/brand-kit.json"
    fb_cand = resolve_layout_face_boxes(remotion_dir, face_boxes_json)
    if (os.environ.get("LAYOUT_FACE_BOXES") or "").strip() and (fb_cand is None or not fb_cand.is_file()):
        return {"ok": False, "error": f"LAYOUT_FACE_BOXES missing: {os.environ.get('LAYOUT_FACE_BOXES')}"}
    solver = ROOT / "skills/presenter-framing-vertical/scripts/auto_fit_face_layout.py"
    if solver.is_file() and sb_p.is_file() and bk_p.is_file() and fb_cand is not None and fb_cand.is_file():
        rc_af, out_af, _ = _run_py(solver, ["--storyboard", str(sb_p), "--brand-kit", str(bk_p), "--face-boxes", str(fb_cand), "--apply"])
        if rc_af == 0 and out_af:
            try:
                auto_fit_rep = json.loads(out_af)
            except ValueError:
                auto_fit_rep = None
    prefix = out_dir / "preflight"
    geom = check_plan_and_geometry(prefix, remotion_dir=remotion_dir, export=True)
    if not Path(f"{prefix}.plan.json").is_file() or not Path(f"{prefix}.overlays.json").is_file():
        return {"ok": False, "geometry": geom, "error": "export_overlays did not produce plan/overlays JSON"}
    plan = json.loads(Path(f"{prefix}.plan.json").read_text(encoding="utf-8"))
    overlays = json.loads(Path(f"{prefix}.overlays.json").read_text(encoding="utf-8"))
    samples_spec = select_full_cue_frames(overlays, plan, fps=fps) if full_cue else select_representative_frames(overlays, plan, fps=fps)

    chrome = _detect_chrome(remotion_dir)
    gl_flag = os.environ.get("REMOTION_GL")
    swangle_allowed = bool(allow_swangle or not house_standards.is_strict_gpu_mode())
    if gl_flag is None:
        has_gpu = shutil.which("nvidia-smi") and subprocess.run(["nvidia-smi", "-L"], capture_output=True, timeout=30).returncode == 0
        if has_gpu:
            gl_flag = "angle-egl"
        elif swangle_allowed:
            gl_flag = "swangle"
        else:
            raise RuntimeError(
                "NVIDIA GPU unavailable for Remotion --gl=angle-egl; refusing silent CPU --gl=swangle fallback in production "
                "(pass --allow-swangle or set CHAOSCUT_ALLOW_CPU_TESTS=1 for CPU-only tests)."
            )
    base_flags = ([f"--browser-executable={chrome}"] if chrome else []) + ([f"--gl={gl_flag}"] if gl_flag else [])
    swangle_flags = ([f"--browser-executable={chrome}"] if chrome else []) + ["--gl=swangle"]

    # Build task list for paired stills + micro-clips + 2s VBV probe
    paired_samples: list[dict[str, Any]] = []
    batch_tasks: list[dict[str, Any]] = []
    for sp in samples_spec:
        fr = sp["frame"]
        tag = f"{sp['label']}_f{fr}"
        full_p = out_dir / f"{tag}.full.png"
        clean_p = out_dir / f"{tag}.clean.png"
        alpha_p = out_dir / f"{tag}.alpha.png"
        batch_tasks.append({"kind": "still", "frame": fr, "out": str(full_p), "props": {}})
        batch_tasks.append({"kind": "still", "frame": fr, "out": str(clean_p), "props": {"overlays": False}})
        batch_tasks.append({"kind": "still", "frame": fr, "out": str(alpha_p), "props": {"overlays": False, "pass": "alpha"}})
        paired_samples.append({**sp, "full": str(full_p), "clean": str(clean_p), "alpha": str(alpha_p)})

    micro_targets: list[tuple[str, Path, int, int]] = []
    co = float(plan.get("cold_open_s") or 0.0)
    if co >= 1.0:
        co_start = int(round(0.35 * fps))
        co_end = co_start + 9
        co_mp4 = out_dir / "cold_open_micro.mp4"
        micro_targets.append(("cold_open", co_mp4, co_start, co_end))
        batch_tasks.append({"kind": "media", "frameRange": [co_start, co_end], "out": str(co_mp4), "props": {}, "muted": True})
    for idx, ec in enumerate(plan.get("end_card") or []):
        t0, t1 = float(ec["t0"]), float(ec["t1"])
        if t1 - t0 >= 0.6:
            ec_start = int(round((t0 + 0.25) * fps))
            ec_end = min(int(round(t1 * fps)) - 1, ec_start + 9)
            if ec_end > ec_start + 1:
                ec_mp4 = out_dir / f"end_card_{idx}_micro.mp4"
                micro_targets.append((f"end_card_{idx}", ec_mp4, ec_start, ec_end))
                batch_tasks.append({"kind": "media", "frameRange": [ec_start, ec_end], "out": str(ec_mp4), "props": {}, "muted": True})

    split_sample = next((s for s in samples_spec if s["kind"] == "caption_split"), None) or samples_spec[-1]
    dur_s = float(plan.get("duration_s") or 0.0)
    total_frames = int(round(dur_s * fps)) if dur_s > 0 else 0
    peak_start = max(0, split_sample["frame"] - fps)
    peak_end = peak_start + max(15, 2 * fps - 1)
    if total_frames > 0:
        peak_end = min(total_frames - 1, peak_end)
        peak_start = min(peak_start, max(0, peak_end - 1))
    peak_mp4 = out_dir / "peak_probe_raw.mp4"
    batch_tasks.append({"kind": "media", "frameRange": [peak_start, peak_end], "out": str(peak_mp4), "props": {}, "muted": True})

    batch_runner = ROOT / "skills/remotion-vertical-short/scripts/remotion_batch_stills.mjs"
    has_batch_deps = (
        batch_runner.is_file()
        and (remotion_dir / "node_modules/@remotion/bundler").is_dir()
        and (remotion_dir / "node_modules/@remotion/renderer").is_dir()
    )
    if has_batch_deps:
        spec_file = out_dir / "batch_spec.json"
        spec_file.write_text(json.dumps({
            "remotionDir": str(remotion_dir.resolve()),
            "compId": comp_id,
            "browserExecutable": chrome,
            "gl": gl_flag or None,
            "allowSwangle": swangle_allowed,
            "concurrency": int(house_standards.get("encode.remotion_concurrency")),
            "tasks": batch_tasks,
        }, indent=2), encoding="utf-8")
        proc = subprocess.run(["node", str(batch_runner), str(spec_file)], capture_output=True, text=True, timeout=900)
        if proc.returncode != 0:
            return {"ok": False, "geometry": geom, "error": f"remotion batch preflight failed: {(proc.stderr or proc.stdout).strip()[:400]}"}
    else:
        for t in batch_tasks:
            props_str = json.dumps(t["props"]) if t["props"] else None
            if t["kind"] == "still":
                cmd = ["npx", "remotion", "still", "src/index.ts", comp_id, t["out"], f"--frame={t['frame']}", *base_flags]
                if props_str:
                    cmd.append(f"--props={props_str}")
                proc = subprocess.run(cmd, cwd=remotion_dir, capture_output=True, text=True, timeout=900)
                if proc.returncode != 0 and gl_flag == "angle-egl" and swangle_allowed:
                    retry_cmd = ["npx", "remotion", "still", "src/index.ts", comp_id, t["out"], f"--frame={t['frame']}", *swangle_flags] + ([f"--props={props_str}"] if props_str else [])
                    proc = subprocess.run(retry_cmd, cwd=remotion_dir, capture_output=True, text=True, timeout=900)
                if proc.returncode != 0:
                    return {"ok": False, "geometry": geom, "error": f"remotion still failed at frame {t['frame']}: {proc.stderr.strip()[:300]}"}
            else:
                s0, s1 = t["frameRange"]
                cmd = ["npx", "remotion", "render", "src/index.ts", comp_id, t["out"], f"--frames={s0}-{s1}", *base_flags]
                if props_str:
                    cmd.append(f"--props={props_str}")
                proc = subprocess.run(cmd, cwd=remotion_dir, capture_output=True, text=True, timeout=900)
                if proc.returncode != 0 and gl_flag == "angle-egl" and swangle_allowed:
                    retry_cmd = ["npx", "remotion", "render", "src/index.ts", comp_id, t["out"], f"--frames={s0}-{s1}", *swangle_flags] + ([f"--props={props_str}"] if props_str else [])
                    proc = subprocess.run(retry_cmd, cwd=remotion_dir, capture_output=True, text=True, timeout=900)
                if proc.returncode != 0:
                    return {"ok": False, "geometry": geom, "error": f"remotion micro-render failed ({s0}-{s1}): {proc.stderr.strip()[:300]}"}

    paired_res = check_paired_stills(
        paired_samples,
        overlays_path=Path(f"{prefix}.overlays.json"),
        captions_path=Path(f"{prefix}.captions.json"),
        text_regions_path=Path(f"{prefix}.text_regions.json"),
        fps=fps,
    )

    micro_checks: list[dict[str, Any]] = [
        check_motion_micro_clip(mp4, lbl) for lbl, mp4, _, _ in micro_targets if mp4.is_file()
    ]
    vbv_probe: dict[str, Any] = _resolve_vbv_probe(peak_mp4, plan_path=Path(f"{prefix}.plan.json"), fps=float(fps), allow_cpu_fallback=allow_cpu_fallback)

    ok = bool(geom.get("ok")) and bool(paired_res.get("ok")) and all(c.get("ok") for c in micro_checks) and bool(vbv_probe.get("ok"))
    return {"ok": ok, "full_cue": full_cue, "gl": gl_flag, "auto_fit_layout": auto_fit_rep, "samples_count": len(samples_spec), "geometry": geom, "paired_stills": paired_res, "micro_motion": micro_checks, "vbv_probe": vbv_probe}


def _plan_waiver_reason(plan_path: Path, check_id: str) -> str | None:
    """Return non-empty waiver reason from plan JSON if waivers.<check_id>.reason is set."""
    if not plan_path.is_file():
        return None
    try:
        data = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    waivers = data.get("waivers") if isinstance(data, dict) else None
    entry = waivers.get(check_id) if isinstance(waivers, dict) else None
    reason = entry.get("reason") if isinstance(entry, dict) else None
    return reason.strip() if isinstance(reason, str) and reason.strip() else None


def _resolve_vbv_probe(peak_mp4: Path, *, plan_path: Path, fps: float, allow_cpu_fallback: bool) -> dict[str, Any]:
    """Run VBV conform probe on peak_mp4 or fail closed unless plan declares waivers.vbv_probe.reason."""
    if peak_mp4.is_file():
        return check_vbv_conform_probe(peak_mp4, fps=fps, allow_cpu_fallback=allow_cpu_fallback)
    waiver = _plan_waiver_reason(plan_path, "vbv_probe")
    if waiver:
        return {"ok": True, "waived": True, "reason": waiver}
    return {
        "ok": False,
        "error": f"vbv_probe cannot run: missing peak micro-clip {peak_mp4} (render peak clip or declare waivers.vbv_probe.reason in plan)",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Shift-left pre-render QA gate before Pass 1")
    ap.add_argument("--remotion-dir", type=Path)
    ap.add_argument("--comp", default="")
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--prefix", type=Path, help="Existing export_overlays prefix (skip remotion export/still when paired with --paired-json)")
    ap.add_argument("--paired-json", type=Path, help="JSON list of pre-rendered paired 1-frame samples [{label,t_s,full,clean,alpha}]")
    ap.add_argument("--vbv-clip", type=Path, help="Optional raw clip for 2s VBV conform probe")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--face-boxes", type=Path, default=None, help="Layout face boxes for auto_fit_face_layout (head envelope; not the inset matte file)")
    ap.add_argument("--representative", action="store_true", help="sample representative frames only instead of full-cue sweep")
    ap.add_argument("--allow-swangle", action="store_true", help="Allow CPU --gl=swangle fallback when NVIDIA EGL is absent (tests only)")
    ap.add_argument("--allow-cpu-fallback", action="store_true", help="Allow CPU libx264 fallback in VBV probe when NVENC is absent (tests only)")
    ap.add_argument("--allow-partial-prefix", action="store_true", help="Allow --prefix without paired/vbv (marks report non_deliverable=True)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    try:
        if a.remotion_dir and a.comp:
            out_dir = a.out_dir or (a.remotion_dir / ".preflight")
            rep = run_remotion_preflight(a.remotion_dir, a.comp, out_dir, fps=a.fps, full_cue=not a.representative, face_boxes_json=a.face_boxes, allow_swangle=a.allow_swangle, allow_cpu_fallback=a.allow_cpu_fallback)
        elif a.prefix:
            plan_p = Path(f"{a.prefix}.plan.json")
            geom = check_plan_and_geometry(a.prefix, remotion_dir=a.remotion_dir, export=False)
            non_deliverable = False
            if a.paired_json:
                samples = json.loads(a.paired_json.read_text(encoding="utf-8"))
                paired = check_paired_stills(
                    samples,
                    overlays_path=Path(f"{a.prefix}.overlays.json"),
                    captions_path=Path(f"{a.prefix}.captions.json"),
                    text_regions_path=Path(f"{a.prefix}.text_regions.json"),
                    fps=a.fps,
                )
            else:
                pw = _plan_waiver_reason(plan_p, "paired_stills")
                if pw:
                    paired = {"ok": True, "waived": True, "reason": pw}
                elif a.allow_partial_prefix:
                    paired = {"ok": False, "skipped": True, "non_deliverable": True, "error": "not checked: partial prefix run (--allow-partial-prefix) is non-deliverable"}
                    non_deliverable = True
                else:
                    paired = {"ok": False, "error": "paired_stills cannot run: --paired-json omitted (pass --paired-json, declare waivers.paired_stills.reason, or use --allow-partial-prefix)"}
            if a.vbv_clip:
                vbv = check_vbv_conform_probe(a.vbv_clip, fps=float(a.fps), allow_cpu_fallback=a.allow_cpu_fallback)
            else:
                vw = _plan_waiver_reason(plan_p, "vbv_probe")
                if vw:
                    vbv = {"ok": True, "waived": True, "reason": vw}
                elif a.allow_partial_prefix:
                    vbv = {"ok": False, "skipped": True, "non_deliverable": True, "error": "not checked: partial prefix run (--allow-partial-prefix) is non-deliverable"}
                    non_deliverable = True
                else:
                    vbv = {"ok": False, "error": "vbv_probe cannot run: --vbv-clip omitted (pass --vbv-clip, declare waivers.vbv_probe.reason, or use --allow-partial-prefix)"}
            ok = bool(geom.get("ok")) and bool(paired.get("ok")) and bool(vbv.get("ok"))
            rep = {"ok": ok, "geometry": geom, "paired_stills": paired, "vbv_probe": vbv}
            if non_deliverable:
                rep["non_deliverable"] = True
        else:
            ap.print_usage()
            return 2
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as e:
        print(json.dumps({"error": str(e)}))
        return 2

    rep["next_action"] = "PROCEED_TO_RENDER" if rep.get("ok") else "FIX_PREFLIGHT_ROOT_CAUSE"
    if a.json:
        print(json.dumps(rep, indent=2))
    else:
        print(json.dumps(rep))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
