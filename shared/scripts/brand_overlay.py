"""Optional private brand overlay resolver for ChaosCut.

Allows ChaosCut to run brand-neutral out of the box (using shared/brand/brand.json)
while seamlessly loading private brand kits, assets, and skills from external brain
repositories when configured via environment variables:

- CHAOSCUT_BRAND_OVERLAY: direct path to a brand overlay directory (or brain root)
- AUTOMATEST_BRAIN_DIR: root of an AutomatestHQ/automatest-brain checkout
- CHAOSCUT_BRAND_OVERLAY_PATH: os.pathsep-separated list of brand overlay directories
  ("<private-brain>/brand/<brand>") or brain checkout roots ("<private-brain>")
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
NEUTRAL_BRAND_JSON = REPO_ROOT / "shared" / "brand" / "brand.json"

_AUTOMATEST_BRAIN = ("AUTOMATEST_BRAIN_DIR", Path("brand") / "automatest")

# brand ids that name the same brand
_BRAND_ALIASES = {"omg": "retro", "retro": "retro", "automatest": "automatest"}


def expand_overlay_entry(path: Path) -> list[Path]:
    """Expand an overlay directory or a brain repo root containing brand/<slug>/ subdirs."""
    p = path.expanduser()
    if not p.is_dir() or p.is_symlink():
        return []
    resolved = p.resolve()
    if (resolved / "brand-kit.json").is_file() or (resolved / "brand.json").is_file():
        return [resolved]
    brand_parent = resolved / "brand"
    if brand_parent.is_dir() and not brand_parent.is_symlink():
        subdirs = [
            sub.resolve()
            for sub in sorted(brand_parent.iterdir())
            if sub.is_dir() and not sub.is_symlink()
        ]
        kit_subdirs = [
            sub for sub in subdirs
            if (sub / "brand-kit.json").is_file() or (sub / "brand.json").is_file()
        ]
        if kit_subdirs:
            return kit_subdirs
        if subdirs:
            return subdirs
    return [resolved]


def overlay_path_entries() -> list[Path]:
    """Return existing overlay directories listed in CHAOSCUT_BRAND_OVERLAY_PATH."""
    out: list[Path] = []
    for part in os.environ.get("CHAOSCUT_BRAND_OVERLAY_PATH", "").split(os.pathsep):
        part = part.strip()
        if not part:
            continue
        for cand in expand_overlay_entry(Path(part)):
            if cand not in out:
                out.append(cand)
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
        expanded = expand_overlay_entry(Path(explicit))
        if expanded:
            if brand_id:
                want = _norm_brand(brand_id)
                for cand in expanded:
                    if want in overlay_brand_names(cand):
                        return cand
            return expanded[0]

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


def discover_sibling_overlays(repo_root: Path | None = None) -> list[Path]:
    """Advisory discovery of local sibling brain checkouts (never auto-activated)."""
    base = (Path(repo_root) if repo_root is not None else REPO_ROOT).resolve()
    parent = base.parent
    if not parent.is_dir():
        return []
    found: list[Path] = []
    for sib in sorted(parent.iterdir()):
        if not sib.is_dir() or sib.is_symlink() or sib.resolve() == base:
            continue
        brand_dir = sib / "brand"
        if not brand_dir.is_dir() or brand_dir.is_symlink():
            continue
        for cand in expand_overlay_entry(sib):
            if ((cand / "brand-kit.json").is_file() or (cand / "brand.json").is_file()) and cand not in found:
                found.append(cand)
    return found


def overlay_status(brand_id: str | None = None, repo_root: Path | None = None) -> dict[str, Any]:
    """Return a diagnostic snapshot of active overlay resolution vs neutral public mode."""
    active_dir = resolve_overlay_dir(brand_id)
    kit = load_brand_kit(brand_id)
    brand_label = (
        kit.get("brandName")
        or (kit.get("brand", {}).get("name") if isinstance(kit.get("brand"), dict) else None)
        or "Example Studio"
    )
    configured = [str(p) for p in overlay_path_entries()]
    ab_root = os.environ.get(_AUTOMATEST_BRAIN[0], "").strip()
    if ab_root:
        ab_cand = (Path(ab_root).expanduser() / _AUTOMATEST_BRAIN[1]).resolve()
        if ab_cand.is_dir() and str(ab_cand) not in configured:
            configured.insert(0, str(ab_cand))
    siblings = [str(p) for p in discover_sibling_overlays(repo_root)]
    hint = ""
    if active_dir is None and siblings:
        hint = f"export CHAOSCUT_BRAND_OVERLAY_PATH={os.pathsep.join(siblings)}"
    return {
        "active": active_dir is not None,
        "mode": "private-overlay" if active_dir is not None else "neutral-default",
        "requested_brand": brand_id,
        "overlay_dir": str(active_dir) if active_dir is not None else None,
        "overlay_source": kit.get("_overlay_source", "neutral-default"),
        "brand_name": brand_label,
        "configured_overlays": configured,
        "sibling_candidates": siblings,
        "suggested_export": hint,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect ChaosCut brand overlay resolution")
    ap.add_argument("--status", action="store_true", help="Print JSON overlay status")
    ap.add_argument("--brand", type=str, default=None, help="Optional brand id (e.g. automatest, retro)")
    ap.add_argument("--resolve", type=str, default=None, help="Resolve a relative asset or legacy skill/card path")
    args = ap.parse_args(argv)
    if args.resolve:
        hit = resolve_asset(args.resolve, args.brand)
        if hit is None:
            import brand_overlay_paths

            cand = brand_overlay_paths.legacy_path(args.resolve)
            if cand.exists():
                hit = cand
        if hit is not None:
            print(hit)
            return 0
        return 1
    print(json.dumps(overlay_status(args.brand), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
