#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shared runtime helper to auto-fetch and SHA-256 verify missing locked weights from docs/setup/models.lock.json."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from typing import Any, Callable, Mapping

NO_AUTO_FETCH_ENV = "CHAOSCUT_NO_AUTO_FETCH"

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOCK = REPO_ROOT / "docs" / "setup" / "models.lock.json"
FETCH_MODELS_SCRIPT = REPO_ROOT / "scripts" / "setup" / "fetch_models.py"

DEFAULT_DIRS = {
    "VP_MODELS_DIR": "~/.local/share/video-producer/models",
    "VP_TOOLS_DIR": "~/.local/share/video-producer/tools",
    "VP_BIN_DIR": "~/.local/bin",
    "VP_FONTS_DIR": "~/.local/share/fonts/video-producer",
    "TORCH_HOME": "~/.cache/torch",
}


@dataclass(frozen=True)
class AutoFetchResult:
    ok: bool
    model_id: str
    paths: tuple[Path, ...]
    fetched: bool
    skipped: bool
    fallback_reason: str = ""


def is_auto_fetch_disabled(env: Mapping[str, str] | None = None) -> bool:
    """Return True when CHAOSCUT_NO_AUTO_FETCH disables runtime weight downloads."""
    env_map = os.environ if env is None else env
    raw = str(env_map.get(NO_AUTO_FETCH_ENV, "")).strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _platform_tag() -> str:
    s = platform.system().lower()
    m = platform.machine().lower().replace("amd64", "x86_64").replace("aarch64", "arm64")
    return f"{s}-{m}"


def expand_lock_dir(template: str, env: Mapping[str, str] | None = None) -> Path:
    """Expand ${VP_*} / ${TORCH_HOME} placeholders using the same defaults as scripts/setup/_lock.py."""
    env_map = os.environ if env is None else env
    out = template
    for key, default in DEFAULT_DIRS.items():
        out = out.replace("${" + key + "}", env_map.get(key) or default)
    home = env_map.get("HOME")
    if out.startswith("~") and home:
        out = home + out[1:]
    p = Path(os.path.expanduser(out))
    return p if p.is_absolute() else REPO_ROOT / p


def find_locked_entry(model_id: str, lock_path: Path = DEFAULT_LOCK) -> dict[str, Any] | None:
    """Return the lock entry dict for `model_id` across models/binaries/fonts, or None."""
    if not lock_path.is_file():
        return None
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    for section in ("models", "binaries", "fonts"):
        for entry in lock.get(section, []):
            if entry.get("id") == model_id:
                return entry
    return None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _spec_ok(dest: Path, spec: dict[str, Any]) -> tuple[bool, str]:
    if not dest.is_file():
        return False, f"missing {dest}"
    want_size = spec.get("size")
    if want_size is not None and dest.stat().st_size != int(want_size):
        return False, f"size mismatch at {dest}: got {dest.stat().st_size}, expected {want_size}"
    want_sha = spec.get("sha256")
    if want_sha and _sha256(dest) != want_sha:
        return False, f"sha256 mismatch at {dest}"
    return True, ""


def verify_locked_entry_on_disk(
    model_id: str,
    *,
    lock_path: Path = DEFAULT_LOCK,
    env: Mapping[str, str] | None = None,
) -> tuple[bool, tuple[Path, ...], str]:
    """Check whether all platform-relevant files for `model_id` exist and match size/SHA-256."""
    entry = find_locked_entry(model_id, lock_path=lock_path)
    if entry is None:
        return False, (), f"locked model {model_id!r} not found in {lock_path}"
    if entry.get("kind") == "system-font" or entry.get("unresolved"):
        return False, (), f"locked model {model_id!r} is not directly downloadable"
    target = expand_lock_dir(str(entry.get("target_dir", "")), env=env)
    plat = _platform_tag()
    paths: list[Path] = []
    for spec in entry.get("files") or []:
        if spec.get("platforms") and plat not in spec["platforms"]:
            continue
        dest = target / spec["path"]
        ok, err = _spec_ok(dest, spec)
        if not ok:
            return False, (), err
        paths.append(dest)
    if not paths:
        return False, (), f"locked model {model_id!r} declared no files for platform {plat}"
    return True, tuple(paths), ""


