#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shared runtime helper to auto-fetch and SHA-256 verify missing locked weights from docs/setup/models.lock.json."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
from typing import Any, Callable, Mapping

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)
import verify_models  # noqa: E402

NO_AUTO_FETCH_ENV = "CHAOSCUT_NO_AUTO_FETCH"
_TEXT_META_EXTS = (
    ".json", ".txt", ".md", ".yaml", ".yml", ".py", ".vocab", ".bpe",
    ".tiktoken", ".cfg", ".ini", ".toml", ".css", ".js",
)
_AUDITED_LOCKED_PICKLE_IDS = frozenset({
    "fastdvdnet", "chatterbox-nano", "wav2vec2-xlsr-53-arabic", "wav2vec2-base-960h",
})
_ALLOWED_LOCK_SPDX = verify_models.DEFAULT_ALLOWED_SPDX | frozenset({"CC0-1.0"})
_ALLOWED_FONT_SPDX = _ALLOWED_LOCK_SPDX | frozenset({"OFL-1.1", "UFL-1.0"})
_LICENSE_FIELDS = ("licence", "license", "weights_licence", "code_spdx", "weights_spdx", "tokenizer_spdx")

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
    digest, _ = verify_models.sha256_regular_nofollow(path)
    return digest


def _is_text_meta_path(rel_path: str) -> bool:
    low = str(rel_path or "").strip().lower()
    return any(low.endswith(ext) for ext in _TEXT_META_EXTS)


def _is_pickle_blocked(rel_path: str, model_id: str, allow_legacy_pickle: bool) -> tuple[bool, str]:
    if allow_legacy_pickle:
        return False, ""
    low = str(rel_path or "").strip().lower()
    base = Path(low).name
    if low.endswith(".pkl"):
        return True, f"refusing untrusted pickle weight {rel_path!r}"
    if (base == "pytorch_model.bin" or any(low.endswith(ext) for ext in (".pth", ".ckpt", ".pt"))) and model_id not in _AUDITED_LOCKED_PICKLE_IDS:
        return True, f"refusing unallowlisted pickle weight {rel_path!r} for model {model_id!r}"
    return False, ""


def _can_omit_sha256(entry: Mapping[str, Any], rel_path: str) -> bool:
    return (
        _is_text_meta_path(rel_path)
        and str(entry.get("kind") or "").strip().lower() == "hf"
        and verify_models.is_valid_commit_sha(entry.get("revision"))
    )


def _entry_license_ok(entry: Mapping[str, Any]) -> tuple[bool, str]:
    kind = str(entry.get("kind") or "").strip().lower()
    if kind == "system-font":
        allowed = _ALLOWED_FONT_SPDX | frozenset({"Bitstream Vera / public domain", "public domain"})
        vals = [entry.get(k) for k in _LICENSE_FIELDS if entry.get(k) is not None]
        if not vals:
            return False, f"locked font {entry.get('id')!r} missing license declaration"
        for lic in vals:
            if not isinstance(lic, str) or verify_models.has_forbidden_spdx_token(lic):
                return False, f"locked font {entry.get('id')!r} has disallowed SPDX license {lic!r}"
            parts = [p.strip() for p in lic.split("/") if p.strip()]
            if not parts or any(p.lower() not in {a.lower() for a in allowed} for p in parts):
                return False, f"locked font {entry.get('id')!r} has disallowed SPDX license {lic!r}"
        return True, ""
    allowed = _ALLOWED_FONT_SPDX if kind == "font" else _ALLOWED_LOCK_SPDX
    vals = [(k, entry.get(k)) for k in _LICENSE_FIELDS if entry.get(k) is not None]
    if not vals:
        return False, f"locked entry {entry.get('id')!r} missing commercial SPDX license"
    for field, lic in vals:
        if not verify_models.is_commercial_safe_spdx(lic, allowed_spdx=allowed):
            return False, f"locked entry {entry.get('id')!r} has disallowed or missing {field}={lic!r}"
    return True, ""


def _spec_ok(
    dest: Path,
    spec: dict[str, Any],
    *,
    target: Path | None = None,
    entry: Mapping[str, Any] | None = None,
    model_id: str = "",
    allow_legacy_pickle: bool = False,
) -> tuple[bool, str]:
    rel = str(spec.get("path") or dest.name).strip()
    if rel in ("", "."):
        return False, f"invalid empty/dot path {rel!r}"
    rel_p = Path(rel)
    if rel_p.is_absolute() or ".." in rel_p.parts:
        return False, f"path traversal refused for {rel!r}"
    if target is not None:
        try:
            dest_r = dest.resolve(strict=False)
            target_r = target.resolve(strict=False)
            if not dest_r.is_relative_to(target_r):
                return False, f"path escapes target_dir: {rel!r}"
            if dest_r == target_r:
                return False, f"path must be a file under target_dir: {rel!r}"
        except (OSError, ValueError):
            return False, f"path resolution failed for {rel!r}"
    pkl_bad, pkl_msg = _is_pickle_blocked(rel, model_id, allow_legacy_pickle)
    if pkl_bad:
        return False, pkl_msg
    want_size = spec.get("size")
    if want_size is not None and (isinstance(want_size, bool) or not isinstance(want_size, int) or want_size < 0):
        return False, f"invalid size field for {rel!r}: {want_size!r}"
    want_sha = spec.get("sha256")
    allow_null_sha = _can_omit_sha256(entry or {}, rel)
    if not allow_null_sha and not verify_models.is_valid_sha256(want_sha):
        return False, f"missing or invalid 64-hex sha256 for downloadable file {rel!r}"
    if want_sha is not None and not verify_models.is_valid_sha256(want_sha):
        return False, f"invalid 64-hex sha256 for {rel!r}"
    try:
        fh, st = verify_models.open_regular_nofollow(dest)
    except OSError:
        if dest.is_symlink():
            return False, f"refusing symlink weight file {dest}"
        return False, f"missing {dest}"
    with fh:
        if want_size is not None and st.st_size != want_size:
            return False, f"size mismatch at {dest}: got {st.st_size}, expected {want_size}"
        if want_sha:
            h = hashlib.sha256()
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
            if not hmac.compare_digest(h.hexdigest().lower(), str(want_sha).strip().lower()):
                return False, f"sha256 mismatch at {dest}"
    return True, ""


