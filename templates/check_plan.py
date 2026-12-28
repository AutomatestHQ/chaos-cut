#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Validate a filled-in Short plan (templates/*/plan.yaml) against the house rules.

Usage: python3 templates/check_plan.py PLAN.yaml [--allow-unfilled]
Exit 0 = no errors (warnings may print), 1 = at least one error, 2 = the plan still has FILL placeholders.

Numbers are never written here: every limit is read from shared/house-standards.json. The plan holds only
episode-specific values (timings, clip ids, names). Two templates are supported (the "template" field):
retro-short/v1 and automatest-anime-short/v1. Stdlib plus PyYAML only; it never renders or publishes anything.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared/scripts"))
import build_qa_checklist as qa  # noqa: E402  (the QA checklist builder; one source for skills and features)
HOUSE = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))

REQUIRED_TOP = {
    "retro-short/v1": ["template", "skills_used", "features", "episode", "brand", "timing", "sprite", "captions", "broll", "audio", "render", "qa", "publish"],
    "automatest-anime-short/v1": ["template", "skills_used", "features", "episode", "brand", "voice", "characters", "background", "sprite", "timing", "captions", "broll", "audio", "gpu", "qa", "publish"],
}
MUSIC_SOURCES = {"self-synth", "royalty-free"}
CAPTION_RENDERERS = {"remotion", "cairo", "libass"}
SPRITE_MODES = {"movement", "pop_in_out"}
PUBLISH_STATUS = {"draft", "hold", "approved_by_owner"}


def h(path: str):
    node = HOUSE
    for part in path.split("."):
        node = node[part]
    return node


def get(d, path, default=None):
    node = d
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def walk_fill(node, prefix=""):
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            out += walk_fill(v, f"{prefix}{k}.")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += walk_fill(v, f"{prefix}{i}.")
    elif isinstance(node, str) and node.strip().startswith("FILL"):
        out.append(prefix.rstrip("."))
    return out


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def check_timing(plan: dict, r: Report) -> None:
    t = plan.get("timing") or {}
    co, sp, ec, beats = t.get("cold_open") or {}, t.get("speech") or {}, t.get("end_card") or {}, t.get("beats") or []
    total = t.get("total_s")
    if not isinstance(total, (int, float)):
        r.err("timing.total_s must be a number")
        return
    if total > h("delivery.short_max_s"):
        r.err(f"timing.total_s {total} exceeds delivery.short_max_s {h('delivery.short_max_s')}")
    if co.get("duration_s", 0) < h("cold_open.min_s"):
        r.err(f"cold open {co.get('duration_s')} s is shorter than cold_open.min_s {h('cold_open.min_s')}")
    if co.get("voice") is not False:
        r.err("cold open must have no voice (timing.cold_open.voice: false)")
    if ec.get("duration_s", 0) < h("qa_thresholds.end_card_min_s"):
        r.err(f"end card {ec.get('duration_s')} s is shorter than qa_thresholds.end_card_min_s {h('qa_thresholds.end_card_min_s')}")
    if ec.get("start_s", 0) < sp.get("last_s", math.inf):
        r.err("end card must start at or after the last spoken frame (timing.speech.last_s)")
    if ec.get("start_s", 0) + ec.get("duration_s", 0) > total + 1e-6:
        r.err("end card runs past timing.total_s")
    if sp.get("first_s", 0) < co.get("start_s", 0) + co.get("duration_s", 0) - 1e-6:
        r.err("speech starts before the cold open ends (no voice from frame 0)")
    prev = co.get("start_s", 0) + co.get("duration_s", 0)
    clips = {c.get("id"): c for c in (plan.get("broll") or {}).get("clips", [])}
    used = set()
    for b in beats:
        s, e = b.get("start_s"), b.get("end_s")
        if not isinstance(s, (int, float)) or not isinstance(e, (int, float)) or e <= s:
            r.err(f"beat {b.get('id')}: start_s/end_s invalid")
            continue
        if s + 1e-6 < prev:
            r.err(f"beat {b.get('id')} overlaps the previous beat or the cold open")
        prev = max(prev, e)
        if b.get("kind") == "speaker" and e - s > h("retention.speaker_only_max_s"):
            r.err(f"beat {b.get('id')}: speaker-only stretch {e - s:.1f} s is over retention.speaker_only_max_s {h('retention.speaker_only_max_s')}")
        if b.get("kind") == "broll":
            c = clips.get(b.get("clip"))
            used.add(b.get("clip"))
            if c is None:
                r.err(f"beat {b.get('id')}: clip {b.get('clip')} is not in broll.clips")
            elif e - s > c.get("duration_s", 0) + 1e-6:
                r.err(f"beat {b.get('id')}: beat is longer than its clip")
            if b.get("layout") != "split":
                r.err(f"beat {b.get('id')}: every B-roll beat uses the top/bottom split layout (shorts_formula.broll.layout)")
    if prev > ec.get("start_s", math.inf) + 1e-6:
        r.err("a beat runs into the end card")
    unused = set(clips) - used
    if unused:
        r.warn(f"unused B-roll clips: {sorted(unused)}")
    need = h("shorts_formula.broll.min_clips_per_38s") * total / 38.0
    if len(used) + 1e-9 < math.floor(need):
        msg = f"only {len(used)} B-roll clips in {total} s; the house formula expects about {need:.0f} (shorts_formula.broll.min_clips_per_38s)"
        if plan.get("template") == "automatest-anime-short/v1":
            # Owner decision (the owner, 2026-12-12): anime Shorts follow the full B-roll formula. No exemption.
            r.err(msg + "; anime Shorts follow the full B-roll formula (owner the owner, 2026-12-12)")
        else:
            r.warn(msg)


