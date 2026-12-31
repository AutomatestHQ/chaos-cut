#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Media-safe off-index undo, SIGINT(130) 0600 checkpoints, and swarm worktree planner (pure stdlib)."""
from __future__ import annotations

import argparse
import ctypes
import errno
try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]
import fnmatch
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import signal
import stat
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

_SHARED_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "shared" / "scripts")
if _SHARED_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS_DIR)
import heavy_build_lock  # noqa: E402

SIGINT_EXIT_CODE = 130
HOLD_EXIT_CODE = 75
MAX_BLOB_BYTES = 8 * 1024 * 1024
GPU_SCHEDULER_TELEMETRY_SCHEMA = "chaoscut.gpu_scheduler_telemetry.v1"
DEFAULT_RETRY_AFTER_S = 15
ALLOWED_RUNTIMES = frozenset({"workstation-gpu", "cloud-cpu"})
RESIDENT_COMPANION_SERVICES = frozenset(
    {
        "chaos-vr-companion",
        "chaos-terminal",
        "chaos-control-desktop",
        "chaos-hub-tunnel",
    }
)
_DEFAULT_HOUSE_STANDARDS_PATH = Path(__file__).resolve().parents[1] / "shared" / "house-standards.json"
_HOUSE_STANDARDS_MODULE_PATH = Path(__file__).resolve().parents[1] / "shared" / "scripts" / "house_standards.py"
_VERSION_DIR_RE = re.compile(r"^v([1-9][0-9]*)$")
_TX_LOCK_NAME = ".tx.lock"
_RENAME_NOREPLACE = 1
_STREAM_CHUNK_BYTES = 65536
TEXT_EXTS = frozenset({".json", ".srt", ".vtt", ".edl", ".txt", ".md", ".yaml", ".yml", ".csv", ".ass"})
BAD_EXTS = frozenset({".mp4", ".mov", ".wav", ".mkv", ".webm", ".flac", ".m4a", ".env", ".pem", ".key", ".p12", ".pfx", ".jks"})
SECRET_NAME_GLOBS = (
    ".env",
    "*.env",
    ".env.*",
    "*.env.*",
    "*secret*.json",
    "*secret*.yaml",
    "*secret*.yml",
    "*oauth*.json",
    "*credential*.json",
    "*credential*.yaml",
    "*credential*.yml",
    "*token*.json",
    "*service?account*.json",
    ".git-credentials",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "id_dsa*",
    "*.keystore",
    ".netrc",
    ".npmrc",
    ".pypirc",
)
SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".pytest_cache", ".venv"})
BAD_BRANCHES = frozenset({"forge-task-1", "task-1"})
RESERVED_BRANCHES = frozenset({"main", "master", "head"})
BIDI_CHARS = frozenset("\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\u2066\u2067\u2068\u2069\ufeff")

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_BRANCH_BAD_CHARS_RE = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")
_PEM_BEGIN_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_PEM_END_RE = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_SECRET_RE = re.compile(
    "(?:"
    + r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{12,}|"
    + r"\b(?:sk|rk)_live_[A-Za-z0-9]{12,}|"
    + r"\b" + "gh" + r"[pousr]_[A-Za-z0-9]{16,}|"
    + r"\b" + "github_" + "pat_" + r"[A-Za-z0-9_]{16,}|"
    + r"\bhf_[A-Za-z0-9]{16,}|"
    + r"\bAIza[0-9A-Za-z_-]{16,}|"
    + r"\b" + "GOC" + "SPX-" + r"[0-9A-Za-z_-]{16,}|"
    + r"\bxox[baprs]-[0-9A-Za-z-]{12,}|"
    + r"\bxapp-[0-9A-Za-z-]{12,}|"
    + r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|"
    + r"(?i:\b(?:Bea" + r"rer|Bas" + r"ic)\s+[A-Za-z0-9._~+/=-]{12,})|"
    + r"://[^/\s:@]*:[^/\s@]+@|"
    + r"(?i:['\"]?[a-z0-9_.-]{0,64}(?:api[_-]?key|x-api-key|pass" + r"word|passwd|sec" + r"ret|tok" + r"en|private[_-]?key)[a-z0-9_.-]{0,64}['\"]?\s*[=:]\s*(?:\"[^\"\n]{6,}\"|'[^'\n]{6,}'|[^\s'\",;}{]{6,}))"
    + ")"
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
    if (
        not isinstance(rel, str)
        or not rel
        or "\x00" in rel
        or rel.startswith("/")
        or rel.endswith("/")
        or "\\" in rel
        or "//" in rel
    ):
        return False
    p = Path(rel)
    if p.as_posix() != rel:
        return False
    parts = p.parts
    return bool(parts) and all(part not in ("", ".", "..") and part not in SKIP_DIRS for part in parts)


def _validate_disjoint_dirs(stage: Path, store: Path) -> None:
    if store == stage or store.is_relative_to(stage) or stage.is_relative_to(store):
        raise ValueError("store_dir and stage_dir must be disjoint (not equal or nested)")


def _read_fd_bounded(fd: int, max_bytes: int = MAX_BLOB_BYTES) -> tuple[bytes | None, str | None, int, int]:
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        return None, "not_regular", 0, st.st_uid
    if st.st_size > max_bytes:
        return None, "too_large", 0, st.st_uid
    chunks: list[bytes] = []
    total = 0
    while True:
        buf = os.read(fd, 65536)
        if not buf:
            break
        total += len(buf)
        if total > max_bytes:
            return None, "too_large", 0, st.st_uid
        chunks.append(buf)
    return b"".join(chunks), None, stat.S_IMODE(st.st_mode), st.st_uid


def _read_regular_nofollow(
    path: Path | str,
    max_bytes: int = MAX_BLOB_BYTES,
    *,
    dir_fd: int | None = None,
) -> tuple[bytes | None, str | None, int, int]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags, dir_fd=dir_fd)
    except OSError as exc:
        return None, f"open_failed:{exc.errno}", 0, -1
    try:
        return _read_fd_bounded(fd, max_bytes=max_bytes)
    finally:
        os.close(fd)


