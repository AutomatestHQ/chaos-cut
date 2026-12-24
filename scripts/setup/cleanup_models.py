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
_HF_PRESERVE_SUBDIRS = ("snapshots", "blobs", "refs")


class _ArgParseError(Exception):
    """Raised internally by _JsonAwareParser instead of calling sys.exit directly."""


class _JsonAwareParser(argparse.ArgumentParser):
    def error(self, message):
        raise _ArgParseError(message)


def _is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    if hasattr(os.path, "isjunction"):
        try:
            return bool(os.path.isjunction(path))
        except OSError:
            return False
    return False


def _has_link_component(path: Path) -> bool:
    for cand in (path, *path.parents):
        if cand == cand.parent:
            break
        if _is_link(cand):
            return True
    return False


def _hf_hub_dir(env=None) -> Path:
    env = os.environ if env is None else env
    hf_home = env.get("HF_HOME") or "~/.cache/huggingface"
    return Path(os.path.expanduser(hf_home)) / "hub"


def _is_within(child: Path, root: Path) -> bool:
    if ".." in child.parts or ".." in root.parts:
        return False
    try:
        child.relative_to(root)
        return True
    except ValueError:
        return False


def _assert_safe_root(rr: Path, env: dict) -> None:
    if rr == rr.parent:
        raise ValueError(f"refusing unsafe managed root (filesystem root): {rr}")

    home_dirs: set[Path] = set()
    try:
        home_dirs.add(Path.home().resolve(strict=False))
    except RuntimeError:
        pass
    if env.get("HOME"):
        home_dirs.add(Path(os.path.expanduser(env["HOME"])).resolve(strict=False))
    for hd in home_dirs:
        if rr == hd or _is_within(hd, rr):
            raise ValueError(f"refusing unsafe managed root ($HOME or ancestor): {rr}")

    repo_root = _lock.REPO.resolve(strict=False)
    if _is_within(rr, repo_root) or _is_within(repo_root, rr):
        raise ValueError(f"refusing unsafe managed root (inside or containing REPO): {rr}")

    bin_raw = _lock.expand("${VP_BIN_DIR}", env)
    bin_candidates = {bin_raw.resolve(strict=False)}
    if ".." not in bin_raw.parts:
        bin_candidates.add(bin_raw)
    for bd in bin_candidates:
        if _is_within(bd, rr) or _is_within(rr, bd):
            raise ValueError(f"refusing unsafe managed root (conflicts with VP_BIN_DIR): {rr}")


def _resolve_safe_root(raw: Path, env: dict) -> Path | None:
    if ".." in raw.parts:
        raise ValueError(f"refusing managed root with parent traversal: {raw}")
    if _has_link_component(raw):
        return None
    rr = raw.resolve(strict=False)
    _assert_safe_root(rr, env)
    return rr


def _entry_size(path: Path) -> int:
    if _is_link(path):
        return 0
    if path.is_file():
        try:
            return path.lstat().st_size
        except OSError:
            return 0
    total = 0
    if path.is_dir():
        for dp, dns, fns in os.walk(path, topdown=True, followlinks=False):
            dp_path = Path(dp)
            dns[:] = [d for d in dns if not _is_link(dp_path / d)]
            for name in fns:
                fp = dp_path / name
                if not _is_link(fp):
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
        rr = _resolve_safe_root(r, env)
        if rr is not None and rr not in roots:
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
        if ".." in target.parts or _has_link_component(target):
            continue
        target_abs = target.resolve(strict=False)
        if _is_within(target_abs, repo_root):
            continue
        if not any(_is_within(target_abs, r) for r in roots):
            continue
        is_archive = bool(e.get("unzip")) or any(
            f.get("unpack") or f.get("path", "").endswith((".tar.gz", ".tgz", ".zip"))
            for f in e.get("files", [])
        )
        if is_archive:
            expected_dirs.add(target_abs)
            continue
        for spec in e.get("files", []):
            if spec.get("platforms") and plat not in spec["platforms"]:
                continue
            raw_rel = Path(spec["path"])
            if raw_rel.is_absolute() or ".." in raw_rel.parts or raw_rel.name in ("", ".", ".."):
                continue
            # Do NOT resolve() the leaf path: fetch_models creates symlinks into HF_HOME/hub/blobs.
            p = target_abs / raw_rel
            if any(_is_within(p, r) for r in roots):
                expected.add(p)
                expected.add(p.with_name(p.name + ".verified"))
                if e.get("bin"):
                    bin_rel = Path(e["bin"])
                    if not bin_rel.is_absolute() and ".." not in bin_rel.parts and bin_rel.name not in ("", ".", ".."):
                        expected.add(target_abs / bin_rel)
    return expected, expected_dirs, allowed_hf