def check_broll(plan: dict, r: Report) -> None:
    for c in (plan.get("broll") or {}).get("clips", []):
        if c.get("duration_s", 0) > h("broll.max_clip_s") + 1e-9:
            r.err(f"B-roll clip {c.get('id')}: {c.get('duration_s')} s is over broll.max_clip_s {h('broll.max_clip_s')}")
        if c.get("muted") is not True:
            r.err(f"B-roll clip {c.get('id')}: must be muted")
        for k in ("source", "licence"):
            if not c.get(k):
                r.err(f"B-roll clip {c.get('id')}: missing {k} (licence log)")


def check_audio(plan: dict, r: Report) -> None:
    a = plan.get("audio") or {}
    m = a.get("music") or {}
    if m.get("source") not in MUSIC_SOURCES:
        r.err(f"music.source must be one of {sorted(MUSIC_SOURCES)} (royalty-free or self-synthesised only)")
    if not m.get("licence"):
        r.err("music.licence is empty (licence log)")
    lu = m.get("under_voice_lu")
    lo, hi = h("bgm.under_voice_lu_range")
    if lu is not None and not (lo <= lu <= hi):
        r.err(f"music.under_voice_lu {lu} is outside bgm.under_voice_lu_range [{lo}, {hi}] (leave null for the house value {h('bgm.under_voice_lu')})")
    for key in ("integrated_lufs", "true_peak_max_dbtp"):
        v = (a.get("loudness") or {}).get(key)
        if v is not None and v != h(f"loudness.{key}"):
            r.err(f"audio.loudness.{key} must be omitted or equal the house value {h('loudness.' + key)}")
    sfx = sorted((a.get("sfx") or []), key=lambda x: x.get("t_s", 0))
    hits = []
    for s in sfx:
        t = s.get("t_s", 0)
        if hits and (t - hits[-1]) * 1000 < h("sfx_mix.merge_within_ms"):
            continue
        hits.append(t)
    for i, t0 in enumerate(hits):
        if sum(1 for t in hits if t0 <= t < t0 + 10) > h("sfx_mix.hits_per_10s_max"):
            r.err(f"SFX density: more than sfx_mix.hits_per_10s_max hits in the 10 s from {t0:.1f} s")
            break
    for t0 in hits:
        if sum(1 for t in hits if t0 <= t < t0 + 60) > h("sfx_mix.hits_per_min_max"):
            r.err("SFX density: more than sfx_mix.hits_per_min_max hits in one minute")
            break
    last: dict[str, float] = {}
    for s in sfx:
        n, t = s.get("name"), s.get("t_s", 0)
        if n in last and t - last[n] < h("sfx_mix.same_sample_min_gap_s"):
            r.err(f"SFX '{n}' repeats within sfx_mix.same_sample_min_gap_s")
        last[n] = t


