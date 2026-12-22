#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Auto-detect and atomically repair dangling worktree `shared` symlinks in episode workdirs."""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path
from typing import TextIO

DEFAULT_TARGETS: tuple[str, ...] = ("shared", "episode/shared")


def repair_shared_symlinks(
    workdir: Path,
    repo_root: Path | None = None,
    *,
    targets: tuple[str, ...] = DEFAULT_TARGETS,
    stream: TextIO | None = None,
) -> list[dict[str, str]]:
    """Inspect `workdir/shared` and `workdir/episode/shared` and atomically repoint dangling symlinks.

    Never deletes episode files. Fails fast with an explicit fix-next if `<repo_root>/shared` is missing.
    """
    wd = Path(workdir)
    root = (Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]).resolve()
    canonical_shared = root / "shared"
    err_stream = sys.stderr if stream is None else stream
    repaired: list[dict[str, str]] = []

    for rel in targets:
        link_path = wd / rel
        if not link_path.is_symlink():
            continue
        if link_path.exists():
            continue
        old_target = os.readlink(link_path)
        if not canonical_shared.is_dir():
            raise FileNotFoundError(
                f"Cannot repair dangling symlink {link_path} -> {old_target}: "
                f"canonical shared directory not found at {canonical_shared}. "
                "fix-next: run from a valid chaos-cut checkout containing shared/."
            )
        print(
            f"WARN worktree_symlink_guard: repairing dangling symlink {link_path} ({old_target}) -> {canonical_shared}",
            file=err_stream,
        )
        tmp_link = link_path.parent / f".shared_repair_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        try:
            os.symlink(str(canonical_shared), tmp_link)
            os.replace(tmp_link, link_path)
        except Exception:
            if tmp_link.is_symlink() or tmp_link.exists():
                try:
                    tmp_link.unlink()
                except OSError:
                    pass
            raise
        repaired.append(
            {
                "path": str(link_path),
                "old_target": old_target,
                "new_target": str(canonical_shared),
            }
        )
    return repaired


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("workdir", type=Path, help="Episode workdir to inspect (checks shared and episode/shared)")
    ap.add_argument("--repo-root", type=Path, default=None, help="Canonical chaos-cut checkout root")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        repaired = repair_shared_symlinks(args.workdir, args.repo_root)
    except FileNotFoundError as exc:
        print(f"ERROR worktree_symlink_guard: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"ok": True, "repaired": repaired}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
