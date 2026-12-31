#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Advisory heavy-build mutex helper for ChaosCut CPU/FFmpeg/Whisper/render scripts (#156).

Coordinates heavy video QA, Whisper ASR, and render entrypoints with ChaosEngine's
`/run/user/<uid>/ce-heavy-build.lock` advisory `flock(2)` mutex (`nice -n 12 ionice -c 3`),
preserving a non-deadlocking nesting guard (`CE_HEAVY_BUILD_LOCK_HELD=1`) and clean
Windows / missing-`flock` / minimal-CI fallbacks. Pure stdlib.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import threading
from typing import Any, Iterator, Sequence

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

ENV_LOCK_HELD = "CE_HEAVY_BUILD_LOCK_HELD"
ENV_LOCK_PATH = "CE_HEAVY_BUILD_LOCK_PATH"
DEFAULT_NICE_LEVEL = 12

_PROCESS_THREAD_LOCK = threading.RLock()
_THREAD_STATE = threading.local()
_HELD_REFCOUNT = 0
_SAVED_OUTER_ENV: str | None = None


def _has_symlink_component(path: Path) -> bool:
    """Return True if path or any ancestor directory is a symlink (excluding macOS system links)."""
    darwin_sys_links = {"/tmp", "/var", "/etc"} if sys.platform == "darwin" else set()
    abs_p = path if path.is_absolute() else (Path.cwd() / path)
    cur = Path(abs_p.anchor)
    for part in abs_p.parts[1:]:
        cur = cur / part
        if str(cur) in darwin_sys_links:
            continue
        if cur.is_symlink():
            return True
    return False


def is_lock_held() -> bool:
    """Return True when the current thread or an outer caller process already holds the mutex."""
    if getattr(_THREAD_STATE, "depth", 0) > 0:
        return True
    with _PROCESS_THREAD_LOCK:
        if _HELD_REFCOUNT > 0:
            return False
    return os.environ.get(ENV_LOCK_HELD, "").strip() == "1"


def resolve_lock_path(override: str | Path | None = None) -> Path | None:
    """Resolve the advisory lock path on POSIX workstations, or None when unavailable."""
    raw = str(override).strip() if override is not None else os.environ.get(ENV_LOCK_PATH, "").strip()
    if raw:
        candidate = Path(raw).expanduser()
        if candidate.is_symlink() or _has_symlink_component(candidate):
            raise PermissionError(f"refusing symlink heavy-build lock path: {candidate}")
        parent = candidate.parent
        if parent.is_dir() and not parent.is_symlink() and os.access(parent, os.W_OK | os.X_OK):
            return candidate
        print(f"heavy_build_lock: warning: explicit lock directory unavailable, running unlocked: {parent}", file=sys.stderr)
        return None

    if os.name != "posix":
        return None

    uid = os.getuid() if hasattr(os, "getuid") else 1000
    run_user = Path(f"/run/user/{uid}")
    if run_user.is_dir() and not run_user.is_symlink() and os.access(run_user, os.W_OK | os.X_OK):
        cand = run_user / "ce-heavy-build.lock"
        if cand.is_symlink():
            raise PermissionError(f"refusing symlink heavy-build lock path: {cand}")
        return cand

    xdg = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if xdg:
        xdg_dir = Path(xdg)
        if xdg_dir.is_dir() and not xdg_dir.is_symlink() and os.access(xdg_dir, os.W_OK | os.X_OK):
            cand = xdg_dir / "ce-heavy-build.lock"
            if cand.is_symlink() or _has_symlink_component(cand):
                raise PermissionError(f"refusing symlink heavy-build lock path: {cand}")
            return cand

    return None