def check_sprite(plan: dict, r: Report, brand: str) -> None:
    sp = plan.get("sprite") or {}
    used = sp.get("use", sp.get("required", False))
    if brand == "retro":
        if sp.get("required") is not True or sp.get("character") != "pixel companion":
            r.err("retro: pixel companion is required (sprite.required: true, sprite.character: pixel companion)")
        used = True
    elif sp.get("character") == "pixel companion":
        r.err("pixel companion is the retro mascot; other brands use a sprite of their own presenter (brand isolation)")
    if not used:
        return
    if sp.get("mode") not in SPRITE_MODES:
        r.err(f"sprite.mode must be one of {sorted(SPRITE_MODES)} (real movement, or a clean pop in, hold and pop out)")
    if sp.get("cycle_frames") == 2 or sp.get("distinct_frames") == 2:
        r.err("sprite: a two-frame loop is banned (use real movement or a pop in/out)")
    if sp.get("mode") == "movement" and (sp.get("distinct_frames") or 0) < 3:
        r.err("sprite.mode movement needs at least 3 distinct frames")


def _norm_logo_token(s: str) -> str:
    return " ".join("".join(ch if ch.isalnum() else " " for ch in s.lower()).split())


def check_logo_authenticity(plan: dict, r: Report, registry_path: Path | None = None) -> None:
    """Reject placeholder pills, unregistered/unavailable mentioned tools, and unspoken SHAFT marks on Shorts."""
    beats = (plan.get("timing") or {}).get("beats") or plan.get("beats") or plan.get("chapters") or []
    reg_path = registry_path or (ROOT / "shared/brand-logos/registry.json")
    if not reg_path.is_file():
        waiver_entry = (plan.get("waivers") or {}).get("brand_logo_authenticity") if isinstance(plan.get("waivers"), dict) else None
        waiver_reason = waiver_entry.get("reason").strip() if isinstance(waiver_entry, dict) and isinstance(waiver_entry.get("reason"), str) else ""
        if waiver_reason:
            waive_msg = f"WAIVED check_logo_authenticity: {waiver_reason} (missing logo registry {reg_path})"
            r.warn(waive_msg)
            print(waive_msg)
        else:
            r.err(
                f"FAIL check_logo_authenticity: missing logo registry {reg_path} "
                "(restore registry or declare waivers.brand_logo_authenticity.reason in plan)"
            )
        reg = {}
    else:
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
    mentioned = reg.get("mentioned_tools") or {}
    alias_map: dict[str, str] = {}
    for tid, tinfo in mentioned.items():
        if not isinstance(tinfo, dict):
            continue
        alias_map[_norm_logo_token(str(tid))] = tid
        if tinfo.get("display_name"):
            alias_map[_norm_logo_token(str(tinfo["display_name"]))] = tid
        for alias in tinfo.get("aliases") or []:
            alias_map[_norm_logo_token(str(alias))] = tid

    is_short = plan.get("template") == "automatest-anime-short/v1" or get(plan, "episode.aspect") == "9:16"
    for b in beats:
        if not isinstance(b, dict):
            continue
        bid = b.get("id", "<unknown>")
        pills = b.get("typography_pills_only") or []
        if pills:
            opt_out = b.get("no_official_mark_exists") is True
            disallowed = []
            for p in pills:
                norm_p = _norm_logo_token(str(p))
                if norm_p in alias_map:
                    tinfo = mentioned.get(alias_map[norm_p]) or {}
                    unavail = tinfo.get("no_official_mark_exists") is True or tinfo.get("official_mark_unavailable") is True
                    if not (unavail and tinfo.get("typography_badge_allowed") is True):
                        disallowed.append(p)
                elif not opt_out:
                    disallowed.append(p)
            if disallowed:
                r.err(
                    f"beat {bid}: typography_pills_only={disallowed} is banned; use mentioned_tool_logos from "
                    "shared/brand-logos/registry.json (typography badges allowed only when registry marks official mark unavailable)"
                )
        for tid in b.get("mentioned_tool_logos") or []:
            if not mentioned:
                r.err(f"beat {bid}: cannot verify mentioned_tool_logos entry {tid!r} (missing registry {reg_path})")
            elif tid not in mentioned:
                r.err(f"beat {bid}: unregistered mentioned_tool_logos entry {tid!r}")
            else:
                tinfo = mentioned[tid]
                if isinstance(tinfo, dict) and (
                    tinfo.get("no_official_mark_exists") is True or tinfo.get("official_mark_unavailable") is True
                ):
                    r.err(
                        f"beat {bid}: mentioned_tool_logos entry {tid!r} has no official mark available in registry"
                    )
        if is_short:
            logos = [str(x).lower() for x in (b.get("logos_shown") or []) + (b.get("first_party_logos") or [])]
            spoken = str(b.get("spoken_text") or b.get("spoken_summary") or "").lower()
            if any("shaft" in x for x in logos) and "shaft" not in spoken:
                r.err(f"beat {bid}: SHAFT Engine mark blocked in 9:16 Short where unspoken")


