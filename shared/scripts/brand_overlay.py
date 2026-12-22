"""Optional private brand overlay resolver for ChaosCut.

Allows ChaosCut to run brand-neutral out of the box (using shared/brand/brand.json)
while seamlessly loading private brand kits, assets, and skills from external brain
repositories (such as automatest-brain or retro-brain) when configured via env vars:

- CHAOSCUT_BRAND_OVERLAY: direct path to a brand overlay directory
- AUTOMATEST_BRAIN_DIR: root of an AutomatestHQ/automatest-brain checkout
- OMG_BRAIN_DIR: root of an AutomatestHQ/retro-brain checkout
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
NEUTRAL_BRAND_JSON = REPO_ROOT / "shared" / "brand" / "brand.json"

_BRAIN_ENV_MAP = {
    "automatest": ("AUTOMATEST_BRAIN_DIR", Path("brand") / "automatest"),
    "omg": ("OMG_BRAIN_DIR", Path("brand") / "omg"),
    "retro": ("OMG_BRAIN_DIR", Path("brand") / "omg"),
}


def resolve_overlay_dir(brand_id: str | None = None) -> Path | None:
    """Return the active private brand overlay directory, or None for neutral mode."""
    explicit = os.environ.get("CHAOSCUT_BRAND_OVERLAY", "").strip()
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if p.is_dir():
            return p

    if brand_id:
        key = brand_id.strip().lower()
        if key in _BRAIN_ENV_MAP:
            env_var, subpath = _BRAIN_ENV_MAP[key]
            root = os.environ.get(env_var, "").strip()
            if root:
                candidate = (Path(root).expanduser() / subpath).resolve()
                if candidate.is_dir():
                    return candidate
    return None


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
