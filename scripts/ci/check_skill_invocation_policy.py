#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shift-left policy gate auditing router-vs-leaf skill invocation visibility
and plugin cache digest parity for ChaosCut.

Pure-stdlib utility disjoint from scripts/ci/check_l1_skill_budget.py.
"""
from __future__ import annotations

import argparse
import errno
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
DMI_RE = re.compile(
    r"""^(?:disable-model-invocation|"disable-model-invocation"|'disable-model-invocation')\s*:\s*(.*)$""",
    re.MULTILINE,
)
POLICY_HEADER_RE = re.compile(r"""^(?:policy|"policy"|'policy')\s*:\s*(?:#.*)?$""")
ALLOW_IMPLICIT_LINE_RE = re.compile(
    r"""^([ ]+)(?:allow_implicit_invocation|"allow_implicit_invocation"|'allow_implicit_invocation')\s*:\s*(.*)$"""
)
ANY_ALLOW_IMPLICIT_RE = re.compile(
    r"""^[ \t]*(?:allow_implicit_invocation|"allow_implicit_invocation"|'allow_implicit_invocation')\s*:""",
    re.MULTILINE,
)


class _SymlinkError(ValueError):
    """Internal sentinel distinguishing symlink rejections from I/O or non-regular errors."""


def _read_regular_bytes(path: Path, max_bytes: int = MAX_READ_BYTES) -> bytes:
    """Safely read a regular non-symlink file using O_NOFOLLOW|O_NONBLOCK."""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise _SymlinkError(f"Symlink file forbidden: {path}") from exc
        raise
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


def _strip_yaml_inline_comment(raw: str) -> str:
    """Strip unquoted inline YAML `# ...` comment while preserving quoted scalars."""
    s = raw.strip()
    if not s:
        return ""
    if s[0] in ('"', "'"):
        quote = s[0]
        escaped = False
        for i in range(1, len(s)):
            ch = s[i]
            if quote == '"' and ch == "\\" and not escaped:
                escaped = True
                continue
            if ch == quote and not escaped:
                return s[: i + 1]
            escaped = False
        return s
    # Unquoted scalar: strip `#` preceded by whitespace (or at start)
    m = re.search(r"(?:^|\s)#", s)
    if m:
        return s[: m.start()].strip()
    return s


def _extract_frontmatter(md_text: str) -> str | None:
    norm = md_text.replace("\r\n", "\n").replace("\r", "\n")
    if not norm.startswith("---\n"):
        return None
    rest = norm[4:]
    # Accept closing `\n---\n`, `\n---` at EOF, or `\n---   \n`
    m = re.search(r"(?:^|\n)---[ \t]*(?:\n|$)", rest)
    if not m:
        return None
    return rest[: m.start()]


def _unquote(val: str) -> str:
    val = _strip_yaml_inline_comment(val)
    if len(val) >= 2 and ((val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'"))):
        return val[1:-1]
    return val


def _parse_skill_meta(md_path: Path) -> dict[str, Any]:
    text = _read_regular_text(md_path)
    fm = _extract_frontmatter(text)
    if fm is None:
        return {
            "frontmatter_ok": False,
            "name": md_path.parent.name,
            "description": "",
            "description_bytes": 0,
            "dmi_raw": None,
            "dmi_state": "invalid_frontmatter",
        }
    name_m = NAME_RE.search(fm)
    desc_m = DESC_RE.search(fm)
    dmi_matches = list(DMI_RE.finditer(fm))

    name = _unquote(name_m.group(1)) if name_m else md_path.parent.name
    desc = _unquote(desc_m.group(1)) if desc_m else ""

    if len(dmi_matches) == 0:
        dmi_raw: str | None = None
        dmi_state = "missing"
    elif len(dmi_matches) > 1:
        dmi_raw = ", ".join(_strip_yaml_inline_comment(m.group(1)) for m in dmi_matches)
        dmi_state = "duplicate"
    else:
        dmi_raw = _strip_yaml_inline_comment(dmi_matches[0].group(1))
        if dmi_raw == "true":
            dmi_state = "true"
        elif dmi_raw == "false":
            dmi_state = "false"
        elif dmi_raw.lower() in ('"true"', "'true'", '"false"', "'false'"):
            dmi_state = "quoted_bool"
        else:
            dmi_state = "invalid"

    return {
        "frontmatter_ok": True,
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
    try:
        st = os.lstat(sidecar)
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unreadable"
    if stat.S_ISLNK(st.st_mode):
        return "symlink_forbidden"
    if not stat.S_ISREG(st.st_mode):
        return "non_regular_file"
    try:
        text = _read_regular_text(sidecar)
    except _SymlinkError:
        return "symlink_forbidden"
    except (ValueError, OSError, UnicodeDecodeError):
        return "unreadable"

    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = norm.split("\n")

    policy_blocks = 0
    in_policy = False
    policy_indent: int | None = None
    found_values: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        leading = line[: len(line) - len(line.lstrip(" \t"))]
        if "\t" in leading:
            return "invalid"
        indent = len(leading)
        if indent == 0:
            if POLICY_HEADER_RE.match(line):
                policy_blocks += 1
                in_policy = True
                policy_indent = None
            else:
                in_policy = False
                policy_indent = None
            continue
        if in_policy:
            if policy_indent is None:
                policy_indent = indent
            m = ALLOW_IMPLICIT_LINE_RE.match(line)
            if m and len(m.group(1)) == policy_indent:
                found_values.append(_strip_yaml_inline_comment(m.group(2)))

    if policy_blocks > 1 or len(found_values) > 1:
        return "duplicate_policy_key"
    # Reject stray allow_implicit_invocation outside the policy: block if also present
    total_mentions = len(ANY_ALLOW_IMPLICIT_RE.findall(norm))
    if total_mentions > len(found_values):
        return "invalid"
    if not found_values:
        return "missing_policy_key"
    raw = found_values[0]
    if raw == "false":
        return "false"
    if raw == "true":
        return "true"
    return "invalid"


def audit_skill_invocation_policy(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    root = repo_root.resolve()
    skills_dir = root / "skills"

    routers: list[dict[str, Any]] = []
    leaf_skills: list[dict[str, Any]] = []
    violations: list[dict[str, str]] = []
    projected_l1_savings_bytes = 0
    total_leaf_count = 0

    skill_dir_entries: list[Path] = []
    if skills_dir.is_symlink():
        violations.append(
            {
                "path": "skills",
                "code": "SYMLINK_FORBIDDEN",
                "message": "skills/ directory must not be a symlink",
            }
        )
    elif skills_dir.is_dir():
        for child in sorted(skills_dir.iterdir()):
            if child.is_symlink():
                violations.append(
                    {
                        "path": child.relative_to(root).as_posix(),
                        "code": "SYMLINK_FORBIDDEN",
                        "message": f"Skill directory {child.name} must not be a symlink",
                    }
                )
                continue
            if child.is_dir():
                cand = child / "SKILL.md"
                try:
                    os.lstat(cand)
                except FileNotFoundError:
                    continue
                skill_dir_entries.append(cand)

    skill_paths: list[Path] = []
    root_skill = root / "SKILL.md"
    try:
        os.lstat(root_skill)
        skill_paths.append(root_skill)
    except FileNotFoundError:
        pass
    skill_paths.extend(skill_dir_entries)

    for sf in skill_paths:
        rel = sf.relative_to(root).as_posix()
        try:
            st = os.lstat(sf)
        except OSError as exc:
            violations.append(
                {
                    "path": rel,
                    "code": "UNREADABLE_OR_NON_REGULAR_FILE",
                    "message": f"Cannot stat {rel}: {exc}",
                }
            )
            continue
        if stat.S_ISLNK(st.st_mode) or (sf != root_skill and sf.parent.is_symlink()):
            violations.append(
                {
                    "path": rel,
                    "code": "SYMLINK_FORBIDDEN",
                    "message": f"Skill file {rel} must be a regular file, not a symlink",
                }
            )
            continue
        if not stat.S_ISREG(st.st_mode):
            violations.append(
                {
                    "path": rel,
                    "code": "UNREADABLE_OR_NON_REGULAR_FILE",
                    "message": f"Skill file {rel} must be a regular file",
                }
            )
            continue
        try:
            meta = _parse_skill_meta(sf)
        except _SymlinkError:
            violations.append(
                {
                    "path": rel,
                    "code": "SYMLINK_FORBIDDEN",
                    "message": f"Skill file {rel} must be a regular file, not a symlink",
                }
            )
            continue
        except (ValueError, OSError, UnicodeDecodeError) as exc:
            violations.append(
                {
                    "path": rel,
                    "code": "UNREADABLE_OR_NON_REGULAR_FILE",
                    "message": f"Failed reading {rel}: {exc}",
                }
            )
            continue

        if not meta["frontmatter_ok"]:
            violations.append(
                {
                    "path": rel,
                    "code": "INVALID_FRONTMATTER",
                    "message": f"Skill file {rel} is missing or has unterminated YAML frontmatter",
                }
            )
            continue

        is_router = (sf == root_skill) or (
            sf.parent.name in PRIMARY_ROUTERS and meta["name"] == sf.parent.name
        )

        if is_router:
            routers.append({"path": rel, **meta})
            if meta["dmi_state"] == "true":
                violations.append(
                    {
                        "path": rel,
                        "code": "PRIMARY_ROUTER_HIDDEN",
                        "message": f"Primary router {meta['name']} must remain model-visible",
                    }
                )
            elif meta["dmi_state"] == "duplicate":
                violations.append(
                    {
                        "path": rel,
                        "code": "DUPLICATE_DISABLE_MODEL_INVOCATION",
                        "message": f"Duplicate disable-model-invocation key in {rel}",
                    }
                )
            elif meta["dmi_state"] not in ("missing", "false"):
                violations.append(
                    {
                        "path": rel,
                        "code": "INVALID_DISABLE_MODEL_INVOCATION_TYPE",
                        "message": f"Invalid disable-model-invocation value {meta['dmi_raw']!r} in router {rel}",
                    }
                )
            continue

        total_leaf_count += 1
        sidecar_state = _check_codex_sidecar(sf.parent)
        entry = {"path": rel, **meta, "codex_allow_implicit_invocation": sidecar_state}
        leaf_skills.append(entry)

        if meta["dmi_state"] != "true":
            projected_l1_savings_bytes += meta["description_bytes"]
            if meta["dmi_state"] == "duplicate":
                code = "DUPLICATE_DISABLE_MODEL_INVOCATION"
            elif meta["dmi_state"] in ("quoted_bool", "invalid"):
                code = "INVALID_DISABLE_MODEL_INVOCATION_TYPE"
            else:
                code = "LEAF_SKILL_MISSING_DISABLE_MODEL_INVOCATION"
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
            code = (
                "SYMLINK_FORBIDDEN"
                if sidecar_state == "symlink_forbidden"
                else (
                    "DUPLICATE_CODEX_SIDECAR_POLICY"
                    if sidecar_state == "duplicate_policy_key"
                    else "LEAF_SKILL_MISSING_CODEX_SIDECAR"
                )
            )
            violations.append(
                {
                    "path": rel,
                    "code": code,
                    "message": (
                        f"Leaf skill {meta['name']} requires agents/openai.yaml "
                        f"with policy.allow_implicit_invocation: false (got {sidecar_state})"
                    ),
                }
            )

    return {
        "skill_count": len(routers) + total_leaf_count,
        "skills_dir_count": len(skill_dir_entries),
        "router_count": len(routers),
        "leaf_count": total_leaf_count,
        "projected_l1_savings_bytes": projected_l1_savings_bytes,
        "violation_count": len(violations),
        "violations": violations,
        "routers": routers,
    }


def _tree_digest(directory: Path) -> str:
    """Deterministic length-prefixed SHA-256 over regular files only; rejects symlinks."""
    hasher = hashlib.sha256()
    if directory.is_symlink():
        raise _SymlinkError(f"Symlink directory forbidden: {directory}")
    if not directory.is_dir():
        return ""
    rel_files: list[tuple[str, Path]] = []
    for cur_root, dirnames, filenames in os.walk(directory, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in {".git", "__pycache__"})
        cur_path = Path(cur_root)
        for dname in dirnames:
            if (cur_path / dname).is_symlink():
                raise _SymlinkError(f"Symlink directory forbidden: {cur_path / dname}")
        for fname in sorted(filenames):
            fpath = cur_path / fname
            if fpath.is_symlink():
                raise _SymlinkError(f"Symlink file forbidden: {fpath}")
            rel = fpath.relative_to(directory).as_posix()
            rel_files.append((rel, fpath))
    rel_files.sort(key=lambda item: item[0])
    for rel, fpath in rel_files:
        rel_bytes = rel.encode("utf-8")
        data = _read_regular_bytes(fpath)
        hasher.update(
            f"{len(rel_bytes)}:".encode("ascii")
            + rel_bytes
            + b"\0"
            + f"{len(data)}:".encode("ascii")
            + data
            + b"\0"
        )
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
    except _SymlinkError:
        return {"in_sync": False, "reason": "SYMLINK_FORBIDDEN", "source_sha256": None, "installed_sha256": None}
    except (ValueError, OSError):
        return {
            "in_sync": False,
            "reason": "UNREADABLE_OR_NON_REGULAR_FILE",
            "source_sha256": None,
            "installed_sha256": None,
        }
    if not inst.is_dir():
        return {
            "in_sync": False,
            "reason": "INSTALLED_CACHE_MISSING",
            "source_sha256": src_digest,
            "installed_sha256": None,
        }
    try:
        inst_digest = _tree_digest(inst)
    except _SymlinkError:
        return {
            "in_sync": False,
            "reason": "SYMLINK_FORBIDDEN",
            "source_sha256": src_digest,
            "installed_sha256": None,
        }
    except (ValueError, OSError):
        return {
            "in_sync": False,
            "reason": "UNREADABLE_OR_NON_REGULAR_FILE",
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