def check_common(plan: dict, r: Report) -> None:
    cap = plan.get("captions") or {}
    if cap.get("renderer") not in CAPTION_RENDERERS:
        r.err(f"captions.renderer must be one of {sorted(CAPTION_RENDERERS)} (never fframes)")
    if cap.get("text_source") != "asr_verbatim":
        r.err("captions.text_source must be asr_verbatim (what was actually spoken)")
    if cap.get("alignment_gate") is not True:
        r.err("captions.alignment_gate must be true (alignment and symmetry are a hard rule)")
    pub = plan.get("publish") or {}
    st = pub.get("status")
    if st not in PUBLISH_STATUS:
        r.err(f"publish.status must be one of {sorted(PUBLISH_STATUS)}")
    if st == "approved_by_owner" and not pub.get("owner_approval_quote"):
        r.err("publish.status approved_by_owner needs the owner's words in publish.owner_approval_quote (nothing is published without an explicit yes)")
    check_timing(plan, r)
    check_broll(plan, r)
    check_audio(plan, r)
    check_logo_authenticity(plan, r)


def check_omg(plan: dict, r: Report) -> None:
    if get(plan, "brand.name") != "retro":
        r.err("brand.name must be retro")
    if "characters" in plan or "anime" in plan:
        r.err("anime characters are never used in retro videos")
    check_sprite(plan, r, "retro")
    check_common(plan, r)


