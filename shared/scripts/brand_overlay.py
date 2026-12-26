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
import re
import stat
from pathlib import Path
from typing import Any

from brand_overlay_paths import _safe_contained, expand_overlay_entry, overlay_path_entries

REPO_ROOT = Path(__file__).resolve().parents[2]
NEUTRAL_BRAND_JSON = REPO_ROOT / "shared" / "brand" / "brand.json"
MAX_BRAND_JSON_BYTES = 1 * 1024 * 1024
_PLACEHOLDER_SEG_RE = re.compile(r"^<[A-Za-z0-9._-]+>$")

_AUTOMATEST_BRAIN = ("AUTOMATEST_BRAIN_DIR", Path("brand") / "automatest")

# brand ids that name the same brand
_BRAND_ALIASES = {"omg": "retro", "retro": "retro", "automatest": "automatest"}


def _norm_brand(value: str) -> str:
    v = value.strip().lower()
    return _BRAND_ALIASES.get(v, v)


def _safe_read_json_file(path: Path, max_bytes: int = MAX_BRAND_JSON_BYTES) -> Any:
    """Read a regular UTF-8 JSON file without following symlinks or exceeding max_bytes."""
    if path.is_symlink():
        raise OSError(f"Refusing symlink JSON path: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Refusing non-regular JSON path: {path}")
        if st.st_size > max_bytes:
            raise ValueError(f"JSON file exceeds {max_bytes} B cap: {path}")
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as fh:
        raw = fh.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"JSON file exceeds {max_bytes} B cap: {path}")
    return json.loads(raw.decode("utf-8"))


def overlay_brand_names(overlay: Path) -> set[str]:
    """Brand names an overlay directory identifies itself with (folder name and kit ids)."""
    names = {_norm_brand(overlay.name)}
    for filename in ("brand-kit.json", "brand.json"):
        f = overlay / filename
        if f.is_symlink() or not f.is_file():
            continue
        try:
            data = _safe_read_json_file(f)
        except (OSError, ValueError, RecursionError):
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


def _has_symlink_component(path: Path) -> bool:
    """Return True if path or any existing parent component is a symlink."""
    cur = path
    while True:
        if cur.is_symlink():
            return True
        parent = cur.parent
        if parent == cur:
            return False
        cur = parent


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
                return None
            return expanded[0]

    entries = overlay_path_entries()
    if brand_id:
        key = brand_id.strip().lower()
        if key == "automatest":
            env_var, subpath = _AUTOMATEST_BRAIN
            root = os.environ.get(env_var, "").strip()
            if root:
                raw_p = Path(root).expanduser()
                brand_dir = raw_p / "brand"
                target_p = raw_p / subpath
                if not _has_symlink_component(raw_p) and not brand_dir.is_symlink() and not target_p.is_symlink():
                    candidate = target_p.resolve()
                    if candidate.is_dir():
                        return candidate
        want = _norm_brand(key)
        for entry in entries:
            if want in overlay_brand_names(entry):
                return entry
        return None

    root = os.environ.get(_AUTOMATEST_BRAIN[0], "").strip()
    if root:
        raw_p = Path(root).expanduser()
        brand_dir = raw_p / "brand"
        target_p = raw_p / _AUTOMATEST_BRAIN[1]
        if not _has_symlink_component(raw_p) and not brand_dir.is_symlink() and not target_p.is_symlink():
            candidate = target_p.resolve()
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
            if candidate.is_file() and not candidate.is_symlink():
                data = _safe_read_json_file(candidate)
                if not isinstance(data, dict):
                    raise ValueError(f"Brand kit root must be an object: {candidate}")
                data["_overlay_source"] = str(candidate)
                return data
    data = _safe_read_json_file(NEUTRAL_BRAND_JSON)
    if not isinstance(data, dict):
        raise ValueError(f"Neutral brand config must be an object: {NEUTRAL_BRAND_JSON}")
    data["_overlay_source"] = "neutral-default"
    return data


def resolve_asset(rel_path: str, brand_id: str | None = None) -> Path | None:
    """Resolve an asset path from the active overlay first, then the public repo."""
    overlay = resolve_overlay_dir(brand_id)
    if overlay is not None:
        try:
            candidate = _safe_contained(overlay, rel_path)
        except ValueError:
            return None
        if candidate.exists():
            return candidate
    try:
        fallback = _safe_contained(REPO_ROOT, rel_path)
    except ValueError:
        return None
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
    ap.add_argument("--verify-links", action="store_true", help="Verify local relative links and chaos:// URIs across SKILL.md files")
    args = ap.parse_args(argv)
    if args.verify_links:
        rep = verify_skill_links()
        print(json.dumps(rep, indent=2))
        return 0 if rep["counts"]["BROKEN"] == 0 else 1
    if args.resolve:
        hit = resolve_asset(args.resolve, args.brand)
        if hit is None:
            import brand_overlay_paths

            try:
                cand = brand_overlay_paths.legacy_path(args.resolve)
            except ValueError:
                return 1
            if cand.exists():
                hit = cand
        if hit is not None:
            print(hit)
            return 0
        return 1
    print(json.dumps(overlay_status(args.brand), indent=2))
    return 0


