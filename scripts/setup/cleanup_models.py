#!/usr/bin/env python3
"""cleanup_models.py: inventory and safely prune ChaosCut model/weight caches against docs/setup/models.lock.json.

Dry-run by default: reports what would be removed and bytes reclaimable without modifying anything.
Pass --apply only after inspecting the dry-run report.

Managed roots (explicitly scoped; external LLM weights such as ~/ai/models/ are never touched):
  - ${VP_MODELS_DIR} (default ~/.local/share/video-producer/models)
  - ${VP_TOOLS_DIR} (default ~/.local/share/video-producer/tools)
  - ${VP_FONTS_DIR} (default ~/.local/share/fonts/video-producer)
  - ${TORCH_HOME}/hub/checkpoints (default ~/.cache/torch/hub/checkpoints)
  - ${HF_HOME}/hub (default ~/.cache/huggingface/hub) — only scanned when --prune-hf-cache is passed

${VP_BIN_DIR} (~/.local/bin) is intentionally never pruned because it contains unrelated user binaries.
Symlinks inside managed roots are unlinked only; cleanup never follows symlinks outside a managed root.
"""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _lock  # noqa: E402

PARTIAL_SUFFIXES = (".part", ".tmp", ".incomplete")


def _hf_hub_dir(env=None) -> Path:
    env = os.environ if env is None else env
    hf_home = env.get("HF_HOME") or "~/.cache/huggingface"
    return Path(os.path.expanduser(hf_home)) / "hub"


def _is_within(child: Path, root: Path) -> bool:
    try:
        child.relative_to(root)
        return True
    except ValueError:
        return False


def _entry_size(path: Path) -> int:
    if path.is_symlink():
        return 0
    if path.is_file():
        try:
            return path.lstat().st_size
        except OSError:
            return 0
    total = 0
    if path.is_dir():
        for dp, dns, fns in os.walk(path, followlinks=False):
            for name in fns:
                fp = Path(dp) / name
                if not fp.is_symlink():
                    try:
                        total += fp.lstat().st_size
                    except OSError:
                        pass
    return total


def _managed_roots(env=None) -> list[Path]:
    env = os.environ if env is None else env
    raw = [
        _lock.expand("${VP_MODELS_DIR}", env),
        _lock.expand("${VP_TOOLS_DIR}", env),
        _lock.expand("${VP_FONTS_DIR}", env),
        _lock.expand("${TORCH_HOME}/hub/checkpoints", env),
    ]
    roots: list[Path] = []
    for r in raw:
        rr = r.resolve(strict=False)
        if rr not in roots:
            roots.append(rr)
    return roots


def _expected_locked_paths(lock: dict, profile: str, roots: list[Path], env=None) -> tuple[set[Path], set[Path], dict[str, set[str]]]:
    """Return (expected_files_under_managed_roots, expected_archive_dirs, allowed_hf_repos_to_revisions)."""
    env = os.environ if env is None else env
    plat = _lock.platform_tag()
    expected: set[Path] = set()
    expected_dirs: set[Path] = set()
    allowed_hf: dict[str, set[str]] = {}
    repo_root = _lock.REPO.resolve(strict=False)

    for _, e in _lock.selected(lock, profile=profile):
        if e.get("kind") in ("bundled", "system-font") or e.get("unresolved"):
            continue
        if e.get("kind") == "hf" and e.get("hf_cache") and e.get("repo") and e.get("revision"):
            folder = "models--" + e["repo"].replace("/", "--")
            allowed_hf.setdefault(folder, set()).add(str(e["revision"]))
        target_tpl = e.get("target_dir")
        if not target_tpl:
            continue
        target = _lock.expand(target_tpl, env)
        target_abs = target.resolve(strict=False)
        if _is_within(target_abs, repo_root):
            continue
        if not any(_is_within(target_abs, r) for r in roots):
            continue
        is_archive = any(
            f.get("unpack") or f.get("path", "").endswith((".tar.gz", ".tgz", ".zip"))
            for f in e.get("files", [])
        )
        if is_archive:
            expected_dirs.add(target_abs)
            continue
        for spec in e.get("files", []):
            if spec.get("platforms") and plat not in spec["platforms"]:
                continue
            # Do NOT resolve() the leaf path: fetch_models creates symlinks into HF_HOME/hub/blobs.
            p = target_abs / spec["path"]
            if any(_is_within(p, r) for r in roots):
                expected.add(p)
                expected.add(p.with_name(p.name + ".verified"))
                if e.get("bin"):
                    expected.add(target_abs / e["bin"])
    return expected, expected_dirs, allowed_hf