def verify_locked_entry_on_disk(
    model_id: str,
    *,
    lock_path: Path = DEFAULT_LOCK,
    env: Mapping[str, str] | None = None,
    allow_legacy_pickle: bool = False,
) -> tuple[bool, tuple[Path, ...], str]:
    """Check whether all platform-relevant files for `model_id` exist and match size/SHA-256 and SPDX license."""
    entry = find_locked_entry(model_id, lock_path=lock_path)
    if entry is None:
        return False, (), f"locked model {model_id!r} not found in {lock_path}"
    if entry.get("kind") == "system-font" or entry.get("unresolved"):
        return False, (), f"locked model {model_id!r} is not directly downloadable"
    lic_ok, lic_err = _entry_license_ok(entry)
    if not lic_ok:
        return False, (), lic_err
    target = expand_lock_dir(str(entry.get("target_dir", "")), env=env)
    plat = _platform_tag()
    paths: list[Path] = []
    for spec in entry.get("files") or []:
        if spec.get("platforms") and plat not in spec["platforms"]:
            continue
        dest = target / spec["path"]
        ok, err = _spec_ok(dest, spec, target=target, entry=entry, model_id=model_id, allow_legacy_pickle=allow_legacy_pickle)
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
    allow_legacy_pickle: bool = False,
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
    lic_ok, lic_err = _entry_license_ok(entry)
    if not lic_ok:
        return AutoFetchResult(ok=False, model_id=model_id, paths=(), fetched=False, skipped=False,
                               fallback_reason=lic_err)
    target = expand_lock_dir(str(entry.get("target_dir", "")), env=env)
    target_r = target.resolve(strict=False)
    for spec in entry.get("files") or []:
        rel = str(spec.get("path") or "").strip()
        if rel in ("", "."):
            return AutoFetchResult(
                ok=False, model_id=model_id, paths=(), fetched=False, skipped=False,
                fallback_reason=f"invalid empty/dot path {rel!r}",
            )
        rel_p = Path(rel)
        if rel_p.is_absolute() or ".." in rel_p.parts:
            return AutoFetchResult(
                ok=False, model_id=model_id, paths=(), fetched=False, skipped=False,
                fallback_reason=f"path traversal refused for {rel!r}",
            )
        dest = target / rel
        dest_r = dest.resolve(strict=False)
        if not dest_r.is_relative_to(target_r) or dest_r == target_r:
            return AutoFetchResult(
                ok=False, model_id=model_id, paths=(), fetched=False, skipped=False,
                fallback_reason=f"path escapes target_dir: {rel!r}",
            )
        spec_url = spec.get("url")
        if isinstance(spec_url, str) and spec_url.strip():
            try:
                verify_models.validate_safe_remote_url(spec_url)
            except ValueError as exc:
                return AutoFetchResult(
                    ok=False, model_id=model_id, paths=(), fetched=False, skipped=False,
                    fallback_reason=f"unsafe URL for {rel!r}: {exc}",
                )
        want_size = spec.get("size")
        if want_size is not None and (isinstance(want_size, bool) or not isinstance(want_size, int) or want_size < 0):
            return AutoFetchResult(
                ok=False, model_id=model_id, paths=(), fetched=False, skipped=False,
                fallback_reason=f"invalid size field for {rel!r}: {want_size!r}",
            )
        pkl_bad, pkl_msg = _is_pickle_blocked(rel, model_id, allow_legacy_pickle)
        if pkl_bad:
            return AutoFetchResult(ok=False, model_id=model_id, paths=(), fetched=False, skipped=False, fallback_reason=pkl_msg)
        want_sha = spec.get("sha256")
        if not _can_omit_sha256(entry, rel) and not verify_models.is_valid_sha256(want_sha):
            return AutoFetchResult(
                ok=False, model_id=model_id, paths=(), fetched=False, skipped=False,
                fallback_reason=f"missing or invalid 64-hex sha256 for downloadable file {rel!r}",
            )

    on_disk, paths, err = verify_locked_entry_on_disk(
        model_id, lock_path=lock_path, env=env, allow_legacy_pickle=allow_legacy_pickle
    )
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

    verified, paths_after, err_after = verify_locked_entry_on_disk(
        model_id, lock_path=lock_path, env=env, allow_legacy_pickle=allow_legacy_pickle
    )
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
