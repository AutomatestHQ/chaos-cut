"""Resolve paths that moved from ChaosCut into optional private brand overlays.

Brand skills, brand cards, brand kits and logos, character packages, episode
packs and archived brand scripts now live in private brain repositories. Code
and tests that still use the old in-repo paths call legacy_path() so the
same relative path resolves from the configured overlay when it is absent from
the repository. Without an overlay the original in-repo path is returned, so
callers keep their existing "missing file" behaviour (tests skip).
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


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


def _overlay_roots() -> list[Path]:
    """Return all configured private brand overlay directories that exist on disk."""
    roots: list[Path] = []
    explicit = os.environ.get("CHAOSCUT_BRAND_OVERLAY", "").strip()
    if explicit:
        for cand in expand_overlay_entry(Path(explicit)):
            if cand not in roots:
                roots.append(cand)
    raw = os.environ.get("AUTOMATEST_BRAIN_DIR", "").strip()
    if raw:
        cand = (Path(raw).expanduser() / "brand" / "automatest").resolve()
        if cand.is_dir() and cand not in roots:
            roots.append(cand)
    for cand in overlay_path_entries():
        if cand not in roots:
            roots.append(cand)
    return roots


def _candidate_rel_paths(rel: str) -> list[str]:
    """Map an old in-repo relative path to candidate relative paths inside an overlay."""
    rel = rel.strip("/")
    cands = [rel, f"from-chaos-cut/{rel}"]
    if rel.startswith("shared/brand-logos/"):
        tail = rel[len("shared/brand-logos/"):]
        cands.append(f"logos/{tail}")
    if rel.startswith("shared/characters/"):
        tail = rel[len("shared/characters/"):]
        cands.append(f"characters/{tail}")
    if rel.startswith("shared/brand/"):
        parts = rel.split("/", 3)
        if len(parts) == 4:
            cands.append(parts[3])
        elif len(parts) == 3:
            cands.append(".")
    if rel.startswith("shared/"):
        tail = rel[len("shared/"):]
        cands.append(f"from-chaos-cut/{tail}")
    if rel.startswith("docs/setup/"):
        tail = rel[len("docs/setup/"):]
        cands.append(f"from-chaos-cut/{tail}")
    parts = rel.split("/")
    if len(parts) >= 4 and parts[0] == "skills" and parts[2] == "references":
        cands.append(f"from-chaos-cut/skills/{parts[1]}-references/{'/'.join(parts[3:])}")
    return cands


def overlay_candidate(rel: str) -> Path | None:
    """Return the first existing overlay location for an old in-repo relative path."""
    rel_clean = rel.strip("/")
    if not rel_clean or ".." in Path(rel_clean).parts:
        return None
    cands = _candidate_rel_paths(rel_clean)
    for root in _overlay_roots():
        for c in cands:
            p = root if c == "." else root / c
            if p.exists():
                return p
        if rel_clean.startswith("skills/"):
            tail = rel_clean[len("skills/"):]
            fcc = root / "from-chaos-cut"
            if fcc.is_dir() and not fcc.is_symlink():
                for grp in sorted(fcc.iterdir()):
                    if grp.is_dir() and not grp.is_symlink() and grp.name != "skills":
                        p = grp / tail
                        if p.exists():
                            return p
            if root.parent.name == "brand" and not root.parent.is_symlink():
                brain_skill = root.parent.parent / rel_clean
                if brain_skill.exists():
                    return brain_skill
    return None


def _safe_contained(base: Path, rel: str | Path) -> Path:
    """Resolve rel under base, rejecting absolute paths, '..' segments, and symlink escapes."""
    rel_p = Path(str(rel))
    if not str(rel).strip() or rel_p.is_absolute() or ".." in rel_p.parts:
        raise ValueError(f"Unsafe or escaping relative path: {rel!r}")
    base_res = base.resolve()
    cand = base / rel_p
    cand.resolve().relative_to(base_res)
    return cand


def _is_within_any_overlay(cand: Path) -> bool:
    cand_res = cand.resolve()
    for root in _overlay_roots():
        root_res = root.resolve()
        try:
            cand_res.relative_to(root_res)
            return True
        except ValueError:
            pass
        if root.parent.name == "brand" and not root.parent.is_symlink():
            try:
                cand_res.relative_to(root.parent.parent.resolve())
                return True
            except ValueError:
                pass
    return False


def legacy_path(rel: str | Path, repo_root: Path | None = None) -> Path:
    """Resolve an old in-repo path: the repo copy if present, else the overlay copy."""
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    rel_s = str(rel)
    local = _safe_contained(root, rel_s)
    if local.exists():
        return local
    cand = overlay_candidate(rel_s)
    if cand is not None and cand.exists() and _is_within_any_overlay(cand):
        return cand
    return local


def episode_pack_dir(episode_slug: str, repo_root: Path | None = None) -> Path:
    """Return the episode pack directory from the repo or a configured overlay."""
    return legacy_path(f"episodes/{episode_slug}", repo_root)


def registry_logo_path(registry_path: Path, rel: str) -> Path:
    """Resolve a logo file named by shared/brand-logos/registry.json."""
    registry_path = Path(registry_path)
    local = _safe_contained(registry_path.parent, rel)
    if local.exists():
        return local
    try:
        reg_rel = registry_path.resolve().parent.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return local
    cand = overlay_candidate(reg_rel + "/" + rel)
    if cand is not None and cand.exists() and _is_within_any_overlay(cand):
        return cand
    return local
