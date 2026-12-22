"""Optional private brand overlay resolver for ChaosCut.

Allows ChaosCut to run brand-neutral out of the box (using shared/brand/brand.json)
while seamlessly loading private brand kits, assets, and skills from external brain
repositories (such as automatest-brain or retro-brain) when configured via env vars:

- CHAOSCUT_BRAND_OVERLAY: direct path to a brand overlay directory
- AUTOMATEST_BRAIN_DIR: root of an AutomatestHQ/automatest-brain checkout
- CHAOSCUT_BRAND_OVERLAY_PATH: os.pathsep-separated list of brand overlay directories
  (for example "<private-brain>/brand/<brand>")
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
NEUTRAL_BRAND_JSON = REPO_ROOT / "shared" / "brand" / "brand.json"

_AUTOMATEST_BRAIN = ("AUTOMATEST_BRAIN_DIR", Path("brand") / "automatest")

# brand ids that name the same brand
_BRAND_ALIASES = {"omg": "retro", "retro": "retro", "automatest": "automatest"}


def overlay_path_entries() -> list[Path]:
    """Return the existing overlay directories listed in CHAOSCUT_BRAND_OVERLAY_PATH."""
    out: list[Path] = []
    for part in os.environ.get("CHAOSCUT_BRAND_OVERLAY_PATH", "").split(os.pathsep):
        part = part.strip()
        if not part:
            continue
        p = Path(part).expanduser()
        if p.is_dir():
            out.append(p.resolve())
    return out


def _norm_brand(value: str) -> str:
    v = value.strip().lower()
    return _BRAND_ALIASES.get(v, v)


def overlay_brand_names(overlay: Path) -> set[str]:
    """Brand names an overlay directory identifies itself with (folder name and kit ids)."""
    names = {_norm_brand(overlay.name)}
    for filename in ("brand-kit.json", "brand.json"):
        f = overlay / filename
        if not f.is_file():
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        for key in ("brandId", "brand_id", "id", "shortName"):
            if isinstance(data.get(key), str):
                names.add(_norm_brand(data[key]))
        brand = data.get("brand")
        if isinstance(brand, dict) and isinstance(brand.get("id"), str):
            names.add(_norm_brand(brand["id"]))
        elif isinstance(brand, str):
            names.add(_norm_brand(brand))
    return names


def resolve_overlay_dir(brand_id: str | None = None) -> Path | None:
    """Return the active private brand overlay directory, or None for neutral mode."""
    explicit = os.environ.get("CHAOSCUT_BRAND_OVERLAY", "").strip()
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if p.is_dir():
            return p

    entries = overlay_path_entries()
    if brand_id:
        key = brand_id.strip().lower()
        if key == "automatest":
            env_var, subpath = _AUTOMATEST_BRAIN
            root = os.environ.get(env_var, "").strip()
            if root:
                candidate = (Path(root).expanduser() / subpath).resolve()
                if candidate.is_dir():
                    return candidate
        want = _norm_brand(key)
        for entry in entries:
            if want in overlay_brand_names(entry):
                return entry
        return None

    root = os.environ.get(_AUTOMATEST_BRAIN[0], "").strip()
    if root:
        candidate = (Path(root).expanduser() / _AUTOMATEST_BRAIN[1]).resolve()
        if candidate.is_dir():
            return candidate
    return entries[0] if entries else None


def is_overlay_active(brand_id: str | None = None) -> bool:
    """Return True when a private brand overlay directory is available."""
    return resolve_overlay_dir(brand_id) is not None


def load_brand_kit(brand_id: str | None = None) -> dict[str, Any]:
    """Load the brand kit JSON from the active overlay, falling back to neutral defaults."""
    overlay = resolve_overlay_dir(brand_id)
    if overlay is not None:
        for filename in ("brand-kit.json", "brand.json"):
            candidate = overlay / filename
            if candidate.is_file():
                data = json.loads(candidate.read_text(encoding="utf-8"))
                data["_overlay_source"] = str(candidate)
                return data
    data = json.loads(NEUTRAL_BRAND_JSON.read_text(encoding="utf-8"))
    data["_overlay_source"] = "neutral-default"
    return data


def resolve_asset(rel_path: str, brand_id: str | None = None) -> Path | None:
    """Resolve an asset path from the active overlay first, then the public repo."""
    overlay = resolve_overlay_dir(brand_id)
    if overlay is not None:
        candidate = overlay / rel_path
        if candidate.exists():
            return candidate
    fallback = REPO_ROOT / rel_path
    return fallback if fallback.exists() else None
