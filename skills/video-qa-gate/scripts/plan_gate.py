#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""plan_gate.py: unified zero-render plan-stage QA gate (Issue #194).

Evaluates all 6 plan-stage checks WITHOUT rendering video, reusing existing gate
helpers and keeping all shared/house-standards.json thresholds unchanged:
  1. end_card                (end_card_check.check_end_card)
  2. motion_density          (motion_density_check.check_motion_density)
  3. no_static_plate         (cold open / end card motion contract; preflight_render.check_motion_micro_clip if clip exists)
  4. brand_typography        (brand_typography_check.check, incl. border vs emphasis collision)
  5. caption_baseline        (layout-box / run baseline deviation vs text_alignment.baseline_dev_px_max)
  6. sprite_caption_overlap  (overlay_face_overlap.collisions & overlap on layout boxes)

Extensible via CHECK_REGISTRY / evaluate_plan_inputs(extra_checks=...) so Wave-2
rehearsal gates (e.g. #205 edit.json rehearsal) can extend rather than duplicate.
Missing critical inputs fail closed with an explicit check name and plan location.

Exit 0 = pass, 1 = one or more checks failed (including missing critical input), 2 = CLI usage error.
"""
import argparse
import json
import math
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
for _p in (
    ROOT / "shared/scripts",
    ROOT / "skills/brand-kit-manifest/scripts",
    HERE,
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import brand_typography_check  # noqa: E402
import end_card_check  # noqa: E402
import house_standards  # noqa: E402
import motion_density_check  # noqa: E402
import overlay_face_overlap  # noqa: E402
import preflight_render  # noqa: E402

SCHEMA = "chaoscut/plan-gate/v1"
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov")


@dataclass
class PlanInputs:
    plan: dict[str, Any] | None = None
    plan_path: Path | None = None
    storyboard: dict[str, Any] | None = None
    storyboard_path: Path | None = None
    brand_kit: dict[str, Any] | None = None
    brand_kit_path: Path | None = None
    words: list[dict[str, Any]] | None = None
    words_path: Path | None = None
    overlays: list[dict[str, Any]] | None = None
    overlays_path: Path | None = None
    sfx: list[dict[str, Any]] | None = None
    sfx_path: Path | None = None
    end_card_text: str | None = None
    text_regions: list[dict[str, Any]] | None = None
    text_regions_path: Path | None = None
    load_errors: list[dict[str, str]] = field(default_factory=list)
    base_dir: Path | None = None
    root: Path = ROOT
    profile: str = "short"
    allow_deferred_render_checks: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def _fail(check: str, location: str, message: str) -> dict[str, str]:
    msg = str(message).strip() or f"{check} check failed"
    loc = str(location).strip() or check
    return {"check": check, "location": loc, "message": msg}


def _check_result(name: str, failures: list[dict[str, str]], stats: dict[str, Any] | None = None) -> dict[str, Any]:
    ok = not failures
    return {
        "name": name,
        "ok": ok,
        "status": "PASS" if ok else "FAIL",
        "failures": failures,
        "stats": stats or {},
    }


def _finite_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _label(path: Path | None, fallback: str) -> str:
    return path.name if path is not None else fallback


def _load_json_or_yaml(path: Path) -> Any:
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".yaml", ".yml"):
        return yaml.safe_load(raw)
    return json.loads(raw)


def _find_first(base: Path, rels: Sequence[str]) -> Path | None:
    for rel in rels:
        p = base / rel
        if p.is_file():
            return p
    return None


def _extract_words(raw: Any) -> list[dict[str, Any]] | None:
    if raw is None:
        return None
    items = raw.get("words") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError("words JSON must be a list or contain a 'words' list")
    return [w for w in items if isinstance(w, dict)]


def _extract_overlays(raw: Any) -> list[dict[str, Any]] | None:
    if raw is None:
        return None
    items = raw.get("overlays") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError("overlays JSON must be a list or contain an 'overlays' list")
    return items


def _extract_sfx(raw: Any) -> list[dict[str, Any]] | None:
    if raw is None:
        return None
    items = raw.get("sfx") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError("SFX JSON must be a list or contain an 'sfx' list")
    return _normalize_sfx_list(items)


def _normalize_sfx_list(items: Sequence[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            out.append(item)  # type: ignore[arg-type]
            continue
        if "t" not in item and "t_s" in item:
            out.append({**item, "t": item["t_s"]})
        else:
            out.append(dict(item))
    return out


def _extract_regions(raw: Any) -> list[dict[str, Any]] | None:
    if raw is None:
        return None
    items = raw.get("regions") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise ValueError("text_regions JSON must be a list or contain a 'regions' list")
    return [r for r in items if isinstance(r, dict)]


def _fps_for(inputs: PlanInputs) -> float:
    for cand in (
        (inputs.plan or {}).get("fps"),
        ((inputs.brand_kit or {}).get("video") or {}).get("fps"),
        house_standards.get("delivery.short_fps"),
    ):
        v = _finite_float(cand)
        if v is not None and v > 0:
            return v
    return 30.0


def _presenter_start_s(inputs: PlanInputs, fps: float) -> float:
    sb = inputs.storyboard or {}
    cold_f = _finite_float(sb.get("cold_frames"))
    if cold_f is not None:
        ov_f = _finite_float(sb.get("overlap_frames")) or 0.0
        return max(0.0, (cold_f - ov_f) / fps)
    return 0.0


def _cold_open_s(inputs: PlanInputs, fps: float) -> float | None:
    plan = inputs.plan or {}
    v = _finite_float(plan.get("cold_open_s"))
    if v is not None:
        return v
    timing = plan.get("timing") if isinstance(plan.get("timing"), dict) else {}
    co = timing.get("cold_open") if isinstance(timing.get("cold_open"), dict) else None
    if co is not None:
        v = _finite_float(co.get("duration_s"))
        if v is not None:
            return v
    sb = inputs.storyboard or {}
    cold_f = _finite_float(sb.get("cold_frames"))
    if cold_f is not None:
        return cold_f / fps
    return None


def _last_caption_t1(inputs: PlanInputs) -> float | None:
    plan = inputs.plan or {}
    v = _finite_float(plan.get("last_caption_t1"))
    if v is not None:
        return v
    timing = plan.get("timing") if isinstance(plan.get("timing"), dict) else {}
    sp = timing.get("speech") if isinstance(timing.get("speech"), dict) else None
    if sp is not None:
        v = _finite_float(sp.get("last_s"))
        if v is not None:
            return v
    if inputs.words:
        ends: list[float] = []
        for w in inputs.words:
            for k in ("end", "end_s", "t1"):
                wv = _finite_float(w.get(k))
                if wv is not None:
                    ends.append(wv)
                    break
        if ends:
            return max(ends)
    return None


def _end_card_entries(inputs: PlanInputs, fps: float) -> list[dict[str, Any]] | None:
    plan = inputs.plan or {}
    ec = plan.get("end_card")
    if isinstance(ec, list):
        return ec
    if isinstance(ec, dict):
        t0 = _finite_float(ec.get("t0") if "t0" in ec else ec.get("start_s"))
        t1 = _finite_float(ec.get("t1"))
        if t1 is None and t0 is not None:
            dur = _finite_float(ec.get("duration_s"))
            if dur is not None:
                t1 = t0 + dur
        if t0 is not None and t1 is not None:
            return [{**ec, "t0": t0, "t1": t1}]
        return [ec]
    timing = plan.get("timing") if isinstance(plan.get("timing"), dict) else {}
    tec = timing.get("end_card")
    if isinstance(tec, dict):
        t0 = _finite_float(tec.get("start_s") if "start_s" in tec else tec.get("t0"))
        t1 = _finite_float(tec.get("t1"))
        if t1 is None and t0 is not None:
            dur = _finite_float(tec.get("duration_s"))
            if dur is not None:
                t1 = t0 + dur
        if t0 is not None and t1 is not None:
            return [{**tec, "t0": t0, "t1": t1}]
        return [tec]
    sb = inputs.storyboard or {}
    p_start = _presenter_start_s(inputs, fps)
    out: list[dict[str, Any]] = []
    for sh in sb.get("shots") or []:
        if isinstance(sh, dict) and sh.get("layout") == "endcard":
            if "t0" in sh and "t1" in sh:
                out.append(dict(sh))
            else:
                s0 = _finite_float(sh.get("from"))
                s1 = _finite_float(sh.get("to"))
                if s0 is not None and s1 is not None:
                    out.append({**sh, "t0": p_start + s0, "t1": p_start + s1})
    return out if out else None


def _end_card_text(inputs: PlanInputs) -> str | None:
    if inputs.end_card_text is not None:
        return inputs.end_card_text
    plan = inputs.plan or {}
    if "end_card_text" in plan:
        return plan["end_card_text"]
    timing = plan.get("timing") if isinstance(plan.get("timing"), dict) else {}
    tec = timing.get("end_card")
    if isinstance(tec, dict) and "text" in tec:
        return tec["text"]
    ec = plan.get("end_card")
    if isinstance(ec, dict) and "text" in ec:
        return ec["text"]
    if isinstance(ec, list) and ec and isinstance(ec[-1], dict) and "text" in ec[-1]:
        return ec[-1]["text"]
    sb = inputs.storyboard or {}
    for k in ("end_card_text", "cta_question"):
        if k in sb:
            return sb[k]
    return None


def _duration_s(inputs: PlanInputs, fps: float, ec_entries: list[dict[str, Any]] | None) -> float | None:
    plan = inputs.plan or {}
    v = _finite_float(plan.get("duration_s"))
    if v is not None:
        return v
    timing = plan.get("timing") if isinstance(plan.get("timing"), dict) else {}
    v = _finite_float(timing.get("total_s"))
    if v is not None:
        return v
    sb = inputs.storyboard or {}
    cf = _finite_float(sb.get("cold_frames"))
    sf = _finite_float(sb.get("speech_frames"))
    of = _finite_float(sb.get("outro_frames"))
    if cf is not None and sf is not None and of is not None:
        ovf = _finite_float(sb.get("overlap_frames")) or 0.0
        return max(0.0, (cf - ovf + sf + of) / fps)
    if ec_entries and isinstance(ec_entries[-1], dict):
        return _finite_float(ec_entries[-1].get("t1"))
    return None


def _presenter_spans(inputs: PlanInputs, fps: float) -> list[dict[str, Any]]:
    plan = inputs.plan or {}
    if isinstance(plan.get("presenter"), list):
        return list(plan["presenter"])
    timing = plan.get("timing") if isinstance(plan.get("timing"), dict) else {}
    beats = timing.get("beats")
    if isinstance(beats, list):
        out: list[dict[str, Any]] = []
        for b in beats:
            if isinstance(b, dict) and str(b.get("layout") or "") in ("full", "presenter"):
                s0, s1 = _finite_float(b.get("start_s")), _finite_float(b.get("end_s"))
                if s0 is not None and s1 is not None:
                    out.append({"t0": s0, "t1": s1, "layout": b.get("layout")})
        return out
    sb = inputs.storyboard or {}
    p_start = _presenter_start_s(inputs, fps)
    out = []
    for sh in sb.get("shots") or []:
        if isinstance(sh, dict) and str(sh.get("layout") or "") in ("presenter", "full"):
            if "t0" in sh and "t1" in sh:
                out.append({"t0": sh["t0"], "t1": sh["t1"], "layout": sh.get("layout")})
            else:
                s0, s1 = _finite_float(sh.get("from")), _finite_float(sh.get("to"))
                if s0 is not None and s1 is not None:
                    out.append({"t0": p_start + s0, "t1": p_start + s1, "layout": sh.get("layout")})
    return out


def _resolve_sfx(inputs: PlanInputs) -> tuple[list[dict[str, Any]] | None, str]:
    if inputs.sfx is not None:
        return inputs.sfx, _label(inputs.sfx_path, "sfx.json")
    plan = inputs.plan or {}
    if "sfx" in plan and isinstance(plan["sfx"], list):
        return _normalize_sfx_list(plan["sfx"]), f"{_label(inputs.plan_path, 'plan')}:sfx"
    audio = plan.get("audio") if isinstance(plan.get("audio"), dict) else {}
    if "sfx" in audio and isinstance(audio["sfx"], list):
        return _normalize_sfx_list(audio["sfx"]), f"{_label(inputs.plan_path, 'plan.yaml')}:audio.sfx"
    sb = inputs.storyboard or {}
    if "sfx" in sb and isinstance(sb["sfx"], list):
        return _normalize_sfx_list(sb["sfx"]), f"{_label(inputs.storyboard_path, 'storyboard.json')}:sfx"
    return None, "sfx"


def _resolve_overlays(inputs: PlanInputs) -> tuple[list[dict[str, Any]] | None, str]:
    if inputs.overlays is not None:
        return inputs.overlays, _label(inputs.overlays_path, "overlays.json")
    sb = inputs.storyboard or {}
    if isinstance(sb.get("overlays"), list):
        return list(sb["overlays"]), f"{_label(inputs.storyboard_path, 'storyboard.json')}:overlays"
    if isinstance(sb.get("custom_overlays"), list):
        return list(sb["custom_overlays"]), f"{_label(inputs.storyboard_path, 'storyboard.json')}:custom_overlays"
    return None, "overlays.json"


def _synthesize_plan_doc(inputs: PlanInputs) -> dict[str, Any]:
    fps = _fps_for(inputs)
    plan = inputs.plan or {}
    ec_entries = _end_card_entries(inputs, fps)
    dur_s = _duration_s(inputs, fps, ec_entries)
    cold_s = _cold_open_s(inputs, fps)
    last_t1 = _last_caption_t1(inputs)
    ec_text = _end_card_text(inputs)
    sfx_list, _ = _resolve_sfx(inputs)
    sprite_raw = plan.get("sprite") if isinstance(plan.get("sprite"), dict) else {}
    style_pack = sprite_raw.get("style_pack") or (inputs.brand_kit or {}).get("style_pack")

    doc: dict[str, Any] = dict(plan)
    if dur_s is not None:
        doc["duration_s"] = dur_s
    if cold_s is not None:
        doc["cold_open_s"] = cold_s
    if last_t1 is not None:
        doc["last_caption_t1"] = last_t1
    if ec_entries is not None:
        doc["end_card"] = ec_entries
    if ec_text is not None:
        doc["end_card_text"] = ec_text
    doc["presenter"] = _presenter_spans(inputs, fps)
    if sfx_list is not None:
        doc["sfx"] = sfx_list
    if style_pack is not None:
        doc["sprite"] = {**sprite_raw, "style_pack": style_pack}
    return doc


def _input_load_fails(inputs: PlanInputs, check: str, targets: Sequence[str]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for err in inputs.load_errors:
        if err.get("input") in targets:
            out.append(_fail(check, err.get("location", err["input"]), err["message"]))
    return out


# ------------------------------------------------------------------ 6 checks

def check_end_card_gate(inputs: PlanInputs) -> dict[str, Any]:
    name = "end_card"
    fails = _input_load_fails(inputs, name, ("plan", "storyboard", "words"))
    if inputs.plan is None and inputs.storyboard is None:
        fails.append(_fail(name, "plan.yaml / storyboard.json", "missing plan and storyboard inputs for end_card check"))
        return _check_result(name, fails)
    doc = _synthesize_plan_doc(inputs)
    loc = f"{_label(inputs.plan_path, 'plan.yaml')}:timing.end_card"
    if "end_card_text" not in doc:
        fails.append(_fail(name, f"{loc} / storyboard.json:cta_question", "missing end_card_text (pass --end-card-text or define in plan/storyboard)"))
    if doc.get("end_card") is None:
        fails.append(_fail(name, loc, "missing end_card timing in plan/storyboard"))
    if doc.get("last_caption_t1") is None:
        fails.append(_fail(name, f"{_label(inputs.words_path, 'words.json')}", "missing last_caption_t1 / caption words end time"))
    if fails:
        return _check_result(name, fails)

    rc, ec_fails, stats = end_card_check.check_end_card(doc, is_short=(inputs.profile == "short"))
    for msg in ec_fails:
        fails.append(_fail(name, loc, msg))
    if rc != 0 and not fails:
        fails.append(_fail(name, loc, f"end_card_check failed (rc={rc})"))
    return _check_result(name, fails, stats)


def check_motion_density_gate(inputs: PlanInputs) -> dict[str, Any]:
    name = "motion_density"
    fails = _input_load_fails(inputs, name, ("plan", "storyboard", "overlays", "sfx", "brand_kit"))
    if inputs.plan is None and inputs.storyboard is None:
        fails.append(_fail(name, "plan.yaml / storyboard.json", "missing plan and storyboard inputs for motion_density check"))
    overlays, ov_loc = _resolve_overlays(inputs)
    if overlays is None:
        fails.append(_fail(name, ov_loc, "missing overlays timeline (pass --overlays or define storyboard.overlays/custom_overlays)"))
    sfx_list, sfx_loc = _resolve_sfx(inputs)
    if sfx_list is None:
        fails.append(_fail(name, sfx_loc, "missing SFX cue list (pass --sfx or define plan.audio.sfx / storyboard.sfx)"))
    doc = _synthesize_plan_doc(inputs)
    if doc.get("duration_s") is None:
        fails.append(_fail(name, f"{_label(inputs.plan_path, 'plan.yaml')}:timing.total_s", "missing duration_s for motion_density check"))
    if fails:
        return _check_result(name, fails)

    try:
        md_fails, stats = motion_density_check.check_motion_density(
            doc, _overlays_with_seam_captions(inputs, overlays), brand_kit=inputs.brand_kit, profile=inputs.profile
        )
    except (ValueError, TypeError, KeyError) as exc:
        return _check_result(name, [_fail(name, ov_loc, f"bad motion_density input: {exc}")])
    for msg in md_fails:
        if "SFX" in msg:
            loc = sfx_loc
        elif "bare presenter" in msg:
            loc = f"{_label(inputs.storyboard_path, _label(inputs.plan_path, 'plan'))}:presenter"
        else:
            loc = ov_loc
        fails.append(_fail(name, loc, msg))
    return _check_result(name, fails, stats)


def _plate_descriptors(inputs: PlanInputs) -> list[tuple[str, str, dict[str, Any]]]:
    plan = inputs.plan or {}
    timing = plan.get("timing") if isinstance(plan.get("timing"), dict) else {}
    sb = inputs.storyboard or {}
    fps = _fps_for(inputs)
    plates: list[tuple[str, str, dict[str, Any]]] = []

    co_desc: dict[str, Any] | None = None
    co_loc = f"{_label(inputs.storyboard_path, _label(inputs.plan_path, 'plan'))}:cold_open"
    if isinstance(sb.get("cold_open"), dict):
        co_desc = sb["cold_open"]
        co_loc = f"{_label(inputs.storyboard_path, 'storyboard.json')}:cold_open"
    elif isinstance(timing.get("cold_open"), dict):
        co_desc = timing["cold_open"]
        co_loc = f"{_label(inputs.plan_path, 'plan.yaml')}:timing.cold_open"
    elif isinstance(plan.get("cold_open"), dict):
        co_desc = plan["cold_open"]
        co_loc = f"{_label(inputs.plan_path, 'plan.json')}:cold_open"
    else:
        co_s = _cold_open_s(inputs, fps)
        if co_s is not None and co_s > 0:
            co_desc = {}
    if co_desc is not None:
        plates.append(("cold_open", co_loc, co_desc))

    ec_desc: dict[str, Any] | None = None
    ec_loc = f"{_label(inputs.storyboard_path, _label(inputs.plan_path, 'plan'))}:end_card"
    sb_ec = [sh for sh in (sb.get("shots") or []) if isinstance(sh, dict) and sh.get("layout") == "endcard"]
    if sb_ec:
        ec_desc = sb_ec[-1]
        ec_loc = f"{_label(inputs.storyboard_path, 'storyboard.json')}:shots[layout=endcard]"
    elif isinstance(sb.get("end_card"), dict):
        ec_desc = sb["end_card"]
        ec_loc = f"{_label(inputs.storyboard_path, 'storyboard.json')}:end_card"
    elif isinstance(timing.get("end_card"), dict):
        ec_desc = timing["end_card"]
        ec_loc = f"{_label(inputs.plan_path, 'plan.yaml')}:timing.end_card"
    elif isinstance(plan.get("end_card"), list) and plan["end_card"] and isinstance(plan["end_card"][-1], dict):
        ec_desc = plan["end_card"][-1]
        ec_loc = f"{_label(inputs.plan_path, 'plan.json')}:end_card[-1]"
    elif isinstance(plan.get("end_card"), dict):
        ec_desc = plan["end_card"]
        ec_loc = f"{_label(inputs.plan_path, 'plan.json')}:end_card"
    if ec_desc is not None:
        plates.append(("end_card", ec_loc, ec_desc))
    return plates


def _resolve_clip_path(raw: str, inputs: PlanInputs) -> Path:
    p = Path(raw)
    if p.is_absolute():
        return p
    for base in (inputs.base_dir, inputs.storyboard_path.parent if inputs.storyboard_path else None, inputs.plan_path.parent if inputs.plan_path else None, inputs.root):
        if base is not None and (base / p).is_file():
            return base / p
    return (inputs.base_dir or inputs.root) / p


def check_no_static_plate_gate(inputs: PlanInputs) -> dict[str, Any]:
    name = "no_static_plate"
    fails = _input_load_fails(inputs, name, ("plan", "storyboard"))
    plates = _plate_descriptors(inputs)
    if not plates:
        fails.append(_fail(name, "plan.yaml / storyboard.json", "no cold_open or end_card plate found for no_static_plate check"))
        return _check_result(name, fails)

    min_diff = float(house_standards.get("qa_thresholds.background_motion_min_mean_abs_diff"))
    plate_stats: dict[str, Any] = {}
    for pname, loc, desc in plates:
        clip_ref = desc.get("micro_clip") or desc.get("clip_path")
        if isinstance(clip_ref, str) and clip_ref.strip():
            cp = _resolve_clip_path(clip_ref.strip(), inputs)
            if not cp.is_file():
                fails.append(_fail(name, loc, f"{pname} declares micro_clip '{clip_ref}' that does not exist"))
                plate_stats[pname] = {"ok": False, "source": "micro_clip_missing"}
                continue
            res = preflight_render.check_motion_micro_clip(cp, pname, min_diff=min_diff)
            plate_stats[pname] = res
            if not res.get("ok"):
                err = res.get("error") or f"mean_abs_diff {res.get('mean_abs_diff')} < min {min_diff}"
                fails.append(_fail(name, loc, f"{pname} static plate detected ({err})"))
            continue

        is_static_flag = (
            desc.get("static") is True
            or desc.get("animated") is False
            or str(desc.get("plate_kind") or "").strip().lower() == "static"
        )
        motion_val = None
        for mk in ("motion", "animation", "bg_motion", "camera_move", "kinetic", "ken_burns"):
            if mk in desc:
                motion_val = desc[mk]
                if motion_val not in (None, False, "", "none", "static"):
                    break
        motion_off = (
            isinstance(motion_val, str) and motion_val.strip().lower() in ("", "none", "static")
        ) or ("motion" in desc and desc["motion"] in (None, False))

        diff_val: float | None = None
        for dk in ("mean_abs_diff", "expected_mean_abs_diff", "bg_motion_diff"):
            if dk in desc:
                diff_val = _finite_float(desc[dk])
                break

        bg_src = str(desc.get("bg_video") or desc.get("background") or desc.get("bg") or desc.get("src") or "").strip().lower()
        has_video_bg = bg_src.endswith(VIDEO_EXTS)
        has_motion_desc = any(
            desc.get(mk) not in (None, False, "", "none", "static")
            for mk in ("motion", "animation", "bg_motion", "camera_move", "kinetic", "ken_burns")
        ) or (desc.get("animated") is True) or has_video_bg

        if is_static_flag or motion_off:
            fails.append(_fail(name, loc, f"{pname} is marked static / has motion disabled (must be animated, min mean_abs_diff >= {min_diff})"))
            plate_stats[pname] = {"ok": False, "source": "descriptor", "static": True}
        elif diff_val is not None and diff_val < min_diff:
            fails.append(_fail(name, loc, f"{pname} mean_abs_diff {diff_val:.4f} < min {min_diff} (static plate)"))
            plate_stats[pname] = {"ok": False, "source": "descriptor", "mean_abs_diff": diff_val, "min_required": min_diff}
        elif not has_motion_desc and diff_val is None:
            if inputs.allow_deferred_render_checks:
                plate_stats[pname] = {"ok": True, "source": "deferred_to_render", "deferred": True, "min_required": min_diff}
            else:
                fails.append(_fail(name, loc, f"{pname} has no declared background motion/animation descriptor (static plate risk, min mean_abs_diff >= {min_diff})"))
                plate_stats[pname] = {"ok": False, "source": "missing_motion_descriptor"}
        else:
            plate_stats[pname] = {"ok": True, "source": "descriptor", "mean_abs_diff": diff_val, "min_required": min_diff}

    return _check_result(name, fails, {"min_required": min_diff, "plates": plate_stats})


def check_brand_typography_gate(inputs: PlanInputs) -> dict[str, Any]:
    name = "brand_typography"
    fails = _input_load_fails(inputs, name, ("brand_kit",))
    kit_loc = str(inputs.brand_kit_path) if inputs.brand_kit_path else "brand-kit.json"
    if inputs.brand_kit_path is None and inputs.brand_kit is None:
        fails.append(_fail(name, kit_loc, "missing brand-kit.json for brand_typography check"))
        return _check_result(name, fails)

    def _run_check(path_str: str) -> tuple[list[str], list[str]]:
        return brand_typography_check.check(path_str, str(inputs.root))

    try:
        if inputs.brand_kit_path is not None and inputs.brand_kit_path.is_file():
            bad, notes = _run_check(str(inputs.brand_kit_path))
        else:
            with tempfile.TemporaryDirectory(prefix="plan_gate_kit_") as td:
                kp = Path(td) / "brand-kit.json"
                kp.write_text(json.dumps(inputs.brand_kit, ensure_ascii=False), encoding="utf-8")
                bad, notes = _run_check(str(kp))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return _check_result(name, [_fail(name, kit_loc, f"bad brand kit input: {exc}")])

    for b in bad:
        msg = str(b).strip() or "unspecified brand_typography failure"
        subloc = f"{_label(inputs.brand_kit_path, 'brand-kit.json')}:colors" if "caption_border_collision" in msg else _label(inputs.brand_kit_path, "brand-kit.json")
        fails.append(_fail(name, subloc, msg))
    return _check_result(name, fails, {"notes_count": len(notes), "error_count": len(bad)})


def _item_baseline(item: dict[str, Any]) -> float | None:
    if "baseline_y" in item:
        return _finite_float(item["baseline_y"])
    box = item.get("box") if isinstance(item.get("box"), dict) else item
    y = _finite_float(box.get("y"))
    h = _finite_float(box.get("h"))
    if y is not None and h is not None:
        return y + h
    return None


def check_caption_baseline_gate(inputs: PlanInputs) -> dict[str, Any]:
    name = "caption_baseline"
    fails = _input_load_fails(inputs, name, ("overlays", "words", "text_regions", "storyboard"))
    limit = float(house_standards.get("text_alignment.baseline_dev_px_max"))
    measured: list[dict[str, Any]] = []

    def _record(loc: str, dev: float, note: str) -> None:
        measured.append({"location": loc, "offset_px": round(dev, 3), "limit_px": limit})
        if dev > limit + 1e-6:
            fails.append(_fail(name, loc, f"caption baseline offset {dev:.2f}px > text_alignment.baseline_dev_px_max ({limit:g}px) ({note})"))

    def _check_group(loc: str, items: Sequence[Any], label: str) -> None:
        bs: list[float] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            off = _finite_float(it.get("baseline_offset_px"))
            if off is not None:
                _record(loc, abs(off), f"{label} explicit baseline_offset_px")
                continue
            b = _item_baseline(it)
            if b is not None:
                bs.append(b)
        if len(bs) >= 2:
            _record(loc, max(bs) - min(bs), f"{label} baselines {min(bs):.1f}..{max(bs):.1f}")

    # 1. text_regions.json (matches text_alignment.py schema)
    reg_label = _label(inputs.text_regions_path, "text_regions.json")
    for idx, reg in enumerate(inputs.text_regions or []):
        rid = str(reg.get("id") or f"region_{idx}")
        loc = f"{reg_label}:{rid}"
        off = _finite_float(reg.get("baseline_offset_px") if "baseline_offset_px" in reg else reg.get("latin_baseline_offset_px"))
        if off is not None:
            _record(loc, abs(off), "region baseline_offset_px")
        if isinstance(reg.get("runs"), list) and reg["runs"]:
            _check_group(loc, reg["runs"], "runs")
        if isinstance(reg.get("words"), list) and reg["words"]:
            _check_group(loc, reg["words"], "words")

    # 2. overlays caption entries
    overlays, ov_label = _resolve_overlays(inputs)
    for idx, ov in enumerate(overlays or []):
        if not isinstance(ov, dict) or ov.get("kind") != "caption":
            continue
        cid = str(ov.get("id") or f"caption_{idx}")
        loc = f"{ov_label}:{cid}"
        off = _finite_float(ov.get("baseline_offset_px") if "baseline_offset_px" in ov else ov.get("latin_baseline_offset_px"))
        if off is not None:
            _record(loc, abs(off), "caption baseline_offset_px")
        ab = _finite_float(ov.get("arabic_baseline_y"))
        lb = _finite_float(ov.get("latin_baseline_y"))
        if ab is not None and lb is not None:
            _record(loc, abs(ab - lb), f"arabic {ab:.1f} vs latin {lb:.1f}")
        if isinstance(ov.get("runs"), list) and ov["runs"]:
            _check_group(loc, ov["runs"], "runs")
        if isinstance(ov.get("words"), list) and ov["words"]:
            _check_group(loc, ov["words"], "words")

    # 3. words.json per-word baseline / box entries
    w_label = _label(inputs.words_path, "words.json")
    groups: dict[str, list[dict[str, Any]]] = {}
    for w in inputs.words or []:
        off = _finite_float(w.get("baseline_offset_px"))
        if off is not None:
            _record(f"{w_label}:{w.get('word', '')}", abs(off), "word baseline_offset_px")
        if _item_baseline(w) is not None:
            gk = str(w.get("group") if w.get("group") is not None else w.get("line", "default"))
            groups.setdefault(gk, []).append(w)
    for gk, items in groups.items():
        _check_group(f"{w_label}:group_{gk}", items, "words")

    # 4. storyboard-level caption baseline declaration
    sb = inputs.storyboard or {}
    sb_label = _label(inputs.storyboard_path, "storyboard.json")
    sb_off = _finite_float(sb.get("caption_baseline_offset_px"))
    if sb_off is not None:
        _record(f"{sb_label}:caption_baseline_offset_px", abs(sb_off), "storyboard caption_baseline_offset_px")
    cap_style = sb.get("caption_style") if isinstance(sb.get("caption_style"), dict) else {}
    for k in ("latin_baseline_offset_px", "baseline_offset_px"):
        v = _finite_float(cap_style.get(k))
        if v is not None:
            _record(f"{sb_label}:caption_style.{k}", abs(v), f"storyboard caption_style.{k}")

    if not measured and not fails:
        if inputs.allow_deferred_render_checks:
            res = _check_result(name, fails, {"max_offset_px": None, "limit_px": limit, "checked": 0, "deferred": True})
            res["deferred"] = True
            res["deferred_reason"] = "no pre-render baseline runs/offsets exported; enforced post-render by text_alignment.py"
            return res
        fails.append(_fail(name, f"{w_label} / {ov_label}", "missing caption baseline layout boxes or offsets (cannot compute baseline deviation)"))
    elif not measured:
        return _check_result(name, fails, {"max_offset_px": None, "limit_px": limit, "checked": 0})
    max_off = max((m["offset_px"] for m in measured), default=None)
    return _check_result(name, fails, {"max_offset_px": max_off, "limit_px": limit, "checked": len(measured)})


def _split_windows(inputs: PlanInputs) -> list[tuple[float, float]]:
    sb = inputs.storyboard or {}
    shots = sb.get("shots") if isinstance(sb.get("shots"), list) else []
    splits = []
    for sh in shots:
        if isinstance(sh, dict) and str(sh.get("layout") or "") == "split":
            t0 = _finite_float(sh.get("from"))
            t1 = _finite_float(sh.get("to"))
            if t0 is not None and t1 is not None and t1 > t0:
                splits.append((float(t0), float(t1)))
    return splits


def _seam_caption_clones(inputs: PlanInputs, items: list) -> list:
    """When a caption overlaps a split beat, also test that span at the split-seam y (issue #232).

    layout.ts moves a caption chunk to the seam when the chunk overlaps a split by more than 0.05s.
    The clone is limited to that overlap so a caption declared across the whole speech is not
    relocated onto presenter time outside the split.
    """
    splits = _split_windows(inputs)
    if not splits:
        return []
    clones = []
    for oid, kind, box, t0, t1 in items:
        if kind != "caption":
            continue
        x, y, w, h = box
        if abs(y - 946.0) < 0.5:
            continue
        for s0, s1 in splits:
            ov0 = max(float(t0), s0)
            ov1 = min(float(t1), s1)
            if ov1 - ov0 <= 0.05:
                continue
            clones.append((f"{oid}@seam", "caption", (x, 946.0, w, h), ov0, ov1))
    return clones


def _overlays_with_seam_captions(inputs: PlanInputs, overlays: list) -> list:
    """Copy overlays and add seam-position caption boxes for split beats."""
    items = []
    for idx, it in enumerate(overlays):
        if not isinstance(it, dict):
            continue
        b = it.get("box") if isinstance(it.get("box"), dict) else it
        vals = [_finite_float(b.get(k)) for k in ("x", "y", "w", "h")]
        t0 = _finite_float(it.get("t0", 0.0))
        t1 = _finite_float(it.get("t1", 1e9))
        if any(v is None for v in vals) or t0 is None or t1 is None:
            continue
        items.append((it.get("id") or f"ov_{idx}", it.get("kind"), tuple(float(v) for v in vals), float(t0), float(t1)))
    out = list(overlays)
    for oid, kind, box, t0, t1 in _seam_caption_clones(inputs, items):
        x, y, w, h = box
        out.append({"id": oid, "kind": kind, "x": x, "y": y, "w": w, "h": h, "t0": t0, "t1": t1})
    return out


def check_sprite_caption_overlap_gate(inputs: PlanInputs) -> dict[str, Any]:
    name = "sprite_caption_overlap"
    fails = _input_load_fails(inputs, name, ("overlays", "brand_kit", "plan", "storyboard"))
    overlays, ov_loc = _resolve_overlays(inputs)
    if overlays is None or not overlays:
        fails.append(_fail(name, ov_loc, "missing or empty overlays list (cannot verify sprite/caption layout boxes)"))
        return _check_result(name, fails)

    items: list[tuple[Any, Any, tuple[float, float, float, float], float, float]] = []
    for idx, it in enumerate(overlays):
        if not isinstance(it, dict):
            fails.append(_fail(name, f"{ov_loc}[{idx}]", f"overlay entry is not an object: {it!r}"))
            continue
        oid = it.get("id") or f"ov_{idx}"
        b = it.get("box") if isinstance(it.get("box"), dict) else it
        vals = [_finite_float(b.get(k)) for k in ("x", "y", "w", "h")]
        t0 = _finite_float(it.get("t0", 0.0))
        t1 = _finite_float(it.get("t1", 1e9))
        if any(v is None for v in vals) or t0 is None or t1 is None:
            fails.append(_fail(name, f"{ov_loc}:{oid}", "overlay missing finite x/y/w/h/t0/t1"))
            continue
        x, y, w, h = (float(v) for v in vals)  # type: ignore[arg-type]
        if w <= 0 or h <= 0 or t1 <= t0:
            fails.append(_fail(name, f"{ov_loc}:{oid}", f"invalid overlay box/time (w={w}, h={h}, t0={t0}, t1={t1})"))
            continue
        items.append((oid, it.get("kind"), (x, y, w, h), float(t0), float(t1)))

    if fails:
        return _check_result(name, fails)

    caps = [it for it in items if it[1] == "caption"]
    sprites = [it for it in items if it[1] in ("sprite", "mascot")]
    if not caps:
        fails.append(_fail(name, ov_loc, "missing caption layout boxes in overlays (cannot verify sprite/caption overlap)"))

    plan_sprite = (inputs.plan or {}).get("sprite") if isinstance((inputs.plan or {}).get("sprite"), dict) else {}
    kit_char = ((inputs.brand_kit or {}).get("assets") or {}).get("character") if isinstance(((inputs.brand_kit or {}).get("assets") or {}), dict) else {}
    sprite_required = plan_sprite.get("required")
    if sprite_required is None and isinstance(kit_char, dict):
        sprite_required = kit_char.get("required")
    if sprite_required is True and not sprites:
        fails.append(_fail(name, ov_loc, "sprite is required but no sprite/mascot layout box found in overlays"))

    items.extend(_seam_caption_clones(inputs, items))
    by_id = {it[0]: it for it in items}
    max_overlap = 0.0
    col_count = 0
    for col in overlay_face_overlap.collisions(items):
        sid, cid, ckind = col["sprite"], col["covers"], col["kind"]
        sa, ca = by_id[sid], by_id[cid]
        area = overlay_face_overlap.overlap(sa[2], ca[2])
        max_overlap = max(max_overlap, area)
        col_count += 1
        t_start = max(sa[3], ca[3])
        t_end = min(sa[4], ca[4])
        fails.append(
            _fail(
                name,
                f"{ov_loc}:{sid} vs {cid}",
                f"sprite '{sid}' overlaps {ckind} '{cid}' by {area:.1f} px2 at {t_start:.2f}-{t_end:.2f}s",
            )
        )

    stats = {
        "captions": len(caps),
        "sprites": len(sprites),
        "collisions": col_count,
        "max_overlap_px2": round(max_overlap, 2),
        "limit_px2": float(house_standards.get("qa_thresholds.face_keepout_overlap_px_max")),
    }
    return _check_result(name, fails, stats)


CheckFn = Callable[[PlanInputs], dict[str, Any]]

CHECK_REGISTRY: dict[str, CheckFn] = {
    "end_card": check_end_card_gate,
    "motion_density": check_motion_density_gate,
    "no_static_plate": check_no_static_plate_gate,
    "brand_typography": check_brand_typography_gate,
    "caption_baseline": check_caption_baseline_gate,
    "sprite_caption_overlap": check_sprite_caption_overlap_gate,
}


def evaluate_plan_inputs(
    inputs: PlanInputs,
    checks: Sequence[str] | None = None,
    extra_checks: Mapping[str, CheckFn] | None = None,
) -> dict[str, Any]:
    """Run registered plan-stage checks (plus optional Wave-2 extra_checks) and return structured JSON report."""
    registry: dict[str, CheckFn] = dict(CHECK_REGISTRY)
    if extra_checks:
        registry.update(extra_checks)
    if checks is None:
        selected = list(registry.keys())
    else:
        selected = list(checks)
        if extra_checks:
            selected.extend(k for k in extra_checks if k not in selected)
    results: dict[str, dict[str, Any]] = {}
    all_failures: list[dict[str, str]] = []
    for cname in selected:
        fn = registry.get(cname)
        if fn is None:
            res = _check_result(cname, [_fail(cname, "plan_gate", f"unknown check '{cname}'")])
        else:
            res = fn(inputs)
        results[cname] = res
        all_failures.extend(res["failures"])
    ok = not all_failures and all(r["ok"] for r in results.values())
    return {
        "schema": SCHEMA,
        "ok": ok,
        "rc": 0 if ok else 1,
        "checks": results,
        "failures": all_failures,
        "next_action": "PROCEED_TO_RENDER" if ok else "FIX_PLAN_BEFORE_RENDER",
    }


def load_plan_inputs(
    *,
    pack_dir: Path | None = None,
    plan_path: Path | None = None,
    storyboard_path: Path | None = None,
    brand_kit_path: Path | None = None,
    words_path: Path | None = None,
    overlays_path: Path | None = None,
    sfx_path: Path | None = None,
    end_card_text: str | None = None,
    text_regions_path: Path | None = None,
    profile: str = "short",
    allow_deferred_render_checks: bool = False,
    root: Path = ROOT,
) -> PlanInputs:
    inputs = PlanInputs(
        end_card_text=end_card_text,
        base_dir=pack_dir,
        root=root,
        profile=profile,
        allow_deferred_render_checks=allow_deferred_render_checks,
    )
    if pack_dir is not None:
        if plan_path is None:
            plan_path = _find_first(pack_dir, ("plan/plan.yaml", "plan/plan.json", "plan.yaml", "plan.json"))
        if storyboard_path is None:
            storyboard_path = _find_first(pack_dir, ("remotion/public/data/storyboard.json", "data/storyboard.json", "storyboard.json"))
        if brand_kit_path is None:
            brand_kit_path = _find_first(pack_dir, ("remotion/public/brand/brand-kit.json", "brand/brand-kit.json", "brand-kit.json"))
        if words_path is None:
            words_path = _find_first(pack_dir, ("remotion/public/data/words.json", "data/words.json", "captions/words.json", "words.json"))
        if overlays_path is None:
            overlays_path = _find_first(pack_dir, ("overlays.json", "plan/overlays.json", "data/overlays.json"))
        if sfx_path is None:
            sfx_path = _find_first(pack_dir, ("sfx.json", "audio/sfx.json", "data/sfx.json"))
        if text_regions_path is None:
            text_regions_path = _find_first(pack_dir, ("text_regions.json", "data/text_regions.json"))

    def _read_opt(kind: str, path: Path | None, expect_dict: bool = True, xform: Callable[[Any], Any] | None = None) -> Any:
        if path is None:
            return None
        if not path.is_file():
            inputs.load_errors.append({"input": kind, "location": str(path), "message": f"{kind} file not found: {path}"})
            return None
        try:
            data = _load_json_or_yaml(path)
            if xform is not None:
                data = xform(data)
            elif expect_dict and not isinstance(data, dict):
                raise ValueError(f"{kind} must parse to an object/mapping")
            return data
        except (OSError, ValueError, TypeError, yaml.YAMLError) as exc:
            inputs.load_errors.append({"input": kind, "location": str(path), "message": f"unreadable {kind}: {exc}"})
            return None

    inputs.plan_path = plan_path
    inputs.plan = _read_opt("plan", plan_path, expect_dict=True)
    inputs.storyboard_path = storyboard_path
    inputs.storyboard = _read_opt("storyboard", storyboard_path, expect_dict=True)
    inputs.brand_kit_path = brand_kit_path
    inputs.brand_kit = _read_opt("brand_kit", brand_kit_path, expect_dict=True)
    inputs.words_path = words_path
    inputs.words = _read_opt("words", words_path, expect_dict=False, xform=_extract_words)
    inputs.overlays_path = overlays_path
    inputs.overlays = _read_opt("overlays", overlays_path, expect_dict=False, xform=_extract_overlays)
    inputs.sfx_path = sfx_path
    inputs.sfx = _read_opt("sfx", sfx_path, expect_dict=False, xform=_extract_sfx)
    inputs.text_regions_path = text_regions_path
    inputs.text_regions = _read_opt("text_regions", text_regions_path, expect_dict=False, xform=_extract_regions)
    return inputs


def format_human_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    for cname, res in report["checks"].items():
        if res["ok"]:
            if res.get("deferred") or any(isinstance(v, dict) and v.get("deferred") for v in ((res.get("stats") or {}).get("plates") or {}).values()):
                lines.append(f"DEFERRED {cname} (enforced post-render; no pre-render descriptor exported)")
            else:
                lines.append(f"PASS {cname}")
        else:
            for f in res["failures"]:
                loc = str(f.get("location") or cname).strip()
                msg = str(f.get("message") or f"{cname} failed").strip()
                lines.append(f"FAIL {cname} [{loc}]: {msg}")
    lines.append(f"plan_gate: {'PASS' if report['ok'] else 'FAIL'} | NEXT_ACTION: {report['next_action']}")
    return "\n".join(lines)


def _file_sha256(path: Path | None) -> str | None:
    if path is None or not Path(path).is_file():
        return None
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _write_plan_stamp(stamp: Path, plan: Path | None, storyboard: Path | None) -> None:
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(json.dumps({
        "schema": "chaoscut/plan-gate-stamp/v1",
        "plan_sha256": _file_sha256(plan),
        "storyboard_sha256": _file_sha256(storyboard),
    }, indent=2) + "\n", encoding="utf-8")


def _check_plan_stamp(stamp: Path, plan: Path | None, storyboard: Path | None) -> int:
    if not stamp.is_file():
        print("plan_gate: stamp missing; plan gate is stale", file=sys.stderr)
        return 1
    data = json.loads(stamp.read_text(encoding="utf-8"))
    if data.get("plan_sha256") != _file_sha256(plan) or data.get("storyboard_sha256") != _file_sha256(storyboard):
        print("plan_gate: plan or storyboard changed since the last pass; re-run the plan gate", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pack-dir", type=Path, help="Episode pack root for auto-discovering plan-stage inputs")
    ap.add_argument("--plan", type=Path, help="plan.yaml or exported plan.json")
    ap.add_argument("--storyboard", type=Path, help="storyboard.json")
    ap.add_argument("--brand-kit", type=Path, help="brand-kit.json")
    ap.add_argument("--words", type=Path, help="caption words.json")
    ap.add_argument("--overlays", type=Path, help="sprite/overlay timeline JSON")
    ap.add_argument("--sfx", type=Path, help="SFX cue list JSON")
    ap.add_argument("--end-card-text", default=None, help="Explicit end-card text override")
    ap.add_argument("--text-regions", type=Path, help="Optional text_regions.json for caption baseline layout boxes")
    ap.add_argument("--profile", choices=("short", "generic"), default="short")
    ap.add_argument("--render-short-export", action="store_true", help="Defer caption_baseline/no_static_plate ONLY when export_overlays.ts has no layout runs or motion descriptors (enforced post-render)")
    ap.add_argument("--root", type=Path, default=ROOT, help="Repo root for font asset resolution")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--stamp", type=Path, help="Write a pass stamp with plan/storyboard hashes")
    ap.add_argument("--check-stamp", type=Path, help="Exit 1 when plan or storyboard changed since the stamp")
    a = ap.parse_args(argv)

    if a.check_stamp is not None:
        return _check_plan_stamp(a.check_stamp, a.plan, a.storyboard)
    if not any([a.pack_dir, a.plan, a.storyboard, a.brand_kit, a.words, a.overlays, a.sfx]):
        ap.print_usage(sys.stderr)
        return 2

    inputs = load_plan_inputs(
        pack_dir=a.pack_dir,
        plan_path=a.plan,
        storyboard_path=a.storyboard,
        brand_kit_path=a.brand_kit,
        words_path=a.words,
        overlays_path=a.overlays,
        sfx_path=a.sfx,
        end_card_text=a.end_card_text,
        text_regions_path=a.text_regions,
        profile=a.profile,
        allow_deferred_render_checks=a.render_short_export,
        root=a.root,
    )
    report = evaluate_plan_inputs(inputs)
    print(json.dumps(report, indent=2) if a.json else format_human_report(report))
    if a.stamp is not None and int(report["rc"]) == 0:
        _write_plan_stamp(a.stamp, a.plan, a.storyboard)
    return int(report["rc"])


if __name__ == "__main__":
    sys.exit(main())
