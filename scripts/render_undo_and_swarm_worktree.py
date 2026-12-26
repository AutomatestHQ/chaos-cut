#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Media-safe off-index undo, SIGINT(130) 0600 checkpoints, and swarm worktree planner (pure stdlib)."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

SIGINT_EXIT_CODE = 130
MAX_BLOB_BYTES = 8 * 1024 * 1024
ALLOWED_RUNTIMES = frozenset({"rog-gpu", "cloud-cpu"})
TEXT_EXTS = frozenset({".json", ".srt", ".vtt", ".edl", ".txt", ".md", ".yaml", ".yml", ".csv", ".ass"})
BAD_EXTS = frozenset({".mp4", ".mov", ".wav", ".mkv", ".webm", ".flac", ".m4a", ".env", ".pem", ".key", ".p12", ".pfx"})
SECRET_NAME_GLOBS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "*.keystore",
    ".netrc",
    ".npmrc",
    ".pypirc",
)
SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".pytest_cache", ".venv"})
BAD_BRANCHES = frozenset({"forge-task-1", "task-1"})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----")
_SECRET_RE = re.compile(
    r"(?i)(sk-(?:proj-|ant-)?[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{16,}|AKIA[0-9A-Z]{16}|"
    r"Bearer\s+[a-z0-9._~+/-]{12,}=*|"
    r"(?:api[_-]?key|x-api-key|password|secret|token)\s*[=:]\s*['\"]?[^\s'\",;}{]{6,})"
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_forbidden(rel: str) -> bool:
    low = rel.lower()
    name = Path(low).name
    return any(fnmatch.fnmatch(name, pat) for pat in SECRET_NAME_GLOBS) or any(low.endswith(ext) for ext in BAD_EXTS)


def _is_text(rel: str) -> bool:
    return (not _is_forbidden(rel)) and Path(rel.lower()).suffix in TEXT_EXTS


def _is_safe_rel_path(rel: str) -> bool:
    if not rel or rel.startswith("/") or "\\" in rel:
        return False
    parts = Path(rel).parts
    return bool(parts) and all(p not in ("", ".", "..", ".git") for p in parts)


def _has_symlink_ancestor(path: Path, stop_at: Path) -> bool:
    cur = path
    while cur != stop_at and cur != cur.parent:
        if cur.is_symlink():
            return True
        cur = cur.parent
    return False


def _read_regular_nofollow(path: Path, max_bytes: int = MAX_BLOB_BYTES) -> tuple[bytes | None, str | None, int]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        return None, f"open_failed:{exc.errno}", 0
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "not_regular", 0
        if st.st_size > max_bytes:
            return None, "too_large", 0
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                return None, "too_large", 0
            chunks.append(buf)
        return b"".join(chunks), None, stat.S_IMODE(st.st_mode)
    finally:
        os.close(fd)


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def redact_secrets(text: str) -> str:
    """Scrub private keys, API keys, bearer tokens, and secret assignments."""
    return _SECRET_RE.sub("[REDACTED]", _PRIVATE_KEY_RE.sub("[REDACTED_PRIVATE_KEY]", text))


def _atomic_0600(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(target.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        os.chmod(target, 0o600)
        _fsync_dir(target.parent)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


@dataclass(frozen=True)
class StageSnapshot:
    snapshot_id: str
    manifest_path: str
    files: dict[str, str]
    skipped_forbidden: list[str]


def snapshot_stage_files(stage_dir: Path, store_dir: Path) -> StageSnapshot:
    """Snapshot eligible text/JSON/SRT/EDL files to 0600 off-index store (never touches git index)."""
    stage = stage_dir.resolve()
    store = store_dir.resolve()
    if ".git" in store.parts:
        raise ValueError("store_dir must not reside inside .git")
    sid = uuid.uuid4().hex[:12]
    root = store / sid
    blobs = root / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    os.chmod(store, 0o700)
    os.chmod(root, 0o700)
    os.chmod(blobs, 0o700)

    files: dict[str, str] = {}
    skipped: list[str] = []
    for cur_root, dirs, names in os.walk(stage, followlinks=False):
        cur_path = Path(cur_root)
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in SKIP_DIRS
            and not (cur_path / d).is_symlink()
            and (cur_path / d).resolve() != store
        )
        for name in sorted(names):
            p = cur_path / name
            if p.is_symlink():
                continue
            rel = p.relative_to(stage).as_posix()
            if _is_forbidden(rel):
                skipped.append(rel)
                continue
            if not _is_text(rel):
                continue
            data, err, _ = _read_regular_nofollow(p, MAX_BLOB_BYTES)
            if err is not None or data is None:
                continue
            digest = _sha256_bytes(data)
            files[rel] = digest
            blob_path = blobs / digest
            if not blob_path.exists():
                _atomic_0600(blob_path, data)

    mp = root / "manifest.json"
    _atomic_0600(
        mp,
        json.dumps(
            {
                "snapshot_id": sid,
                "stage_dir": str(stage),
                "store_dir": str(store),
                "files": files,
                "skipped_forbidden": skipped,
            },
            sort_keys=True,
        ).encode("utf-8"),
    )
    return StageSnapshot(sid, str(mp), files, skipped)


def rollback_stage_files(manifest_path: Path) -> dict[str, list[str]]:
    """Restore modified/deleted snapshot files and unlink eligible untracked files created afterward."""
    raw_manifest, err, _ = _read_regular_nofollow(manifest_path, MAX_BLOB_BYTES)
    if err is not None or raw_manifest is None:
        raise ValueError(f"invalid manifest: {err}")
    m = json.loads(raw_manifest.decode("utf-8"))
    stage = Path(m["stage_dir"]).resolve()
    store = Path(m["store_dir"]).resolve() if "store_dir" in m else manifest_path.resolve().parents[1]
    blobs = (manifest_path.resolve().parent / "blobs").resolve()
    exp: Mapping[str, str] = m["files"]
    restored: list[str] = []
    deleted: list[str] = []

    for rel, digest in sorted(exp.items()):
        if not _is_safe_rel_path(rel) or not _is_text(rel):
            continue
        if not isinstance(digest, str) or not _SHA256_RE.match(digest):
            raise ValueError(f"invalid blob digest for {rel}")
        target = stage / rel
        if _has_symlink_ancestor(target.parent, stage) or target.is_symlink():
            continue
        if not target.resolve(strict=False).is_relative_to(stage):
            raise ValueError(f"path escape refused: {rel}")
        cur_data, cur_err, _ = _read_regular_nofollow(target, MAX_BLOB_BYTES) if target.exists() else (None, "missing", 0)
        if cur_err is None and cur_data is not None and _sha256_bytes(cur_data) == digest:
            continue
        blob_path = (blobs / digest).resolve()
        if blob_path.parent != blobs:
            raise ValueError(f"blob path escape refused: {digest}")
        blob_data, blob_err, _ = _read_regular_nofollow(blob_path, MAX_BLOB_BYTES)
        if blob_err is not None or blob_data is None:
            raise FileNotFoundError(f"missing or invalid blob {digest}: {blob_err}")
        if _sha256_bytes(blob_data) != digest:
            raise ValueError(f"blob integrity mismatch for {digest}")
        _atomic_0600(target, blob_data)
        restored.append(rel)

    for cur_root, dirs, names in os.walk(stage, followlinks=False):
        cur_path = Path(cur_root)
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in SKIP_DIRS
            and not (cur_path / d).is_symlink()
            and (cur_path / d).resolve() != store
        )
        for name in sorted(names):
            p = cur_path / name
            if p.is_symlink() or not p.is_file():
                continue
            rel = p.relative_to(stage).as_posix()
            if rel not in exp and _is_text(rel):
                p.unlink()
                deleted.append(rel)

    return {"restored": restored, "deleted_untracked": deleted}


def write_stage_checkpoint(
    cp: Path,
    *,
    stage_name: str,
    runtime_profile: str,
    completed_steps: Sequence[str],
    exit_code: int = SIGINT_EXIT_CODE,
    notes: str = "",
) -> dict[str, object]:
    """Atomically persist 0600 redacted checkpoint for SIGINT(130) ROG-GPU / Cloud-CPU resume."""
    if runtime_profile not in ALLOWED_RUNTIMES:
        raise ValueError(f"bad runtime: {runtime_profile}")
    if exit_code not in (0, SIGINT_EXIT_CODE):
        raise ValueError(f"bad exit_code: {exit_code}")
    payload: dict[str, object] = {
        "stage_name": stage_name,
        "runtime_profile": runtime_profile,
        "completed_steps": list(completed_steps),
        "exit_code": exit_code,
        "notes": redact_secrets(notes),
    }
    _atomic_0600(cp, json.dumps(payload, sort_keys=True).encode("utf-8"))
    return payload


def load_stage_checkpoint(cp: Path, target_runtime: str) -> dict[str, object]:
    """Load and validate a 0600 non-symlink checkpoint for ROG-GPU / Cloud-CPU resume."""
    if target_runtime not in ALLOWED_RUNTIMES:
        raise ValueError(f"bad runtime: {target_runtime}")
    raw, err, mode = _read_regular_nofollow(cp, MAX_BLOB_BYTES)
    if err is not None or raw is None:
        raise PermissionError(f"checkpoint unreadable or non-regular: {err}")
    if mode != 0o600:
        raise PermissionError(f"expected 0600, got {oct(mode)}")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("checkpoint payload must be a JSON object")
    data["resumed_on"] = target_runtime
    return data


@dataclass(frozen=True)
class SwarmVariantPlan:
    variant_id: str
    branch_name: str
    worktree_dir: str
    shared_assets_mount: str
    shared_assets_mode: str
    media_duplication_bytes: int
    auto_approve: bool


def _existing_ancestor(path: Path) -> Path:
    cur = path.resolve(strict=False)
    while not cur.exists() and cur != cur.parent:
        cur = cur.parent
    return cur


def plan_swarm_worktrees(
    base_dir: Path,
    shared_assets_dir: Path,
    variants: Iterable[str],
    *,
    run_id: str | None = None,
    min_free_disk_bytes: int = 2 * 1024**3,
    min_free_inodes: int = 10_000,
    free_disk_bytes: int | None = None,
    free_inodes: int | None = None,
    branch_override: Mapping[str, str] | None = None,
) -> list[SwarmVariantPlan]:
    """Plan collision-free variant worktrees with read-only shared media (0 B duplication)."""
    base_resolved = base_dir.resolve(strict=False)
    probe = _existing_ancestor(base_resolved)
    avail = shutil.disk_usage(probe).free if free_disk_bytes is None else free_disk_bytes
    if avail < min_free_disk_bytes:
        raise RuntimeError(f"low disk: {avail} < {min_free_disk_bytes}")

    if free_inodes is not None:
        avail_inodes = free_inodes
    elif free_disk_bytes is None and hasattr(os, "statvfs"):
        avail_inodes = os.statvfs(str(probe)).f_favail
    else:
        avail_inodes = None
    if avail_inodes is not None and avail_inodes < min_free_inodes:
        raise RuntimeError(f"low inodes: {avail_inodes} < {min_free_inodes}")

    rid = (run_id or uuid.uuid4().hex[:8]).strip()
    if not _RUN_ID_RE.match(rid):
        raise ValueError(f"invalid run_id: {rid!r}")
    ov = branch_override or {}
    seen_b: set[str] = set()
    seen_d: set[str] = set()
    plans: list[SwarmVariantPlan] = []
    shared_mount = str(shared_assets_dir.resolve())

    for raw in variants:
        vid = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.strip()).strip("-")
        if not vid:
            raise ValueError(f"invalid variant: {raw!r}")
        br = ov.get(raw, f"swarm/{rid}/{vid}").strip()
        if (
            not br
            or br in BAD_BRANCHES
            or br in seen_b
            or ".." in br
            or br.startswith("/")
            or any(ch.isspace() for ch in br)
        ):
            raise ValueError(f"branch collision or invalid branch: {br!r}")
        wt_path = (base_resolved / f"{rid}-{vid}").resolve(strict=False)
        if not wt_path.is_relative_to(base_resolved):
            raise ValueError(f"worktree path escape: {wt_path}")
        wt = str(wt_path)
        if wt in seen_d:
            raise ValueError(f"dir collision: {wt}")
        seen_b.add(br)
        seen_d.add(wt)
        plans.append(SwarmVariantPlan(vid, br, wt, shared_mount, "ro", 0, False))

    if not plans:
        raise ValueError("variants required")
    return plans
