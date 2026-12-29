# SPDX-License-Identifier: Apache-2.0
"""Universal Chaos Apps commit-derived CalVer resolver for ChaosCut.

Format: <MAJOR>.<YYYYMMDD>.<INDEX> (UTC committer date, --first-parent order, 0-based index).
Majors: chaos-cut=1.
5-tier resolver: env -> non-shallow git -> RELEASE_META.json (O_NOFOLLOW) -> env RELEASE_META_PATH -> fallback.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from typing import Any, Mapping

MAJOR = 1
EPOCH_DAY = date(2026, 1, 1)
MAX_INDEX_PER_DAY = 999
MAX_DAYS_SINCE_EPOCH = 99_999
MAX_ANDROID_VERSION_CODE = 2_100_000_000
FALLBACK_VERSION = "1.0.0"

ENV_DERIVED_VERSION = "CHAOS_CUT_DERIVED_VERSION"
ENV_RELEASE_META_PATH = "CHAOS_CUT_RELEASE_META_PATH"

COMMIT_VERSION_RE = re.compile(r"^(?P<major>[1-9]\d*)\.(?P<date>\d{8})\.(?P<index>0|[1-9]\d*)$")
LEGACY_SEMVER_RE = re.compile(r"^(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)$")
COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


def _strip_optional_v_prefix(raw: str) -> str:
    cleaned = raw.strip()
    return cleaned[1:] if cleaned.startswith("v") else cleaned


def parse_commit_version(raw: str) -> tuple[int, str, int]:
    if not isinstance(raw, str):
        raise ValueError(f"Invalid commit-derived version {raw!r}; expected str.")
    cleaned = _strip_optional_v_prefix(raw)
    m = COMMIT_VERSION_RE.fullmatch(cleaned)
    if not m:
        raise ValueError(f"Invalid commit-derived version {raw!r}; expected <MAJOR>.<YYYYMMDD>.<INDEX>.")
    major = int(m.group("major"))
    date_str = m.group("date")
    index = int(m.group("index"))
    if index < 0 or index > MAX_INDEX_PER_DAY:
        raise ValueError(f"Commit index {index} out of range 0..{MAX_INDEX_PER_DAY}.")
    datetime.strptime(date_str, "%Y%m%d")
    return major, date_str, index


def is_valid_version(raw: str | None) -> bool:
    if not raw or not isinstance(raw, str):
        return False
    cleaned = _strip_optional_v_prefix(raw)
    if COMMIT_VERSION_RE.fullmatch(cleaned):
        try:
            version_to_android_code(cleaned)
            return True
        except ValueError:
            return False
    return bool(LEGACY_SEMVER_RE.fullmatch(cleaned))


def version_to_android_code(version: str) -> int:
    major, date_str, index = parse_commit_version(version)
    d = datetime.strptime(date_str, "%Y%m%d").date()
    days = (d - EPOCH_DAY).days
    if days < 0 or days > MAX_DAYS_SINCE_EPOCH:
        raise ValueError(f"Date {date_str} outside supported epoch window.")
    code = major * 100_000_000 + days * 1_000 + index
    if code <= 0 or code > MAX_ANDROID_VERSION_CODE:
        raise ValueError(f"Derived Android versionCode {code} out of valid range.")
    return code


def _run_git(repo_root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def derive_from_git(
    repo_root: Path,
    *,
    major: int = MAJOR,
    now_utc: datetime | None = None,
    allow_future: bool = False,
) -> dict[str, Any]:
    if isinstance(major, bool) or not isinstance(major, int) or major < 1:
        raise ValueError(f"major must be a positive integer, got {major!r}.")
    if now_utc is not None and now_utc.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware.")
    if _run_git(repo_root, "rev-parse", "--is-shallow-repository").lower() == "true":
        raise RuntimeError("Shallow git clone rejected; run 'git fetch --unshallow'.")
    commit_sha = _run_git(repo_root, "rev-parse", "HEAD")
    head_ts = int(_run_git(repo_root, "show", "-s", "--format=%ct", commit_sha))
    head_dt = datetime.fromtimestamp(head_ts, tz=timezone.utc)
    if not allow_future:
        ref_now = now_utc.astimezone(timezone.utc) if now_utc is not None else datetime.now(tz=timezone.utc)
        if head_dt > ref_now:
            raise RuntimeError(f"HEAD timestamp {head_dt.isoformat()} is in the future relative to {ref_now.isoformat()}.")
    date_str = head_dt.strftime("%Y%m%d")
    log_out = _run_git(repo_root, "log", "--first-parent", "--reverse", "--format=%H %ct", commit_sha)
    same_day: list[str] = []
    for line in log_out.splitlines():
        parts = line.strip().split()
        if len(parts) == 2:
            sha_i, ts_i = parts[0], int(parts[1])
            if datetime.fromtimestamp(ts_i, tz=timezone.utc).strftime("%Y%m%d") == date_str:
                same_day.append(sha_i)
    if commit_sha not in same_day:
        raise RuntimeError(f"HEAD commit {commit_sha} not found in same-day --first-parent log for {date_str}.")
    index = same_day.index(commit_sha)
    version = f"{major}.{date_str}.{index}"
    return {
        "schema_version": 1,
        "version": version,
        "release_tag": f"v{version}",
        "commit_sha": commit_sha,
        "commit_utc": head_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "android_version_code": version_to_android_code(version),
        "fallback_version": FALLBACK_VERSION,
        "derived_from": "git_first_parent_utc",
    }


def _read_regular_json_nofollow(path: Path, max_bytes: int = 65_536) -> dict[str, Any] | None:
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(str(path), flags)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
                return None
            with os.fdopen(fd, "rb", closefd=False) as fh:
                raw = fh.read(max_bytes + 1)
        finally:
            os.close(fd)
        if len(raw) > max_bytes:
            return None
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _validate_release_meta(data: dict[str, Any]) -> tuple[str, str] | None:
    raw_ver = data.get("version")
    if not is_valid_version(raw_ver):
        return None
    norm_ver = _strip_optional_v_prefix(str(raw_ver))
    if "android_version_code" in data and COMMIT_VERSION_RE.fullmatch(norm_ver):
        vc = data.get("android_version_code")
        if isinstance(vc, bool) or not isinstance(vc, int):
            return None
        try:
            if vc != version_to_android_code(norm_ver):
                return None
        except ValueError:
            return None
    sha_raw = data.get("commit_sha", "")
    sha = sha_raw.strip().lower() if isinstance(sha_raw, str) else ""
    return norm_ver, sha if COMMIT_SHA_RE.fullmatch(sha) else ""


def default_release_meta_candidates(pkg_file: Path | None = None) -> list[Path]:
    anchor = (pkg_file or Path(__file__)).resolve()
    cands = [anchor.parent / "RELEASE_META.json"]
    if len(anchor.parents) > 1:
        cands.append(anchor.parents[1] / "RELEASE_META.json")
    return cands


def resolve_runtime_version(
    *,
    env: Mapping[str, str] | None = None,
    repo_root: Path | None = None,
    release_meta_path: Path | None = None,
    pkg_file: Path | None = None,
    fallback_version: str = FALLBACK_VERSION,
    now_utc: datetime | None = None,
) -> dict[str, str]:
    """5-tier resolver: env -> non-shallow git -> RELEASE_META (parent first, O_NOFOLLOW) -> env meta -> fallback."""
    eff_env = dict(env) if env is not None else dict(os.environ)
    env_ver = eff_env.get(ENV_DERIVED_VERSION, "")
    if isinstance(env_ver, str) and is_valid_version(env_ver):
        return {"version": _strip_optional_v_prefix(env_ver), "source": "env"}

    if repo_root is not None and (repo_root / ".git").exists():
        try:
            meta = derive_from_git(repo_root, now_utc=now_utc)
            return {"version": str(meta["version"]), "source": "git", "commit_sha": str(meta["commit_sha"])}
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            pass

    meta_candidates: list[Path] = []
    if release_meta_path is not None:
        meta_candidates.append(release_meta_path)
    for cand in default_release_meta_candidates(pkg_file):
        if cand not in meta_candidates:
            meta_candidates.append(cand)
    env_meta = eff_env.get(ENV_RELEASE_META_PATH, "").strip()
    if env_meta:
        meta_candidates.append(Path(env_meta))

    for cand in meta_candidates:
        data = _read_regular_json_nofollow(cand)
        if not data:
            continue
        validated = _validate_release_meta(data)
        if validated is not None:
            norm_ver, sha = validated
            return {"version": norm_ver, "source": "release_meta", "commit_sha": sha}

    return {"version": fallback_version, "source": "fallback"}


def resolve_package_version(
    module_file: Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    repo_root: Path | None = None,
    fallback_version: str = FALLBACK_VERSION,
    now_utc: datetime | None = None,
) -> dict[str, str]:
    """Resolve package version from source checkout (src/chaos_cut/) or installed wheel."""
    anchor = (module_file or Path(__file__)).resolve()
    parents = anchor.parents
    eff_root = repo_root if repo_root is not None else (
        parents[2] if len(parents) > 2 and parents[1].name == "src" and (parents[2] / ".git").exists() else None
    )
    return resolve_runtime_version(
        env=env,
        repo_root=eff_root,
        pkg_file=anchor,
        fallback_version=fallback_version,
        now_utc=now_utc,
    )


def build_release_meta(
    *,
    env: Mapping[str, str] | None = None,
    repo_root: Path | None = None,
    pkg_file: Path | None = None,
    now_utc: datetime | None = None,
    fail_on_git_error: bool = False,
) -> dict[str, Any]:
    """Build RELEASE_META.json payload preserving normalized metadata from git or existing RELEASE_META.json."""
    eff_env = dict(env) if env is not None else dict(os.environ)
    env_ver = eff_env.get(ENV_DERIVED_VERSION, "")
    if isinstance(env_ver, str) and is_valid_version(env_ver):
        ver = _strip_optional_v_prefix(env_ver)
        out: dict[str, Any] = {
            "schema_version": 1,
            "version": ver,
            "release_tag": f"v{ver}",
            "commit_sha": "",
            "fallback_version": FALLBACK_VERSION,
            "derived_from": "env",
        }
        if COMMIT_VERSION_RE.fullmatch(ver):
            out["android_version_code"] = version_to_android_code(ver)
        return out

    if repo_root is not None and (repo_root / ".git").exists():
        try:
            return derive_from_git(repo_root, now_utc=now_utc)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            if fail_on_git_error:
                raise

    meta_candidates = list(default_release_meta_candidates(pkg_file))
    env_meta = eff_env.get(ENV_RELEASE_META_PATH, "").strip()
    if env_meta:
        meta_candidates.append(Path(env_meta))
    for cand in meta_candidates:
        data = _read_regular_json_nofollow(cand)
        if not data:
            continue
        validated = _validate_release_meta(data)
        if validated is not None:
            norm_ver, sha = validated
            norm: dict[str, Any] = {
                "schema_version": 1,
                "version": norm_ver,
                "release_tag": f"v{norm_ver}",
                "commit_sha": sha,
                "fallback_version": FALLBACK_VERSION,
                "derived_from": "release_meta",
            }
            if COMMIT_VERSION_RE.fullmatch(norm_ver):
                norm["android_version_code"] = version_to_android_code(norm_ver)
            commit_utc = data.get("commit_utc")
            if isinstance(commit_utc, str) and commit_utc.strip():
                norm["commit_utc"] = commit_utc.strip()
            return norm

    return {
        "schema_version": 1,
        "version": FALLBACK_VERSION,
        "release_tag": f"v{FALLBACK_VERSION}",
        "commit_sha": "",
        "fallback_version": FALLBACK_VERSION,
        "derived_from": "fallback",
    }


BUILD_VERSION: str = resolve_package_version()["version"]