def _find_managed_candidates(
    roots: list[Path],
    expected: set[Path],
    expected_dirs: set[Path],
    clean_partials: bool,
    prune_unlocked: bool,
    fonts_root: Path | None,
) -> tuple[int, int, list[dict], list[Path]]:
    kept_files = 0
    kept_bytes = 0
    items: list[dict] = []
    kept_symlinks: list[Path] = []

    for root in roots:
        if not root.exists() or _is_link(root):
            continue
        for dp, dns, fns in os.walk(root, topdown=True, followlinks=False):
            dp_path = Path(dp)
            # Never descend into symlinks/junctions pointing to directories; treat them as single entries.
            link_dirs = []
            for d in list(dns):
                p = dp_path / d
                if _is_link(p):
                    link_dirs.append(d)
                    dns.remove(d)
            for name in link_dirs + fns:
                p = dp_path / name
                is_link = _is_link(p)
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
                if fonts_root is not None and name == ".uuid" and root == fonts_root:
                    kept_files += 1
                    kept_bytes += sz
                    if is_link:
                        kept_symlinks.append(p)
                    continue
                if p_cmp in expected or any(_is_within(p_cmp, d) for d in expected_dirs):
                    kept_files += 1
                    kept_bytes += sz
                    if is_link:
                        kept_symlinks.append(p)
                    continue
                if prune_unlocked:
                    items.append({
                        "category": "unlocked",
                        "path": str(p),
                        "bytes": sz,
                        "reason": "symlink not in active profile lock" if is_link else "not locked in active profile",
                        "root": str(root),
                    })
                elif is_link:
                    kept_symlinks.append(p)
    return kept_files, kept_bytes, items, kept_symlinks


def _add_link_targets(link_path: Path, kept_blobs: set[Path]) -> bool:
    """Resolve symlink target into kept_blobs. Return False on OSError (fail-closed signal)."""
    try:
        raw_target = os.readlink(link_path)
        kept_blobs.add((link_path.parent / raw_target).resolve(strict=False))
        kept_blobs.add(link_path.resolve(strict=False))
        return True
    except OSError:
        return False


def _collect_kept_blob_targets(kept_snap_dirs: list[Path]) -> tuple[set[Path], bool]:
    kept_blobs: set[Path] = set()
    uncertain = False

    def _on_walk_error(_exc: OSError) -> None:
        nonlocal uncertain
        uncertain = True

    for snap_dir in kept_snap_dirs:
        if _is_link(snap_dir) or not snap_dir.is_dir():
            uncertain = True
            continue
        for dp, dns, fns in os.walk(snap_dir, topdown=True, followlinks=False, onerror=_on_walk_error):
            dp_path = Path(dp)
            for d in list(dns):
                dp_child = dp_path / d
                if _is_link(dp_child):
                    dns.remove(d)
                    if not _add_link_targets(dp_child, kept_blobs):
                        uncertain = True
            for name in fns:
                fp = dp_path / name
                if _is_link(fp):
                    if not _add_link_targets(fp, kept_blobs):
                        uncertain = True
                else:
                    kept_blobs.add(fp.resolve(strict=False))
    return kept_blobs, uncertain