def _sha256_regular_nofollow(
    path: Path | str,
    *,
    dir_fd: int | None = None,
) -> str:
    """Stream SHA-256 of a regular file without following symlinks or capping at MAX_BLOB_BYTES."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PermissionError(f"symlink file refused: {path}") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"non-regular file refused: {path}")
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, _STREAM_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
        return digest.hexdigest()
    finally:
        os.close(fd)


def _open_dir_nofollow(root: Path, rel_parts: Sequence[str] = (), *, create: bool = False) -> int:
    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(root), dir_flags)
    try:
        for part in rel_parts:
            if part in ("", ".", "..") or "/" in part or "\\" in part or "\x00" in part:
                raise ValueError(f"unsafe directory segment: {part!r}")
            try:
                next_fd = os.open(part, dir_flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, 0o700, dir_fd=fd)
                next_fd = os.open(part, dir_flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _fsync_fd(fd: int) -> None:
    try:
        os.fsync(fd)
    except OSError:
        pass


def _redact_pem_linear(text: str) -> str:
    """Redact PEM private key blocks in O(n) without catastrophic backtracking."""
    out: list[str] = []
    pos = 0
    while True:
        m = _PEM_BEGIN_RE.search(text, pos)
        if m is None:
            out.append(text[pos:])
            break
        out.append(text[pos : m.start()])
        out.append("[REDACTED_PRIVATE_KEY]")
        end_m = _PEM_END_RE.search(text, m.end())
        if end_m is None:
            break
        pos = end_m.end()
    return "".join(out)


def redact_secrets(text: str) -> str:
    """Scrub private keys, API keys, bearer/basic tokens, URL credentials, and secret assignments."""
    return _SECRET_RE.sub("[REDACTED]", _redact_pem_linear(text))


def _atomic_write_in_dir_fd(dir_fd: int, name: str, data: bytes, mode: int = 0o600) -> None:
    tmp_name = f".tmp-{os.getpid()}-{uuid.uuid4().hex[:10]}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp_name, flags, 0o600, dir_fd=dir_fd)
    wrapped = False
    try:
        os.fchmod(fd, mode & 0o777)
        with os.fdopen(fd, "wb") as fh:
            wrapped = True
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        _fsync_fd(dir_fd)
    except BaseException:
        if not wrapped:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name, dir_fd=dir_fd)
        except OSError:
            pass
        raise


def _atomic_0600(target: Path, data: bytes, mode: int = 0o600) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    dfd = _open_dir_nofollow(target.parent)
    try:
        _atomic_write_in_dir_fd(dfd, target.name, data, mode=mode)
    finally:
        os.close(dfd)


def _is_owner_ok(uid: int) -> bool:
    return (not hasattr(os, "getuid")) or uid == os.getuid()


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
    _validate_disjoint_dirs(stage, store)

    sid = uuid.uuid4().hex[:12]
    if not store.exists():
        store.mkdir(parents=True, mode=0o700, exist_ok=True)
    store_fd = _open_dir_nofollow(store)
    root_fd = -1
    blobs_fd = -1
    try:
        os.mkdir(sid, 0o700, dir_fd=store_fd)
        dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        root_fd = os.open(sid, dir_flags, dir_fd=store_fd)
        os.mkdir("blobs", 0o700, dir_fd=root_fd)
        blobs_fd = os.open("blobs", dir_flags, dir_fd=root_fd)

        files: dict[str, str] = {}
        file_modes: dict[str, int] = {}
        skipped: list[str] = []
        skipped_untracked: list[str] = []
        for cur_root, dirs, names in os.walk(stage, followlinks=False):
            cur_path = Path(cur_root)
            dirs[:] = sorted(
                d for d in dirs if d not in SKIP_DIRS and not (cur_path / d).is_symlink()
            )
            rel_dir = cur_path.relative_to(stage)
            rel_dir_parts = () if rel_dir == Path(".") else rel_dir.parts
            try:
                dfd = _open_dir_nofollow(stage, rel_dir_parts, create=False)
            except OSError:
                continue
            try:
                for name in sorted(names):
                    rel = (rel_dir / name).as_posix() if rel_dir != Path(".") else name
                    try:
                        lst = os.lstat(name, dir_fd=dfd)
                    except OSError:
                        continue
                    if stat.S_ISLNK(lst.st_mode):
                        continue
                    if _is_forbidden(rel):
                        skipped.append(rel)
                        continue
                    if not _is_text(rel):
                        continue
                    data, err, mode, _ = _read_regular_nofollow(name, MAX_BLOB_BYTES, dir_fd=dfd)
                    if err is not None or data is None:
                        skipped_untracked.append(rel)
                        continue
                    digest = _sha256_bytes(data)
                    files[rel] = digest
                    file_modes[rel] = mode
                    try:
                        os.lstat(digest, dir_fd=blobs_fd)
                    except FileNotFoundError:
                        _atomic_write_in_dir_fd(blobs_fd, digest, data, mode=0o600)
            finally:
                os.close(dfd)

        _atomic_write_in_dir_fd(
            root_fd,
            "manifest.json",
            json.dumps(
                {
                    "snapshot_id": sid,
                    "stage_dir": str(stage),
                    "store_dir": str(store),
                    "files": files,
                    "file_modes": file_modes,
                    "skipped_forbidden": skipped,
                    "skipped_untracked": skipped_untracked,
                },
                sort_keys=True,
            ).encode("utf-8"),
            mode=0o600,
        )
    finally:
        if blobs_fd >= 0:
            os.close(blobs_fd)
        if root_fd >= 0:
            os.close(root_fd)
        os.close(store_fd)

    return StageSnapshot(sid, str(store / sid / "manifest.json"), files, skipped)


def rollback_stage_files(
    manifest_path: Path,
    *,
    expected_stage_dir: Path | None = None,
) -> dict[str, list[str]]:
    """Restore modified/deleted snapshot files and unlink eligible untracked files created afterward."""
    if manifest_path.is_symlink():
        raise PermissionError("manifest symlink refused")
    parent_resolved = manifest_path.parent.resolve()
    if len(parent_resolved.parents) < 1 or parent_resolved == parent_resolved.parent:
        raise ValueError("manifest path too shallow")
    expected_store = parent_resolved.parent

    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    root_fd = _open_dir_nofollow(parent_resolved, (), create=False)
    blobs_fd = -1
    try:
        raw_manifest, err, mode, uid = _read_regular_nofollow(manifest_path.name, MAX_BLOB_BYTES, dir_fd=root_fd)
        if err is not None or raw_manifest is None:
            raise ValueError(f"invalid manifest: {err}")
        if mode != 0o600 or not _is_owner_ok(uid):
            raise PermissionError(f"manifest must be owned by current user with mode 0600, got {oct(mode)}")
        m = json.loads(raw_manifest.decode("utf-8"))
        if not isinstance(m, dict) or not isinstance(m.get("files"), dict):
            raise ValueError("manifest schema invalid")
        raw_stage = m.get("stage_dir")
        if not isinstance(raw_stage, str) or not raw_stage.strip() or not Path(raw_stage).is_absolute():
            raise ValueError("manifest stage_dir must be a non-empty absolute path")

        stage = Path(raw_stage).resolve()
        if expected_stage_dir is not None and stage != expected_stage_dir.resolve():
            raise ValueError("manifest stage_dir does not match expected_stage_dir")
        if "store_dir" in m:
            if not isinstance(m["store_dir"], str) or Path(m["store_dir"]).resolve() != expected_store:
                raise ValueError("manifest store_dir does not match manifest location")
        store = expected_store
        if ".git" in store.parts:
            raise ValueError("manifest store_dir invalid")
        _validate_disjoint_dirs(stage, store)

        blobs_fd = os.open("blobs", dir_flags, dir_fd=root_fd)
        exp: Mapping[str, object] = m["files"]
        raw_modes = m.get("file_modes", {})
        file_modes: Mapping[str, object] = raw_modes if isinstance(raw_modes, dict) else {}
        raw_skip_u = m.get("skipped_untracked", [])
        if not isinstance(raw_skip_u, list) or not all(isinstance(x, str) for x in raw_skip_u):
            raise ValueError("manifest skipped_untracked invalid")
        preserved_untracked = {x for x in raw_skip_u if _is_safe_rel_path(x)}

        restored: list[str] = []
        deleted: list[str] = []
        skipped: list[str] = []
        for rel, digest in sorted(exp.items()):
            if not _is_safe_rel_path(rel) or not _is_text(rel):
                raise ValueError(f"unsafe or ineligible manifest path: {rel!r}")
            if not isinstance(digest, str) or not _SHA256_RE.match(digest):
                raise ValueError(f"invalid blob digest for {rel}")
            rel_path = Path(rel)
            try:
                parent_fd = _open_dir_nofollow(stage, rel_path.parts[:-1], create=True)
            except OSError:
                skipped.append(rel)
                continue
            try:
                need_restore = True
                try:
                    cur_st = os.lstat(rel_path.name, dir_fd=parent_fd)
                except FileNotFoundError:
                    cur_st = None
                if cur_st is not None:
                    if not stat.S_ISREG(cur_st.st_mode):
                        skipped.append(rel)
                        continue
                    cur_data, cur_err, _, _ = _read_regular_nofollow(rel_path.name, MAX_BLOB_BYTES, dir_fd=parent_fd)
                    if cur_err == "open_failed:13":
                        skipped.append(rel)
                        continue
                    if cur_err is None and cur_data is not None and _sha256_bytes(cur_data) == digest:
                        need_restore = False
                if not need_restore:
                    continue

                blob_data, b_err, b_mode, b_uid = _read_regular_nofollow(digest, MAX_BLOB_BYTES, dir_fd=blobs_fd)
                if b_err is not None or blob_data is None:
                    raise FileNotFoundError(f"missing or invalid blob {digest}: {b_err}")
                if b_mode != 0o600 or not _is_owner_ok(b_uid):
                    raise PermissionError(f"blob must be owned 0600: {digest}")
                if _sha256_bytes(blob_data) != digest:
                    raise ValueError(f"blob integrity mismatch for {digest}")
                orig_mode = file_modes.get(rel, 0o600)
                restore_mode = (
                    orig_mode & 0o777 if isinstance(orig_mode, int) and not isinstance(orig_mode, bool) else 0o600
                )
                _atomic_write_in_dir_fd(parent_fd, rel_path.name, blob_data, mode=restore_mode)
                restored.append(rel)
            finally:
                os.close(parent_fd)
    finally:
        if blobs_fd >= 0:
            os.close(blobs_fd)
        os.close(root_fd)

    for cur_root, dirs, names in os.walk(stage, followlinks=False):
        cur_path = Path(cur_root)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (cur_path / d).is_symlink())
        rel_dir = cur_path.relative_to(stage)
        rel_dir_parts = () if rel_dir == Path(".") else rel_dir.parts
        try:
            dfd = _open_dir_nofollow(stage, rel_dir_parts, create=False)
        except OSError:
            continue
        try:
            for name in sorted(names):
                rel = (rel_dir / name).as_posix() if rel_dir != Path(".") else name
                if rel in exp or rel in preserved_untracked or not _is_text(rel):
                    continue
                try:
                    st = os.lstat(name, dir_fd=dfd)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                os.unlink(name, dir_fd=dfd)
                deleted.append(rel)
        finally:
            os.close(dfd)

    return {"restored": restored, "deleted_untracked": deleted, "skipped": skipped}


def install_sigint_handler(on_cancel: Callable[[], None] | None = None) -> Any:
    """Install a SIGINT handler invoking on_cancel or exiting with SIGINT_EXIT_CODE (130)."""

    def _handler(_signum: int, _frame: Any) -> None:
        if on_cancel is not None:
            on_cancel()
            return
        raise SystemExit(SIGINT_EXIT_CODE)

    return signal.signal(signal.SIGINT, _handler)


def _valid_exit_code(val: object) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val in (0, SIGINT_EXIT_CODE)


def write_stage_checkpoint(
    cp: Path,
    *,
    stage_name: str,
    runtime_profile: str,
    completed_steps: Sequence[str],
    exit_code: int = SIGINT_EXIT_CODE,
    notes: str = "",
) -> dict[str, object]:
    """Atomically persist 0600 redacted checkpoint for SIGINT(130) workstation-GPU / Cloud-CPU resume."""
    if runtime_profile not in ALLOWED_RUNTIMES:
        raise ValueError(f"bad runtime: {runtime_profile}")
    if not _valid_exit_code(exit_code):
        raise ValueError(f"bad exit_code: {exit_code}")
    payload: dict[str, object] = {
        "stage_name": redact_secrets(stage_name),
        "runtime_profile": runtime_profile,
        "completed_steps": [redact_secrets(str(s)) for s in completed_steps],
        "exit_code": exit_code,
        "notes": redact_secrets(notes),
    }
    _atomic_0600(cp, json.dumps(payload, sort_keys=True).encode("utf-8"), mode=0o600)
    return payload


def load_stage_checkpoint(cp: Path, target_runtime: str) -> dict[str, object]:
    """Load and validate a 0600 non-symlink owned checkpoint for workstation-GPU / Cloud-CPU resume."""
    if target_runtime not in ALLOWED_RUNTIMES:
        raise ValueError(f"bad runtime: {target_runtime}")
    raw, err, mode, uid = _read_regular_nofollow(cp, MAX_BLOB_BYTES)
    if err is not None or raw is None:
        raise PermissionError(f"checkpoint unreadable or non-regular: {err}")
    if mode != 0o600 or not _is_owner_ok(uid):
        raise PermissionError(f"expected owned 0600, got {oct(mode)}")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("checkpoint payload must be a JSON object")
    if not isinstance(data.get("stage_name"), str):
        raise ValueError("checkpoint missing valid stage_name")
    if data.get("runtime_profile") not in ALLOWED_RUNTIMES:
        raise ValueError("checkpoint missing valid runtime_profile")
    steps = data.get("completed_steps")
    if not isinstance(steps, list) or not all(isinstance(s, str) for s in steps):
        raise ValueError("checkpoint missing valid completed_steps")
    if not _valid_exit_code(data.get("exit_code")):
        raise ValueError("checkpoint missing valid exit_code")
    if "notes" in data and not isinstance(data["notes"], str):
        raise ValueError("checkpoint notes must be a string")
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


def _strip_refs_heads(branch: str) -> str:
    b = branch.strip()
    return b[len("refs/heads/") :] if b.lower().startswith("refs/heads/") else b


def _validate_branch_name(br: str) -> bool:
    if not br or br == "@" or br.startswith(("-", "/")) or br.endswith(("/", ".")):
        return False
    low = br.lower()
    if low.startswith("refs/") or low in BAD_BRANCHES or low in RESERVED_BRANCHES:
        return False
    if "//" in br or ".." in br or "@{" in br or _BRANCH_BAD_CHARS_RE.search(br):
        return False
    if any((not ch.isprintable()) or ch in BIDI_CHARS for ch in br):
        return False
    for seg in br.split("/"):
        if not seg or seg.startswith(".") or seg.lower().endswith(".lock"):
            return False
    return True


def _df_collides(a_low: str, b_low: str) -> bool:
    return a_low == b_low or a_low.startswith(b_low + "/") or b_low.startswith(a_low + "/")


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
    existing_branches: Iterable[str] = (),
    max_concurrency: int | None = 4,
) -> list[SwarmVariantPlan]:
    """Plan collision-free variant worktrees with read-only shared media (0 B duplication)."""
    if not shared_assets_dir.is_dir():
        raise FileNotFoundError(f"shared_assets_dir not found: {shared_assets_dir}")
    base_resolved = base_dir.resolve(strict=False)
    shared_resolved = shared_assets_dir.resolve()
    probe = _existing_ancestor(base_resolved)
    avail = shutil.disk_usage(probe).free if free_disk_bytes is None else free_disk_bytes
    if avail < min_free_disk_bytes:
        raise RuntimeError(f"low disk: {avail} < {min_free_disk_bytes}")

    if free_inodes is not None:
        avail_inodes: int | None = free_inodes
    elif hasattr(os, "statvfs"):
        stv = os.statvfs(str(probe))
        avail_inodes = stv.f_favail if stv.f_files > 0 else None
    else:
        avail_inodes = None
    if avail_inodes is not None and avail_inodes < min_free_inodes:
        raise RuntimeError(f"low inodes: {avail_inodes} < {min_free_inodes}")

    rid = uuid.uuid4().hex[:8] if run_id is None else run_id.strip()
    if not _RUN_ID_RE.match(rid):
        raise ValueError(f"invalid run_id: {rid!r}")
    ov = branch_override or {}
    existing_low = [_strip_refs_heads(b).casefold() for b in existing_branches if _strip_refs_heads(b)]
    seen_b_low: list[str] = []
    seen_d_low: set[str] = set()
    plans: list[SwarmVariantPlan] = []
    shared_mount = str(shared_resolved)

    variant_list = list(variants)
    if max_concurrency is not None and len(variant_list) > max_concurrency:
        raise ValueError(f"concurrency exceeded: {len(variant_list)} > {max_concurrency}")

    for raw in variant_list:
        vid = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.strip()).strip("-")
        if not vid:
            raise ValueError(f"invalid variant: {raw!r}")
        br = ov.get(raw, f"swarm/{rid}/{vid}").strip()
        br_low = br.casefold()
        if (
            not _validate_branch_name(br)
            or any(_df_collides(br_low, s) for s in seen_b_low)
            or any(_df_collides(br_low, e) for e in existing_low)
        ):
            raise ValueError(f"branch collision or invalid branch: {br!r}")
        wt_path = (base_resolved / f"{rid}-{vid}").resolve(strict=False)
        if not wt_path.is_relative_to(base_resolved):
            raise ValueError(f"worktree path escape: {wt_path}")
        if (
            wt_path == shared_resolved
            or wt_path.is_relative_to(shared_resolved)
            or shared_resolved.is_relative_to(wt_path)
        ):
            raise ValueError(f"worktree overlaps shared_assets_dir: {wt_path}")
        wt = str(wt_path)
        wt_low = wt.casefold()
        if wt_low in seen_d_low:
            raise ValueError(f"dir collision: {wt}")
        seen_b_low.append(br_low)
        seen_d_low.add(wt_low)
        plans.append(SwarmVariantPlan(vid, br, wt, shared_mount, "ro", 0, False))

    if not plans:
        raise ValueError("variants required")
    return plans


class _PreflightRefusalError(RuntimeError):
    """Internal RuntimeError subclass signaling a hold/refusal (CLI exit 75)."""

    def __init__(self, message: str, *, payload: dict[str, Any]) -> None:
        super().__init__(message)
        self.payload = payload


class RenderTransactionAbortedError(RuntimeError):
    """Raised when an atomic render transaction aborts and rolls back."""

    def __init__(
        self,
        message: str,
        *,
        reason: str,
        rollback: dict[str, list[str]],
        preserved_versions: dict[str, Any],
        checkpoint_path: str | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.rollback = rollback
        self.preserved_versions = preserved_versions
        self.checkpoint_path = checkpoint_path


def _is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _require_finite_number(mapping: Mapping[str, Any], key: str, path_label: str) -> float:
    if key not in mapping:
        raise KeyError(f"missing house-standards key: {path_label}.{key}")
    val = mapping[key]
    if not _is_finite_number(val):
        raise ValueError(f"non-numeric or non-finite house-standards key: {path_label}.{key}={val!r}")
    return float(val)


def _load_default_house_standards_module() -> Any | None:
    if not _HOUSE_STANDARDS_MODULE_PATH.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_chaoscut_house_standards", _HOUSE_STANDARDS_MODULE_PATH)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_workstation_limits(house_standards_path: Path | None = None) -> dict[str, Any]:
    """Load workstation VRAM and thermal guard limits from shared/house-standards.json."""
    cfg_path = _DEFAULT_HOUSE_STANDARDS_PATH if house_standards_path is None else Path(house_standards_path)
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("house-standards root must be a JSON object")
    ws = raw.get("workstation")
    if not isinstance(ws, dict):
        raise KeyError("missing house-standards section: workstation")
    vram = ws.get("vram")
    if not isinstance(vram, dict):
        raise KeyError("missing house-standards section: workstation.vram")
    thermal = ws.get("thermal")
    if not isinstance(thermal, dict):
        raise KeyError("missing house-standards section: workstation.thermal")

    gpu_vram_gb = _require_finite_number(ws, "gpu_vram_gb", "workstation")
    peak_ceiling_gb = _require_finite_number(vram, "peak_ceiling_gb", "workstation.vram")
    gate_mib_per_gb = _require_finite_number(vram, "gate_mib_per_gb", "workstation.vram")
    guard_margin_mib = _require_finite_number(vram, "guard_margin_mib", "workstation.vram")
    pause_c = _require_finite_number(thermal, "pause_c", "workstation.thermal")
    resume_c = _require_finite_number(thermal, "resume_c", "workstation.thermal")
    abort_c = _require_finite_number(thermal, "abort_c", "workstation.thermal")
    workers_raw = _require_finite_number(thermal, "workers_when_shared", "workstation.thermal")

    if gpu_vram_gb <= 0:
        raise ValueError(f"workstation.gpu_vram_gb must be > 0, got {gpu_vram_gb!r}")
    if peak_ceiling_gb <= 0:
        raise ValueError(f"workstation.vram.peak_ceiling_gb must be > 0, got {peak_ceiling_gb!r}")
    if gate_mib_per_gb <= 0:
        raise ValueError(f"workstation.vram.gate_mib_per_gb must be > 0, got {gate_mib_per_gb!r}")
    if guard_margin_mib < 0:
        raise ValueError(f"workstation.vram.guard_margin_mib must be >= 0, got {guard_margin_mib!r}")
    if not (0 < resume_c < pause_c < abort_c):
        raise ValueError(
            "workstation.thermal thresholds must satisfy 0 < resume_c < pause_c < abort_c, "
            f"got resume_c={resume_c!r}, pause_c={pause_c!r}, abort_c={abort_c!r}"
        )
    if int(workers_raw) != workers_raw or int(workers_raw) < 1:
        raise ValueError(f"workstation.thermal.workers_when_shared must be an integer >= 1, got {workers_raw!r}")

    use_hs_helper = cfg_path.resolve() == _DEFAULT_HOUSE_STANDARDS_PATH.resolve()
    hs_mod = _load_default_house_standards_module() if use_hs_helper else None
    if hs_mod is not None and Path(hs_mod.PATH).resolve() == cfg_path.resolve():
        derived = hs_mod.vram_limits()
        vram_gate_mib = int(derived["gate_mib"])
        vram_guard_mib = int(derived["guard_mib"])
    else:
        vram_gate_mib = int(round(peak_ceiling_gb * gate_mib_per_gb))
        vram_guard_mib = int(round(vram_gate_mib - guard_margin_mib))

    if vram_gate_mib <= 0:
        raise ValueError(f"derived vram_gate_mib must be > 0, got {vram_gate_mib!r}")
    if vram_guard_mib <= 0:
        raise ValueError(f"derived vram_guard_mib must be > 0, got {vram_guard_mib!r}")

    gpu_vram_ceiling_mib = int(round(gpu_vram_gb * 1024))

    return {
        "house_standards_path": str(cfg_path),
        "gpu_vram_gb": gpu_vram_gb,
        "peak_ceiling_gb": peak_ceiling_gb,
        "gate_mib_per_gb": gate_mib_per_gb,
        "guard_margin_mib": guard_margin_mib,
        "vram_gate_mib": vram_gate_mib,
        "vram_guard_mib": vram_guard_mib,
        "gpu_vram_ceiling_mib": gpu_vram_ceiling_mib,
        "pause_c": pause_c,
        "resume_c": resume_c,
        "abort_c": abort_c,
        "workers_when_shared": int(workers_raw),
    }


def _normalize_service_name(name: str) -> str:
    cleaned = name.strip()
    if cleaned.endswith(".service"):
        cleaned = cleaned[: -len(".service")]
    return cleaned


def _validate_planned_stop_services(planned_stop_services: Iterable[str]) -> tuple[str, ...]:
    if isinstance(planned_stop_services, (str, bytes, bytearray)):
        raise ValueError("planned_stop_services must be an iterable of service names, not a bare string or bytes")
    items = tuple(planned_stop_services)
    for item in items:
        if not isinstance(item, str):
            raise ValueError(f"planned_stop_services elements must be str, got {type(item).__name__}")
    return items


def _is_service_active(entry: Mapping[str, Any]) -> bool:
    has_active = "active" in entry and entry["active"] is not None
    has_state = "state" in entry and entry["state"] is not None
    if has_active and not isinstance(entry["active"], bool):
        raise ValueError(f"service entry 'active' must be a bool, got {entry['active']!r}")
    if has_state and not isinstance(entry["state"], str):
        raise ValueError(f"service entry 'state' must be a string, got {entry['state']!r}")
    if has_active and has_state:
        active_bool = bool(entry["active"])
        state_active = entry["state"].strip().lower() == "active"
        if active_bool != state_active:
            raise ValueError(
                f"contradictory service state: active={entry['active']!r}, state={entry['state']!r}"
            )
        return active_bool
    if has_active:
        return bool(entry["active"])
    if has_state:
        return entry["state"].strip().lower() == "active"
    return False


def _normalize_service_map(
    states: Mapping[str, Mapping[str, Any]] | None,
    label: str,
) -> dict[str, Mapping[str, Any]] | None:
    if states is None:
        return None
    if not isinstance(states, Mapping):
        raise ValueError(f"{label} must be a mapping")
    norm: dict[str, Mapping[str, Any]] = {}
    for k, v in states.items():
        if not isinstance(k, str):
            raise ValueError(f"{label} key must be str, got {type(k).__name__}")
        if not isinstance(v, Mapping):
            raise ValueError(f"{label}[{k!r}] must be a mapping")
        nk = _normalize_service_name(k)
        if nk in norm:
            raise ValueError(f"duplicate normalized service key in {label}: {nk!r}")
        _is_service_active(v)
        norm[nk] = v
    return norm


def verify_companion_services_undisturbed(
    before_states: Mapping[str, Mapping[str, Any]] | None,
    after_states: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    planned_stop_services: Iterable[str] = (),
) -> dict[str, Any]:
    """Verify resident companion services are neither targeted for stop nor disturbed."""
    stops = _validate_planned_stop_services(planned_stop_services)
    refused_stops = sorted(
        {
            _normalize_service_name(s)
            for s in stops
            if _normalize_service_name(s) in RESIDENT_COMPANION_SERVICES
        }
    )
    norm_before = _normalize_service_map(before_states, "before_states") or {}
    norm_after = _normalize_service_map(after_states, "after_states")

    disturbed: list[dict[str, Any]] = []
    if norm_after is not None:
        for svc in sorted(RESIDENT_COMPANION_SERVICES):
            b_entry = norm_before.get(svc)
            if b_entry is None or not _is_service_active(b_entry):
                continue
            a_entry = norm_after.get(svc)
            if a_entry is None:
                disturbed.append({"service": svc, "reason": "missing_after", "before_pid": b_entry.get("pid")})
                continue
            if not _is_service_active(a_entry):
                disturbed.append(
                    {
                        "service": svc,
                        "reason": "stopped_or_inactive",
                        "before_state": b_entry.get("state", "active"),
                        "after_state": a_entry.get("state", "inactive"),
                        "before_pid": b_entry.get("pid"),
                        "after_pid": a_entry.get("pid"),
                    }
                )
                continue
            if "pid" in b_entry and b_entry.get("pid") is not None:
                b_pid = b_entry.get("pid")
                a_pid = a_entry.get("pid")
                if type(a_pid) is not type(b_pid) or a_pid != b_pid:
                    disturbed.append(
                        {
                            "service": svc,
                            "reason": "pid_changed",
                            "before_pid": b_pid,
                            "after_pid": a_pid,
                        }
                    )

    reasons: list[str] = []
    if refused_stops:
        reasons.append("protected_companion_service_stop_refused")
    if disturbed:
        reasons.append("protected_companion_service_disturbed")
        for item in disturbed:
            reasons.append(f"companion_service_disturbed:{item['service']}:{item['reason']}")

    return {
        "ok": len(reasons) == 0,
        "protected_services": sorted(RESIDENT_COMPANION_SERVICES),
        "refused_stops": refused_stops,
        "disturbed": disturbed,
        "reasons": reasons,
    }


def _require_bool(val: Any, name: str) -> bool:
    if not isinstance(val, bool):
        raise ValueError(f"{name} must be a bool, got {type(val).__name__} ({val!r})")
    return val


def evaluate_gpusched_pause_resume(
    *,
    cpu_temp_c: float | None,
    gpu_temp_c: float | None,
    protect_pause_active: bool = False,
    currently_paused: bool = False,
    pause_reasons: Sequence[str] = (),
    house_standards_path: Path | None = None,
    limits: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate gpusched pause/resume thermal hysteresis contract (fail-closed on bad sensors)."""
    p_active = _require_bool(protect_pause_active, "protect_pause_active")
    cur_paused = _require_bool(currently_paused, "currently_paused")
    eff_limits = dict(limits) if limits is not None else load_workstation_limits(house_standards_path)
    reasons: list[str] = []
    valid_temps: list[float] = []
    for label, val in (("cpu_temp_c", cpu_temp_c), ("gpu_temp_c", gpu_temp_c)):
        if not _is_finite_number(val):
            reasons.append(f"invalid_telemetry:{label}")
        elif float(val) < 0:
            reasons.append(f"invalid_telemetry:{label}_negative")
        else:
            valid_temps.append(float(val))
    if reasons:
        # Never downgrade a valid sensor hitting abort_c into a mere pause.
        max_valid = max(valid_temps) if valid_temps else None
        is_abort = max_valid is not None and max_valid >= eff_limits["abort_c"]
        if is_abort:
            reasons.append("thermal_abort_threshold_exceeded")
        return {
            "action": "abort" if is_abort else "pause",
            "band": "abort" if is_abort else "unknown",
            "resume_eligible": False,
            "max_temp_c": max_valid,
            "pause_active": True,
            "reasons": reasons,
            "limits": {
                "resume_c": eff_limits["resume_c"],
                "pause_c": eff_limits["pause_c"],
                "abort_c": eff_limits["abort_c"],
            },
        }

    max_temp = max(valid_temps)
    if max_temp >= eff_limits["abort_c"]:
        action = "abort"
        band = "abort"
        resume_eligible = False
        reasons.append("thermal_abort_threshold_exceeded")
    elif max_temp >= eff_limits["pause_c"] or p_active:
        action = "pause"
        band = "pause" if max_temp >= eff_limits["pause_c"] else ("cool" if max_temp <= eff_limits["resume_c"] else "warm")
        resume_eligible = False
        if max_temp >= eff_limits["pause_c"]:
            reasons.append("thermal_pause_threshold_exceeded")
        if p_active:
            reasons.append("gpusched_pause_active")
            reasons.extend(str(r) for r in pause_reasons if str(r).strip())
    elif cur_paused:
        if max_temp <= eff_limits["resume_c"]:
            action = "resume"
            band = "cool"
            resume_eligible = True
        else:
            action = "pause"
            band = "warm"
            resume_eligible = False
            reasons.append("thermal_hysteresis_hold")
    else:
        action = "run"
        band = "cool" if max_temp <= eff_limits["resume_c"] else "warm"
        resume_eligible = True

    return {
        "action": action,
        "band": band,
        "resume_eligible": resume_eligible,
        "max_temp_c": max_temp,
        "pause_active": action in ("pause", "abort"),
        "reasons": reasons,
        "limits": {
            "resume_c": eff_limits["resume_c"],
            "pause_c": eff_limits["pause_c"],
            "abort_c": eff_limits["abort_c"],
        },
    }


