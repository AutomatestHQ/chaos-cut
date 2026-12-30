#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Episode pack contract validator & missing-input generator (generate or fail closed)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILL_DIR = Path(__file__).resolve().parents[1]
CONTRACT_YAML = SKILL_DIR / "required-inputs.yaml"
SCHEMA_JSON = REPO_ROOT / "shared/schemas/episode_pack_contract.v1.schema.json"
STAGE_GATES_JSON = REPO_ROOT / "shared/stage-gates/vertical-short.stage-gates.json"
REQUIRED_LIFECYCLE_STAGES = ("ingest", "aroll", "captions", "matte", "compose", "packaging", "render")
EPISODE_LIFECYCLE_ORDER = ("ingest", "pre-render", "qa", "pre-delivery", "publish")
VALID_GATE_STATUSES = ("existing", "planned", "pending-merge")
VALID_RISK_SEVERITIES = ("blocker", "major")
def _contract_item_paths(item_id: str, fallback: list[str]) -> list[str]:
    """Derive path + alt_paths for item_id from CONTRACT_YAML (falling back only if missing)."""
    try:
        raw = yaml.safe_load(CONTRACT_YAML.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return list(fallback)
    stages = raw.get("stages") if isinstance(raw, dict) else None
    if isinstance(stages, dict):
        for items in stages.values():
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict) and str(item.get("id") or "") == item_id:
                    out: list[str] = []
                    p = item.get("path")
                    if isinstance(p, str) and p.strip():
                        out.append(p.strip())
                    for ap in item.get("alt_paths") or []:
                        if isinstance(ap, str) and ap.strip() and ap.strip() not in out:
                            out.append(ap.strip())
                    if out:
                        return out
    return list(fallback)


WORDS_ALT_PATHS = _contract_item_paths(
    "words_json",
    [
        "words.json",
        "captions/words.json",
        "plan/words.json",
        "remotion/public/words.json",
        "data/words.json",
        "remotion/public/data/words.json",
    ],
)
LICENCES_ALT_PATHS = _contract_item_paths(
    "bgm_and_licences",
    [
        "licences.md",
        "plan/licences.md",
        "docs/licences.md",
        "notes/licences.md",
        "pack/notes/licences.md",
        "output/licences.md",
        "output/delivery_staging/licences.md",
    ],
)
PUBLISH_MANIFEST_ALT_PATHS = _contract_item_paths(
    "publish_manifest",
    [
        "data/publish_manifest.json",
        "publish_manifest.json",
    ],
)
PUBLISH_GATE_REPORT_ALT_PATHS = _contract_item_paths(
    "gate_reports",
    [
        "publish_gate_report.json",
        "qa/publish_gate_report.json",
        "delivery/publish_gate_report.json",
        "qa/publish_gate/publish_gate_report.json",
        "output/publish_gate_report.json",
        "output/delivery_staging/publish_gate_report.json",
        "work/triage/publish_gate/publish_gate_report.json",
    ],
)
RETRO_ALT_PATHS = [
    "retro.yaml",
    "notes/retro.yaml",
    "retro/retro.yaml",
]
DEFAULT_REGISTRY = REPO_ROOT / "shared/brand-logos/registry.json"
BRAND_KIT_TEMPLATES = {
    "retro": REPO_ROOT / "skills/brand-kit-manifest/templates/brand-kit.retro.example.json",
    "automatest": REPO_ROOT / "skills/brand-kit-manifest/templates/brand-kit.automatest.example.json",
}
import sys as _sys
if str(REPO_ROOT / "shared/scripts") not in _sys.path:
    _sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
import brand_overlay_paths  # noqa: E402  (brand templates may live in a private overlay)
PLAN_TEMPLATE_EXAMPLES = (
    brand_overlay_paths.legacy_path("templates/omg-short/plan.example.yaml", REPO_ROOT),
    REPO_ROOT / "templates/automatest-anime-short/plan.example.yaml",
)


