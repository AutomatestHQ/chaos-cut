#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shift-left policy gate auditing router-vs-leaf skill invocation visibility
and plugin cache digest parity for ChaosCut.

Pure-stdlib utility disjoint from scripts/ci/check_l1_skill_budget.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
MAX_READ_BYTES = 2 * 1024 * 1024

# Model-visible primary entry/router skills.
PRIMARY_ROUTERS = frozenset(
    {
        "video-producer",
        "shorts-producer",
        "brand-video-pipeline",
        "iterative-production-loop",
        "environment-preparation",
    }
)

NAME_RE = re.compile(r"^name\s*:\s*(.+?)\s*$", re.MULTILINE)
DESC_RE = re.compile(r"^description\s*:\s*(.+?)\s*$", re.MULTILINE)
DMI_RE = re.compile(r"^disable-model-invocation\s*:\s*(.+?)\s*$", re.MULTILINE)
ALLOW_IMPLICIT_RE = re.compile(
    r"^\s*allow_implicit_invocation\s*:\s*(.+?)\s*$", re.MULTILINE
)


def _read_regular_bytes(path: Path, max_bytes: int = MAX_READ_BYTES) -> bytes:
    """Safely read a regular non-symlink file using O_NOFOLLOW|O_NONBLOCK."""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    fd = os.open(os.fspath(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Non-regular file rejected: {path}")
        if st.st_size > max_bytes:
            raise ValueError(f"File exceeds {max_bytes} byte safety cap: {path}")
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                raise ValueError(f"File exceeds {max_bytes} byte safety cap: {path}")
            chunks.append(buf)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _read_regular_text(path: Path) -> str:
    return _read_regular_bytes(path).decode("utf-8")


def _extract_frontmatter(md_text: str) -> str:
    if not md_text.startswith("---\n"):
        return ""
    end = md_text.find("\n---\n", 4)
    if end == -1:
        return ""
    return md_text[4:end]


def _unquote(val: str) -> str:
    val = val.strip()
    if (val.startswith('"') and val.endswith('"')) or (
        val.startswith("'") and val.endswith("'")
    ):
        return val[1:-1]
    return val


def _parse_skill_meta(md_path: Path) -> dict[str, Any]:
    text = _read_regular_text(md_path)
    fm = _extract_frontmatter(text)
    name_m = NAME_RE.search(fm)
    desc_m = DESC_RE.search(fm)
    dmi_m = DMI_RE.search(fm)

    name = _unquote(name_m.group(1)) if name_m else md_path.parent.name
    desc = _unquote(desc_m.group(1)) if desc_m else ""
    dmi_raw = dmi_m.group(1).strip() if dmi_m else None

    if dmi_raw is None:
        dmi_state = "missing"
    elif dmi_raw == "true":
        dmi_state = "true"
    elif dmi_raw == "false":
        dmi_state = "false"
    elif dmi_raw.lower() in ('"true"', "'true'", '"false"', "'false'"):
        dmi_state = "quoted_bool"
    else:
        dmi_state = "invalid"

    return {
        "name": name,
        "description": desc,
        "description_bytes": len(desc.encode("utf-8")),
        "dmi_raw": dmi_raw,
        "dmi_state": dmi_state,
    }


def _check_codex_sidecar(skill_dir: Path) -> str:
    agents_dir = skill_dir / "agents"
    sidecar = agents_dir / "openai.yaml"
    if agents_dir.is_symlink() or sidecar.is_symlink():
        return "symlink_forbidden"
    if not sidecar.is_file():
        return "missing"
    text = _read_regular_text(sidecar)
    m = ALLOW_IMPLICIT_RE.search(text)
    if not m:
        return "missing_policy_key"
    raw = m.group(1).strip()
    if raw == "false":
        return "false"
    if raw == "true":
        return "true"
    return "invalid"


def audit_skill_invocation_policy(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    root = repo_root.resolve()
    skills_dir = root / "skills"
    skill_dir_entries = sorted(skills_dir.glob("*/SKILL.md")) if skills_dir.is_dir() else []
    skill_paths = [root / "SKILL.md", *skill_dir_entries]

    routers: list[dict[str, Any]] = []
    leaf_skills: list[dict[str, Any]] = []
    violations: list[dict[str, str]] = []
    projected_l1_savings_bytes = 0
    total_leaf_count = 0

    for sf in skill_paths:
        if sf.is_symlink() or (sf != root / "SKILL.md" and sf.parent.is_symlink()):
            rel = sf.relative_to(root).as_posix()
            violations.append(
                {
                    "path": rel,
                    "code": "SYMLINK_FORBIDDEN",
                    "message": f"Skill file {rel} must be a regular file, not a symlink",
                }
            )
            continue
        if not sf.is_file():
            continue
        rel = sf.relative_to(root).as_posix()
        meta = _parse_skill_meta(sf)
        is_router = sf == root / "SKILL.md" or meta["name"] in PRIMARY_ROUTERS

        if is_router:
            routers.append({"path": rel, **meta})
            if meta["dmi_state"] == "quoted_bool":
                violations.append(
                    {
                        "path": rel,
                        "code": "INVALID_DISABLE_MODEL_INVOCATION_TYPE",
                        "message": f"Quoted boolean {meta['dmi_raw']} forbidden",
                    }
                )
            elif meta["dmi_state"] == "true":
                violations.append(
                    {
                        "path": rel,
                        "code": "PRIMARY_ROUTER_HIDDEN",
                        "message": f"Primary router {meta['name']} must remain model-visible",
                    }
                )
            continue

        total_leaf_count += 1
        sidecar_state = _check_codex_sidecar(sf.parent)
        entry = {"path": rel, **meta, "codex_allow_implicit_invocation": sidecar_state}
        leaf_skills.append(entry)

        if meta["dmi_state"] != "true":
            projected_l1_savings_bytes += meta["description_bytes"]
            code = (
                "INVALID_DISABLE_MODEL_INVOCATION_TYPE"
                if meta["dmi_state"] == "quoted_bool"
                else "LEAF_SKILL_MISSING_DISABLE_MODEL_INVOCATION"
            )
            violations.append(
                {
                    "path": rel,
                    "code": code,
                    "message": (
                        f"Leaf skill {meta['name']} requires bare boolean "
                        "disable-model-invocation: true"
                    ),
                }
            )
        if sidecar_state != "false":
            violations.append(
                {
                    "path": rel,
                    "code": "LEAF_SKILL_MISSING_CODEX_SIDECAR",
                    "message": (
                        f"Leaf skill {meta['name']} requires agents/openai.yaml "
                        "with allow_implicit_invocation: false"
                    ),
                }
            )

    return {
        "skill_count": len([p for p in skill_paths if p.is_file() and not p.is_symlink()]),
        "skills_dir_count": len(skill_dir_entries),
        "router_count": len(routers),
        "leaf_count": total_leaf_count,
        "projected_l1_savings_bytes": projected_l1_savings_bytes,
        "violation_count": len(violations),
        "violations": violations,
        "routers": routers,
    }


def _tree_digest(directory: Path) -> str:
    """Deterministic SHA-256 over regular files only; rejects symlinks inside the tree."""
    hasher = hashlib.sha256()
    if directory.is_symlink():
        raise ValueError(f"Symlink directory forbidden: {directory}")
    if not directory.is_dir():
        return ""
    rel_files: list[tuple[str, Path]] = []
    for cur_root, dirnames, filenames in os.walk(directory, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in {".git", "__pycache__"})
        cur_path = Path(cur_root)
        for dname in dirnames:
            if (cur_path / dname).is_symlink():
                raise ValueError(f"Symlink directory forbidden: {cur_path / dname}")
        for fname in sorted(filenames):
            fpath = cur_path / fname
            if fpath.is_symlink():
                raise ValueError(f"Symlink file forbidden: {fpath}")
            rel = fpath.relative_to(directory).as_posix()
            rel_files.append((rel, fpath))
    rel_files.sort(key=lambda item: item[0])
    for rel, fpath in rel_files:
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(_read_regular_bytes(fpath))
        hasher.update(b"\0")
    return hasher.hexdigest()


def check_installed_cache_parity(source_dir: Path, installed_dir: Path) -> dict[str, Any]:
    """Catch version-keyed plugin cache drift on content-only commits (hookify guard)."""
    if source_dir.is_symlink() or installed_dir.is_symlink():
        return {
            "in_sync": False,
            "reason": "SYMLINK_FORBIDDEN",
            "source_sha256": None,
            "installed_sha256": None,
        }
    src = source_dir.resolve()
    inst = installed_dir.resolve()
    if not src.is_dir():
        return {"in_sync": False, "reason": "SOURCE_MISSING", "source_sha256": None, "installed_sha256": None}
    try:
        src_digest = _tree_digest(src)
    except ValueError:
        return {"in_sync": False, "reason": "SYMLINK_FORBIDDEN", "source_sha256": None, "installed_sha256": None}
    if not inst.is_dir():
        return {
            "in_sync": False,
            "reason": "INSTALLED_CACHE_MISSING",
            "source_sha256": src_digest,
            "installed_sha256": None,
        }
    try:
        inst_digest = _tree_digest(inst)
    except ValueError:
        return {
            "in_sync": False,
            "reason": "SYMLINK_FORBIDDEN",
            "source_sha256": src_digest,
            "installed_sha256": None,
        }
    in_sync = src_digest == inst_digest
    return {
        "in_sync": in_sync,
        "reason": "OK" if in_sync else "PLUGIN_CACHE_DIGEST_DRIFT",
        "source_sha256": src_digest,
        "installed_sha256": inst_digest,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--report-only", action="store_true", help="Report findings and exit 0")
    parser.add_argument("--enforce", action="store_true", help="Exit 1 when policy violations exist")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    args = parser.parse_args(argv)

    report = audit_skill_invocation_policy(args.repo_root)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"Skill invocation audit: {report['skill_count']} skills "
            f"({report['router_count']} routers, {report['leaf_count']} leaf), "
            f"projected_l1_savings_bytes={report['projected_l1_savings_bytes']}, "
            f"violations={report['violation_count']}"
        )

    if args.enforce and not args.report_only and report["violation_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