def _find_managed_candidates(
    roots: list[Path],
    expected: set[Path],
    expected_dirs: set[Path],
    clean_partials: bool,
    prune_unlocked: bool,
    fonts_root: Path,
) -> tuple[int, int, list[dict]]:
    kept_files = 0
    kept_bytes = 0
    items: list[dict] = []

    for root in roots:
        if not root.exists() or root.is_symlink():
            continue
        for dp, dns, fns in os.walk(root, topdown=True, followlinks=False):
            dp_path = Path(dp)
            # Never descend into symlinks pointing to directories; treat them as single entries.
            link_dirs = []
            for d in list(dns):
                p = dp_path / d
                if p.is_symlink():
                    link_dirs.append(d)
                    dns.remove(d)
            for name in link_dirs + fns:
                p = dp_path / name
                is_link = p.is_symlink()
                p_cmp = dp_path.resolve(strict=False) / name
                sz = _entry_size(p)
                if clean_partials and name.endswith(PARTIAL_SUFFIXES):
                    items.append({
                        "category": "partial",
                        "path": str(p),
                        "bytes": sz,
                        "reason": "incomplete download/temp file",
                        "root": str(root),
                    })
                    continue
                if name == ".uuid" and root == fonts_root:
                    kept_files += 1
                    kept_bytes += sz
                    continue
                if p_cmp in expected or any(_is_within(p_cmp, d) for d in expected_dirs):
                    kept_files += 1
                    kept_bytes += sz
                    continue
                if prune_unlocked:
                    items.append({
                        "category": "unlocked",
                        "path": str(p),
                        "bytes": sz,
                        "reason": "symlink not in active profile lock" if is_link else "not locked in active profile",
                        "root": str(root),
                    })
    return kept_files, kept_bytes, items


def _collect_kept_blob_targets(kept_snap_dirs: list[Path]) -> set[Path]:
    kept_blobs: set[Path] = set()
    for snap_dir in kept_snap_dirs:
        if not snap_dir.is_dir() or snap_dir.is_symlink():
            continue
        for dp, dns, fns in os.walk(snap_dir, followlinks=False):
            for name in fns:
                fp = Path(dp) / name
                if fp.is_symlink():
                    try:
                        raw_target = os.readlink(fp)
                        resolved = (fp.parent / raw_target).resolve(strict=False)
                        kept_blobs.add(resolved)
                    except OSError:
                        pass
                else:
                    kept_blobs.add(fp.resolve(strict=False))
    return kept_blobs


def _find_hf_cache_candidates(
    hf_hub: Path,
    allowed_hf: dict[str, set[str]],
    clean_partials: bool,
) -> list[dict]:
    items: list[dict] = []
    if not hf_hub.is_dir() or hf_hub.is_symlink():
        return items
    hub_root = hf_hub.resolve(strict=False)
    kept_snap_dirs: list[Path] = []
    blob_dirs: list[Path] = []

    top_blobs = hub_root / "blobs"
    if top_blobs.is_dir() and not top_blobs.is_symlink():
        blob_dirs.append(top_blobs)

    for child in sorted(hub_root.iterdir()):
        name = child.name
        if not name.startswith("models--"):
            continue
        if name not in allowed_hf:
            items.append({
                "category": "hf-repo",
                "path": str(child),
                "bytes": _entry_size(child),
                "reason": "Hugging Face repo not in active profile lock",
                "root": str(hub_root),
            })
            continue
        pinned_revs = allowed_hf[name]
        snaps = child / "snapshots"
        if snaps.is_dir() and not snaps.is_symlink():
            for rev_dir in sorted(snaps.iterdir()):
                if rev_dir.name in pinned_revs:
                    kept_snap_dirs.append(rev_dir)
                else:
                    items.append({
                        "category": "hf-snapshot",
                        "path": str(rev_dir),
                        "bytes": _entry_size(rev_dir),
                        "reason": f"stale revision (pinned: {','.join(sorted(pinned_revs))})",
                        "root": str(hub_root),
                    })
        repo_blobs = child / "blobs"
        if repo_blobs.is_dir() and not repo_blobs.is_symlink():
            blob_dirs.append(repo_blobs)

    kept_blobs = _collect_kept_blob_targets(kept_snap_dirs)
    for bdir in blob_dirs:
        for dp, _, fns in os.walk(bdir, followlinks=False):
            for name in sorted(fns):
                if name == ".huggingface-shared-blobs":
                    continue
                bf = Path(dp) / name
                resolved = bf.resolve(strict=False)
                if clean_partials and bf.name.endswith(PARTIAL_SUFFIXES):
                    items.append({
                        "category": "partial",
                        "path": str(bf),
                        "bytes": _entry_size(bf),
                        "reason": "incomplete Hugging Face blob download",
                        "root": str(hub_root),
                    })
                    continue
                if resolved not in kept_blobs:
                    items.append({
                        "category": "hf-blob",
                        "path": str(bf),
                        "bytes": _entry_size(bf),
                        "reason": "blob unreferenced by any kept locked snapshot",
                        "root": str(hub_root),
                    })
    return items