def build_gpu_reservation_telemetry(
    *,
    event: str,
    decision: str,
    reasons: Sequence[str] = (),
    limits: Mapping[str, Any] | None = None,
    vram_total_mib: float | None = None,
    vram_used_mib: float | None = None,
    requested_vram_mib: float | None = None,
    projected_vram_mib: float | None = None,
    cpu_temp_c: float | None = None,
    gpu_temp_c: float | None = None,
    max_temp_c: float | None = None,
    gpusched_lease_id: str | None = None,
    gpusched_pause_active: bool = False,
    gpusched_pause_reasons: Sequence[str] = (),
    stage_name: str = "render",
    runtime_profile: str = "workstation-gpu",
    heavy_lock_path: Path | None = None,
    mutex_state: Mapping[str, Any] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a structured ChaosEngine/gpusched VRAM+thermal reservation telemetry payload."""
    lim = dict(limits) if limits is not None else load_workstation_limits()
    pause_eval = evaluate_gpusched_pause_resume(
        cpu_temp_c=cpu_temp_c,
        gpu_temp_c=gpu_temp_c,
        protect_pause_active=gpusched_pause_active,
        pause_reasons=gpusched_pause_reasons,
        limits=lim,
    ) if (cpu_temp_c is not None or gpu_temp_c is not None or gpusched_pause_active) else {
        "action": "run",
        "band": "unknown",
        "resume_eligible": not gpusched_pause_active,
        "pause_active": gpusched_pause_active,
    }
    mutex_info = dict(mutex_state) if mutex_state is not None else heavy_build_lock.get_mutex_status(heavy_lock_path)
    payload: dict[str, Any] = {
        "schema": GPU_SCHEDULER_TELEMETRY_SCHEMA,
        "event": str(event),
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pid": os.getpid(),
        "stage_name": redact_secrets(str(stage_name)),
        "runtime_profile": runtime_profile,
        "decision": str(decision),
        "reasons": [redact_secrets(str(r)) for r in reasons],
        "heavy_build_mutex": mutex_info,
        "gpusched": {
            "lease_id": redact_secrets(gpusched_lease_id) if gpusched_lease_id else None,
            "pause_active": bool(gpusched_pause_active or pause_eval.get("pause_active", False)),
            "pause_reasons": [redact_secrets(str(r)) for r in gpusched_pause_reasons],
            "action": pause_eval.get("action", "run"),
            "resume_eligible": bool(pause_eval.get("resume_eligible", True)),
            "retry_after_s": DEFAULT_RETRY_AFTER_S if decision in ("hold", "pause") else 0,
        },
        "vram": {
            "total_mib": vram_total_mib,
            "used_mib": vram_used_mib,
            "requested_mib": requested_vram_mib,
            "projected_mib": projected_vram_mib,
            "guard_mib": lim.get("vram_guard_mib"),
            "ceiling_mib": lim.get("gpu_vram_ceiling_mib"),
        },
        "thermal": {
            "cpu_temp_c": cpu_temp_c,
            "gpu_temp_c": gpu_temp_c,
            "max_temp_c": max_temp_c,
            "resume_c": lim.get("resume_c"),
            "pause_c": lim.get("pause_c"),
            "abort_c": lim.get("abort_c"),
            "band": pause_eval.get("band", "unknown"),
        },
    }
    if extra:
        payload["extra"] = {str(k): redact_secrets(str(v)) if isinstance(v, str) else v for k, v in extra.items()}
    return payload


def _redact_json_values(obj: Any) -> Any:
    """Recursively redact secret strings inside JSON structures without corrupting JSON syntax."""
    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, Mapping):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if re.search(r"(?i)(?:api[_-]?key|password|passwd|secret|token|private[_-]?key)", ks) and isinstance(v, str):
                out[ks] = "[REDACTED]"
            else:
                out[ks] = _redact_json_values(v)
        return out
    if isinstance(obj, list):
        return [_redact_json_values(item) for item in obj]
    return obj


def emit_gpu_telemetry_event(log_path: Path, event: Mapping[str, Any]) -> None:
    """Append a 0600, symlink-safe, secret-redacted JSONL record for ChaosEngine/gpusched observers."""
    p = Path(log_path)
    if p.is_symlink():
        raise PermissionError(f"telemetry log symlink refused: {p}")
    p.parent.mkdir(parents=True, exist_ok=True)
    dfd = _open_dir_nofollow(p.parent)
    flags = os.O_CREAT | os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    try:
        try:
            fd = os.open(p.name, flags, 0o600, dir_fd=dfd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise PermissionError(f"telemetry log symlink refused: {p}") from exc
            raise
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f"telemetry log is not a regular file: {p}")
            if not _is_owner_ok(st.st_uid):
                raise PermissionError(f"telemetry log not owned by current user: {p}")
            os.fchmod(fd, 0o600)
            safe_event = _redact_json_values(event)
            payload_bytes = (json.dumps(safe_event, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
            view = memoryview(payload_bytes)
            written = 0
            while written < len(view):
                n = os.write(fd, view[written:])
                if n <= 0:
                    raise OSError("short write while appending telemetry event")
                written += n
            _fsync_fd(fd)
        finally:
            os.close(fd)
    finally:
        os.close(dfd)


def check_gpu_preflight(
    *,
    vram_total_mib: float | None,
    vram_used_mib: float | None,
    requested_vram_mib: float,
    cpu_temp_c: float | None,
    gpu_temp_c: float | None,
    llama_coder_active: bool = False,
    allow_active_llama_coder: bool = False,
    planned_stop_services: Iterable[str] = (),
    house_standards_path: Path | None = None,
    gpusched_pause_active: bool = False,
    gpusched_lease_id: str | None = None,
    gpusched_pause_reasons: Sequence[str] = (),
    heavy_lock_path: Path | None = None,
    telemetry_log_path: Path | None = None,
    stage_name: str = "preflight",
    runtime_profile: str = "workstation-gpu",
) -> dict[str, Any]:
    """Fail-closed VRAM, thermal, Decision #7 llama-coder, gpusched pause, and companion service pre-flight guard."""
    llama_active = _require_bool(llama_coder_active, "llama_coder_active")
    allow_llama = _require_bool(allow_active_llama_coder, "allow_active_llama_coder")
    pause_active = _require_bool(gpusched_pause_active, "gpusched_pause_active")
    limits = load_workstation_limits(house_standards_path)
    stops = _validate_planned_stop_services(planned_stop_services)
    reasons: list[str] = []

    fields: tuple[tuple[str, Any], ...] = (
        ("vram_total_mib", vram_total_mib),
        ("vram_used_mib", vram_used_mib),
        ("requested_vram_mib", requested_vram_mib),
        ("cpu_temp_c", cpu_temp_c),
        ("gpu_temp_c", gpu_temp_c),
    )
    valid: dict[str, bool] = {}
    for name, val in fields:
        if not _is_finite_number(val):
            reasons.append(f"invalid_telemetry:{name}")
            valid[name] = False
        elif float(val) < 0:
            reasons.append(f"invalid_telemetry:{name}_negative")
            valid[name] = False
        else:
            valid[name] = True

    if valid["requested_vram_mib"] and float(requested_vram_mib) <= 0:
        reasons.append("invalid_telemetry:requested_vram_mib_non_positive")
        valid["requested_vram_mib"] = False
    if valid["vram_total_mib"] and float(vram_total_mib) <= 0:
        reasons.append("invalid_telemetry:vram_total_mib_non_positive")
        valid["vram_total_mib"] = False

    projected_vram_mib: float | None = None
    if valid["vram_total_mib"] and valid["vram_used_mib"] and valid["requested_vram_mib"]:
        projected_vram_mib = float(vram_used_mib) + float(requested_vram_mib)
        if projected_vram_mib > limits["vram_guard_mib"]:
            reasons.append("vram_guard_exceeded")
        if projected_vram_mib > float(vram_total_mib):
            reasons.append("vram_total_exceeded")
        if projected_vram_mib > limits["gpu_vram_ceiling_mib"]:
            reasons.append("gpu_vram_ceiling_exceeded")

    temps: list[float] = []
    if valid["cpu_temp_c"]:
        temps.append(float(cpu_temp_c))  # type: ignore[arg-type]
    if valid["gpu_temp_c"]:
        temps.append(float(gpu_temp_c))  # type: ignore[arg-type]
    max_temp_c = max(temps) if temps else None
    if max_temp_c is not None:
        if max_temp_c >= limits["abort_c"]:
            reasons.append("thermal_abort_threshold_exceeded")
        elif max_temp_c >= limits["pause_c"]:
            reasons.append("thermal_pause_threshold_exceeded")

    if pause_active:
        reasons.append("gpusched_pause_active")

    if llama_active and not allow_llama:
        reasons.append("llama_coder_active_decision7_violation")

    companions = verify_companion_services_undisturbed({}, planned_stop_services=stops)
    if companions["refused_stops"]:
        reasons.append("protected_companion_service_stop_refused")

    ok = len(reasons) == 0
    if ok:
        decision = "admit"
    elif "thermal_abort_threshold_exceeded" in reasons:
        decision = "abort"
    elif pause_active or "thermal_pause_threshold_exceeded" in reasons:
        decision = "pause"
    else:
        decision = "hold"

    scheduler_telemetry = build_gpu_reservation_telemetry(
        event="admit" if ok else decision,
        decision=decision,
        reasons=reasons,
        limits=limits,
        vram_total_mib=vram_total_mib if valid["vram_total_mib"] else None,
        vram_used_mib=vram_used_mib if valid["vram_used_mib"] else None,
        requested_vram_mib=requested_vram_mib if valid["requested_vram_mib"] else None,
        projected_vram_mib=projected_vram_mib,
        cpu_temp_c=cpu_temp_c if valid["cpu_temp_c"] else None,
        gpu_temp_c=gpu_temp_c if valid["gpu_temp_c"] else None,
        max_temp_c=max_temp_c,
        gpusched_lease_id=gpusched_lease_id,
        gpusched_pause_active=pause_active,
        gpusched_pause_reasons=gpusched_pause_reasons,
        stage_name=stage_name,
        runtime_profile=runtime_profile,
        heavy_lock_path=heavy_lock_path,
    )
    if telemetry_log_path is not None:
        emit_gpu_telemetry_event(telemetry_log_path, scheduler_telemetry)

    return {
        "ok": ok,
        "reasons": reasons,
        "limits": limits,
        "projected_vram_mib": projected_vram_mib,
        "max_temp_c": max_temp_c,
        "refused_stops": companions["refused_stops"],
        "scheduler_telemetry": scheduler_telemetry,
        "telemetry": {
            "vram_total_mib": vram_total_mib,
            "vram_used_mib": vram_used_mib,
            "requested_vram_mib": requested_vram_mib,
            "cpu_temp_c": cpu_temp_c,
            "gpu_temp_c": gpu_temp_c,
            "llama_coder_active": llama_active,
            "allow_active_llama_coder": allow_llama,
            "gpusched_pause_active": pause_active,
            "gpusched_lease_id": gpusched_lease_id,
        },
    }


def discover_versions(renders_dir: Path) -> list[int]:
    """Return sorted integer versions for canonical vN directories under renders_dir (refuses symlinks)."""
    if renders_dir.is_symlink():
        raise PermissionError(f"renders_dir symlink refused: {renders_dir}")
    if not renders_dir.exists():
        return []
    if not renders_dir.is_dir():
        raise NotADirectoryError(f"renders_dir is not a directory: {renders_dir}")
    versions: list[int] = []
    with os.scandir(renders_dir) as it:
        for entry in it:
            if entry.name == _TX_LOCK_NAME:
                continue
            m = _VERSION_DIR_RE.match(entry.name)
            if m is None:
                continue
            if entry.is_symlink():
                raise PermissionError(f"version symlink refused: {entry.name}")
            if not entry.is_dir(follow_symlinks=False):
                raise ValueError(f"version entry is not a directory: {entry.name}")
            versions.append(int(m.group(1)))
    return sorted(versions)


def allocate_next_version(renders_dir: Path) -> tuple[int, Path]:
    """Allocate the next immutable vN version number and target directory path."""
    versions = discover_versions(renders_dir)
    next_ver = (max(versions) + 1) if versions else 1
    return next_ver, renders_dir / f"v{next_ver}"


def _collect_regular_files_strict(root_dir: Path, *, exclude_root_names: frozenset[str] = frozenset()) -> dict[str, str]:
    """Collect relative paths -> sha256 for all regular files under root_dir, refusing symlinks/special files."""
    if root_dir.is_symlink():
        raise PermissionError(f"directory symlink refused: {root_dir}")
    collected: dict[str, str] = {}
    for cur_root, dirs, names in os.walk(root_dir, followlinks=False):
        cur_path = Path(cur_root)
        dirs.sort()
        for d in dirs:
            if (cur_path / d).is_symlink():
                rel_d = (cur_path.relative_to(root_dir) / d).as_posix()
                raise PermissionError(f"symlink directory refused: {rel_d}")
        rel_dir = cur_path.relative_to(root_dir)
        rel_dir_parts = () if rel_dir == Path(".") else rel_dir.parts
        dfd = _open_dir_nofollow(root_dir, rel_dir_parts, create=False)
        try:
            for name in sorted(names):
                rel = (rel_dir / name).as_posix() if rel_dir != Path(".") else name
                if rel_dir == Path(".") and name in exclude_root_names:
                    continue
                if not _is_safe_rel_path(rel):
                    raise ValueError(f"unsafe output relative path: {rel!r}")
                lst = os.lstat(name, dir_fd=dfd)
                if stat.S_ISLNK(lst.st_mode):
                    raise PermissionError(f"symlink file refused: {rel}")
                if not stat.S_ISREG(lst.st_mode):
                    raise ValueError(f"non-regular file refused: {rel}")
                collected[rel] = _sha256_regular_nofollow(name, dir_fd=dfd)
        finally:
            os.close(dfd)
    return collected


def verify_immutable_versions(
    renders_dir: Path,
    expected_hashes: Mapping[int, Mapping[str, str]] | None = None,
) -> dict[str, Any]:
    """Verify every committed vN directory matches its immutable manifest and optional expected SHA-256 map."""
    errors: list[str] = []
    hashes: dict[int, dict[str, str]] = {}
    try:
        versions = discover_versions(renders_dir)
    except (PermissionError, NotADirectoryError, ValueError, OSError) as exc:
        return {"ok": False, "versions": [], "hashes": {}, "errors": [str(exc)]}

    for ver in versions:
        vdir = renders_dir / f"v{ver}"
        try:
            vfd = _open_dir_nofollow(vdir, (), create=False)
        except OSError as exc:
            errors.append(f"v{ver}: cannot open directory: {exc}")
            continue
        try:
            raw_m, err, _, _ = _read_regular_nofollow("manifest.json", MAX_BLOB_BYTES, dir_fd=vfd)
        finally:
            os.close(vfd)
        if err is not None or raw_m is None:
            errors.append(f"v{ver}: invalid or missing manifest.json ({err})")
            continue
        try:
            manifest = json.loads(raw_m.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(f"v{ver}: malformed manifest.json ({exc})")
            continue
        if not isinstance(manifest, dict):
            errors.append(f"v{ver}: manifest.json must be a JSON object")
            continue
        if manifest.get("immutable") is not True:
            errors.append(f"v{ver}: manifest.immutable is not true")
        m_ver = manifest.get("version")
        if not isinstance(m_ver, int) or isinstance(m_ver, bool) or m_ver != ver:
            errors.append(f"v{ver}: manifest.version mismatch ({m_ver!r})")
        m_files = manifest.get("files")
        if not isinstance(m_files, dict):
            errors.append(f"v{ver}: manifest.files must be an object")
            continue
        valid_manifest_files: dict[str, str] = {}
        manifest_ok = True
        for rel, digest in m_files.items():
            if not _is_safe_rel_path(rel) or rel == "manifest.json":
                errors.append(f"v{ver}: unsafe manifest file key {rel!r}")
                manifest_ok = False
                continue
            if not isinstance(digest, str) or not _SHA256_RE.match(digest):
                errors.append(f"v{ver}: invalid sha256 for {rel!r}")
                manifest_ok = False
                continue
            valid_manifest_files[rel] = digest

        try:
            actual_files = _collect_regular_files_strict(vdir, exclude_root_names=frozenset({"manifest.json"}))
        except (PermissionError, ValueError, OSError) as exc:
            errors.append(f"v{ver}: {exc}")
            continue

        if manifest_ok:
            for rel, digest in sorted(valid_manifest_files.items()):
                if rel not in actual_files:
                    errors.append(f"v{ver}: missing file {rel}")
                elif actual_files[rel] != digest:
                    errors.append(f"v{ver}: hash mismatch for {rel}")
            for rel in sorted(actual_files):
                if rel not in valid_manifest_files:
                    errors.append(f"v{ver}: extra untrusted file {rel}")

        hashes[ver] = dict(actual_files)
        if expected_hashes is not None and ver in expected_hashes:
            if dict(expected_hashes[ver]) != actual_files:
                errors.append(f"v{ver}: does not match expected_hashes")

    if expected_hashes is not None:
        for exp_ver in sorted(expected_hashes):
            if exp_ver not in hashes:
                errors.append(f"v{exp_ver}: expected version missing")

    return {"ok": len(errors) == 0, "versions": versions, "hashes": hashes, "errors": errors}


def _set_tree_files_readonly(root_dir: Path) -> None:
    """Clear write bits on all regular files under root_dir via dir_fd + O_NOFOLLOW + fchmod."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    for cur_root, dirs, names in os.walk(root_dir, followlinks=False):
        cur_path = Path(cur_root)
        dirs[:] = [d for d in dirs if not (cur_path / d).is_symlink()]
        rel_dir = cur_path.relative_to(root_dir)
        rel_dir_parts = () if rel_dir == Path(".") else rel_dir.parts
        dfd = _open_dir_nofollow(root_dir, rel_dir_parts, create=False)
        try:
            for name in names:
                try:
                    fd = os.open(name, flags, dir_fd=dfd)
                except OSError as exc:
                    if exc.errno == errno.ELOOP:
                        raise PermissionError(f"symlink file refused during readonly lock: {name}") from exc
                    raise
                try:
                    st = os.fstat(fd)
                    if not stat.S_ISREG(st.st_mode):
                        raise ValueError(f"non-regular file refused during readonly lock: {name}")
                    os.fchmod(fd, stat.S_IMODE(st.st_mode) & ~0o222)
                finally:
                    os.close(fd)
        finally:
            os.close(dfd)


def _acquire_tx_lock(renders_dir: Path) -> int:
    """Acquire an exclusive flock on renders_dir/.tx.lock without following symlinks."""
    if fcntl is None:
        raise NotImplementedError("exclusive transaction file locking requires POSIX fcntl")
    rfd = _open_dir_nofollow(renders_dir, (), create=False)
    try:
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            lock_fd = os.open(_TX_LOCK_NAME, flags, 0o600, dir_fd=rfd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise PermissionError(f"transaction lock symlink refused: {renders_dir / _TX_LOCK_NAME}") from exc
            raise
    finally:
        os.close(rfd)
    try:
        st = os.fstat(lock_fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"transaction lock is not a regular file: {renders_dir / _TX_LOCK_NAME}")
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        return lock_fd
    except BaseException:
        os.close(lock_fd)
        raise


def _release_tx_lock(lock_fd: int) -> None:
    try:
        if fcntl is not None:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)


def _rename_noreplace_in_dir(parent_dir: Path, src_name: str, dst_name: str) -> None:
    """Atomically rename src_name -> dst_name without replacing an existing entry."""
    dfd = _open_dir_nofollow(parent_dir, (), create=False)
    try:
        used_renameat2 = False
        if sys.platform.startswith("linux"):
            try:
                libc = ctypes.CDLL(None, use_errno=True)
                renameat2 = getattr(libc, "renameat2", None)
            except OSError:
                renameat2 = None
            if renameat2 is not None:
                renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
                renameat2.restype = ctypes.c_int
                ctypes.set_errno(0)
                rc = renameat2(dfd, os.fsencode(src_name), dfd, os.fsencode(dst_name), _RENAME_NOREPLACE)
                if rc == 0:
                    used_renameat2 = True
                else:
                    err = ctypes.get_errno()
                    if err == errno.EEXIST:
                        raise FileExistsError(err, os.strerror(err), str(parent_dir / dst_name))
                    if err not in (errno.ENOSYS, errno.EINVAL):
                        raise OSError(err, os.strerror(err), str(parent_dir / dst_name))
        if not used_renameat2:
            try:
                os.lstat(dst_name, dir_fd=dfd)
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError(f"target version already exists: {parent_dir / dst_name}")
            os.rename(src_name, dst_name, src_dir_fd=dfd, dst_dir_fd=dfd)
        _fsync_fd(dfd)
    finally:
        os.close(dfd)


def _remove_staging_dir_safe(staging_dir: Path) -> None:
    """Best-effort removal of a transaction staging directory without following symlinks."""
    if staging_dir.is_symlink():
        staging_dir.unlink()
        return
    if not staging_dir.exists():
        return
    for cur_root, dirs, _names in os.walk(staging_dir, topdown=True, followlinks=False):
        cur_path = Path(cur_root)
        dirs[:] = [d for d in dirs if not (cur_path / d).is_symlink()]
        try:
            os.chmod(cur_path, 0o700)
        except OSError:
            pass
    shutil.rmtree(staging_dir, ignore_errors=False)


def atomic_render_transaction(
    stage_dir: Path,
    store_dir: Path,
    renders_dir: Path,
    render_fn: Callable[[Path, int], Any] | None = None,
    *,
    checkpoint_path: Path | None = None,
    runtime_profile: str = "workstation-gpu",
    stage_name: str = "render",
    dry_run: bool = False,
    preflight_telemetry: Mapping[str, Any] | None = None,
    companion_before: Mapping[str, Mapping[str, Any]] | None = None,
    companion_after_fn: Callable[[], Mapping[str, Mapping[str, Any]]] | None = None,
    planned_stop_services: Iterable[str] = (),
    house_standards_path: Path | None = None,
    telemetry_log_path: Path | None = None,
    gpusched_lease_id: str | None = None,
    gpusched_pause_active: bool = False,
    heavy_lock_path: Path | None = None,
) -> dict[str, Any]:
    """Execute an atomic, versioned vN render transaction with fail-closed preflight and rollback."""
    if runtime_profile not in ALLOWED_RUNTIMES:
        raise ValueError(f"bad runtime: {runtime_profile}")
    pause_active = _require_bool(gpusched_pause_active, "gpusched_pause_active")
    for label, p in (("stage_dir", stage_dir), ("store_dir", store_dir), ("renders_dir", renders_dir)):
        if p.is_symlink():
            raise PermissionError(f"{label} symlink refused: {p}")
    if not stage_dir.exists() or not stage_dir.is_dir():
        raise FileNotFoundError(f"stage_dir not found: {stage_dir}")

    stage = stage_dir.resolve()
    store = store_dir.resolve()
    renders = renders_dir.resolve()
    if ".git" in store.parts:
        raise ValueError("store_dir must not reside inside .git")
    if ".git" in renders.parts:
        raise ValueError("renders_dir must not reside inside .git")
    _validate_disjoint_dirs(stage, store)
    if renders == stage or renders.is_relative_to(stage) or stage.is_relative_to(renders):
        raise ValueError("renders_dir and stage_dir must be disjoint (not equal or nested)")
    if renders == store or renders.is_relative_to(store) or store.is_relative_to(renders):
        raise ValueError("renders_dir and store_dir must be disjoint (not equal or nested)")

    if not dry_run and ((companion_before is None) != (companion_after_fn is None)):
        raise ValueError("companion_before and companion_after_fn must both be provided or both omitted")

    stops = _validate_planned_stop_services(planned_stop_services)
    merged_stops = list(stops)
    comp_check = verify_companion_services_undisturbed(companion_before, planned_stop_services=stops)
    if not comp_check["ok"]:
        raise _PreflightRefusalError(
            f"companion service check failed: {', '.join(comp_check['reasons'])}",
            payload={"ok": False, "reasons": comp_check["reasons"], "companions": comp_check},
        )

    preflight: dict[str, Any] | None = None
    eff_lease_id: str | None = gpusched_lease_id
    if preflight_telemetry is not None:
        pt = dict(preflight_telemetry)
        if "planned_stop_services" in pt and pt["planned_stop_services"] is not None:
            merged_stops.extend(_validate_planned_stop_services(pt.pop("planned_stop_services")))
        hs_path = house_standards_path if house_standards_path is not None else pt.pop("house_standards_path", None)
        llama_active = _require_bool(pt.get("llama_coder_active", False), "llama_coder_active")
        allow_llama = _require_bool(pt.get("allow_active_llama_coder", False), "allow_active_llama_coder")
        pt_pause = _require_bool(pt.get("gpusched_pause_active", False), "gpusched_pause_active") or pause_active
        eff_lease_id = pt.get("gpusched_lease_id") or gpusched_lease_id
        preflight = check_gpu_preflight(
            vram_total_mib=pt.get("vram_total_mib"),
            vram_used_mib=pt.get("vram_used_mib"),
            requested_vram_mib=pt.get("requested_vram_mib"),  # type: ignore[arg-type]
            cpu_temp_c=pt.get("cpu_temp_c"),
            gpu_temp_c=pt.get("gpu_temp_c"),
            llama_coder_active=llama_active,
            allow_active_llama_coder=allow_llama,
            planned_stop_services=merged_stops,
            house_standards_path=hs_path,
            gpusched_pause_active=pt_pause,
            gpusched_lease_id=eff_lease_id,
            heavy_lock_path=heavy_lock_path,
            telemetry_log_path=telemetry_log_path,
            stage_name=stage_name,
            runtime_profile=runtime_profile,
        )
        if not preflight["ok"]:
            raise _PreflightRefusalError(
                f"gpu preflight refused: {', '.join(preflight['reasons'])}",
                payload={"ok": False, "reasons": preflight["reasons"], "preflight": preflight},
            )
    elif pause_active:
        hold_tel = build_gpu_reservation_telemetry(
            event="pause",
            decision="pause",
            reasons=["gpusched_pause_active"],
            gpusched_lease_id=eff_lease_id,
            gpusched_pause_active=True,
            stage_name=stage_name,
            runtime_profile=runtime_profile,
            heavy_lock_path=heavy_lock_path,
        )
        if telemetry_log_path is not None:
            emit_gpu_telemetry_event(telemetry_log_path, hold_tel)
        raise _PreflightRefusalError(
            "gpusched pause active",
            payload={"ok": False, "reasons": ["gpusched_pause_active"], "scheduler_telemetry": hold_tel},
        )

    if dry_run:
        existing = verify_immutable_versions(renders)
        if not existing["ok"]:
            raise ValueError(f"existing render versions invalid: {'; '.join(existing['errors'])}")
        version, target_dir = allocate_next_version(renders)
        sched_tel = (
            preflight["scheduler_telemetry"]
            if preflight is not None
            else build_gpu_reservation_telemetry(
                event="reserve",
                decision="admit",
                gpusched_lease_id=eff_lease_id,
                gpusched_pause_active=False,
                stage_name=stage_name,
                runtime_profile=runtime_profile,
                heavy_lock_path=heavy_lock_path,
                extra={"dry_run": True, "next_version": version},
            )
        )
        return {
            "ok": True,
            "dry_run": True,
            "next_version": version,
            "target_dir": str(target_dir),
            "existing_versions": existing["versions"],
            "preflight": preflight,
            "companions": comp_check,
            "scheduler_telemetry": sched_tel,
        }

    eff_heavy_lock = heavy_build_lock.resolve_lock_path(heavy_lock_path)
    if eff_heavy_lock is not None:
        resolved_hlp = eff_heavy_lock.resolve(strict=False)
        tx_lock_candidate = (renders / _TX_LOCK_NAME).resolve(strict=False)
        if resolved_hlp == tx_lock_candidate:
            raise ValueError("heavy_lock_path must not alias renders_dir/.tx.lock")
        try:
            if resolved_hlp.exists() and tx_lock_candidate.exists():
                st_h = os.lstat(resolved_hlp)
                st_t = os.lstat(tx_lock_candidate)
                if (st_h.st_dev, st_h.st_ino) == (st_t.st_dev, st_t.st_ino):
                    raise ValueError("heavy_lock_path must not hard-link to renders_dir/.tx.lock")
        except OSError:
            pass

    with heavy_build_lock.heavy_build_lock(heavy_lock_path) as heavy_state:
        if not renders.exists():
            renders.mkdir(parents=True, mode=0o755, exist_ok=True)
        lock_fd = _acquire_tx_lock(renders)
        try:
            existing = verify_immutable_versions(renders)
            if not existing["ok"]:
                raise ValueError(f"existing render versions invalid: {'; '.join(existing['errors'])}")

            version, target_dir = allocate_next_version(renders)
            snap = snapshot_stage_files(stage, store)
            staging_name = f".staging-v{version}-{os.getpid()}-{uuid.uuid4().hex[:10]}"
            staging_dir = renders / staging_name
            os.mkdir(staging_dir, 0o700)

            final_companions = comp_check
            try:
                if render_fn is not None:
                    render_fn(staging_dir, version)

                if companion_before is not None and companion_after_fn is not None:
                    after_states = companion_after_fn()
                    final_companions = verify_companion_services_undisturbed(
                        companion_before,
                        after_states,
                        planned_stop_services=merged_stops,
                    )
                    if not final_companions["ok"]:
                        raise RuntimeError(
                            f"companion service disturbed during render: {', '.join(final_companions['reasons'])}"
                        )

                produced = _collect_regular_files_strict(staging_dir, exclude_root_names=frozenset({"manifest.json"}))
                if not produced:
                    raise RuntimeError("render produced no output files")

                manifest_payload = {
                    "version": version,
                    "immutable": True,
                    "status": "committed",
                    "stage_name": stage_name,
                    "runtime_profile": runtime_profile,
                    "files": produced,
                }
                sfd = _open_dir_nofollow(staging_dir, (), create=False)
                try:
                    _atomic_write_in_dir_fd(
                        sfd,
                        "manifest.json",
                        json.dumps(manifest_payload, indent=2, sort_keys=True).encode("utf-8"),
                        mode=0o600,
                    )
                finally:
                    os.close(sfd)

                if target_dir.exists() or target_dir.is_symlink():
                    raise FileExistsError(f"target version already exists: {target_dir}")

                _set_tree_files_readonly(staging_dir)
                _rename_noreplace_in_dir(renders, staging_name, f"v{version}")
            except BaseException as exc:
                cleanup_note = ""
                try:
                    _remove_staging_dir_safe(staging_dir)
                except OSError as cleanup_exc:
                    cleanup_note = f"; staging_cleanup_error={type(cleanup_exc).__name__}: {cleanup_exc}"
                rb = rollback_stage_files(Path(snap.manifest_path), expected_stage_dir=stage)
                preserved = verify_immutable_versions(renders, expected_hashes=existing["hashes"])
                reason = f"{type(exc).__name__}: {exc}{cleanup_note}"
                cp_str: str | None = None
                if checkpoint_path is not None:
                    write_stage_checkpoint(
                        checkpoint_path,
                        stage_name=stage_name,
                        runtime_profile=runtime_profile,
                        completed_steps=[
                            f"snapshot:{snap.snapshot_id}",
                            f"verified_prior:{len(existing['versions'])}",
                        ],
                        exit_code=SIGINT_EXIT_CODE,
                        notes=f"aborted v{version}: {reason}",
                    )
                    cp_str = str(checkpoint_path)
                if telemetry_log_path is not None:
                    try:
                        rb_tel = build_gpu_reservation_telemetry(
                            event="rollback",
                            decision="abort",
                            reasons=[reason],
                            limits=preflight["limits"] if preflight is not None else None,
                            gpusched_lease_id=eff_lease_id,
                            gpusched_pause_active=False,
                            stage_name=stage_name,
                            runtime_profile=runtime_profile,
                            heavy_lock_path=heavy_lock_path,
                            mutex_state={**heavy_build_lock.get_mutex_status(heavy_lock_path), **heavy_state},
                            extra={"aborted_version": version, "preserved_versions": preserved["versions"]},
                        )
                        emit_gpu_telemetry_event(telemetry_log_path, rb_tel)
                    except (OSError, PermissionError, ValueError):
                        pass
                raise RenderTransactionAbortedError(
                    f"render transaction v{version} aborted and rolled back: {exc}{cleanup_note}",
                    reason=reason,
                    rollback=rb,
                    preserved_versions=preserved,
                    checkpoint_path=cp_str,
                ) from exc

            # Commit succeeded atomically; post-commit telemetry failure MUST NOT roll back stage_dir.
            commit_tel = build_gpu_reservation_telemetry(
                event="commit",
                decision="admit",
                limits=preflight["limits"] if preflight is not None else None,
                vram_total_mib=preflight["telemetry"]["vram_total_mib"] if preflight is not None else None,
                vram_used_mib=preflight["telemetry"]["vram_used_mib"] if preflight is not None else None,
                requested_vram_mib=preflight["telemetry"]["requested_vram_mib"] if preflight is not None else None,
                projected_vram_mib=preflight["projected_vram_mib"] if preflight is not None else None,
                cpu_temp_c=preflight["telemetry"]["cpu_temp_c"] if preflight is not None else None,
                gpu_temp_c=preflight["telemetry"]["gpu_temp_c"] if preflight is not None else None,
                max_temp_c=preflight["max_temp_c"] if preflight is not None else None,
                gpusched_lease_id=eff_lease_id,
                gpusched_pause_active=False,
                stage_name=stage_name,
                runtime_profile=runtime_profile,
                heavy_lock_path=heavy_lock_path,
                mutex_state={**heavy_build_lock.get_mutex_status(heavy_lock_path), **heavy_state},
                extra={"version": version, "snapshot_id": snap.snapshot_id},
            )
            telemetry_warning: str | None = None
            if telemetry_log_path is not None:
                try:
                    emit_gpu_telemetry_event(telemetry_log_path, commit_tel)
                except (OSError, PermissionError, ValueError) as tel_exc:
                    telemetry_warning = f"{type(tel_exc).__name__}: {tel_exc}"

            receipt: dict[str, Any] = {
                "ok": True,
                "dry_run": False,
                "version": version,
                "target_dir": str(target_dir),
                "manifest_path": str(target_dir / "manifest.json"),
                "files": produced,
                "existing_versions": existing["versions"],
                "snapshot_id": snap.snapshot_id,
                "preflight": preflight,
                "companions": final_companions,
                "scheduler_telemetry": commit_tel,
            }
            if telemetry_warning is not None:
                receipt["telemetry_warning"] = telemetry_warning
            return receipt
        finally:
            _release_tx_lock(lock_fd)


def _load_json_arg(raw: str | None) -> Mapping[str, Mapping[str, Any]] | None:
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        p = Path(raw)
        data, err, _, _ = _read_regular_nofollow(p, MAX_BLOB_BYTES)
        if err is not None or data is None:
            if err == f"open_failed:{errno.ELOOP}":
                raise PermissionError(f"symlink JSON argument refused: {raw!r}")
            raise ValueError(f"invalid JSON argument ({err}): {raw!r}")
        parsed = json.loads(data.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("JSON service state mapping must be an object")
    for k, v in parsed.items():
        if not isinstance(k, str) or not isinstance(v, dict):
            raise ValueError(f"JSON service state entry for {k!r} must be an object")
    return parsed


def _emit(payload: Mapping[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, sort_keys=True))
    else:
        print(json.dumps(payload, indent=2, sort_keys=True))


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for GPU pre-flight checks, atomic vN render transactions, and version verification."""
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)

    pf = sub.add_parser("preflight", help="Run fail-closed VRAM/thermal/companion pre-flight guard")
    pf.add_argument("--vram-total-mib", type=float, default=None)
    pf.add_argument("--vram-used-mib", type=float, default=None)
    pf.add_argument("--requested-vram-mib", type=float, required=True)
    pf.add_argument("--cpu-temp-c", type=float, default=None)
    pf.add_argument("--gpu-temp-c", type=float, default=None)
    pf.add_argument("--llama-coder-active", action="store_true")
    pf.add_argument("--allow-active-llama-coder", action="store_true")
    pf.add_argument("--planned-stop", action="append", default=[])
    pf.add_argument("--house-standards", type=Path, default=None)
    pf.add_argument("--gpusched-lease-id", default=None)
    pf.add_argument("--gpusched-pause-active", action="store_true")
    pf.add_argument("--heavy-lock-path", type=Path, default=None)
    pf.add_argument("--telemetry-log", type=Path, default=None)
    pf.add_argument("--stage-name", default="preflight")
    pf.add_argument("--json", action="store_true")

    pr = sub.add_parser("pause-resume", help="Evaluate gpusched pause/resume thermal hysteresis contract")
    pr.add_argument("--cpu-temp-c", type=float, default=None)
    pr.add_argument("--gpu-temp-c", type=float, default=None)
    pr.add_argument("--protect-pause-active", action="store_true")
    pr.add_argument("--currently-paused", action="store_true")
    pr.add_argument("--house-standards", type=Path, default=None)
    pr.add_argument("--json", action="store_true")

    tx = sub.add_parser("render-tx", help="Run an atomic versioned vN render transaction")
    tx.add_argument("--stage-dir", type=Path, required=True)
    tx.add_argument("--store-dir", type=Path, required=True)
    tx.add_argument("--renders-dir", type=Path, required=True)
    tx.add_argument("--checkpoint", type=Path, default=None)
    tx.add_argument("--stage-name", default="render")
    tx.add_argument("--runtime", default="workstation-gpu")
    tx.add_argument("--dry-run", action="store_true")
    tx.add_argument("--simulate-fail", action="store_true")
    tx.add_argument("--output-name", default="output.bin")
    tx.add_argument("--vram-total-mib", type=float, default=None)
    tx.add_argument("--vram-used-mib", type=float, default=None)
    tx.add_argument("--requested-vram-mib", type=float, default=None)
    tx.add_argument("--cpu-temp-c", type=float, default=None)
    tx.add_argument("--gpu-temp-c", type=float, default=None)
    tx.add_argument("--llama-coder-active", action="store_true")
    tx.add_argument("--allow-active-llama-coder", action="store_true")
    tx.add_argument("--planned-stop", action="append", default=[])
    tx.add_argument("--companion-before-json", default=None)
    tx.add_argument("--companion-after-json", default=None)
    tx.add_argument("--house-standards", type=Path, default=None)
    tx.add_argument("--gpusched-lease-id", default=None)
    tx.add_argument("--gpusched-pause-active", action="store_true")
    tx.add_argument("--heavy-lock-path", type=Path, default=None)
    tx.add_argument("--telemetry-log", type=Path, default=None)
    tx.add_argument("--json", action="store_true")

    vv = sub.add_parser("verify-versions", help="Verify immutable vN render directories")
    vv.add_argument("--renders-dir", type=Path, required=True)
    vv.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)

    if args.command == "pause-resume":
        try:
            res = evaluate_gpusched_pause_resume(
                cpu_temp_c=args.cpu_temp_c,
                gpu_temp_c=args.gpu_temp_c,
                protect_pause_active=args.protect_pause_active,
                currently_paused=args.currently_paused,
                house_standards_path=args.house_standards,
            )
        except Exception as exc:
            _emit({"ok": False, "error": str(exc)}, as_json=args.json)
            return HOLD_EXIT_CODE
        _emit(res, as_json=args.json)
        return 0 if res["action"] in ("run", "resume") else HOLD_EXIT_CODE

    if args.command == "preflight":
        try:
            res = check_gpu_preflight(
                vram_total_mib=args.vram_total_mib,
                vram_used_mib=args.vram_used_mib,
                requested_vram_mib=args.requested_vram_mib,
                cpu_temp_c=args.cpu_temp_c,
                gpu_temp_c=args.gpu_temp_c,
                llama_coder_active=args.llama_coder_active,
                allow_active_llama_coder=args.allow_active_llama_coder,
                planned_stop_services=args.planned_stop,
                house_standards_path=args.house_standards,
                gpusched_pause_active=args.gpusched_pause_active,
                gpusched_lease_id=args.gpusched_lease_id,
                heavy_lock_path=args.heavy_lock_path,
                telemetry_log_path=args.telemetry_log,
                stage_name=args.stage_name,
            )
        except Exception as exc:
            _emit({"ok": False, "error": str(exc)}, as_json=args.json)
            return HOLD_EXIT_CODE
        _emit(res, as_json=args.json)
        return 0 if res["ok"] else HOLD_EXIT_CODE

    if args.command == "verify-versions":
        res = verify_immutable_versions(args.renders_dir)
        _emit(res, as_json=args.json)
        return 0 if res["ok"] else 1

    if args.command == "render-tx":
        try:
            if not _is_safe_rel_path(args.output_name) or args.output_name == "manifest.json":
                raise ValueError(f"unsafe output_name: {args.output_name!r}")
            comp_before = _load_json_arg(args.companion_before_json)
            comp_after = _load_json_arg(args.companion_after_json)
            if (comp_before is None) != (comp_after is None):
                raise ValueError(
                    "--companion-before-json and --companion-after-json must both be provided or both omitted"
                )
            has_telemetry = any(
                v is not None
                for v in (
                    args.vram_total_mib,
                    args.vram_used_mib,
                    args.requested_vram_mib,
                    args.cpu_temp_c,
                    args.gpu_temp_c,
                )
            ) or args.llama_coder_active
            preflight_telemetry: dict[str, Any] | None = None
            if has_telemetry:
                preflight_telemetry = {
                    "vram_total_mib": args.vram_total_mib,
                    "vram_used_mib": args.vram_used_mib,
                    "requested_vram_mib": args.requested_vram_mib,
                    "cpu_temp_c": args.cpu_temp_c,
                    "gpu_temp_c": args.gpu_temp_c,
                    "llama_coder_active": args.llama_coder_active,
                    "allow_active_llama_coder": args.allow_active_llama_coder,
                }

            def _cli_render(staging_dir: Path, version: int) -> None:
                if args.simulate_fail:
                    (args.stage_dir / ".tx-simulated-dirty.txt").write_text("dirty\n", encoding="utf-8")
                    (staging_dir / "partial.part").write_bytes(b"incomplete")
                    raise RuntimeError("simulated mid-render failure")
                out_path = staging_dir / args.output_name
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(f"render v{version} stage={args.stage_name}\n", encoding="utf-8")

            after_fn = (lambda: comp_after) if (comp_before is not None and comp_after is not None) else None
            res = atomic_render_transaction(
                args.stage_dir,
                args.store_dir,
                args.renders_dir,
                _cli_render,
                checkpoint_path=args.checkpoint,
                runtime_profile=args.runtime,
                stage_name=args.stage_name,
                dry_run=args.dry_run,
                preflight_telemetry=preflight_telemetry,
                companion_before=comp_before,
                companion_after_fn=after_fn,
                planned_stop_services=args.planned_stop,
                house_standards_path=args.house_standards,
                telemetry_log_path=args.telemetry_log,
                gpusched_lease_id=args.gpusched_lease_id,
                gpusched_pause_active=args.gpusched_pause_active,
                heavy_lock_path=args.heavy_lock_path,
            )
            _emit(res, as_json=args.json)
            return 0
        except _PreflightRefusalError as exc:
            _emit(exc.payload, as_json=args.json)
            return HOLD_EXIT_CODE
        except RenderTransactionAbortedError as exc:
            _emit(
                {
                    "ok": False,
                    "reason": exc.reason,
                    "rollback": exc.rollback,
                    "preserved_versions": exc.preserved_versions,
                    "checkpoint_path": exc.checkpoint_path,
                },
                as_json=args.json,
            )
            return SIGINT_EXIT_CODE
        except Exception as exc:
            _emit({"ok": False, "error": str(exc)}, as_json=args.json)
            return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