def resolve_chaos_uri(uri: str, repo_root: Path | str | None = None) -> dict[str, str | None]:
    """Resolve logical chaos://<repo-id>/<path> URIs for ChaosCut and brand overlays."""
    import re as _re

    root = Path(repo_root).resolve() if repo_root is not None else Path(__file__).resolve().parents[2]
    if not isinstance(uri, str) or not uri.startswith("chaos://"):
        return {"uri": str(uri), "status": "BROKEN", "path": None, "reason": "invalid_scheme"}
    rest = uri[len("chaos://") :]
    if "/" not in rest:
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "missing_path"}
    repo_id, rel_path = rest.split("/", 1)
    rel_clean = rel_path.split("#", 1)[0].strip()
    if not repo_id or not rel_clean:
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "empty_segment"}
    if repo_id in (".", "..") or not _re.fullmatch(r"[A-Za-z0-9._-]+", repo_id):
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "invalid_repo_id"}
    if "\\" in rel_clean or rel_clean.startswith("/") or ".." in Path(rel_clean).parts:
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "path_traversal"}

    if repo_id == "chaos-cut":
        target = (root / rel_clean).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            return {"uri": uri, "status": "BROKEN", "path": None, "reason": "escapes_root"}
        if target.exists():
            return {"uri": uri, "status": "RESOLVED", "path": str(target)}
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "missing_target"}

    if repo_id == "brand-overlay":
        ov_root = resolve_overlay_dir()
        if ov_root is None:
            legacy_env = os.environ.get("CHAOS_BRAND_OVERLAY", "").strip()
            if legacy_env:
                raw_ov = Path(legacy_env).expanduser()
                if ".." in raw_ov.parts or _has_symlink_component(raw_ov):
                    return {"uri": uri, "status": "BROKEN", "path": None, "reason": "symlink_overlay"}
                cand_ov = raw_ov.resolve()
                if cand_ov.is_dir():
                    ov_root = cand_ov
        if ov_root is not None:
            if _has_symlink_component(ov_root):
                return {"uri": uri, "status": "BROKEN", "path": None, "reason": "symlink_overlay"}
            ov_root = ov_root.resolve()
            if "<" in rel_clean or ">" in rel_clean:
                if any(ord(ch) < 32 or ord(ch) == 127 for ch in rel_clean):
                    return {"uri": uri, "status": "BROKEN", "path": None, "reason": "control_char"}
                parts = [seg for seg in rel_clean.split("/") if seg != ""]
                if not parts or any(seg in (".", "..") for seg in parts):
                    return {"uri": uri, "status": "BROKEN", "path": None, "reason": "invalid_placeholder_path"}
                prefix_parts: list[str] = []
                in_placeholders = False
                for seg in parts:
                    if "<" in seg or ">" in seg:
                        if not _PLACEHOLDER_SEG_RE.fullmatch(seg) or seg[1:-1] in (".", ".."):
                            return {"uri": uri, "status": "BROKEN", "path": None, "reason": "invalid_placeholder_segment"}
                        in_placeholders = True
                    elif not in_placeholders:
                        prefix_parts.append(seg)
                cur = ov_root
                for seg in prefix_parts:
                    cur = cur / seg
                    if cur.is_symlink():
                        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "symlink_prefix"}
                try:
                    cur.resolve(strict=False).relative_to(ov_root)
                except ValueError:
                    return {"uri": uri, "status": "BROKEN", "path": None, "reason": "escapes_overlay"}
                if ov_root.exists():
                    return {"uri": uri, "status": "RESOLVED", "path": str(ov_root)}
                return {"uri": uri, "status": "OPTIONAL_ABSENT", "path": None}
            cand = (ov_root / rel_clean).resolve()
            try:
                cand.relative_to(ov_root)
            except ValueError:
                return {"uri": uri, "status": "BROKEN", "path": None, "reason": "escapes_overlay"}
            if cand.exists():
                return {"uri": uri, "status": "RESOLVED", "path": str(cand)}
        return {"uri": uri, "status": "OPTIONAL_ABSENT", "path": None}

    sib_root = (root.parent / repo_id).resolve()
    try:
        sib_root.relative_to(root.parent.resolve())
    except ValueError:
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "escapes_workspace"}
    sib = (sib_root / rel_clean).resolve()
    try:
        sib.relative_to(sib_root)
    except ValueError:
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "escapes_sibling"}
    if sib.exists():
        return {"uri": uri, "status": "RESOLVED", "path": str(sib)}
    return {"uri": uri, "status": "OPTIONAL_ABSENT", "path": None}


def verify_skill_links(repo_root: Path | str | None = None) -> dict[str, object]:
    """Scan all SKILL.md files and verify local relative links and chaos:// URIs."""
    import re as _re

    root = Path(repo_root).resolve() if repo_root is not None else Path(__file__).resolve().parents[2]
    skill_files = [root / "SKILL.md"] + sorted((root / "skills").glob("*/SKILL.md"))
    counts = {"RESOLVED": 0, "OPTIONAL_ABSENT": 0, "BROKEN": 0}
    broken_details: list[str] = []
    link_re = _re.compile(r"\[[^\]]+\]\(([^)\s]+)\)")
    for sf in skill_files:
        if not sf.exists():
            continue
        text = sf.read_text(encoding="utf-8")
        stripped = _re.sub(r"```.*?```", "", text, flags=_re.S)
        for m in link_re.finditer(stripped):
            raw_t = m.group(1).strip()
            t = raw_t.split("#", 1)[0].strip()
            if not t or t.startswith(("http://", "https://", "mailto:")):
                continue
            if t.startswith("chaos://"):
                res = resolve_chaos_uri(t, repo_root=root)
                st = str(res["status"])
                counts[st] = counts.get(st, 0) + 1
                if st == "BROKEN":
                    broken_details.append(f"{sf.relative_to(root)} -> {raw_t}")
            else:
                cand = (sf.parent / t).resolve()
                try:
                    cand.relative_to(root)
                    in_root = True
                except ValueError:
                    in_root = False
                if in_root and cand.exists():
                    counts["RESOLVED"] += 1
                else:
                    counts["BROKEN"] += 1
                    broken_details.append(f"{sf.relative_to(root)} -> {raw_t}")
    return {"counts": counts, "broken": broken_details}


if __name__ == "__main__":
    raise SystemExit(main())