def _probe_cmd(cmd: Sequence[str]) -> bool:
    if not shutil.which(cmd[0]):
        return False
    try:
        res = subprocess.run(list(cmd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
        return res.returncode == 0
    except OSError:
        return False


def _priority_prefix(*, check_ionice: bool = True) -> list[str]:
    prefix: list[str] = []
    if _probe_cmd(("nice", "-n", str(DEFAULT_NICE_LEVEL), "true")):
        prefix.extend(["nice", "-n", str(DEFAULT_NICE_LEVEL)])
    if check_ionice and _probe_cmd(("ionice", "-c", "3", "true")):
        prefix.extend(["ionice", "-c", "3"])
    return prefix


def _ancestor_holds_flock(lock_path: Path) -> bool:
    """Return True on Linux if this process or any ancestor PID already holds an exclusive FLOCK on lock_path.

    Prevents self-deadlock when an outer caller holds the lock and spawns a child with a sanitized
    environment that omits `CE_HEAVY_BUILD_LOCK_HELD=1`, while still blocking unrelated sibling processes.
    """
    if os.name != "posix" or not Path("/proc/locks").is_file():
        return False
    try:
        st = os.lstat(lock_path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    if not (hasattr(os, "major") and hasattr(os, "minor")):
        return False
    target = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"

    ancestors: set[int] = set()
    pid = os.getpid()
    for _ in range(64):
        if pid <= 1 or pid in ancestors:
            break
        ancestors.add(pid)
        try:
            raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            break
        rparen = raw.rfind(")")
        if rparen == -1:
            break
        fields = raw[rparen + 2 :].split()
        if len(fields) < 2:
            break
        try:
            pid = int(fields[1])
        except ValueError:
            break

    try:
        locks_txt = Path("/proc/locks").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    for line in locks_txt.splitlines():
        parts = line.split()
        if len(parts) >= 6 and parts[1] == "FLOCK" and parts[3] == "WRITE" and parts[5] == target:
            try:
                holder = int(parts[4])
            except ValueError:
                continue
            if holder in ancestors:
                return True
    return False


def wrap_command(
    cmd: Sequence[str],
    *,
    lock_path: str | Path | None = None,
    check_ionice: bool = True,
) -> list[str]:
    """Wrap a subprocess command with `flock -x <lock> env CE_HEAVY_BUILD_LOCK_HELD=1 nice -n 12 ionice -c 3`.

    Degrades cleanly to `list(cmd)` when already nested (`CE_HEAVY_BUILD_LOCK_HELD=1` or ancestor-held lock),
    on Windows/non-POSIX hosts, when `flock` is unavailable, or when no writable lock directory exists.
    """
    base = [str(part) for part in cmd]
    if not base:
        raise ValueError("command must not be empty")
    if is_lock_held():
        return base
    if os.name != "posix" or not shutil.which("flock"):
        return base
    lp = resolve_lock_path(lock_path)
    if lp is None or _ancestor_holds_flock(lp):
        return base
    prio = _priority_prefix(check_ionice=check_ionice)
    return ["flock", "-x", str(lp), "env", f"{ENV_LOCK_HELD}=1", *prio, *base]


def _lower_process_nice() -> None:
    if not hasattr(os, "nice"):
        return
    try:
        cur = os.nice(0)
        if cur < DEFAULT_NICE_LEVEL:
            os.nice(DEFAULT_NICE_LEVEL - cur)
    except OSError:
        pass


def _enter_env_guard() -> None:
    global _HELD_REFCOUNT, _SAVED_OUTER_ENV
    if _HELD_REFCOUNT == 0:
        _SAVED_OUTER_ENV = os.environ.get(ENV_LOCK_HELD)
        os.environ[ENV_LOCK_HELD] = "1"
    _HELD_REFCOUNT += 1
    _THREAD_STATE.depth = getattr(_THREAD_STATE, "depth", 0) + 1


def _exit_env_guard() -> None:
    global _HELD_REFCOUNT, _SAVED_OUTER_ENV
    _THREAD_STATE.depth = max(0, getattr(_THREAD_STATE, "depth", 0) - 1)
    _HELD_REFCOUNT = max(0, _HELD_REFCOUNT - 1)
    if _HELD_REFCOUNT == 0:
        if _SAVED_OUTER_ENV is None:
            os.environ.pop(ENV_LOCK_HELD, None)
        else:
            os.environ[ENV_LOCK_HELD] = _SAVED_OUTER_ENV
        _SAVED_OUTER_ENV = None


@contextmanager
def heavy_build_lock(
    lock_path: str | Path | None = None,
    *,
    apply_nice: bool = False,
) -> Iterator[dict[str, Any]]:
    """Acquire the POSIX advisory `ce-heavy-build.lock` mutex with nested-call, thread, and fallback safety.

    Uses `O_NOFOLLOW` + owner check + kernel `fcntl.flock(LOCK_EX)` which shares the exact lock
    namespace with `flock(1) -x` without any path-to-open TOCTOU race. Sets `CE_HEAVY_BUILD_LOCK_HELD=1`
    for child processes spawned inside the context and restores the previous environment upon release.
    """
    with _PROCESS_THREAD_LOCK:
        if is_lock_held():
            resolved = None
            try:
                resolved = resolve_lock_path(lock_path)
            except PermissionError:
                resolved = None
            _enter_env_guard()
            try:
                yield {
                    "acquired": False,
                    "nested": True,
                    "fallback": False,
                    "lock_path": str(resolved) if resolved is not None else None,
                    "reason": "already_held",
                }
            finally:
                _exit_env_guard()
            return

        if os.name != "posix" or fcntl is None:
            _enter_env_guard()
            try:
                yield {
                    "acquired": False,
                    "nested": False,
                    "fallback": True,
                    "lock_path": None,
                    "reason": "non_posix_or_no_fcntl",
                }
            finally:
                _exit_env_guard()
            return

        lp = resolve_lock_path(lock_path)
        if lp is None:
            _enter_env_guard()
            try:
                yield {
                    "acquired": False,
                    "nested": False,
                    "fallback": True,
                    "lock_path": None,
                    "reason": "lock_dir_unavailable",
                }
            finally:
                _exit_env_guard()
            return

        if _ancestor_holds_flock(lp):
            _enter_env_guard()
            try:
                yield {
                    "acquired": False,
                    "nested": True,
                    "fallback": False,
                    "lock_path": str(lp),
                    "reason": "ancestor_already_holds_lock",
                }
            finally:
                _exit_env_guard()
            return

        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(str(lp), flags, 0o600)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise PermissionError(f"refusing symlink heavy-build lock path: {lp}") from exc
            if exc.errno in (errno.EACCES, errno.EPERM):
                raise PermissionError(f"refusing inaccessible heavy-build lock path: {lp}: {exc}") from exc
            _enter_env_guard()
            try:
                yield {
                    "acquired": False,
                    "nested": False,
                    "fallback": True,
                    "lock_path": str(lp),
                    "reason": f"lock_open_fallback:{exc.errno}",
                }
            finally:
                _exit_env_guard()
            return

        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f"heavy-build lock path is not a regular file: {lp}")
            if hasattr(os, "getuid") and st.st_uid != os.getuid():
                raise PermissionError(f"heavy-build lock file not owned by current user: {lp}")
            fcntl.flock(fd, fcntl.LOCK_EX)
            _enter_env_guard()
            if apply_nice:
                _lower_process_nice()
            try:
                yield {
                    "acquired": True,
                    "nested": False,
                    "fallback": False,
                    "lock_path": str(lp),
                    "reason": "acquired",
                }
            finally:
                _exit_env_guard()
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            os.close(fd)


def get_mutex_status(lock_path: str | Path | None = None) -> dict[str, Any]:
    """Return a read-only telemetry snapshot of heavy-build mutex configuration and state."""
    lp: Path | None = None
    err: str | None = None
    try:
        lp = resolve_lock_path(lock_path)
    except PermissionError as exc:
        err = str(exc)
    return {
        "lock_path": str(lp) if lp is not None else None,
        "held": is_lock_held(),
        "env_guard": ENV_LOCK_HELD,
        "posix": os.name == "posix",
        "fcntl_available": fcntl is not None,
        "flock_available": bool(shutil.which("flock")),
        "error": err,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run a command under the advisory ce-heavy-build.lock mutex (TOCTOU-safe O_NOFOLLOW).")
    ap.add_argument("--lock", type=Path, default=None, help="Explicit lock file path override")
    ap.add_argument(
        "--timeout",
        type=float,
        default=float(os.environ.get("CE_HEAVY_BUILD_LOCK_TIMEOUT_S", "7200")),
        help="Subprocess timeout in seconds (default: 7200 or CE_HEAVY_BUILD_LOCK_TIMEOUT_S)",
    )
    ap.add_argument("cmd", nargs=argparse.REMAINDER, help="Command to execute (prefix with --)")
    args = ap.parse_args(argv)
    cmd = list(args.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        ap.print_help(sys.stderr)
        return 2
    if args.timeout <= 0:
        print("heavy_build_lock: --timeout must be > 0", file=sys.stderr)
        return 2
    try:
        with heavy_build_lock(args.lock) as st:
            prio = _priority_prefix() if st.get("acquired") else []
            run_cmd = [*prio, *cmd]
            proc = subprocess.run(run_cmd, env=dict(os.environ), timeout=args.timeout, check=False)
            return int(proc.returncode)
    except (PermissionError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"heavy_build_lock: {exc}", file=sys.stderr)
        return 124 if isinstance(exc, subprocess.TimeoutExpired) else 1


if __name__ == "__main__":
    raise SystemExit(main())