def _find_hf_cache_candidates(
    hf_hub: Path,
    allowed_hf: dict[str, set[str]],
    clean_partials: bool,
    kept_symlinks: list[Path] | None = None,
) -> list[dict]:
    items: list[dict] = []
    if not hf_hub.is_dir() or _is_link(hf_hub):
        return items
    hub_root = hf_hub.resolve(strict=False)
    kept_snap_dirs: list[Path] = []
    extra_kept_snap_dirs: list[Path] = []
    repo_blob_dirs: list[Path] = []
    uncertain_shared_blobs = False

    top_blobs = hub_root / "blobs"
    has_top_blobs = top_blobs.is_dir() and not _is_link(top_blobs)

    for child in sorted(hub_root.iterdir()):
        name = child.name
        if name.startswith(("datasets--", "spaces--")):
            if _is_link(child) or not child.is_dir():
                uncertain_shared_blobs = True
                continue
            snaps = child / "snapshots"
            if _is_link(snaps):
                uncertain_shared_blobs = True
                continue
            if snaps.is_dir():
                try:
                    for rev_dir in sorted(snaps.iterdir()):
                        if _is_link(rev_dir) or not rev_dir.is_dir():
                            uncertain_shared_blobs = True
                        else:
                            extra_kept_snap_dirs.append(rev_dir)
                except OSError:
                    uncertain_shared_blobs = True
            continue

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
        if child.is_symlink() or _is_link(child) or not child.is_dir():
            uncertain_shared_blobs = True
            continue
        pinned_revs = allowed_hf[name]
        snaps = child / "snapshots"
        repo_uncertain = False
        if _is_link(snaps):
            repo_uncertain = True
            uncertain_shared_blobs = True
        elif snaps.is_dir():
            try:
                for rev_dir in sorted(snaps.iterdir()):
                    if rev_dir.name in pinned_revs:
                        if _is_link(rev_dir) or not rev_dir.is_dir():
                            repo_uncertain = True
                            uncertain_shared_blobs = True
                        else:
                            kept_snap_dirs.append(rev_dir)
                    else:
                        items.append({
                            "category": "hf-snapshot",
                            "path": str(rev_dir),
                            "bytes": _entry_size(rev_dir),
                            "reason": f"stale revision (pinned: {','.join(sorted(pinned_revs))})",
                            "root": str(hub_root),
                        })
            except OSError:
                repo_uncertain = True
                uncertain_shared_blobs = True
        repo_blobs = child / "blobs"
        if repo_blobs.is_dir() and not _is_link(repo_blobs) and not repo_uncertain:
            repo_blob_dirs.append(repo_blobs)

    kept_blobs, snap_uncertain = _collect_kept_blob_targets(kept_snap_dirs)
    extra_blobs, extra_uncertain = _collect_kept_blob_targets(extra_kept_snap_dirs)
    kept_blobs.update(extra_blobs)
    if snap_uncertain or extra_uncertain:
        uncertain_shared_blobs = True

    for link_path in kept_symlinks or ():
        if not _add_link_targets(link_path, kept_blobs):
            uncertain_shared_blobs = True

    blob_targets: list[tuple[Path, bool]] = []
    if has_top_blobs:
        blob_targets.append((top_blobs, uncertain_shared_blobs))
    for rb in repo_blob_dirs:
        blob_targets.append((rb, snap_uncertain))

    for bdir, skip_unreferenced in blob_targets:
        for dp, dns, fns in os.walk(bdir, topdown=True, followlinks=False):
            dp_path = Path(dp)
            dns[:] = [d for d in dns if not _is_link(dp_path / d)]
            for name in sorted(fns):
                if name == ".huggingface-shared-blobs":
                    continue
                bf = dp_path / name
                if _is_link(bf):
                    continue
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
                if skip_unreferenced:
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


def _rmtree_readonly(path: Path) -> None:
    def _handle(func, target, _exc):
        os.chmod(target, 0o700)
        func(target)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_handle)
    else:
        shutil.rmtree(path, onerror=_handle)


def _delete_item(item: dict) -> tuple[bool, int]:
    p = Path(item["path"])
    root_raw = Path(item["root"])
    if ".." in p.parts or p.name in ("", ".", ".."):
        raise RuntimeError(f"refusing to delete unsafe path: {p}")
    if ".." in root_raw.parts or _has_link_component(root_raw):
        raise RuntimeError(f"refusing to delete under unsafe/symlinked root: {root_raw}")
    root = root_raw.resolve(strict=False)
    # Safety check: parent must stay inside managed root with no symlink traversal.
    if _has_link_component(p.parent):
        raise RuntimeError(f"refusing to delete through symlinked parent outside managed root {root}: {p}")
    parent_resolved = p.parent.resolve(strict=False)
    if not _is_within(parent_resolved, root):
        raise RuntimeError(f"refusing to delete path outside managed root {root}: {p}")
    p_lex = parent_resolved / p.name
    if not _is_within(p_lex, root) or p_lex == root:
        raise RuntimeError(f"refusing to delete managed root or invalid path {root}: {p}")

    if p.is_symlink():
        p.unlink()
        return True, 0
    if hasattr(os.path, "isjunction") and os.path.isjunction(p):
        p.rmdir()
        return True, 0

    p_resolved = p.resolve(strict=False)
    if not _is_within(p_resolved, root) or p_resolved == root:
        raise RuntimeError(f"refusing to delete resolved path outside managed root {root}: {p}")
    if p.is_file():
        sz = item["bytes"]
        p.unlink()
        return True, sz
    if p.is_dir():
        sz = item["bytes"]
        _rmtree_readonly(p)
        return True, sz
    return False, 0


