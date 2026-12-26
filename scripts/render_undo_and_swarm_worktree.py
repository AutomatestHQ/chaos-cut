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
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

SIGINT_EXIT_CODE = 130
MAX_BLOB_BYTES = 8 * 1024 * 1024
ALLOWED_RUNTIMES = frozenset({"rog-gpu", "cloud-cpu"})
TEXT_EXTS = frozenset({".json", ".srt", ".vtt", ".edl", ".txt", ".md", ".yaml", ".yml", ".csv", ".ass"})
BAD_EXTS = frozenset({".mp4", ".mov", ".wav", ".mkv", ".webm", ".flac", ".m4a", ".env", ".pem", ".key", ".p12", ".pfx", ".jks"})
SECRET_NAME_GLOBS = (
    ".env",
    ".env.*",
    "*secret*.json",
    "*oauth*.json",
    "credentials.json",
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

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_BRANCH_BAD_CHARS_RE = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")
_PEM_BEGIN_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_PEM_END_RE = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY-----")
_SECRET_RE = re.compile(
    r"(?i)("
    r"sk-(?:proj-|ant-)?[a-z0-9_-]{12,}|"
    r"gh[pousr]_[a-z0-9]{16,}|"
    r"github_pat_[a-z0-9_]{16,}|"
    r"hf_[a-z0-9]{16,}|"
    r"AIza[0-9a-z_-]{16,}|"
    r"GOCSPX-[0-9a-z_-]{16,}|"
    r"xox[baprs]-[0-9a-z-]{12,}|"
    r"(?:AKIA|ASIA)[0-9A-Z]{16}|"
    r"(?:Bearer|Basic)\s+[a-z0-9._~+/=-]{12,}|"
    r"://[^/\s:@]+:[^/\s@]+@|"
    r"['\"]?(?:api[_-]?key|x-api-key|password|passwd|secret|token)['\"]?\s*[=:]\s*['\"]?[^\s'\",;}{]{6,}"
    r")"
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
    if not isinstance(rel, str) or not rel or "\x00" in rel or rel.startswith("/") or rel.endswith("/") or "\\" in rel or "//" in rel:
        return False
    p = Path(rel)
    if p.as_posix() != rel:
        return False
    parts = p.parts
    return bool(parts) and all(part not in ("", ".", "..") and part not in SKIP_DIRS for part in parts)


def _read_regular_nofollow(path: Path, max_bytes: int = MAX_BLOB_BYTES) -> tuple[bytes | None, str | None, int, int]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        return None, f"open_failed:{exc.errno}", 0, -1
    try:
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
    try:
        os.fchmod(fd, mode & 0o777)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        _fsync_fd(dir_fd)
    except BaseException:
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
    if store == stage:
        raise ValueError("store_dir must not equal stage_dir")
    sid = uuid.uuid4().hex[:12]
    root = store / sid
    blobs = root / "blobs"
    store_existed = store.exists()
    blobs.mkdir(parents=True, exist_ok=True)
    if not store_existed:
        os.chmod(store, 0o700)
    os.chmod(root, 0o700)
    os.chmod(blobs, 0o700)

    files: dict[str, str] = {}
    file_modes: dict[str, int] = {}
    skipped: list[str] = []
    skipped_untracked: list[str] = []
    for cur_root, dirs, names in os.walk(stage, followlinks=False):
        cur_path = Path(cur_root)
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in SKIP_DIRS
            and not (cur_path / d).is_symlink()
            and (cur_path / d).resolve(strict=False) != store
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
            data, err, mode, _ = _read_regular_nofollow(p, MAX_BLOB_BYTES)
            if err is not None or data is None:
                skipped_untracked.append(rel)
                continue
            digest = _sha256_bytes(data)
            files[rel] = digest
            file_modes[rel] = mode
            blob_path = blobs / digest
            if not blob_path.exists():
                _atomic_0600(blob_path, data, mode=0o600)

    mp = root / "manifest.json"
    _atomic_0600(
        mp,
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
    return StageSnapshot(sid, str(mp), files, skipped)


def rollback_stage_files(
    manifest_path: Path,
    *,
    expected_stage_dir: Path | None = None,
) -> dict[str, list[str]]:
    """Restore modified/deleted snapshot files and unlink eligible untracked files created afterward."""
    raw_manifest, err, mode, uid = _read_regular_nofollow(manifest_path, MAX_BLOB_BYTES)
    if err is not None or raw_manifest is None:
        raise ValueError(f"invalid manifest: {err}")
    if mode != 0o600 or not _is_owner_ok(uid):
        raise PermissionError(f"manifest must be owned by current user with mode 0600, got {oct(mode)}")
    m = json.loads(raw_manifest.decode("utf-8"))
    if not isinstance(m, dict) or not isinstance(m.get("stage_dir"), str) or not isinstance(m.get("files"), dict):
        raise ValueError("manifest schema invalid")

    mp_resolved = manifest_path.resolve()
    expected_store = mp_resolved.parents[1]
    stage = Path(m["stage_dir"]).resolve()
    if expected_stage_dir is not None and stage != expected_stage_dir.resolve():
        raise ValueError("manifest stage_dir does not match expected_stage_dir")
    if "store_dir" in m:
        if not isinstance(m["store_dir"], str) or Path(m["store_dir"]).resolve() != expected_store:
            raise ValueError("manifest store_dir does not match manifest location")
    store = expected_store
    if ".git" in store.parts or store == stage:
        raise ValueError("manifest store_dir invalid")

    blobs_fd = _open_dir_nofollow(mp_resolved.parent, ("blobs",), create=False)
    exp: Mapping[str, object] = m["files"]
    raw_modes = m.get("file_modes", {})
    file_modes: Mapping[str, object] = raw_modes if isinstance(raw_modes, dict) else {}
    raw_skip_u = m.get("skipped_untracked", [])
    if not isinstance(raw_skip_u, list) or not all(isinstance(x, str) for x in raw_skip_u):
        raise ValueError("manifest skipped_untracked invalid")
    preserved_untracked = {x for x in raw_skip_u if _is_safe_rel_path(x)}

    restored: list[str] = []
    deleted: list[str] = []
    try:
        for rel, digest in sorted(exp.items()):
            if not _is_safe_rel_path(rel) or not _is_text(rel):
                raise ValueError(f"unsafe or ineligible manifest path: {rel!r}")
            if not isinstance(digest, str) or not _SHA256_RE.match(digest):
                raise ValueError(f"invalid blob digest for {rel}")
            rel_path = Path(rel)
            try:
                parent_fd = _open_dir_nofollow(stage, rel_path.parts[:-1], create=True)
            except OSError:
                continue
            try:
                need_restore = True
                try:
                    cur_st = os.lstat(rel_path.name, dir_fd=parent_fd)
                except FileNotFoundError:
                    cur_st = None
                if cur_st is not None:
                    if not stat.S_ISREG(cur_st.st_mode):
                        continue
                    cur_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                    try:
                        cfd = os.open(rel_path.name, cur_flags, dir_fd=parent_fd)
                    except OSError:
                        continue
                    try:
                        cst = os.fstat(cfd)
                        if stat.S_ISREG(cst.st_mode) and cst.st_size <= MAX_BLOB_BYTES:
                            chunks = []
                            while True:
                                buf = os.read(cfd, 65536)
                                if not buf:
                                    break
                                chunks.append(buf)
                            if _sha256_bytes(b"".join(chunks)) == digest:
                                need_restore = False
                    finally:
                        os.close(cfd)
                if not need_restore:
                    continue

                b_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                try:
                    bfd = os.open(digest, b_flags, dir_fd=blobs_fd)
                except OSError as exc:
                    raise FileNotFoundError(f"missing or invalid blob {digest}: {exc}") from exc
                try:
                    bst = os.fstat(bfd)
                    if not stat.S_ISREG(bst.st_mode) or bst.st_size > MAX_BLOB_BYTES:
                        raise ValueError(f"invalid blob object {digest}")
                    if stat.S_IMODE(bst.st_mode) != 0o600 or not _is_owner_ok(bst.st_uid):
                        raise PermissionError(f"blob must be owned 0600: {digest}")
                    b_chunks = []
                    total = 0
                    while True:
                        buf = os.read(bfd, 65536)
                        if not buf:
                            break
                        total += len(buf)
                        if total > MAX_BLOB_BYTES:
                            raise ValueError(f"blob exceeds size cap: {digest}")
                        b_chunks.append(buf)
                    blob_data = b"".join(b_chunks)
                finally:
                    os.close(bfd)
                if _sha256_bytes(blob_data) != digest:
                    raise ValueError(f"blob integrity mismatch for {digest}")
                orig_mode = file_modes.get(rel, 0o600)
                restore_mode = orig_mode & 0o777 if isinstance(orig_mode, int) and not isinstance(orig_mode, bool) else 0o600
                _atomic_write_in_dir_fd(parent_fd, rel_path.name, blob_data, mode=restore_mode)
                restored.append(rel)
            finally:
                os.close(parent_fd)
    finally:
        os.close(blobs_fd)

    for cur_root, dirs, names in os.walk(stage, followlinks=False):
        cur_path = Path(cur_root)
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in SKIP_DIRS
            and not (cur_path / d).is_symlink()
            and (cur_path / d).resolve(strict=False) != store
            and (cur_path / d).resolve(strict=False) != mp_resolved.parent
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

    return {"restored": restored, "deleted_untracked": deleted}


def install_sigint_handler(on_cancel: Callable[[], None] | None = None) -> Any:
    """Install a SIGINT handler invoking on_cancel cleanly."""
    def _handler(_signum: int, _frame: Any) -> None:
        if on_cancel is not None:
            on_cancel()

    return signal.signal(signal.SIGINT, _handler)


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
    if isinstance(exit_code, bool) or exit_code not in (0, SIGINT_EXIT_CODE):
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
    """Load and validate a 0600 non-symlink owned checkpoint for ROG-GPU / Cloud-CPU resume."""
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
    exit_code = data.get("exit_code")
    if isinstance(exit_code, bool) or exit_code not in (0, SIGINT_EXIT_CODE):
        raise ValueError("checkpoint missing valid exit_code")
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


def _validate_branch_name(br: str) -> bool:
    if not br or br.startswith(("-", "/")) or br.endswith(("/", ".")):
        return False
    if br.lower().startswith("refs/") or br in BAD_BRANCHES or br.lower() in RESERVED_BRANCHES:
        return False
    if "//" in br or ".." in br or "@{" in br or _BRANCH_BAD_CHARS_RE.search(br):
        return False
    for seg in br.split("/"):
        if not seg or seg.startswith(".") or seg.endswith(".lock"):
            return False
    return True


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
    max_concurrency: int | None = None,
) -> list[SwarmVariantPlan]:
    """Plan collision-free variant worktrees with read-only shared media (0 B duplication)."""
    if not shared_assets_dir.is_dir():
        raise FileNotFoundError(f"shared_assets_dir not found: {shared_assets_dir}")
    base_resolved = base_dir.resolve(strict=False)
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
    existing_low = {b.strip().casefold() for b in existing_branches}
    seen_b_low: set[str] = set()
    seen_d_low: set[str] = set()
    plans: list[SwarmVariantPlan] = []
    shared_mount = str(shared_assets_dir.resolve())

    variant_list = list(variants)
    if max_concurrency is not None and len(variant_list) > max_concurrency:
        raise ValueError(f"concurrency exceeded: {len(variant_list)} > {max_concurrency}")

    for raw in variant_list:
        vid = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.strip()).strip("-")
        if not vid:
            raise ValueError(f"invalid variant: {raw!r}")
        br = ov.get(raw, f"swarm/{rid}/{vid}").strip()
        br_low = br.casefold()
        if not _validate_branch_name(br) or br_low in seen_b_low or br_low in existing_low:
            raise ValueError(f"branch collision or invalid branch: {br!r}")
        wt_path = (base_resolved / f"{rid}-{vid}").resolve(strict=False)
        if not wt_path.is_relative_to(base_resolved):
            raise ValueError(f"worktree path escape: {wt_path}")
        wt = str(wt_path)
        wt_low = wt.casefold()
        if wt_low in seen_d_low:
            raise ValueError(f"dir collision: {wt}")
        seen_b_low.add(br_low)
        seen_d_low.add(wt_low)
        plans.append(SwarmVariantPlan(vid, br, wt, shared_mount, "ro", 0, False))

    if not plans:
        raise ValueError("variants required")
    return plans
