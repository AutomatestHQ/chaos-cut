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
import signal
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

SIGINT_EXIT_CODE = 130
MAX_BLOB_BYTES = 8 * 1024 * 1024
ALLOWED_RUNTIMES = frozenset({"workstation-gpu", "cloud-cpu"})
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