def _delete_item(item: dict) -> int:
    p = Path(item["path"])
    root = Path(item["root"]).resolve(strict=False)
    # Safety check: parent must stay strictly inside managed root.
    parent_resolved = p.parent.resolve(strict=False)
    if not (_is_within(parent_resolved, root) or parent_resolved == root):
        raise RuntimeError(f"refusing to delete path outside managed root {root}: {p}")
    if p.is_symlink():
        p.unlink()
        return 0
    if p.is_file():
        sz = item["bytes"]
        p.unlink()
        return sz
    if p.is_dir():
        sz = item["bytes"]
        shutil.rmtree(p)
        return sz
    return 0


def _remove_empty_dirs(roots: list[Path]) -> None:
    for root in roots:
        if not root.is_dir() or root.is_symlink():
            continue
        for dp, dns, fns in os.walk(root, topdown=False, followlinks=False):
            p = Path(dp)
            if p.resolve(strict=False) == root.resolve(strict=False):
                continue
            if p.is_symlink():
                continue
            try:
                if not any(p.iterdir()):
                    p.rmdir()
            except OSError:
                pass


def run_cleanup(
    profile: str = "gpu",
    apply: bool = False,
    clean_partials: bool = True,
    prune_unlocked: bool = True,
    prune_hf_cache: bool = False,
    lock_path=None,
    env=None,
) -> dict:
    env = os.environ if env is None else env
    lock = _lock.load(lock_path)
    roots = _managed_roots(env)
    expected, expected_dirs, allowed_hf = _expected_locked_paths(lock, profile, roots, env)
    fonts_root = _lock.expand("${VP_FONTS_DIR}", env).resolve(strict=False)
    kept_files, kept_bytes, items = _find_managed_candidates(roots, expected, expected_dirs, clean_partials, prune_unlocked, fonts_root)

    hf_hub = _hf_hub_dir(env)
    if prune_hf_cache:
        items.extend(_find_hf_cache_candidates(hf_hub, allowed_hf, clean_partials))

    reclaimable_bytes = sum(it["bytes"] for it in items)
    deleted_count = 0
    deleted_bytes = 0
    if apply:
        for it in items:
            deleted_bytes += _delete_item(it)
            deleted_count += 1
        prune_roots = list(roots)
        if prune_hf_cache and hf_hub.is_dir():
            prune_roots.append(hf_hub.resolve(strict=False))
        _remove_empty_dirs(prune_roots)

    public_items = [
        {"category": it["category"], "path": it["path"], "bytes": it["bytes"], "reason": it["reason"]}
        for it in items
    ]
    return {
        "mode": "apply" if apply else "dry-run",
        "profile": profile,
        "kept_files": kept_files,
        "kept_bytes": kept_bytes,
        "reclaimable_bytes": reclaimable_bytes,
        "items": public_items,
        "deleted_count": deleted_count,
        "deleted_bytes": deleted_bytes,
    }


def _fmt_bytes(n: int) -> str:
    val = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if val < 1024.0 or unit == "TiB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{n} B"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Inventory and safely prune ChaosCut model/weight caches.")
    ap.add_argument("--profile", choices=(*_lock.PROFILES, "all"), default="gpu")
    ap.add_argument("--apply", action="store_true", help="actually delete reported items (default is dry-run)")
    ap.add_argument("--clean-partials", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--prune-unlocked", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--prune-hf-cache", action="store_true", default=False,
                    help="also scan HF_HOME/hub for unlocked repos, stale revisions, and unreferenced blobs")
    ap.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = ap.parse_args(argv)

    report = run_cleanup(
        profile=args.profile,
        apply=args.apply,
        clean_partials=args.clean_partials,
        prune_unlocked=args.prune_unlocked,
        prune_hf_cache=args.prune_hf_cache,
    )
    if args.json:
        print(json.dumps(report, indent=2))
        return 0

    print(
        f"cleanup_models ({report['mode']}, profile={report['profile']}): "
        f"kept {report['kept_files']} locked file(s) ({_fmt_bytes(report['kept_bytes'])}), "
        f"{len(report['items'])} item(s) reclaimable ({_fmt_bytes(report['reclaimable_bytes'])})"
    )
    for it in report["items"]:
        print(f"  [{it['category']}] {_fmt_bytes(it['bytes']):>10s}  {it['path']}  ({it['reason']})")
    if report["mode"] == "apply":
        print(f"deleted {report['deleted_count']} item(s) ({_fmt_bytes(report['deleted_bytes'])})")
    elif report["items"]:
        print("dry-run only; re-run with --apply after reviewing the list above")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