for _p in (REPO_ROOT / "shared/scripts", REPO_ROOT / "skills/video-qa-gate/scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import house_standards  # noqa: E402
import sprite_motion_check  # noqa: E402


def _norm(token: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", token.lower()))


def _waiver_reason(plan: dict[str, Any] | None, check_id: str) -> str | None:
    if not isinstance(plan, dict):
        return None
    waivers = plan.get("waivers")
    if not isinstance(waivers, dict):
        return None
    entry = waivers.get(check_id)
    if not isinstance(entry, dict):
        return None
    reason = entry.get("reason")
    return reason.strip() if isinstance(reason, str) and reason.strip() else None


def _find_first(pack_dir: Path, rel_paths: list[str]) -> Path | None:
    roots = [pack_dir]
    if pack_dir.name == "pack" and pack_dir.parent.is_dir():
        roots.append(pack_dir.parent)  # run-root layout: pack/ next to output/, renders/, work/
    for root in roots:
      for rel in rel_paths:
        if "*" in rel:
            hits = sorted(h for h in root.glob(rel) if h.exists())
            if hits:
                if rel.endswith(".preflight"):
                    # Prefer the newest preflight dir that recorded its report (older versions may predate it).
                    withrep = [h for h in hits if h.is_dir() and (h / "preflight_report.json").is_file()]
                    pool = withrep or hits
                    return max(pool, key=lambda h: h.stat().st_mtime)
                return hits[0]
        else:
            cand = root / rel
            if cand.exists():
                return cand
    return None


def _measure_speech_end_s(pack_dir: Path, explicit_s: float | None = None, plan: dict[str, Any] | None = None) -> float | None:
    if explicit_s is not None:
        if isinstance(explicit_s, bool) or not isinstance(explicit_s, (int, float)):
            return None
        val_f = float(explicit_s)
        return val_f if math.isfinite(val_f) and val_f >= 0.0 else None
    cands = list(WORDS_ALT_PATHS)
    caps = (plan or {}).get("captions") if isinstance((plan or {}).get("captions"), dict) else {}
    wj = caps.get("words_json")
    if isinstance(wj, str) and wj.strip():
        cands.insert(0, wj.strip())
    wp = _find_first(pack_dir, cands)
    if not wp or not wp.is_file():
        return None
    try:
        data = json.loads(wp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    words = data.get("words") if isinstance(data, dict) else data
    if not isinstance(words, list):
        return None
    ends: list[float] = []
    for w in words:
        if isinstance(w, dict):
            val = w.get("end") if w.get("end") is not None else w.get("end_s")
            if val is None:
                continue
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                return None
            fv = float(val)
            if not math.isfinite(fv) or fv < 0.0:
                return None
            ends.append(fv)
    return max(ends) if ends else None


def _load_template_timing_defaults() -> list[dict[str, float]]:
    out: list[dict[str, float]] = []
    for tp in PLAN_TEMPLATE_EXAMPLES:
        if not tp.is_file():
            continue
        try:
            d = yaml.safe_load(tp.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        t = d.get("timing") if isinstance(d, dict) else None
        if not isinstance(t, dict):
            continue
        row: dict[str, float] = {}
        if isinstance(t.get("total_s"), (int, float)):
            row["total_s"] = float(t["total_s"])
        ec = t.get("end_card")
        if isinstance(ec, dict) and isinstance(ec.get("start_s"), (int, float)):
            row["end_card_start_s"] = float(ec["start_s"])
        sp = t.get("speech")
        if isinstance(sp, dict) and isinstance(sp.get("last_s"), (int, float)):
            row["speech_last_s"] = float(sp["last_s"])
        if row:
            out.append(row)
    return out


def generate_missing_inputs(
    pack_dir: Path,
    *,
    brand: str | None = None,
    measured_speech_s: float | None = None,
) -> tuple[list[str], list[str]]:
    """Generate missing plan/plan.yaml and remotion/public/brand/brand-kit.json when source data exists.

    Returns (generated_paths, generation_errors).
    """
    generated: list[str] = []
    errors: list[str] = []

    plan_path = pack_dir / "plan/plan.yaml"
    plan_data: dict[str, Any] | None = None
    if plan_path.is_file():
        try:
            plan_data = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            plan_data = None

    resolved_brand = (brand or "").strip().lower()
    if not resolved_brand and isinstance(plan_data, dict):
        b = plan_data.get("brand")
        if isinstance(b, dict):
            resolved_brand = str(b.get("name") or b.get("id") or "").strip().lower()
        elif isinstance(b, str):
            resolved_brand = b.strip().lower()

    # 1. Generate missing plan/plan.yaml only from real episode metadata + measured speech
    if not plan_path.is_file():
        meta_path = _find_first(pack_dir, ["episode.json", "manifest.json", "plan/episode.json"])
        speech_s = _measure_speech_end_s(pack_dir, measured_speech_s)
        missing_src: list[str] = []
        if not meta_path:
            missing_src.append("episode.json (or manifest.json)")
        if speech_s is None:
            missing_src.append("words.json (or --measured-speech-s)")
        if missing_src:
            errors.append(
                f"cannot generate plan/plan.yaml: missing source inputs: {', '.join(missing_src)}"
            )
        else:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            bname = resolved_brand or str(meta.get("brand") or "").strip().lower()
            if not bname:
                errors.append("cannot generate plan/plan.yaml: brand not specified in metadata or --brand")
            else:
                resolved_brand = bname
                end_card_dur = float(house_standards.get("qa_thresholds.end_card_min_s"))
                end_card_start = round(speech_s + 0.15, 3)
                total_s = round(end_card_start + end_card_dur, 3)
                plan_data = {
                    "episode": {
                        "id": str(meta.get("id") or pack_dir.name),
                        "title": str(meta.get("title") or pack_dir.name),
                        "game": meta.get("game"),
                    },
                    "brand": {"name": bname},
                    "skills_used": list(meta.get("skills_used") or ["iterative-production-loop", "episode-pack-contract"]),
                    "features": dict(meta.get("features") or {"has_presenter": True, "has_bgm": True}),
                    "games": list(meta.get("games") or ([] if not meta.get("game") else [meta["game"]])),
                    "timing": {
                        "speech": {"first_s": 0.0, "last_s": round(speech_s, 3)},
                        "end_card": {"start_s": end_card_start, "duration_s": end_card_dur},
                        "total_s": total_s,
                    },
                }
                plan_path.parent.mkdir(parents=True, exist_ok=True)
                plan_path.write_text(yaml.safe_dump(plan_data, sort_keys=False), encoding="utf-8")
                generated.append("plan/plan.yaml")

    # 2. Generate missing remotion/public/brand/brand-kit.json from pack manifest or brand template
    kit_dst = pack_dir / "remotion/public/brand/brand-kit.json"
    if not kit_dst.is_file():
        src_json = _find_first(pack_dir, ["brand/brand-kit.json", "brand-kit.json"])
        src_yaml = _find_first(pack_dir, ["brand/brand-kit.yaml", "brand-kit.yaml"])
        tpl = BRAND_KIT_TEMPLATES.get(resolved_brand)
        if src_json and src_json.is_file():
            kit_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_json, kit_dst)
            generated.append("remotion/public/brand/brand-kit.json")
        elif src_yaml and src_yaml.is_file():
            kit_obj = yaml.safe_load(src_yaml.read_text(encoding="utf-8"))
            kit_dst.parent.mkdir(parents=True, exist_ok=True)
            kit_dst.write_text(json.dumps(kit_obj, indent=2) + "\n", encoding="utf-8")
            generated.append("remotion/public/brand/brand-kit.json")
        elif tpl and tpl.is_file():
            kit_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tpl, kit_dst)
            generated.append("remotion/public/brand/brand-kit.json")
        else:
            errors.append(
                "cannot generate remotion/public/brand/brand-kit.json: "
                "missing brand/brand-kit.{json,yaml} and unknown brand template"
            )

    return generated, errors


def check_template_default_timings(
    plan: dict[str, Any],
    pack_dir: Path,
    *,
    measured_speech_s: float | None = None,
    extra_template_defaults: list[dict[str, float]] | None = None,
) -> tuple[list[str], list[str]]:
    """Flag plan.yaml timings copied from a template default that disagree with measured media."""
    fails: list[str] = []
    waived: list[str] = []
    timing = plan.get("timing")
    if not isinstance(timing, dict):
        return ["plan.timing missing or not a mapping"], waived

    raw_text = yaml.safe_dump(plan, sort_keys=False)
    if re.search(r"\bFILL\b", raw_text):
        fails.append("plan.yaml still contains FILL placeholder(s)")

    speech_s = _measure_speech_end_s(pack_dir, measured_speech_s, plan=plan)
    if speech_s is None:
        cands = list(WORDS_ALT_PATHS)
        caps = plan.get("captions") if isinstance(plan.get("captions"), dict) else {}
        wj = caps.get("words_json")
        if isinstance(wj, str) and wj.strip():
            cands.insert(0, wj.strip())
        wp = _find_first(pack_dir, cands)
        if measured_speech_s is None and wp is not None:
            fails.append(f"{wp.name} exists but no word end times could be read (corrupt or empty); template-timing check cannot run")
        return fails, waived

    total_s = timing.get("total_s")
    ec = timing.get("end_card") if isinstance(timing.get("end_card"), dict) else {}
    ec_start = ec.get("start_s")

    defaults = _load_template_timing_defaults() + list(extra_template_defaults or [])
    for tpl in defaults:
        t_tot = tpl.get("total_s")
        t_ec = tpl.get("end_card_start_s")
        t_sp = tpl.get("speech_last_s")
        if isinstance(total_s, (int, float)) and t_tot is not None and abs(float(total_s) - t_tot) <= 0.02:
            if t_sp is not None and abs(speech_s - t_sp) > 0.25:
                fails.append(
                    f"template_default_timing: timing.total_s={total_s} equals template default "
                    f"({t_tot}) while measured speech ends at {speech_s:.3f}s (template {t_sp}s)"
                )
        if isinstance(ec_start, (int, float)) and t_ec is not None and abs(float(ec_start) - t_ec) <= 0.02:
            if abs(float(ec_start) - speech_s) > 0.35 or float(ec_start) < speech_s - 0.1:
                fails.append(
                    f"template_default_timing: timing.end_card.start_s={ec_start} equals template default "
                    f"({t_ec}) while measured speech ends at {speech_s:.3f}s"
                )

    if isinstance(ec_start, (int, float)) and float(ec_start) < speech_s - 0.1:
        fails.append(
            f"timing_mismatch: timing.end_card.start_s={ec_start} starts before measured speech ends ({speech_s:.3f}s)"
        )
    if isinstance(total_s, (int, float)) and float(total_s) < speech_s:
        fails.append(
            f"timing_mismatch: timing.total_s={total_s} is shorter than measured speech ({speech_s:.3f}s)"
        )

    if fails:
        w = _waiver_reason(plan, "template_default_timing")
        if w:
            return [], [f"WAIVED template_default_timing: {w}"]
    return fails, waived


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_REGISTRY_GAME_FIELDS = ("display_name", "file", "source_url", "author", "licence", "sha256")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _registry_logo_path(registry_path: Path, rel: str) -> Path | None:
    raw = Path(str(rel).strip())
    cand = raw if raw.is_absolute() else registry_path.parent / raw
    if not raw.is_absolute() and not cand.is_file():
        import brand_overlay_paths
        cand = brand_overlay_paths.registry_logo_path(registry_path, str(raw))
    if cand.is_file() and cand.stat().st_size > 0:
        return cand
    return None


def _registry_game_problems(entry: Any, registry_path: Path, name: str) -> list[str]:
    if not isinstance(entry, dict):
        return [f"game_logo_registry: '{name}' registry entry is not a mapping"]
    missing = [k for k in _REGISTRY_GAME_FIELDS if not str(entry.get(k) or "").strip()]
    if entry.get("verified") is not True:
        missing.append("verified")
    sha = str(entry.get("sha256") or "").strip().lower()
    if sha and not _SHA256_RE.match(sha) and "sha256" not in missing:
        missing.append("sha256")
    if missing:
        return [
            f"game_logo_registry: '{name}' registry entry missing verified official fields: {', '.join(missing)}"
        ]
    logo = _registry_logo_path(registry_path, str(entry.get("file")))
    if logo is None:
        return [f"game_logo_registry: official logo file missing or empty for '{name}': {entry.get('file')}"]
    got = _sha256_file(logo)
    if got != sha:
        return [f"game_logo_registry: SHA-256 mismatch for '{name}': got {got}, expected {sha}"]
    if entry.get("is_publisher_or_platform") or str(entry.get("role") or "").strip().lower() in ("publisher", "platform"):
        return [f"game_logo_authenticity: '{name}' registry entry is a publisher/platform logo; the game's own title logo is required"]
    return []


def check_game_logo_registry_and_provenance(
    plan: dict[str, Any],
    pack_dir: Path,
    *,
    registry_path: Path = DEFAULT_REGISTRY,
) -> tuple[list[str], list[str]]:
    """Verify every game named in plan has a verified registry logo, or an explicit no-logo rule."""
    fails: list[str] = []
    waived: list[str] = []

    raw_games: list[Any] = []
    if isinstance(plan.get("games"), list):
        raw_games.extend(plan["games"])
    ep = plan.get("episode")
    if isinstance(ep, dict) and ep.get("game"):
        raw_games.append(ep["game"])
    intro = plan.get("intro")
    if isinstance(intro, dict) and intro.get("game_logo"):
        raw_games.append(intro["game_logo"])

    if not raw_games:
        return fails, waived

    if not registry_path.is_file():
        w = _waiver_reason(plan, "game_logo_registry")
        if w:
            return [], [f"WAIVED game_logo_registry: {w}"]
        return [f"game_logo_registry: missing registry {registry_path}"], waived

    reg = json.loads(registry_path.read_text(encoding="utf-8"))
    reg_games = reg.get("games") if isinstance(reg.get("games"), dict) else {}
    reg_first = reg.get("first_party_brands") if isinstance(reg.get("first_party_brands"), dict) else {}
    known_games = {_norm(k): k for k in reg_games}
    for k, v in reg_games.items():
        if isinstance(v, dict):
            if v.get("display_name"):
                known_games[_norm(str(v["display_name"]))] = k
            for al in v.get("aliases") or []:
                known_games[_norm(str(al))] = k
    known_first = {_norm(k): k for k in reg_first}

    seen: set[str] = set()
    for item in raw_games:
        if isinstance(item, str):
            name, info = item, {}
        elif isinstance(item, dict):
            name = str(item.get("id") or item.get("slug") or item.get("name") or "").strip()
            info = item
        else:
            continue
        if not name:
            continue
        slug = _norm(name)
        if slug in seen:
            continue
        seen.add(slug)

        # Allow explicit first-party channel logo (e.g. retro for non-game Backlog episodes)
        if info.get("use_channel_logo") and slug in known_first:
            continue

        role = str(info.get("role") or "").strip().lower()
        if info.get("is_publisher_or_platform") or role in ("publisher", "platform"):
            fails.append(
                f"game_logo_authenticity: '{name}' uses a publisher/platform logo; the game's own title logo is required"
            )

        logo_rel = info.get("logo_file") or info.get("title_logo")
        found_logo = None
        if logo_rel:
            lp = pack_dir / str(logo_rel)
            if lp.is_file() and lp.stat().st_size > 0:
                found_logo = lp
        else:
            found_logo = _find_first(
                pack_dir,
                [
                    f"brand/game-logo/{slug}.*",
                    f"brand/game-logo/*{slug}*",
                    f"remotion/public/brand/{slug}.*",
                ],
            )

        # Explicit no-logo rule: no official press-kit file, and no stand-in in the pack.
        if info.get("no_official_logo") is True:
            reason = str(info.get("no_official_logo_reason") or "").strip()
            if not reason:
                fails.append(
                    f"game_logo_registry: '{name}' sets no_official_logo without no_official_logo_reason"
                )
            if found_logo is not None or logo_rel:
                fails.append(
                    f"game_logo_file: '{name}' declares no official logo but the pack still supplies a logo file"
                )
            continue

        entry = None
        if slug not in known_games:
            fails.append(
                f"game_logo_registry: episode game '{name}' (slug '{slug}') has no entry in "
                f"{registry_path.name} (games); register official game title logo and provenance, "
                f"or set no_official_logo with a reason when no official file exists"
            )
        else:
            entry = reg_games.get(known_games[slug])
            fails.extend(_registry_game_problems(entry, registry_path, name))

        if logo_rel and found_logo is None:
            fails.append(f"game_logo_file: missing or empty game title logo for '{name}': {logo_rel}")
        elif found_logo is None:
            fails.append(
                f"game_logo_file: pack must supply the game's own title logo for '{name}' "
                f"(set games[].logo_file or place under brand/game-logo/{slug}.png)"
            )

        prov = info.get("provenance") if isinstance(info.get("provenance"), dict) else {}
        missing_prov = []
        source_url = str(prov.get("source_url") or prov.get("source") or "").strip()
        author = str(prov.get("author") or prov.get("creator") or "").strip()
        licence = str(prov.get("licence") or prov.get("license") or "").strip()
        sha = str(prov.get("sha256") or "").strip().lower()
        if not source_url:
            missing_prov.append("source_url")
        if not author:
            missing_prov.append("author")
        if not licence:
            missing_prov.append("licence")
        if not sha:
            missing_prov.append("sha256")
        elif not _SHA256_RE.match(sha):
            missing_prov.append("sha256")
        if missing_prov:
            fails.append(
                f"game_logo_provenance: '{name}' missing provenance fields: {', '.join(missing_prov)}"
            )
        elif found_logo is not None:
            got = _sha256_file(found_logo)
            if got != sha:
                fails.append(
                    f"game_logo_provenance: '{name}' SHA-256 mismatch for {found_logo.name}: got {got}, expected {sha}"
                )
            if isinstance(entry, dict):
                reg_sha = str(entry.get("sha256") or "").strip().lower()
                if reg_sha and got != reg_sha:
                    fails.append(
                        f"game_logo_provenance: '{name}' pack logo does not match the verified registry file"
                    )

    if fails:
        w = _waiver_reason(plan, "game_logo_registry")
        if w:
            return [], [f"WAIVED game_logo_registry: {w}"]
    return fails, waived


def _pose_family(frame_name: str) -> str:
    stem = Path(frame_name).stem.lower()
    # Strip trailing numeric/frame indices like _01, -f2, _frame3, 01
    stem = re.sub(r"([_-]?(?:f|frame)?\d+)$", "", stem).strip("_-")
    parts = [p for p in re.split(r"[_-]+", stem) if p]
    while len(parts) > 1 and parts[0].isdigit():
        parts.pop(0)  # leading frame index: 01_idle_calm -> idle
    return parts[0] if parts else stem


def _sprite_palette_declared(plan: dict[str, Any], pack_dir: Path) -> bool:
    """True when the plan or brand kit declares a sprite palette / quantization (then the colour cap is enforced)."""
    sp = plan.get("sprite") if isinstance(plan.get("sprite"), dict) else {}
    for k in ("palette", "palette_max", "palette_max_colors", "quantize", "quantized", "palette_quantized"):
        v = sp.get(k)
        if v not in (None, False, "", [], {}):
            return True
    for rel in ("remotion/public/brand/brand-kit.json", "brand/brand-kit.json"):
        kp = pack_dir / rel
        if kp.is_file():
            try:
                kit = json.loads(kp.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(kit, dict):
                for k in ("sprite_palette", "sprite"):
                    v = kit.get(k)
                    if isinstance(v, dict) and any(x in v for x in ("palette", "palette_max", "palette_max_colors", "quantize")):
                        return True
                    if k == "sprite_palette" and v:
                        return True
    return False


def check_sprite_pack_spec(
    plan: dict[str, Any],
    pack_dir: Path,
    warnings: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Validate sprite frames at pack build: palette, binary alpha, holes, 1 island, baseline, related poses."""
    fails: list[str] = []
    waived: list[str] = []

    sprite_cfg = plan.get("sprite") if isinstance(plan.get("sprite"), dict) else {}
    if sprite_cfg.get("required") is False and not sprite_cfg.get("frames") and not sprite_cfg.get("cycles"):
        return fails, waived

    png_groups: list[tuple[str, list[Path]]] = []
    declared_cycles = (isinstance(sprite_cfg.get("cycles"), dict) and bool(sprite_cfg.get("cycles"))) or (isinstance(sprite_cfg.get("frames"), list) and bool(sprite_cfg.get("frames")))
    if isinstance(sprite_cfg.get("cycles"), dict):
        for cname, files in sprite_cfg["cycles"].items():
            if isinstance(files, list) and files:
                png_groups.append((str(cname), [pack_dir / str(f) for f in files]))
    elif isinstance(sprite_cfg.get("frames"), list) and sprite_cfg["frames"]:
        png_groups.append(("default", [pack_dir / str(f) for f in sprite_cfg["frames"]]))
    else:
        sprite_dirs = [pack_dir / "remotion/public/sprites", pack_dir / "sprites", pack_dir / "assets/sprites",
                       pack_dir / "pack/remotion/public/sprites", pack_dir / "pack/assets/sprites"]
        for cand_dir in sprite_dirs:
            if not cand_dir.is_dir():
                continue
            subs = sorted(d for d in cand_dir.glob("**/frames") if d.is_dir() and list(d.glob("*.png")))
            if not list(cand_dir.glob("*.png")) and subs:
                for d in subs:
                    png_groups.append((d.parent.name, sorted(d.glob("*.png"))))
            else:
                pngs = sorted(cand_dir.glob("*.png"))
                if pngs:
                    png_groups.append((cand_dir.name, pngs))
            if png_groups:
                break

    if not png_groups:
        if sprite_cfg.get("required"):
            w = _waiver_reason(plan, "sprite_pack_spec")
            if w:
                return [], [f"WAIVED sprite_pack_spec: {w}"]
            return ["sprite_pack_spec: sprite.required=true but no sprite PNG frames found in pack"], waived
        return fails, waived

    for gname, paths in png_groups:
        missing = [str(p) for p in paths if not p.is_file()]
        if missing:
            fails.append(f"sprite_pack_spec ({gname}): missing frame file(s): {', '.join(missing[:4])}")
            continue
            # Palette cap: enforced when the plan/brand kit declares a sprite palette or quantization; otherwise reported as WARN with colour counts.
        sprite_kw: dict[str, Any] = {}
        palette_declared = _sprite_palette_declared(plan, pack_dir)
        if "prop" in gname.lower() and not declared_cycles:
            ab = []  # auto-discovered prop/story-icon sets are not character cutouts (interior holes by design)
            if warnings is not None:
                warnings.append(f"SKIP sprite_pack_spec ({gname}): auto-discovered prop/story-icon set, character cutout hygiene not applied ({len(paths)} frames)")
        elif declared_cycles:
            try:
                ab, _an = sprite_motion_check.check_sprite_assets([str(p) for p in paths], **sprite_kw)
            except Exception as exc:
                ab = [f"sprite asset unreadable ({type(exc).__name__}: {exc})"]
        else:
            # Auto-discovered folder may be a pose library: per-frame hygiene only, no pair/baseline coherence.
            ab = []
            for p in paths:
                try:
                    one, _ = sprite_motion_check.check_sprite_assets([str(p)], **sprite_kw)
                except Exception as exc:
                    one = [f"sprite asset {p.name}: unreadable ({type(exc).__name__}: {exc})"]
                ab.extend(one)
        if not ("prop" in gname.lower() and not declared_cycles):
            try:
                from PIL import Image
                import numpy as np
            except ImportError as exc:
                ab.append(f"sprite_pack_spec binary alpha check unavailable (missing PIL/numpy): {exc}")
            else:
                for p in paths:
                    try:
                        with Image.open(p) as im:
                            a = np.asarray(im.convert("RGBA"), dtype=np.uint8)[..., 3]
                    except Exception as exc:
                        ab.append(f"sprite asset {p.name}: unreadable image ({type(exc).__name__}: {exc})")
                        continue
                    semi = int(((a > 0) & (a < 255)).sum())
                    if semi > 0:
                        ab.append(f"sprite asset {p.name}: {semi} non-binary semi-transparent alpha px (0 < alpha < 255)")
        for err in ab:
            if "unique RGB colors" in err and not palette_declared:
                if warnings is not None:
                    msg = err if err.startswith("WARN ") else f"WARN sprite_pack_spec ({gname}): {err}; palette quantization not declared, reported only"
                    warnings.append(msg)
                continue
            fails.append(f"sprite_pack_spec ({gname}): {err}")
        # Pose-relatedness check for animated cycles (>= 2 frames)
        # Relatedness applies to frames/cycles the plan declares; an auto-discovered folder may be a prop/story-icon set.
        if len(paths) >= 2 and declared_cycles:
            pose_map = sprite_cfg.get("pose_families") if isinstance(sprite_cfg.get("pose_families"), dict) else {}
            families = {
                str(pose_map.get(p.name) or pose_map.get(p.stem) or _pose_family(p.name)).strip().lower()
                for p in paths
            }
            families.discard("")
            if len(families) > 1:
                fails.append(
                    f"sprite_pack_spec ({gname}): animated cycle mixes unrelated pose families {sorted(families)} "
                    "(animated cycles may use only related poses)"
                )

    if fails:
        w = _waiver_reason(plan, "sprite_pack_spec")
        if w:
            return [], [f"WAIVED sprite_pack_spec: {w}"]
    return fails, waived


def check_broll_licences_and_publisher_policy(
    plan: dict[str, Any],
    pack_dir: Path,
) -> tuple[list[str], list[str]]:
    """Verify every B-roll clip (including reuse) is logged in licences.md and publisher policy has official source_url."""
    fails: list[str] = []
    waived: list[str] = []
    clips: list[str] = []
    aliases: dict[str, list[str]] = {}
    nested = (plan.get("broll") or {}).get("clips") if isinstance(plan.get("broll"), dict) else None
    for c in list(plan.get("broll_clips") or []) + list(nested or []):
        cid = c.get("id") or c.get("file") if isinstance(c, dict) else c
        if isinstance(cid, str) and cid.strip():
            clips.append(cid.strip())
            if isinstance(c, dict):
                al = []
                for k in ("file", "path", "filename", "source", "source_url", "url"):
                    v = c.get(k)
                    if isinstance(v, str) and v.strip():
                        vs = v.strip()
                        al.append(vs)
                        if "/" in vs:
                            al.append(vs.rstrip("/").rsplit("/", 1)[-1])
                        m_yt = re.search(r"[?&]v=([A-Za-z0-9_-]{11})", vs)
                        if m_yt:
                            al.append(m_yt.group(1))
                aliases[cid.strip()] = al
    for beat in ((plan.get("timing") or {}).get("beats") or []):
        if isinstance(beat, dict) and isinstance(beat.get("clip"), str) and beat["clip"].strip():
            clips.append(beat["clip"].strip())
    if clips:
        lic = _find_first(pack_dir, ["licences.md", "plan/licences.md", "docs/licences.md", "notes/licences.md", "output/licences.md", "output/delivery_staging/licences.md"])
        lic_txt = lic.read_text(encoding="utf-8", errors="ignore").lower() if lic and lic.is_file() else ""
        missing_clips = sorted({c for c in clips if c.lower() not in lic_txt and not any(len(a) >= 4 and a.lower() in lic_txt for a in aliases.get(c, []))})
        if missing_clips:
            w = _waiver_reason(plan, "broll_licences")
            if w:
                waived.append(f"WAIVED broll_licences: {w}")
            else:
                fails.append(f"broll_licences: licences.md missing entries for B-roll clip(s): {missing_clips}")

    pub_policy = plan.get("publisher_policy")
    games = plan.get("games") if isinstance(plan.get("games"), list) else []
    publishers = [g.get("publisher") for g in games if isinstance(g, dict) and g.get("publisher")]
    if publishers:
        rows = pub_policy if isinstance(pub_policy, list) else ([pub_policy] if isinstance(pub_policy, dict) else [])
        by_pub = {_norm(str(r.get("publisher") or "")): r for r in rows if isinstance(r, dict)}
        for pub in publishers:
            row = by_pub.get(_norm(str(pub)))
            url = str((row or {}).get("source_url") or "").strip()
            if not row or not url.startswith(("http://", "https://")):
                w = _waiver_reason(plan, "publisher_policy")
                if w:
                    waived.append(f"WAIVED publisher_policy: {w}")
                else:
                    fails.append(f"publisher_policy: missing policy row with official source_url for publisher '{pub}'")
    return fails, waived


_LICENCE_FORBIDDEN_RE = re.compile(
    r"(?i)(?:"
    r"cc[\s_-]*by[\s_-]*nc|cc[\s_-]*by[\s_-]*nd|"
    r"non[- ]?commercial|noncommercial|"
    r"\b(?:a?gpl|lgpl)(?:v?\d+(?:\.\d+)*)?(?:[-_a-z0-9.]*)?\b|"
    r"\bmixkit\b|\barphic\b|\bclawd\b|\bcommunity\b|"
    r"\bproprietary\b|\ball[- ]?rights[- ]?reserved\b|\bresearch[- ]?only\b|"
    r"\bdinov3\b|\bdino\s+license\b|\bfish[- ]?audio\b|\bprosperity\b|"
    r"\bunverified\b|\btbd\b|\btodo\b|\bfixme\b"
    r")"
)
_TRIVIAL_STUBS = frozenset({"ok", "n/a", "na", "none", "yes", "no", "pass", "done", "stub", "placeholder"})


def _is_meaningful_licence_entry(line: str) -> bool:
    body = re.sub(r"^[-*+]\s*", "", line).strip()
    if body.lower() in _TRIVIAL_STUBS:
        return False
    if ":" in body or "|" in body:
        sep = "|" if "|" in body else ":"
        parts = [p.strip() for p in body.split(sep) if p.strip()]
        if len(parts) >= 2 and all(p.lower() not in _TRIVIAL_STUBS for p in parts[:2]):
            return True
    words = re.findall(r"[A-Za-z0-9]{2,}", body)
    return len(words) >= 2 and not all(w.lower() in _TRIVIAL_STUBS for w in words)


def _content_problem(iid: str, found: Path) -> str | None:
    """Preflight dirs/reports must record a passing run; gate reports must be non-empty JSON objects; licences.md must hold clean provenance entries."""
    if iid == "bgm_and_licences":
        try:
            raw = found.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return f"licences.md unreadable: {exc}"
        if not raw.strip():
            return "licences.md is empty"
        import verify_models as _vm
        stripped = re.sub(r"<!--.*?-->", "", raw, flags=re.DOTALL)
        entries = []
        for ln in stripped.splitlines():
            s = ln.strip()
            if not s or s.startswith("#") or re.fullmatch(r"[-*_=|\s:]+", s):
                continue
            entries.append(s)
        if not entries or not any(_is_meaningful_licence_entry(e) for e in entries):
            return "licences.md contains no meaningful provenance entries (headings/empty/stub only)"
        for ln in entries:
            norm_ln = _vm.normalize_spdx(ln)
            m = _LICENCE_FORBIDDEN_RE.search(norm_ln)
            if m:
                return f"licences.md contains forbidden or unverified marker: {m.group(0)!r}"
        return None
    if iid == "preflight_report":
        if found.is_dir():
            reps = sorted(x for x in found.glob("*.json") if "report" in x.name or "result" in x.name or "summary" in x.name)
            if not reps:
                return "no preflight report recorded (expected preflight_report.json with ok=true)"
            for rp in reps:
                try:
                    rd = json.loads(rp.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return f"{rp.name} unreadable"
                if not isinstance(rd, dict) or rd.get("ok") is not True:
                    return f"{rp.name} does not record ok=true"
        else:
            reps = [found]
        for rp in reps:
            try:
                dd = json.loads(rp.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return f"{rp.name} unreadable"
            if not isinstance(dd, dict):
                if found.is_dir():
                    continue
                return f"{rp.name} is not a JSON object"
            if dd.get("non_deliverable") is True or dd.get("skipped") is True:
                return f"{rp.name} is non-deliverable/skipped"
            if not found.is_dir() and dd.get("ok") is not True:
                return f"{rp.name} does not record ok=true"
            if "ok" in dd and dd.get("ok") is not True:
                return f"{rp.name} ok is not true"
        return None
    if iid == "inherited_open_items":
        try:
            dd = json.loads(found.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "inherited_open_items file unreadable"
        if not isinstance(dd, dict):
            return "inherited_open_items file must be a JSON object"
        import production_loop
        ok_inh, detail_inh = production_loop.validate_inherited_open_items(dd)
        return None if ok_inh else detail_inh
    if iid == "gate_reports":
        try:
            dd = json.loads(found.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "report unreadable or empty"
        if not isinstance(dd, dict) or not dd:
            return "report is empty"
    return None


def validate_stage_gates_contract(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Validate episode_pack_contract schema, required-inputs.yaml, and vertical-short.stage-gates.json."""
    schema_path = repo_root / "shared/schemas/episode_pack_contract.v1.schema.json"
    req_path = repo_root / "skills/episode-pack-contract/required-inputs.yaml"
    sg_path = repo_root / "shared/stage-gates/vertical-short.stage-gates.json"
    errors: list[str] = []

    # 1. Schema file validation
    if not schema_path.is_file():
        errors.append(f"missing schema file: {schema_path}")
        schema_obj: dict[str, Any] = {}
    else:
        try:
            loaded = json.loads(schema_path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                errors.append("episode_pack_contract.v1.schema.json must be a JSON object")
                schema_obj = {}
            else:
                schema_obj = loaded
                if "2020-12" not in str(schema_obj.get("$schema") or ""):
                    errors.append("episode_pack_contract.v1.schema.json must declare JSON Schema draft 2020-12")
                defs = schema_obj.get("$defs")
                if not isinstance(defs, dict):
                    errors.append("episode_pack_contract.v1.schema.json missing $defs")
                else:
                    for req_def in ("requiredInputsContract", "stageGatesContract", "lifecycleContract"):
                        if not isinstance(defs.get(req_def), dict):
                            errors.append(f"episode_pack_contract.v1.schema.json missing $defs.{req_def}")
                    lc_props = ((defs.get("lifecycleContract") or {}).get("properties") or {})
                    lc_order = (lc_props.get("stage_order") or {}).get("const")
                    if lc_order != list(EPISODE_LIFECYCLE_ORDER):
                        errors.append(
                            f"lifecycleContract.stage_order must equal {list(EPISODE_LIFECYCLE_ORDER)}, got {lc_order!r}"
                        )
                    if (lc_props.get("silent_skips_allowed") or {}).get("const") is not False:
                        errors.append("lifecycleContract.silent_skips_allowed must be const false")
                    if (lc_props.get("fail_closed") or {}).get("const") is not True:
                        errors.append("lifecycleContract.fail_closed must be const true")
        except (OSError, ValueError) as exc:
            errors.append(f"episode_pack_contract.v1.schema.json unreadable or invalid JSON: {exc}")
            schema_obj = {}

    # 2. required-inputs.yaml validation
    if not req_path.is_file():
        errors.append(f"missing required-inputs contract: {req_path}")
    else:
        try:
            req_obj = yaml.safe_load(req_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            errors.append(f"required-inputs.yaml unreadable or invalid YAML: {exc}")
            req_obj = None
        if not isinstance(req_obj, dict):
            errors.append("required-inputs.yaml must parse to a YAML mapping")
        else:
            if req_obj.get("schema") != "chaoscut/episode-pack-contract/v1":
                errors.append(
                    f"required-inputs.yaml schema must be 'chaoscut/episode-pack-contract/v1', got {req_obj.get('schema')!r}"
                )
            stages = req_obj.get("stages")
            if not isinstance(stages, dict):
                errors.append("required-inputs.yaml missing stages mapping")
            else:
                for st_name in ("pre-render", "qa", "pre-delivery"):
                    items = stages.get(st_name)
                    if not isinstance(items, list) or not items:
                        errors.append(f"required-inputs.yaml missing non-empty stage '{st_name}'")
                for st_name, items in stages.items():
                    if not isinstance(items, list):
                        errors.append(f"required-inputs.yaml stage '{st_name}' must be a list")
                        continue
                    for idx, item in enumerate(items):
                        if not isinstance(item, dict):
                            errors.append(f"required-inputs.yaml {st_name}[{idx}] must be a mapping")
                            continue
                        iid = item.get("id")
                        for fld in ("id", "path", "producer", "generator"):
                            val = item.get(fld)
                            if not isinstance(val, str) or not val.strip():
                                errors.append(f"required-inputs.yaml {st_name}[{idx}] ({iid!r}) missing non-empty '{fld}'")
                        rules = item.get("rules")
                        def _valid_rule(rule: Any) -> bool:
                            if isinstance(rule, str):
                                return bool(rule.strip())
                            if isinstance(rule, dict) and len(rule) == 1:
                                k, v = next(iter(rule.items()))
                                return isinstance(k, str) and bool(k.strip()) and isinstance(v, str) and bool(v.strip())
                            return False
                        if not isinstance(rules, list) or not rules or not all(_valid_rule(r) for r in rules):
                            errors.append(f"required-inputs.yaml {st_name}[{idx}] ({iid!r}) must declare non-empty rules list")

    # 3. vertical-short.stage-gates.json validation
    stages_present: list[str] = []
    risks_map: dict[str, str] = {}
    total_gates = 0
    if not sg_path.is_file():
        errors.append(f"missing stage-gates spec: {sg_path}")
    else:
        try:
            sg_obj = json.loads(sg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            errors.append(f"vertical-short.stage-gates.json unreadable or invalid JSON: {exc}")
            sg_obj = None
        if not isinstance(sg_obj, dict):
            errors.append("vertical-short.stage-gates.json must be a JSON object")
        else:
            if sg_obj.get("schema") != "chaos-engine/stage-gates/v1":
                errors.append(
                    f"vertical-short.stage-gates.json schema must be 'chaos-engine/stage-gates/v1', got {sg_obj.get('schema')!r}"
                )
            for fld in ("workflow", "work_type"):
                if not isinstance(sg_obj.get(fld), str) or not str(sg_obj[fld]).strip():
                    errors.append(f"vertical-short.stage-gates.json missing non-empty '{fld}'")

            raw_risks = sg_obj.get("risks")
            if not isinstance(raw_risks, list) or not raw_risks:
                errors.append("vertical-short.stage-gates.json missing non-empty risks list")
            else:
                for r in raw_risks:
                    if not isinstance(r, dict):
                        errors.append(f"invalid risk entry: {r!r}")
                        continue
                    rid = str(r.get("id") or "").strip()
                    sev = str(r.get("severity") or "").strip()
                    if not rid or sev not in VALID_RISK_SEVERITIES:
                        errors.append(f"invalid risk entry {r!r} (severity must be in {VALID_RISK_SEVERITIES})")
                        continue
                    if rid in risks_map:
                        errors.append(f"duplicate risk id: {rid}")
                        continue
                    risks_map[rid] = sev

            early_covered: set[str] = set()
            seen_gate_ids: set[str] = set()
            def _validate_gate(stage_label: str, gate: Any) -> None:
                nonlocal total_gates
                if not isinstance(gate, dict):
                    errors.append(f"stage '{stage_label}' has non-object gate: {gate!r}")
                    return
                total_gates += 1
                gid = str(gate.get("id") or "").strip()
                if not gid:
                    errors.append(f"stage '{stage_label}' gate missing non-empty 'id'")
                elif gid in seen_gate_ids:
                    errors.append(f"duplicate gate id: {gid}")
                else:
                    seen_gate_ids.add(gid)
                layer = gate.get("layer")
                if not isinstance(layer, str) or not layer.strip():
                    errors.append(f"gate '{gid or stage_label}' missing non-empty 'layer'")
                fix_hint = gate.get("fix_hint")
                if not isinstance(fix_hint, str) or not fix_hint.strip():
                    errors.append(f"gate '{gid or stage_label}' missing non-empty 'fix_hint'")
                elif len(fix_hint.strip()) < 10:
                    errors.append(
                        f"gate '{gid or stage_label}' fix_hint must be at least 10 characters "
                        f"(got {len(fix_hint.strip())})"
                    )
                cost_s = gate.get("cost_s")
                if (
                    isinstance(cost_s, bool)
                    or not isinstance(cost_s, (int, float))
                    or not math.isfinite(float(cost_s))
                    or float(cost_s) < 0
                ):
                    errors.append(f"gate '{gid or stage_label}' invalid cost_s: {cost_s!r}")
                check = gate.get("check")
                if not isinstance(check, dict) or not check:
                    errors.append(f"gate '{gid or stage_label}' missing non-empty 'check' object")
                    check = {}
                covers = gate.get("covers")
                if not isinstance(covers, list) or not covers:
                    errors.append(f"gate '{gid or stage_label}' missing non-empty 'covers' list")
                else:
                    for cid in covers:
                        if not isinstance(cid, str) or not cid.strip():
                            errors.append(
                                f"gate '{gid or stage_label}' covers entry must be a non-empty string, got {cid!r}"
                            )
                            continue
                        if cid not in risks_map:
                            errors.append(f"gate '{gid or stage_label}' covers unknown risk '{cid}'")
                        elif stage_label != "final":
                            early_covered.add(cid)
                status = gate.get("status")
                if status not in VALID_GATE_STATUSES:
                    errors.append(f"gate '{gid or stage_label}' invalid status: {status!r}")
                elif status == "existing":
                    cmd = str(check.get("command") or "")
                    for sname, rel in re.findall(r"skill:([a-z0-9-]+)/(\S+)", cmd):
                        if ".." in rel.split("/") or "\\" in rel or "\x00" in rel or rel.startswith("/"):
                            errors.append(f"existing gate '{gid}' unsafe skill script path: skills/{sname}/{rel}")
                            continue
                        skill_root_raw = repo_root / "skills" / sname
                        if skill_root_raw.is_symlink():
                            errors.append(f"existing gate '{gid}' symlink skill directory rejected: skills/{sname}")
                            continue
                        skill_root = skill_root_raw.resolve()
                        target = skill_root_raw / rel
                        cur = skill_root_raw
                        has_sym = False
                        for part in Path(rel).parts:
                            cur = cur / part
                            if cur.is_symlink():
                                has_sym = True
                                break
                        if has_sym or target.is_symlink():
                            errors.append(f"existing gate '{gid}' symlink script rejected: skills/{sname}/{rel}")
                            continue
                        try:
                            resolved_target = target.resolve()
                        except OSError as exc:
                            errors.append(f"existing gate '{gid}' unresolvable script skills/{sname}/{rel}: {exc}")
                            continue
                        if not resolved_target.is_relative_to(skill_root):
                            errors.append(f"existing gate '{gid}' script escapes skill directory: skills/{sname}/{rel}")
                            continue
                        if not resolved_target.is_file():
                            errors.append(f"existing gate '{gid}' missing script: skills/{sname}/{rel}")

            raw_stages = sg_obj.get("stages")
            stage_map: dict[str, list[Any]] = {}
            seen_stage_ids: set[str] = set()
            if not isinstance(raw_stages, list) or not raw_stages:
                errors.append("vertical-short.stage-gates.json missing non-empty stages list")
            else:
                for st in raw_stages:
                    if not isinstance(st, dict):
                        errors.append(f"invalid stage entry: {st!r}")
                        continue
                    sid = str(st.get("id") or "").strip()
                    gates = st.get("gates")
                    if not sid:
                        errors.append("stage entry missing id")
                        continue
                    if sid in seen_stage_ids:
                        errors.append(f"duplicate stage id: {sid}")
                        continue
                    seen_stage_ids.add(sid)
                    stages_present.append(sid)
                    if not isinstance(gates, list) or not gates:
                        errors.append(f"stage '{sid}' must have non-empty gates list")
                        stage_map[sid] = []
                        continue
                    stage_map[sid] = gates
                    for g in gates:
                        _validate_gate(sid, g)

            for req_st in REQUIRED_LIFECYCLE_STAGES:
                if req_st not in stage_map:
                    errors.append(f"vertical-short.stage-gates.json missing required lifecycle stage '{req_st}'")
                elif not stage_map[req_st]:
                    errors.append(f"vertical-short.stage-gates.json stage '{req_st}' has no gates")

            final_gate = sg_obj.get("final_gate")
            if not isinstance(final_gate, dict) or not isinstance(final_gate.get("gates"), list) or not final_gate["gates"]:
                errors.append("vertical-short.stage-gates.json missing non-empty final_gate.gates")
            else:
                for g in final_gate["gates"]:
                    _validate_gate("final", g)

            for rid, sev in risks_map.items():
                if sev == "blocker" and rid not in early_covered:
                    errors.append(f"blocker risk '{rid}' lacks a pre-final early gate")

    return {
        "ok": len(errors) == 0,
        "schema_path": str(schema_path),
        "required_inputs_path": str(req_path),
        "stage_gates_path": str(sg_path),
        "stages_checked": stages_present,
        "lifecycle_order": list(EPISODE_LIFECYCLE_ORDER),
        "risk_count": len(risks_map),
        "gate_count": total_gates,
        "errors": errors,
    }


_TAINT_BOOL_KEYS = frozenset(
    {"preflight_skipped", "preflight_skip", "tainted", "non_deliverable", "skipped"}
)
_TAINT_VALUE_RE = re.compile(r"preflight[_-]skip|tainted|non[_-]deliverable", re.IGNORECASE)
_TAINT_FILE_RE = re.compile(r"preflight[_-]skip|tainted|non[_-]deliverable", re.IGNORECASE)
_TAINT_SCAN_SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__"})


def _find_taint_markers(obj: Any, prefix: str = "") -> list[str]:
    """Detect taint markers inside a publish gate report JSON payload."""
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_norm = re.sub(r"-+", "_", str(k).strip().lower())
            loc = f"{prefix}.{k}" if prefix else str(k)
            if key_norm in _TAINT_BOOL_KEYS:
                if isinstance(v, bool):
                    if v:
                        hits.append(f"{loc}={v!r}")
                elif isinstance(v, str):
                    if v.strip().lower() not in ("", "false", "no", "0", "none", "null"):
                        hits.append(f"{loc}={v!r}")
                elif isinstance(v, (dict, list)):
                    if v:
                        hits.append(f"{loc}={v!r}")
                elif v:
                    hits.append(f"{loc}={v!r}")
            elif isinstance(v, (dict, list)):
                hits.extend(_find_taint_markers(v, loc))
            elif isinstance(v, str) and _TAINT_VALUE_RE.search(v):
                hits.append(f"{loc}={v!r}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            loc = f"{prefix}[{idx}]"
            if isinstance(item, str) and _TAINT_VALUE_RE.search(item):
                hits.append(f"{loc}={item!r}")
            elif isinstance(item, (dict, list)):
                hits.extend(_find_taint_markers(item, loc))
    return hits


def _scan_taint_marker_files(pack_dir: Path) -> list[Path]:
    """Scan pack_dir (and run-root parent when pack_dir.name == 'pack') for taint marker files (case-insensitive)."""
    roots = [pack_dir]
    if pack_dir.name == "pack" and pack_dir.parent.is_dir():
        roots.append(pack_dir.parent)
    seen: set[Path] = set()
    hits: list[Path] = []
    for root in roots:
        for hit in sorted(root.rglob("*")):
            rel_parts = hit.relative_to(root).parts
            if any(part in _TAINT_SCAN_SKIP_DIRS for part in rel_parts):
                continue
            if not _TAINT_FILE_RE.search(hit.name):
                continue
            if hit.is_file() or hit.is_symlink():
                key = hit.absolute()
                if key not in seen:
                    seen.add(key)
                    hits.append(hit)
    return hits


def _check_unauthorized_publish_flag(
    label: str,
    obj: dict[str, Any] | None,
    *,
    allow_section_dict: bool = False,
) -> list[str]:
    """Enforce publish-without-yes blocker: publish must be bool (or plan.yaml section dict), and true/live requires owner approval."""
    if not isinstance(obj, dict):
        return []
    if "publish" in obj:
        pub_val = obj.get("publish")
        if allow_section_dict and isinstance(pub_val, dict):
            explicitly_denied = (
                obj.get("publish_approved_by_owner") is False
                or pub_val.get("publish_approved_by_owner") is False
            )
            has_owner_approval = (not explicitly_denied) and (
                obj.get("publish_approved_by_owner") is True
                or pub_val.get("publish_approved_by_owner") is True
                or (
                    isinstance(pub_val.get("owner_approval_quote"), str)
                    and bool(pub_val["owner_approval_quote"].strip())
                )
            )
            errs: list[str] = []
            for key in ("publish", "enabled", "allow"):
                if key in pub_val:
                    flag = pub_val[key]
                    if not isinstance(flag, bool):
                        errs.append(
                            f"publish_without_yes: {label} publish.{key} must be a boolean, got {type(flag).__name__} ({flag!r})"
                        )
                    elif flag is True and not has_owner_approval:
                        errs.append(
                            f"publish_without_yes: {label} sets publish.{key}=true without explicit owner approval"
                        )
            if "status" in pub_val and pub_val["status"] is not None:
                status_val = pub_val["status"]
                if not isinstance(status_val, str):
                    errs.append(
                        f"publish_without_yes: {label} publish.status must be a string, got {type(status_val).__name__} ({status_val!r})"
                    )
                elif status_val.strip().lower() in ("published", "public", "live", "scheduled", "uploaded"):
                    if not has_owner_approval:
                        errs.append(
                            f"publish_without_yes: {label} sets publish.status={status_val!r} without explicit owner approval"
                        )
            return errs
        if not isinstance(pub_val, bool):
            return [
                f"publish_without_yes: {label} must set 'publish' as a boolean, got {type(pub_val).__name__} ({pub_val!r})"
            ]
        if pub_val is True and obj.get("publish_approved_by_owner") is not True:
            return [
                f"publish_without_yes: {label} sets publish=true without explicit publish_approved_by_owner=true"
            ]
    return []


def _check_manifest_publish_flag(stage_label: str, pack_dir: Path) -> list[str]:
    """Validate publish_manifest.json (if present) does not carry unauthorized/non-bool publish flag."""
    mp = _find_first(pack_dir, PUBLISH_MANIFEST_ALT_PATHS)
    if not mp or not mp.is_file():
        return []
    try:
        manifest = json.loads(mp.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"{stage_label}: {mp.name} unreadable: {exc}"]
    if not isinstance(manifest, dict):
        return [f"{stage_label}: {mp.name} must be a JSON object"]
    return _check_unauthorized_publish_flag(mp.name, manifest)


def _check_ingest_stage(pack_dir: Path, plan: dict[str, Any] | None) -> tuple[list[str], list[str]]:
    """Fail-closed ingest stage checks: words.json, licences.md, and no premature publish=true."""
    fails: list[str] = []
    waived: list[str] = []

    wp = _find_first(pack_dir, WORDS_ALT_PATHS)
    if not wp or not wp.is_file():
        fails.append("ingest: missing required input 'words_json' (expected words.json)")
    else:
        speech_end = _measure_speech_end_s(pack_dir, plan=plan)
        if speech_end is None:
            fails.append(f"ingest: words_json invalid or empty: {wp.name}")

    lp = _find_first(pack_dir, LICENCES_ALT_PATHS)
    if not lp or not lp.is_file():
        fails.append("ingest: missing required input 'bgm_and_licences' (expected licences.md)")
    else:
        lic_err = _content_problem("bgm_and_licences", lp)
        if lic_err:
            fails.append(f"ingest: bgm_and_licences invalid: {lp.name}: {lic_err}")

    fails.extend(_check_unauthorized_publish_flag("plan/plan.yaml", plan, allow_section_dict=True))

    mp = _find_first(pack_dir, PUBLISH_MANIFEST_ALT_PATHS)
    if mp and mp.is_file():
        try:
            manifest = json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            fails.append(f"ingest: {mp.name} unreadable: {exc}")
        else:
            if isinstance(manifest, dict):
                fails.extend(_check_unauthorized_publish_flag(mp.name, manifest))
            else:
                fails.append(f"ingest: {mp.name} must be a JSON object")

    return fails, waived


def _check_publish_stage(pack_dir: Path, plan: dict[str, Any] | None) -> tuple[list[str], list[str]]:
    """Fail-closed publish stage checks: gate report, retro.yaml, explicit publish bool & owner approval."""
    fails: list[str] = []
    waived: list[str] = []

    # 1. publish_gate_report.json must exist, pass, and have zero taint markers
    rp = _find_first(pack_dir, PUBLISH_GATE_REPORT_ALT_PATHS)
    if not rp or not rp.is_file():
        fails.append("publish: missing required input 'publish_gate_report.json'")
    else:
        try:
            rep = json.loads(rp.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            fails.append(f"publish: {rp.name} unreadable or invalid JSON: {exc}")
        else:
            if not isinstance(rep, dict) or not rep:
                fails.append(f"publish: {rp.name} must be a non-empty JSON object")
            else:
                positive = False
                contradictions: list[str] = []
                if "ok" in rep:
                    if not isinstance(rep["ok"], bool):
                        contradictions.append(f"ok must be a boolean, got {rep['ok']!r}")
                    elif rep["ok"] is True:
                        positive = True
                    else:
                        contradictions.append("ok=false")
                if "passed" in rep:
                    if not isinstance(rep["passed"], bool):
                        contradictions.append(f"passed must be a boolean, got {rep['passed']!r}")
                    elif rep["passed"] is True:
                        positive = True
                    else:
                        contradictions.append("passed=false")
                if "status" in rep:
                    if not isinstance(rep["status"], str):
                        contradictions.append(f"status must be a string, got {rep['status']!r}")
                    elif rep["status"].strip().lower() == "pass":
                        positive = True
                    else:
                        contradictions.append(f"status={rep['status']!r}")
                if contradictions:
                    fails.append(
                        f"publish: {rp.name} contains failing or contradictory status signal(s): "
                        + ", ".join(contradictions)
                    )
                elif not positive:
                    fails.append(
                        f"publish: {rp.name} does not record a passing result (expected ok=true, passed=true, or status='pass')"
                    )
                taints = _find_taint_markers(rep)
                if taints:
                    fails.append(f"publish: {rp.name} contains taint marker(s): {', '.join(taints)}")

    # Check filesystem preflight_skip / preflight-skip / tainted marker files across pack_dir and run-root
    for hit in _scan_taint_marker_files(pack_dir):
        fails.append(f"publish: taint marker file present: {hit.name}")

    # 2. retro.yaml (or waiver) must exist and be non-empty
    retro = _find_first(pack_dir, RETRO_ALT_PATHS)
    if not retro or not retro.is_file() or not retro.read_text(encoding="utf-8", errors="ignore").strip():
        w = _waiver_reason(plan, "retro_filed")
        if w:
            waived.append(f"WAIVED retro_filed: {w}")
        else:
            fails.append("publish: missing or empty retro.yaml (or waivers.retro_filed.reason in plan.yaml)")

    # 3. publish_manifest.json must explicitly record publish boolean and owner approval when true
    mp = _find_first(pack_dir, PUBLISH_MANIFEST_ALT_PATHS)
    if not mp or not mp.is_file():
        fails.append("publish: missing required input 'publish_manifest.json'")
    else:
        try:
            manifest = json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            fails.append(f"publish: {mp.name} unreadable or invalid JSON: {exc}")
        else:
            if not isinstance(manifest, dict):
                fails.append(f"publish: {mp.name} must be a JSON object")
            elif not isinstance(manifest.get("publish"), bool):
                fails.append(f"publish: {mp.name} must explicitly record 'publish' as a boolean")
            else:
                fails.extend(_check_unauthorized_publish_flag(mp.name, manifest))

    fails.extend(_check_unauthorized_publish_flag("plan/plan.yaml", plan, allow_section_dict=True))
    return fails, waived


def validate_pack(
    pack_dir: Path,
    *,
    stage: str = "pre-render",
    generate: bool = False,
    brand: str | None = None,
    registry_path: Path = DEFAULT_REGISTRY,
    measured_speech_s: float | None = None,
    extra_template_defaults: list[dict[str, float]] | None = None,
    skip_ids: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Validate (and optionally generate missing inputs for) an episode pack."""
    generated: list[str] = []
    fails: list[str] = []
    waived: list[str] = []
    warnings: list[str] = []
    stage_results: dict[str, dict[str, Any]] = {}
    stage_gates_contract: dict[str, Any] | None = None

    if generate:
        g, g_errs = generate_missing_inputs(pack_dir, brand=brand, measured_speech_s=measured_speech_s)
        generated.extend(g)
        fails.extend(g_errs)

    def _append_unique_fails(msgs: list[str]) -> None:
        for msg in msgs:
            if msg not in fails:
                fails.append(msg)

    plan_path = pack_dir / "plan/plan.yaml"
    plan: dict[str, Any] | None = None
    plan_load_errors: list[str] = []
    if not plan_path.is_file():
        if stage != "ingest":
            plan_load_errors.append("missing required input: plan/plan.yaml")
    else:
        try:
            loaded = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                plan = loaded
            else:
                plan_load_errors.append("plan/plan.yaml must parse to a YAML mapping")
        except (OSError, yaml.YAMLError) as exc:
            plan_load_errors.append(f"plan/plan.yaml unreadable: {exc}")
    _append_unique_fails(plan_load_errors)

    # Ingest stage check (standalone or part of 'all')
    if stage in ("ingest", "all"):
        ing_fails, ing_waived = _check_ingest_stage(pack_dir, plan)
        _append_unique_fails(ing_fails)
        waived.extend(ing_waived)
        stage_results["ingest"] = {"ok": len(ing_fails) == 0, "fails": list(ing_fails)}

    # Check required inputs for contract stages
    if stage == "all":
        stages_to_check = ["pre-render", "qa", "pre-delivery"]
    elif stage == "publish":
        stages_to_check = ["pre-delivery"]
    elif stage == "ingest":
        stages_to_check = []
    else:
        stages_to_check = [stage]

    contract = yaml.safe_load(CONTRACT_YAML.read_text(encoding="utf-8")) or {}
    stage_defs = contract.get("stages") or {}

    plan_pub_fails = _check_unauthorized_publish_flag("plan/plan.yaml", plan, allow_section_dict=True)
    manifest_pub_fails = _check_manifest_publish_flag(stage, pack_dir)

    for st in stages_to_check:
        st_fails: list[str] = []
        if st == "pre-render" and plan_load_errors:
            st_fails.extend(plan_load_errors)
        for item in stage_defs.get(st) or []:
            iid = str(item["id"])
            if iid in ("plan_yaml", "official_game_logo", "sprite_frames") or iid in skip_ids:
                continue  # checked by dedicated validators below
            cands = [str(item["path"])] + [str(p) for p in (item.get("alt_paths") or [])]
            found = _find_first(pack_dir, cands)
            content_err = _content_problem(iid, found) if found else None
            if content_err:
                w = _waiver_reason(plan, iid)
                if w:
                    waived.append(f"WAIVED {iid}: {w}")
                else:
                    msg = f"{st} input '{iid}' invalid: {found.name}: {content_err}"
                    fails.append(msg)
                    st_fails.append(msg)
            elif not found:
                w = _waiver_reason(plan, iid)
                if w:
                    waived.append(f"WAIVED {iid}: {w}")
                else:
                    msg = (
                        f"missing required {st} input '{iid}': expected {cands[0]} "
                        f"(generator: {item.get('generator', 'n/a')})"
                    )
                    fails.append(msg)
                    st_fails.append(msg)
        for pf in plan_pub_fails + manifest_pub_fails:
            if pf not in st_fails:
                st_fails.append(pf)
        _append_unique_fails(plan_pub_fails + manifest_pub_fails)
        stage_results[st] = {"ok": len(st_fails) == 0, "fails": st_fails}

    if plan is not None and stage != "ingest":
        plan_fails: list[str] = []
        plan_req = ["episode", "brand", "timing", "skills_used", "features"]
        for st_items in stage_defs.values():
            for item in st_items or []:
                if item.get("id") == "plan_yaml" and item.get("required_fields"):
                    plan_req = [str(x) for x in item["required_fields"]]
        for req_k in plan_req:
            v = plan.get(req_k)
            if req_k not in plan or v is None or (isinstance(v, (list, dict, str)) and len(v) == 0 and req_k in ("skills_used", "features", "brand", "episode", "timing")):
                plan_fails.append(f"plan/plan.yaml missing or empty required field: {req_k}")
        kit_p = pack_dir / "remotion/public/brand/brand-kit.json"
        if kit_p.is_file():
            try:
                kit = json.loads(kit_p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                kit = None
                plan_fails.append(f"brand-kit.json unreadable: {exc}")
            if isinstance(kit, dict):
                kit_req = ["brand", "palette", "fonts"]
                for st_items in stage_defs.values():
                    for item in st_items or []:
                        if item.get("id") == "brand_kit_json" and item.get("required_fields"):
                            kit_req = [str(x) for x in item["required_fields"]]
                for req_k in kit_req:
                    if req_k not in kit:
                        plan_fails.append(f"brand-kit.json missing required field: {req_k}")
                kit_txt = json.dumps(kit, ensure_ascii=False)
                if re.search(r"PLACEHOLDER|<@[A-Za-z_]+>|\bFILL\b", kit_txt):
                    plan_fails.append("brand-kit.json still contains template placeholders (PLACEHOLDER / <@handle> / FILL)")
        elif kit_p.parent.parent.parent.is_dir():
            plan_fails.append("missing required input: remotion/public/brand/brand-kit.json")

        t_fails, t_waived = check_template_default_timings(
            plan, pack_dir, measured_speech_s=measured_speech_s, extra_template_defaults=extra_template_defaults
        )
        plan_fails.extend(t_fails)
        waived.extend(t_waived)

        g_fails, g_waived = check_game_logo_registry_and_provenance(
            plan, pack_dir, registry_path=registry_path
        )
        plan_fails.extend(g_fails)
        waived.extend(g_waived)

        s_fails, s_waived = check_sprite_pack_spec(plan, pack_dir, warnings=warnings)
        plan_fails.extend(s_fails)
        waived.extend(s_waived)

        b_fails, b_waived = check_broll_licences_and_publisher_policy(plan, pack_dir)
        plan_fails.extend(b_fails)
        waived.extend(b_waived)

        fails.extend(plan_fails)
        if "pre-render" in stage_results:
            stage_results["pre-render"]["fails"].extend(plan_fails)
            stage_results["pre-render"]["ok"] = len(stage_results["pre-render"]["fails"]) == 0

    # Publish stage checks (standalone or part of 'all')
    if stage in ("publish", "all"):
        pub_fails, pub_waived = _check_publish_stage(pack_dir, plan)
        _append_unique_fails(pub_fails)
        waived.extend(pub_waived)
        stage_results["publish"] = {"ok": len(pub_fails) == 0, "fails": list(pub_fails)}

    # Contract check on 'all'
    if stage == "all":
        stage_gates_contract = validate_stage_gates_contract(REPO_ROOT)
        if not stage_gates_contract["ok"]:
            for err in stage_gates_contract["errors"]:
                fails.append(f"stage_gates_contract: {err}")

    ok = len(fails) == 0
    result: dict[str, Any] = {
        "ok": ok,
        "stage": stage,
        "pack_dir": str(pack_dir),
        "lifecycle_order": list(EPISODE_LIFECYCLE_ORDER),
        "generated": generated,
        "waived": waived,
        "warnings": warnings,
        "fails": fails,
        "next_action": "PROCEED" if ok else "FIX_EPISODE_PACK_MISSING_OR_INVALID_INPUTS",
    }
    if stage_results:
        result["stage_results"] = stage_results
    if stage_gates_contract is not None:
        result["stage_gates_contract"] = stage_gates_contract
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pack-dir", type=Path, default=None)
    ap.add_argument(
        "--stage",
        choices=("ingest", "pre-render", "qa", "pre-delivery", "publish", "all"),
        default="pre-render",
    )
    ap.add_argument(
        "--verify-stage-gates",
        action="store_true",
        help="Validate episode_pack_contract.v1.schema.json, required-inputs.yaml, and vertical-short.stage-gates.json",
    )
    ap.add_argument("--generate", action="store_true", help="Generate missing plan.yaml / brand-kit.json when source inputs exist")
    ap.add_argument("--brand", help="Optional brand hint (retro, automatest) when generating missing files")
    ap.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    ap.add_argument("--measured-speech-s", type=float, default=None)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if a.verify_stage_gates and a.pack_dir is None:
        sg_rep = validate_stage_gates_contract(REPO_ROOT)
        if a.json:
            print(json.dumps(sg_rep, indent=2))
        else:
            for err in sg_rep["errors"]:
                print(f"FAIL {err}")
            print(
                f"stage_gates_contract: {'PASS' if sg_rep['ok'] else 'FAIL'} "
                f"({len(sg_rep['stages_checked'])} stages, {sg_rep['gate_count']} gates, {sg_rep['risk_count']} risks)"
            )
        return 0 if sg_rep["ok"] else 1

    if a.pack_dir is None:
        ap.error("--pack-dir is required unless --verify-stage-gates is specified")
    if not a.pack_dir.is_dir():
        msg = f"pack_check: --pack-dir is not a directory: {a.pack_dir}"
        print(json.dumps({"ok": False, "error": msg}) if a.json else msg, file=sys.stderr)
        return 2
    rep = validate_pack(
        a.pack_dir,
        stage=a.stage,
        generate=a.generate,
        brand=a.brand,
        registry_path=a.registry,
        measured_speech_s=a.measured_speech_s,
    )
    if a.verify_stage_gates and "stage_gates_contract" not in rep:
        sg_rep = validate_stage_gates_contract(REPO_ROOT)
        rep["stage_gates_contract"] = sg_rep
        if not sg_rep["ok"]:
            for err in sg_rep["errors"]:
                rep["fails"].append(f"stage_gates_contract: {err}")
            rep["ok"] = False
            rep["next_action"] = "FIX_EPISODE_PACK_MISSING_OR_INVALID_INPUTS"
    if a.json:
        print(json.dumps(rep, indent=2))
    else:
        for g in rep["generated"]:
            print(f"GENERATED {g}")
        for w in rep["waived"]:
            print(w)
        for w in rep.get("warnings") or []:
            print(w)
        for f in rep["fails"]:
            print(f"FAIL {f}")
        print(f"pack_check ({a.stage}): {'PASS' if rep['ok'] else 'FAIL'} | NEXT_ACTION: {rep['next_action']}")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