def check_automatest(plan: dict, r: Report) -> None:
    if get(plan, "brand.name") != "Automatest":
        r.err("brand.name must be Automatest (no retro assets)")
    v = plan.get("voice") or {}
    if v.get("route") == "english-dub-chain":
        c = v.get("english_chain") or {}
        if c.get("engine") != "chatterbox-nano":
            r.err("voice.english_chain.engine must be chatterbox-nano (Turbo was rejected by ear)")
        if c.get("reference") != "c09.wav":
            r.err("voice.english_chain.reference must be the owner's c09.wav")
        if c.get("room_tone") is not True or c.get("denoise") != "deepfilternet3":
            r.err("english chain: room_tone true and denoise deepfilternet3 are part of the approved chain")
        if c.get("atten_lim_db") not in (None, h("denoise.deepfilternet_atten_lim_db")):
            r.err("english chain: atten_lim_db must be omitted or equal denoise.deepfilternet_atten_lim_db")
    elif v.get("route") == "arabic-option":
        if not get(v, "arabic.option"):
            r.err("voice.arabic.option is required for the Arabic route")
    else:
        r.err("voice.route must be english-dub-chain or arabic-option")
    if get(v, "ai_disclosure.enabled") is not True:
        r.err("voice.ai_disclosure.enabled must be true (AI-audio disclosure stays)")
    if get(v, "watermark.perth") is not True:
        r.err("voice.watermark.perth must be true (the Perth watermark stays on)")
    chars = plan.get("characters") or []
    if not chars:
        r.err("at least one anime character is required")
    for c in chars:
        if c.get("renderer") != "fframes":
            r.err(f"character {c.get('id')}: renderer must be fframes")
        if c.get("fps") != h("anime.fps"):
            r.err(f"character {c.get('id')}: fps must equal anime.fps {h('anime.fps')}")
        if c.get("lipsync") != "drawn_viseme_swap":
            r.err(f"character {c.get('id')}: lipsync must be drawn_viseme_swap (no neural lip-sync)")
        if c.get("text_in_fframes") is not False:
            r.err(f"character {c.get('id')}: text_in_fframes must be false (captions and cards never render in fframes)")
        if c.get("approved_by_owner") is not True:
            r.warn(f"character {c.get('id')}: art not yet approved by the owner (draft only; never present as final)")
    bg = plan.get("background") or {}
    if bg.get("kind") == "ambient_living" and bg.get("fps") != h("anime.living_background_fps"):
        r.err("background.fps must equal anime.living_background_fps")
    gpu = plan.get("gpu") or {}
    if gpu.get("llama_coder") not in ("off", False):   # YAML 1.1 reads an unquoted off as false
        r.err("gpu.llama_coder must be off (stopped, never restarted after GPU jobs)")
    if not gpu.get("session"):
        r.err("gpu.session is required (workstation-gpu-session) for any GPU job")
    check_sprite(plan, r, "Automatest")
    check_common(plan, r)


def check_qa_skills(plan: dict, r: Report) -> None:
    """skills_used and features must resolve, and the QA checklist must build from them (every skill declares QA or none)."""
    used, feats = plan.get("skills_used"), plan.get("features")
    if not isinstance(used, list) or not used or not all(isinstance(x, str) for x in used):
        r.err("skills_used must be a non-empty list of skill names")
        return
    if not isinstance(feats, list):
        r.err("features must be a list (use [] when there are none)")
        return
    if len(set(used)) != len(used):
        r.err("skills_used has duplicates")
    registry = qa.load_registry()
    for f in feats:
        if f not in registry:
            r.err(f"unknown QA feature {f!r} (shared/qa-features.json)")
    if r.errors:
        return
    res = qa.build(used, qa.derive_features(plan, registry), qa.load_json(qa.HOUSE_PATH), registry)
    for e in res["errors"]:
        r.err("QA checklist: " + e)
    for p in res["unregistered"]:
        r.warn(f"skill {p} is pending (not merged); its QA items are not in the checklist yet")


def validate(plan: dict) -> Report:
    r = Report()
    tpl = plan.get("template")
    if tpl not in REQUIRED_TOP:
        r.err(f"unknown template {tpl!r}; expected one of {sorted(REQUIRED_TOP)}")
        return r
    for k in REQUIRED_TOP[tpl]:
        if k not in plan:
            r.err(f"missing top-level key: {k}")
    if r.errors:
        return r
    (check_omg if tpl.startswith("retro") else check_automatest)(plan, r)
    check_qa_skills(plan, r)
    return r


def main(argv: list[str]) -> int:
    import yaml  # PyYAML (pinned in requirements-lock.txt)

    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1:
        print(__doc__)
        return 1
    plan = yaml.safe_load(Path(args[0]).read_text(encoding="utf-8"))
    fills = walk_fill(plan)
    if fills and "--allow-unfilled" not in argv:
        print(f"INCOMPLETE: {len(fills)} FILL placeholders left, first: {fills[:5]}")
        return 2
    r = validate(plan)
    for w in r.warnings:
        print("WARN ", w)
    for e in r.errors:
        print("ERROR", e)
    print("plan: " + ("FAIL" if r.errors else "ok") + f" ({len(r.errors)} errors, {len(r.warnings)} warnings)")
    return 1 if r.errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
