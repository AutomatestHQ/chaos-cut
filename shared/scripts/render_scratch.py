#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Episode render scratch ledger. Scratch stays off the root disk and rejected variants are deleted."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

FLOOR_BYTES = 20 * 1024 * 1024 * 1024
EPISODE_BUDGET_BYTES = 10 * 1024 * 1024 * 1024


def _is_root_scratch(path: Path) -> bool:
    resolved = path.resolve()
    text = str(resolved)
    return text == "/" or text == "/tmp" or text.startswith("/tmp/")


def default_scratch_dir(episode_dir: Path) -> Path:
    env = os.environ.get("CHAOSCUT_SCRATCH_DIR")
    if env:
        root = Path(env)
    else:
        root = episode_dir / "work" / "scratch"
    if _is_root_scratch(root) and os.environ.get("CHAOSCUT_ALLOW_CPU_TESTS") != "1":
        raise SystemExit(f"render_scratch: refusing root-disk scratch {root}")
    return root


def ledger_path(episode_dir: Path) -> Path:
    return episode_dir / "work" / "renders.jsonl"


def _read_ledger(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _write_ledger(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def free_bytes(path: Path) -> int:
    usage = shutil.disk_usage(path if path.exists() else path.parent)
    return int(usage.free)


def guard(episode_dir: Path, scratch: Path, estimate_bytes: int = 0) -> None:
    scratch.mkdir(parents=True, exist_ok=True)
    if _is_root_scratch(scratch) and os.environ.get("CHAOSCUT_ALLOW_CPU_TESTS") != "1":
        raise SystemExit(f"render_scratch: scratch {scratch} is on the root disk")
    need = max(FLOOR_BYTES, int(estimate_bytes) * 2)
    free = free_bytes(scratch)
    if free < need and os.environ.get("CHAOSCUT_ALLOW_CPU_TESTS") != "1":
        raise SystemExit(
            f"render_scratch: free space {free} B is below floor {need} B on {scratch}"
        )
    prune_episode(episode_dir, scratch)


def record_variant(episode_dir: Path, path: Path, *, job: str, status: str) -> dict:
    scratch = default_scratch_dir(episode_dir)
    if not _inside(path, scratch) and not _inside(path, episode_dir / "work"):
        raise SystemExit(f"render_scratch: refusing to ledger path outside scratch: {path}")
    row = {
        "path": str(path),
        "size": path.stat().st_size if path.is_file() else 0,
        "job": job,
        "status": status,
        "sha256": _sha256(path) if path.is_file() else "",
    }
    led = ledger_path(episode_dir)
    rows = _read_ledger(led)
    rows.append(row)
    _write_ledger(led, rows)
    return row


def decide(episode_dir: Path, path: Path, status: str) -> None:
    if status not in {"accepted", "rejected"}:
        raise SystemExit("status must be accepted or rejected")
    scratch = default_scratch_dir(episode_dir)
    led = ledger_path(episode_dir)
    rows = _read_ledger(led)
    found = False
    for row in rows:
        if Path(row["path"]) == path:
            row["status"] = status
            found = True
    if not found:
        raise SystemExit(f"render_scratch: {path} is not in the ledger")
    _write_ledger(led, rows)
    if status == "rejected":
        if not (_inside(path, scratch) or _inside(path, episode_dir / "work")):
            raise SystemExit("render_scratch: refusing delete outside scratch")
        if path.is_file():
            path.unlink()


def prune_episode(episode_dir: Path, scratch: Path) -> None:
    led = ledger_path(episode_dir)
    rows = _read_ledger(led)
    total = 0
    for row in rows:
        p = Path(row["path"])
        if p.is_file() and (_inside(p, scratch) or _inside(p, episode_dir / "work")):
            total += p.stat().st_size
    if total <= EPISODE_BUDGET_BYTES:
        return
    for row in rows:
        if total <= EPISODE_BUDGET_BYTES:
            break
        if row.get("status") == "accepted":
            continue
        p = Path(row["path"])
        if p.is_file() and (_inside(p, scratch) or _inside(p, episode_dir / "work")):
            total -= p.stat().st_size
            p.unlink()
            row["status"] = "pruned"
    _write_ledger(led, rows)


def sweep_job(scratch: Path) -> None:
    if not scratch.exists():
        return
    if not _inside(scratch, scratch):
        return
    # Only delete the job scratch directory itself, never parents or docker volumes.
    if scratch.is_dir() and scratch.name not in {"", ".", ".."}:
        shutil.rmtree(scratch)


def report(episode_dir: Path) -> str:
    scratch = default_scratch_dir(episode_dir)
    rows = _read_ledger(ledger_path(episode_dir))
    live = 0
    for row in rows:
        p = Path(row["path"])
        if p.is_file():
            live += p.stat().st_size
    msg = f"scratch_usage_bytes={live} ledger_rows={len(rows)} scratch={scratch}"
    print(msg)
    return msg


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_def = sub.add_parser("default-tmpdir")
    p_def.add_argument("--episode-dir", type=Path, required=True)
    p_g = sub.add_parser("guard")
    p_g.add_argument("--episode-dir", type=Path, required=True)
    p_g.add_argument("--scratch", type=Path, required=True)
    p_g.add_argument("--estimate-bytes", type=int, default=0)
    p_r = sub.add_parser("record")
    p_r.add_argument("--episode-dir", type=Path, required=True)
    p_r.add_argument("--path", type=Path, required=True)
    p_r.add_argument("--job", required=True)
    p_r.add_argument("--status", default="undecided")
    p_d = sub.add_parser("decide")
    p_d.add_argument("--episode-dir", type=Path, required=True)
    p_d.add_argument("--path", type=Path, required=True)
    p_d.add_argument("--status", required=True)
    p_s = sub.add_parser("sweep")
    p_s.add_argument("--scratch", type=Path, required=True)
    p_rep = sub.add_parser("report")
    p_rep.add_argument("--episode-dir", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "default-tmpdir":
        print(default_scratch_dir(a.episode_dir))
        return 0
    if a.cmd == "guard":
        guard(a.episode_dir, a.scratch, a.estimate_bytes)
        return 0
    if a.cmd == "record":
        record_variant(a.episode_dir, a.path, job=a.job, status=a.status)
        return 0
    if a.cmd == "decide":
        decide(a.episode_dir, a.path, a.status)
        return 0
    if a.cmd == "sweep":
        sweep_job(a.scratch)
        return 0
    if a.cmd == "report":
        report(a.episode_dir)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