def _hf_preserved_dirs(hf_hub: Path, allowed_hf: dict[str, set[str]]) -> set[Path]:
    preserved: set[Path] = set()
    if not hf_hub.is_dir() or _is_link(hf_hub):
        return preserved
    hub_root = hf_hub.resolve(strict=False)
    preserved.add((hub_root / "blobs").resolve(strict=False))
    try:
        children = list(hub_root.iterdir())
    except OSError:
        return preserved
    for child in children:
        if _is_link(child) or not child.is_dir():
            continue
        if child.name in allowed_hf or child.name.startswith(("datasets--", "spaces--")):
            child_res = child.resolve(strict=False)
            preserved.add(child_res)
            for sub in _HF_PRESERVE_SUBDIRS:
                preserved.add((child_res / sub).resolve(strict=False))
    return preserved


def _remove_empty_dirs(roots: list[Path], preserve_dirs: set[Path] | None = None) -> None:
    preserve = preserve_dirs or set()
    for root in roots:
        if not root.is_dir() or _is_link(root):
            continue
        root_res = root.resolve(strict=False)
        for dp, dns, fns in os.walk(root, topdown=False, followlinks=False):
            p = Path(dp)
            if _is_link(p):
                continue
            p_res = p.resolve(strict=False)
            if p_res == root_res or p_res in preserve:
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
    raw_fonts = _lock.expand("${VP_FONTS_DIR}", env)
    fonts_root = None if _has_link_component(raw_fonts) else raw_fonts.resolve(strict=False)
    kept_files, kept_bytes, items, kept_symlinks = _find_managed_candidates(
        roots, expected, expected_dirs, clean_partials, prune_unlocked, fonts_root
    )

    hf_hub_raw = _hf_hub_dir(env)
    hf_hub_safe: Path | None = None
    if prune_hf_cache:
        hf_hub_safe = _resolve_safe_root(hf_hub_raw, env)
        if hf_hub_safe is not None:
            items.extend(_find_hf_cache_candidates(hf_hub_safe, allowed_hf, clean_partials, kept_symlinks=kept_symlinks))

    reclaimable_bytes = sum(it["bytes"] for it in items)
    deleted_count = 0
    deleted_bytes = 0
    if apply:
        for it in items:
            removed, removed_bytes = _delete_item(it)
            if removed:
                deleted_count += 1
                deleted_bytes += removed_bytes
        prune_roots = list(roots)
        preserve_dirs: set[Path] = set()
        if (
            prune_hf_cache
            and hf_hub_safe is not None
            and hf_hub_safe.is_dir()
            and not hf_hub_raw.is_symlink()
            and not _is_link(hf_hub_raw)
            and not hf_hub_safe.is_symlink()
            and not _is_link(hf_hub_safe)
        ):
            preserve_dirs.update(_hf_preserved_dirs(hf_hub_safe, allowed_hf))
            prune_roots.append(hf_hub_safe)
        _remove_empty_dirs(prune_roots, preserve_dirs=preserve_dirs)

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
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    want_json = "--json" in raw_argv
    ap = _JsonAwareParser(description="Inventory and safely prune ChaosCut model/weight caches.")
    ap.add_argument("--profile", choices=(*_lock.PROFILES, "all"), default="gpu")
    ap.add_argument("--apply", action="store_true", help="actually delete reported items (default is dry-run)")
    ap.add_argument("--clean-partials", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--prune-unlocked", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--prune-hf-cache", action="store_true", default=False,
                    help="also scan HF_HOME/hub for unlocked repos, stale revisions, and unreferenced blobs")
    ap.add_argument("--lock", default=None, help="optional path to models.lock.json")
    ap.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    try:
        args = ap.parse_args(raw_argv)
        want_json = bool(args.json)
        report = run_cleanup(
            profile=args.profile,
            apply=args.apply,
            clean_partials=args.clean_partials,
            prune_unlocked=args.prune_unlocked,
            prune_hf_cache=args.prune_hf_cache,
            lock_path=args.lock,
        )
    except _ArgParseError as exc:
        if want_json:
            print(json.dumps({"error": str(exc), "error_type": "ArgumentError", "exit_code": 2}, indent=2))
        else:
            ap.print_usage(sys.stderr)
            print(f"{ap.prog}: error: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        if want_json:
            print(json.dumps({"error": str(exc), "error_type": type(exc).__name__, "exit_code": 2}, indent=2))
        else:
            print(f"cleanup_models ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        if want_json:
            print(json.dumps({"error": str(exc), "error_type": type(exc).__name__, "exit_code": 1}, indent=2))
        else:
            print(f"cleanup_models ERROR: {exc}", file=sys.stderr)
        return 1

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