def ensure_locked_weights(
    model_id: str,
    *,
    lock_path: Path = DEFAULT_LOCK,
    fetch_script: Path = FETCH_MODELS_SCRIPT,
    env: Mapping[str, str] | None = None,
    runner: Callable[..., Any] = subprocess.run,
    timeout_s: int = 300,
    allow_opt_in: bool = False,
) -> AutoFetchResult:
    """Ensure locked model weights exist and pass SHA-256, auto-fetching via fetch_models.py when missing."""
    entry = find_locked_entry(model_id, lock_path=lock_path)
    if entry is None:
        return AutoFetchResult(ok=False, model_id=model_id, paths=(), fetched=False, skipped=False,
                               fallback_reason=f"locked model {model_id!r} not found in {lock_path}")
    opt_in_flag = str(entry.get("opt_in_flag") or "").strip()
    if opt_in_flag and not allow_opt_in:
        return AutoFetchResult(
            ok=False,
            model_id=model_id,
            paths=(),
            fetched=False,
            skipped=True,
            fallback_reason=(
                f"Locked model {model_id!r} carries opt_in_flag {opt_in_flag!r}; "
                "refusing automatic use/fetch without explicit allow_opt_in=True"
            ),
        )

    on_disk, paths, err = verify_locked_entry_on_disk(model_id, lock_path=lock_path, env=env)
    if on_disk:
        return AutoFetchResult(ok=True, model_id=model_id, paths=paths, fetched=False, skipped=False)

    if is_auto_fetch_disabled(env):
        return AutoFetchResult(
            ok=False,
            model_id=model_id,
            paths=(),
            fetched=False,
            skipped=True,
            fallback_reason=(
                f"Locked weights for {model_id!r} missing ({err}); auto-fetch disabled by "
                f"{NO_AUTO_FETCH_ENV}=1 (run `python3 scripts/setup/fetch_models.py --only {model_id}`)"
            ),
        )

    if not fetch_script.is_file():
        return AutoFetchResult(
            ok=False,
            model_id=model_id,
            paths=(),
            fetched=False,
            skipped=False,
            fallback_reason=f"Locked weights for {model_id!r} missing and fetch_models.py not found at {fetch_script}",
        )

    merged_env = dict(os.environ) if env is None else dict(env)
    cmd = [sys.executable, str(fetch_script), "--only", model_id, "--lock", str(lock_path)]
    try:
        proc = runner(cmd, env=merged_env, capture_output=True, text=True, timeout=timeout_s, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return AutoFetchResult(
            ok=False,
            model_id=model_id,
            paths=(),
            fetched=False,
            skipped=False,
            fallback_reason=f"Auto-fetch failed for {model_id!r}: {exc}",
        )

    if getattr(proc, "returncode", 1) != 0:
        detail = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or f"exit {proc.returncode}").strip()
        last_line = detail.splitlines()[-1] if detail else f"exit {proc.returncode}"
        return AutoFetchResult(
            ok=False,
            model_id=model_id,
            paths=(),
            fetched=False,
            skipped=False,
            fallback_reason=f"Auto-fetch failed for {model_id!r}: {last_line}",
        )

    verified, paths_after, err_after = verify_locked_entry_on_disk(model_id, lock_path=lock_path, env=env)
    if not verified:
        return AutoFetchResult(
            ok=False,
            model_id=model_id,
            paths=(),
            fetched=False,
            skipped=False,
            fallback_reason=f"Auto-fetch verification failed for {model_id!r}: {err_after}",
        )
    return AutoFetchResult(ok=True, model_id=model_id, paths=paths_after, fetched=True, skipped=False)
