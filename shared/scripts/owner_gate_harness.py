#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Autonomous config-switch, flash-screen calibration harness, and read-only provisional inventory (#5).

Subcommands:
  c2pa-check             Validate c2pa.signing_mode ("local_dev_ca" | "public_trust_cert") fail-closed.
  flash-calibrate        Evaluate luminance-delta JSON fixtures using publish_gate flash thresholds
                         and emit a deterministic threshold proposal JSON (never mutates house-standards.json).
  provisional-inventory  Read-only inventory of status:"interim" and provisional keys in house-standards.json.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import errno
import hashlib
import importlib.util
import json
import math
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
HOUSE_JSON = REPO_ROOT / "shared" / "house-standards.json"
FLASH_SCREEN_SCRIPT = REPO_ROOT / "skills" / "publish-gate" / "scripts" / "flash_screen.py"

ALLOWED_C2PA_SIGNING_MODES: frozenset[str] = frozenset({"local_dev_ca", "public_trust_cert"})
ALLOWED_CERT_FILE_MODES: frozenset[int] = frozenset({0o600, 0o400})
C2PA_CERT_CHAIN_ENV: str = "CHAOSCUT_C2PA_CERT_CHAIN"
WAIVER_TOKENS: tuple[str, ...] = ("untrusted", "local test ca", "self-signed", "expired", "revoked", "todo")

MAX_HOUSE_JSON_BYTES: int = 2 * 1024 * 1024
MAX_FIXTURE_BYTES: int = 2 * 1024 * 1024
MAX_CERT_BYTES: int = 256 * 1024
MAX_SAMPLES: int = 10_000
MAX_SERIES_LEN: int = 100_000
MAX_JSON_DEPTH: int = 64

_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN ([A-Z0-9 ]+)-----\r?\n([A-Za-z0-9+/=\r\n]+?)\r?\n-----END \1-----"
)
_PRIVATE_KEY_HEADER_RE = re.compile(r"-----BEGIN\s+[A-Z0-9 ]*PRIVATE\s+KEY-----", re.IGNORECASE)

_FLASH_SCREEN_MOD: Any = None


def _norm_path_key(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(os.path.realpath(os.fspath(path))))


def _validate_path_obj(raw: str | Path, label: str) -> Path:
    if isinstance(raw, bool) or not isinstance(raw, (str, Path)):
        raise ValueError(f"{label} must be a path string, got {type(raw).__name__}")
    text = os.fspath(raw)
    if not isinstance(text, str) or not text or text != text.strip() or "\x00" in text:
        raise ValueError(f"{label} must be a non-empty path without surrounding whitespace or NUL bytes")
    return Path(text)


def _reject_symlink_ancestors(path: Path, *, include_self: bool = True, label: str = "path") -> None:
    """Walk every existing component of raw un-collapsed path (anchored to cwd) and reject any symlink."""
    raw_text = os.fspath(path)
    raw_p = Path(raw_text) if os.path.isabs(raw_text) else Path(os.getcwd()) / raw_text
    parts = raw_p.parts if include_self else raw_p.parts[:-1]
    if not parts:
        return
    cur = Path(parts[0])
    darwin_sys_links = {"/tmp", "/var", "/etc"} if sys.platform == "darwin" else set()
    for idx, part in enumerate(parts):
        if idx > 0:
            cur = cur / part
        cur_str = os.fspath(cur)
        if cur_str in darwin_sys_links:
            continue
        if cur.is_symlink():
            raise ValueError(f"Symlink component forbidden in {label}: {cur}")


def _read_regular_file(
    path: Path,
    *,
    max_bytes: int,
    allowed_modes: frozenset[int] | None = None,
    require_owner: bool = False,
    reject_symlink_ancestors: bool = False,
) -> tuple[bytes, os.stat_result]:
    """Read a regular non-symlink file via O_NOFOLLOW|O_NONBLOCK with bounded size and optional mode/owner checks."""
    if reject_symlink_ancestors:
        _reject_symlink_ancestors(path, include_self=True, label="file path")
    if path.is_symlink():
        raise ValueError(f"Symlink file forbidden: {path}")
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f"Symlink file forbidden: {path}") from exc
        raise ValueError(f"Cannot open regular file {path}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Non-regular file rejected: {path}")
        if require_owner and hasattr(os, "geteuid"):
            euid = os.geteuid()
            if st.st_uid != euid:
                raise ValueError(f"File owner uid {st.st_uid} does not match current euid {euid}: {path}")
        if allowed_modes is not None:
            mode = stat.S_IMODE(st.st_mode)
            if mode not in allowed_modes:
                allowed_str = ", ".join(oct(m) for m in sorted(allowed_modes))
                raise ValueError(f"File mode {oct(mode)} forbidden for {path}; required one of: {allowed_str}")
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
        return b"".join(chunks), st
    finally:
        os.close(fd)


def _atomic_write_json(
    out_path: str | Path,
    payload: dict[str, Any],
    *,
    forbidden_same_as: Sequence[Path] = (),
) -> Path:
    """Atomically write deterministic JSON with 0o600 permissions, strictly distinct from forbidden paths."""
    target = _validate_path_obj(out_path, "out_path")
    _reject_symlink_ancestors(target, include_self=True, label="output path")
    if target.name in ("", ".", ".."):
        raise ValueError(f"Output path must name a file, got: {target}")
    abs_target = Path(os.path.abspath(os.fspath(target)))
    if target.is_symlink():
        raise ValueError(f"Refusing to write through symlink output path: {target}")
    if target.exists() and not target.is_file():
        raise ValueError(f"Output path exists and is not a regular file: {target}")

    target_key = _norm_path_key(target)
    target_stat: os.stat_result | None = None
    if target.exists():
        target_stat = os.lstat(target)

    blocked = [HOUSE_JSON, *forbidden_same_as]
    for other in blocked:
        other_key = _norm_path_key(other)
        if target_key == other_key:
            raise ValueError(f"Output path {target} must be distinct from protected/input path {other}")
        if target_stat is not None and other.exists():
            try:
                ost = os.stat(other)
                if (target_stat.st_dev, target_stat.st_ino) == (ost.st_dev, ost.st_ino):
                    raise ValueError(f"Output path {target} shares inode with protected/input path {other}")
            except OSError:
                pass

    parent = abs_target.parent
    parent.mkdir(parents=True, exist_ok=True)
    _reject_symlink_ancestors(parent, include_self=True, label="output directory")
    real_parent = Path(os.path.realpath(os.fspath(parent)))
    final_target = real_parent / abs_target.name

    target_key = _norm_path_key(final_target)
    for other in blocked:
        if target_key == _norm_path_key(other):
            raise ValueError(f"Output path {target} must be distinct from protected/input path {other}")

    encoded = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".owner-gate.", suffix=".tmp", dir=str(real_parent))
    fd_owned = True
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fd_owned = False
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, final_target)
    except BaseException:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return final_target


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Non-standard JSON numeric constant forbidden: {token!r}")


def _load_json_regular(path: Path, *, max_bytes: int, label: str) -> tuple[dict[str, Any], str]:
    raw, _ = _read_regular_file(path, max_bytes=max_bytes)
    digest = hashlib.sha256(raw).hexdigest()
    try:
        doc = json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"Invalid UTF-8 JSON in {label} ({path}): {exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"{label} root must be a JSON object: {path}")
    return doc, digest


def _is_strict_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _require_strict_float(val: Any, name: str, *, lo: float | None = None, hi: float | None = None) -> float:
    if not _is_strict_number(val):
        raise ValueError(f"{name} must be a finite non-bool number, got {val!r}")
    out = float(val)
    if lo is not None and out < lo:
        raise ValueError(f"{name} must be >= {lo}, got {out}")
    if hi is not None and out > hi:
        raise ValueError(f"{name} must be <= {hi}, got {out}")
    return out


def _get_nested(node: dict[str, Any], dotted: str) -> Any:
    cur: Any = node
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _load_flash_screen_module() -> Any:
    global _FLASH_SCREEN_MOD
    if _FLASH_SCREEN_MOD is None:
        spec = importlib.util.spec_from_file_location("_owner_gate_flash_screen", FLASH_SCREEN_SCRIPT)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Cannot load flash_screen module from {FLASH_SCREEN_SCRIPT}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _FLASH_SCREEN_MOD = mod
    return _FLASH_SCREEN_MOD


# ---------------------------------------------------------------------------
# 1. C2PA signing_mode config switch ("local_dev_ca" | "public_trust_cert")
# ---------------------------------------------------------------------------


def parse_signing_mode(raw: Any) -> str:
    """Strictly validate c2pa.signing_mode; reject bool, non-str, empty, whitespace, or unknown values."""
    if isinstance(raw, bool) or not isinstance(raw, str):
        raise ValueError(f"c2pa.signing_mode must be a string, got {type(raw).__name__}")
    if not raw or raw != raw.strip():
        raise ValueError(f"c2pa.signing_mode must be non-empty without surrounding whitespace, got {raw!r}")
    if raw not in ALLOWED_C2PA_SIGNING_MODES:
        raise ValueError(
            f"Unknown c2pa.signing_mode {raw!r}; allowed: {sorted(ALLOWED_C2PA_SIGNING_MODES)}"
        )
    return raw


def _validate_der_sequence(der: bytes) -> bool:
    """Verify bytes form a single valid ASN.1 DER SEQUENCE envelope (X.509 certificate structure)."""
    if len(der) < 16 or der[0] != 0x30:
        return False
    first_len = der[1]
    if first_len < 0x80:
        return len(der) == 2 + first_len
    nlen = first_len & 0x7F
    if nlen < 1 or nlen > 4 or len(der) < 2 + nlen:
        return False
    if der[2] == 0x00:
        return False
    body_len = int.from_bytes(der[2 : 2 + nlen], "big")
    if body_len < 0x80:
        return False
    return len(der) == 2 + nlen + body_len


def _ensure_outside_repo(cert_path: Path, repo_root: Path) -> str:
    repo_abs = os.path.normcase(os.path.abspath(os.fspath(repo_root)))
    repo_real = os.path.normcase(os.path.realpath(os.fspath(repo_root)))
    cand_abs = os.path.normcase(os.path.abspath(os.fspath(cert_path)))
    cand_real = os.path.normcase(os.path.realpath(os.fspath(cert_path)))
    for r in (repo_abs, repo_real):
        for c in (cand_abs, cand_real):
            try:
                common = os.path.commonpath([r, c])
            except ValueError:
                continue
            if common == r:
                raise ValueError(
                    f"Public-trust cert path must reside strictly outside repository root ({repo_real}): {cert_path}"
                )
    return os.path.realpath(os.fspath(cert_path))


def validate_external_cert_chain(
    cert_path: str | Path | None,
    *,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Fail-closed validator for an external non-symlink 0o600/0o400 PEM cert/chain outside the repo."""
    if cert_path is None:
        raise ValueError(
            f"public_trust_cert mode requires an external cert/chain path (--cert-chain or {C2PA_CERT_CHAIN_ENV})"
        )
    p = _validate_path_obj(cert_path, "cert_chain_path")
    _reject_symlink_ancestors(p, include_self=True, label="cert_chain_path")
    resolved = _ensure_outside_repo(p, repo_root)
    raw, st = _read_regular_file(
        p,
        max_bytes=MAX_CERT_BYTES,
        allowed_modes=ALLOWED_CERT_FILE_MODES,
        require_owner=True,
        reject_symlink_ancestors=True,
    )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Cert/chain file is not valid UTF-8 PEM: {p}") from exc
    if _PRIVATE_KEY_HEADER_RE.search(text):
        raise ValueError(f"Private key block forbidden inside cert/chain file: {p}")

    matches = list(_PEM_BLOCK_RE.finditer(text))
    if not matches:
        raise ValueError(f"No valid PEM CERTIFICATE block found in {p}")
    leftover = _PEM_BLOCK_RE.sub("", text).strip()
    if leftover:
        raise ValueError(f"Unexpected non-PEM content in cert/chain file: {p}")

    cert_count = 0
    for m in matches:
        label = m.group(1)
        if label != "CERTIFICATE":
            raise ValueError(f"Unexpected PEM block {label!r} in cert/chain file (expected CERTIFICATE only): {p}")
        b64_body = re.sub(r"\s+", "", m.group(2))
        if not b64_body:
            raise ValueError(f"Empty PEM CERTIFICATE block in {p}")
        try:
            der = base64.b64decode(b64_body, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"Invalid base64 in PEM CERTIFICATE block ({p}): {exc}") from exc
        if not _validate_der_sequence(der):
            raise ValueError(f"PEM CERTIFICATE block is not a valid ASN.1 DER SEQUENCE: {p}")
        cert_count += 1

    return {
        "cert_chain_path": resolved,
        "file_mode": oct(stat.S_IMODE(st.st_mode)),
        "certificate_count": cert_count,
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def resolve_c2pa_signing_config(
    *,
    house_path: Path = HOUSE_JSON,
    signing_mode_override: Any = None,
    cert_chain_path: str | Path | None = None,
    repo_root: Path = REPO_ROOT,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Load and validate C2PA signing_mode config switch without silent fallback."""
    house_data, house_sha = _load_json_regular(house_path, max_bytes=MAX_HOUSE_JSON_BYTES, label="house-standards.json")
    c2pa_cfg = _get_nested(house_data, "publish_gate.hidden_markers.c2pa")
    if not isinstance(c2pa_cfg, dict):
        raise ValueError("Missing publish_gate.hidden_markers.c2pa object in house-standards.json")

    raw_mode = signing_mode_override if signing_mode_override is not None else c2pa_cfg.get("signing_mode")
    mode = parse_signing_mode(raw_mode)

    accepted_failure = c2pa_cfg.get("accepted_validation_failure")
    has_waiver = isinstance(accepted_failure, str) and any(
        tok in accepted_failure.lower() for tok in WAIVER_TOKENS
    )

    if mode == "local_dev_ca":
        return {
            "schema": "chaos-cut/c2pa-signing-config/v1",
            "ok": True,
            "signing_mode": "local_dev_ca",
            "effective_mode": "local_dev_ca",
            "require_trusted_c2pa": False,
            "waiver_active": has_waiver,
            "accepted_validation_failure": accepted_failure,
            "house_standards_sha256": house_sha,
            "errors": [],
        }

    # Strict public_trust_cert mode: NEVER silently fall back to local_dev_ca.
    env_map = os.environ if env is None else env
    configured_cert: str | Path | None = cert_chain_path
    if configured_cert is None:
        env_val = env_map.get(C2PA_CERT_CHAIN_ENV)
        if env_val is not None:
            configured_cert = env_val
        elif "cert_chain_path" in c2pa_cfg and c2pa_cfg.get("cert_chain_path") is not None:
            configured_cert = c2pa_cfg.get("cert_chain_path")

    errors: list[str] = []
    cert_info: dict[str, Any] | None = None
    try:
        cert_info = validate_external_cert_chain(configured_cert, repo_root=repo_root)
    except ValueError as exc:
        errors.append(str(exc))

    if not isinstance(accepted_failure, str) or not accepted_failure.strip():
        errors.append("publish_gate.hidden_markers.c2pa.accepted_validation_failure must be a non-empty string")
    elif has_waiver:
        errors.append(
            f"public_trust_cert forbids local-dev waiver in accepted_validation_failure ({accepted_failure!r})"
        )

    return {
        "schema": "chaos-cut/c2pa-signing-config/v1",
        "ok": len(errors) == 0,
        "signing_mode": "public_trust_cert",
        "effective_mode": "public_trust_cert",
        "require_trusted_c2pa": True,
        "waiver_active": has_waiver,
        "accepted_validation_failure": accepted_failure,
        "cert_chain": cert_info,
        "house_standards_sha256": house_sha,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# 2. Flash-screen calibration CLI / fixture harness (reusing flash_screen.py)
# ---------------------------------------------------------------------------


def _count_opposing_flashes_per_s(
    luminance: list[float],
    fps: float,
    delta_thr: float,
    dark_below: float,
) -> float:
    """Count opposing relative-luminance transitions per sliding 1-second window (WCAG 2.3.1 / ambient_qa rule)."""
    n = len(luminance)
    if n < 2:
        return 0.0
    ext = luminance[0]
    direction = 0
    events = [0] * n
    for t in range(1, n):
        v = luminance[t]
        if direction == 0:
            if abs(v - ext) >= delta_thr:
                direction = 1 if v > ext else -1
                ext = v
        elif direction == 1:
            if v > ext:
                ext = v
            elif ext - v >= delta_thr and min(ext, v) < dark_below:
                events[t] = 1
                direction = -1
                ext = v
        else:
            if v < ext:
                ext = v
            elif v - ext >= delta_thr and min(ext, v) < dark_below:
                events[t] = 1
                direction = 1
                ext = v

    win_frames = max(1, int(round(fps)))
    prefix = [0] * (n + 1)
    for i, ev in enumerate(events):
        prefix[i + 1] = prefix[i] + ev
    if n <= win_frames:
        max_changes = prefix[n]
    else:
        max_changes = max(prefix[i + win_frames] - prefix[i] for i in range(n - win_frames + 1))
    return float(max_changes) / 2.0


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(0.95 * len(ordered)) - 1))
    return float(ordered[idx])


def _extract_sample_luminance(sample: dict[str, Any], default_fps: float) -> dict[str, Any]:
    if not isinstance(sample, dict):
        raise ValueError(f"Fixture sample must be an object, got {type(sample).__name__}")
    raw_id = sample.get("id")
    if isinstance(raw_id, bool) or not isinstance(raw_id, str) or not raw_id.strip() or raw_id != raw_id.strip():
        raise ValueError(f"Sample id must be a trimmed non-empty string, got {raw_id!r}")
    label = sample.get("label")
    if isinstance(label, bool) or not isinstance(label, str) or label not in ("benign", "strobe"):
        raise ValueError(f"Sample {raw_id!r}: label must be 'benign' or 'strobe', got {label!r}")

    fps = default_fps if "fps" not in sample else _require_strict_float(sample["fps"], f"sample[{raw_id}].fps", lo=1.0, hi=240.0)
    area_pct = 100.0 if "area_pct" not in sample else _require_strict_float(
        sample["area_pct"], f"sample[{raw_id}].area_pct", lo=0.0, hi=100.0
    )

    has_series = "luminance_series" in sample
    has_deltas = "luminance_deltas" in sample
    if has_series == has_deltas:
        raise ValueError(f"Sample {raw_id!r}: specify exactly one of 'luminance_series' or 'luminance_deltas'")

    if has_series:
        raw_seq = sample["luminance_series"]
        if not isinstance(raw_seq, list) or len(raw_seq) < 2 or len(raw_seq) > MAX_SERIES_LEN:
            raise ValueError(f"Sample {raw_id!r}: luminance_series must be a list of 2..{MAX_SERIES_LEN} numbers")
        lum = [
            _require_strict_float(v, f"sample[{raw_id}].luminance_series[{i}]", lo=0.0, hi=1.0)
            for i, v in enumerate(raw_seq)
        ]
        abs_deltas = [abs(lum[i] - lum[i - 1]) for i in range(1, len(lum))]
    else:
        raw_deltas = sample["luminance_deltas"]
        if not isinstance(raw_deltas, list) or len(raw_deltas) < 1 or len(raw_deltas) > MAX_SERIES_LEN:
            raise ValueError(f"Sample {raw_id!r}: luminance_deltas must be a list of 1..{MAX_SERIES_LEN} numbers")
        start_y = 0.5 if "start_luminance" not in sample else _require_strict_float(
            sample["start_luminance"], f"sample[{raw_id}].start_luminance", lo=0.0, hi=1.0
        )
        lum = [start_y]
        abs_deltas = []
        cur = start_y
        for i, dv in enumerate(raw_deltas):
            d = _require_strict_float(dv, f"sample[{raw_id}].luminance_deltas[{i}]", lo=-1.0, hi=1.0)
            nxt = cur + d
            if nxt < -1e-9 or nxt > 1.0 + 1e-9:
                raise ValueError(
                    f"Sample {raw_id!r}: cumulative luminance at delta[{i}] out of [0, 1] range ({nxt:.4f})"
                )
            cur = min(1.0, max(0.0, nxt))
            lum.append(cur)
            abs_deltas.append(abs(d))

    return {
        "id": raw_id,
        "label": label,
        "fps": fps,
        "area_pct": area_pct,
        "luminance": lum,
        "abs_deltas": abs_deltas,
    }


def calibrate_flash_thresholds(
    input_path: str | Path,
    *,
    out_path: str | Path | None = None,
    house_path: Path = HOUSE_JSON,
) -> dict[str, Any]:
    """Evaluate a luminance-delta fixture using publish_gate thresholds and emit a deterministic proposal JSON."""
    inp = _validate_path_obj(input_path, "input_path")
    fixture, fixture_sha = _load_json_regular(inp, max_bytes=MAX_FIXTURE_BYTES, label="flash calibration fixture")
    house_data, house_sha = _load_json_regular(house_path, max_bytes=MAX_HOUSE_JSON_BYTES, label="house-standards.json")

    if "schema" in fixture:
        s = fixture["schema"]
        if isinstance(s, bool) or not isinstance(s, str) or not s.strip():
            raise ValueError(f"Fixture schema must be a non-empty string if present, got {s!r}")

    raw_samples = fixture.get("samples")
    if not isinstance(raw_samples, list) or not (1 <= len(raw_samples) <= MAX_SAMPLES):
        raise ValueError(f"Fixture 'samples' must be a list of 1..{MAX_SAMPLES} items")

    fs_mod = _load_flash_screen_module()
    thresholds = fs_mod.load_flash_thresholds(house_data)
    default_fps = float(thresholds["decode_fps"])
    delta_thr = float(thresholds["luminance_delta"])
    dark_below = float(thresholds["dark_luminance_below"])
    wcag_cap = float(thresholds["wcag_max_per_second"])
    house_lim = float(thresholds["house_max_per_second"])

    seen_ids: set[str] = set()
    evaluated: list[dict[str, Any]] = []
    for raw_sample in raw_samples:
        parsed = _extract_sample_luminance(raw_sample, default_fps)
        sid = parsed["id"]
        if sid in seen_ids:
            raise ValueError(f"Duplicate sample id {sid!r} in fixture")
        seen_ids.add(sid)

        flashes_per_s = _count_opposing_flashes_per_s(parsed["luminance"], parsed["fps"], delta_thr, dark_below)
        area_pct = parsed["area_pct"]
        worst = {
            "worst_flashes_per_s": flashes_per_s,
            "area_pct_over_wcag": area_pct if flashes_per_s > wcag_cap else 0.0,
            "area_pct_over_house": area_pct if flashes_per_s > house_lim else 0.0,
            "global_flashes_per_s": flashes_per_s if area_pct >= 100.0 else 0.0,
        }
        problems = list(fs_mod.evaluate_flash_stats(worst, thresholds))
        gate_ok = len(problems) == 0
        expected_pass = parsed["label"] == "benign"
        evaluated.append({
            "id": sid,
            "label": parsed["label"],
            "fps": round(parsed["fps"], 3),
            "frames": len(parsed["luminance"]),
            "area_pct": round(area_pct, 3),
            "max_abs_delta": round(max(parsed["abs_deltas"]), 6),
            "p95_abs_delta": round(_p95(parsed["abs_deltas"]), 6),
            "flashes_per_s": round(flashes_per_s, 3),
            "current_gate_ok": gate_ok,
            "current_gate_problems": problems,
            "expected_pass": expected_pass,
            "classification_match": gate_ok == expected_pass,
        })

    evaluated.sort(key=lambda r: r["id"])
    benign = [r for r in evaluated if r["label"] == "benign"]
    strobe = [r for r in evaluated if r["label"] == "strobe"]

    false_positives = sum(1 for r in benign if not r["current_gate_ok"])
    false_negatives = sum(1 for r in strobe if r["current_gate_ok"])
    matches = sum(1 for r in evaluated if r["classification_match"])
    benign_max_fps = max((r["flashes_per_s"] for r in benign), default=None)
    strobe_min_fps = min((r["flashes_per_s"] for r in strobe), default=None)
    benign_max_delta = max((r["max_abs_delta"] for r in benign), default=None)
    strobe_min_delta = min((r["max_abs_delta"] for r in strobe), default=None)

    proposed_house_max = house_lim
    if benign_max_fps is None or strobe_min_fps is None:
        rec_status = "insufficient_labeled_classes"
    elif benign_max_fps >= strobe_min_fps or benign_max_fps > wcag_cap:
        rec_status = "needs_owner_review_overlap"
    elif false_positives == 0 and false_negatives == 0:
        rec_status = "keep_current"
    else:
        midpoint = round(min(wcag_cap, max(0.5, (benign_max_fps + strobe_min_fps) / 2.0)), 3)
        proposed_house_max = midpoint
        rec_status = "propose_adjustment"

    proposal: dict[str, Any] = {
        "schema": "chaos-cut/flash-calibration-proposal/v1",
        "owner_approval_required": True,
        "auto_mutated_house_standards": False,
        "fixture_sha256": fixture_sha,
        "house_standards_sha256": house_sha,
        "current_thresholds": {
            "ambient.flash_luminance_delta": thresholds["luminance_delta"],
            "ambient.flash_dark_luminance_below": thresholds["dark_luminance_below"],
            "ambient.flash_max_per_second": thresholds["wcag_max_per_second"],
            "ambient.flash_house_max_per_second": thresholds["house_max_per_second"],
            "ambient.flash_area_pct_max": thresholds["area_pct_max"],
            "publish_gate.flash_decode_fps": thresholds["decode_fps"],
        },
        "proposed_thresholds": {
            "ambient.flash_luminance_delta": thresholds["luminance_delta"],
            "ambient.flash_dark_luminance_below": thresholds["dark_luminance_below"],
            "ambient.flash_max_per_second": wcag_cap,
            "ambient.flash_house_max_per_second": proposed_house_max,
            "ambient.flash_area_pct_max": thresholds["area_pct_max"],
            "publish_gate.flash_decode_fps": thresholds["decode_fps"],
        },
        "recommendation_status": rec_status,
        "summary": {
            "total_samples": len(evaluated),
            "benign_count": len(benign),
            "strobe_count": len(strobe),
            "false_positives": false_positives,
            "false_negatives": false_negatives,
            "accuracy": round(matches / len(evaluated), 6),
            "benign_max_flashes_per_s": benign_max_fps,
            "strobe_min_flashes_per_s": strobe_min_fps,
            "benign_max_abs_delta": benign_max_delta,
            "strobe_min_abs_delta": strobe_min_delta,
        },
        "samples": evaluated,
    }

    if out_path is not None:
        _atomic_write_json(out_path, proposal, forbidden_same_as=(inp, house_path))
    return proposal


# ---------------------------------------------------------------------------
# 3. Read-only provisional threshold inventory (never promotes thresholds!)
# ---------------------------------------------------------------------------


def collect_provisional_inventory(
    house_path: Path = HOUSE_JSON,
    *,
    out_path: str | Path | None = None,
) -> dict[str, Any]:
    """Recursively list status:'interim' and provisional markers read-only from house-standards.json."""
    house_data, house_sha = _load_json_regular(house_path, max_bytes=MAX_HOUSE_JSON_BYTES, label="house-standards.json")

    promote_after = _get_nested(house_data, "retro.promote_after_real_uses")
    if isinstance(promote_after, bool) or not isinstance(promote_after, int) or promote_after < 1:
        raise ValueError(f"retro.promote_after_real_uses must be a positive int, got {promote_after!r}")

    items: list[dict[str, Any]] = []

    def _walk(node: Any, prefix: str, depth: int = 0) -> None:
        if depth > MAX_JSON_DEPTH:
            raise ValueError(
                f"house-standards.json nesting depth exceeds {MAX_JSON_DEPTH} at {prefix or '<root>'}"
            )
        if not isinstance(node, dict):
            return
        for key in sorted(node.keys()):
            val = node[key]
            dotted = f"{prefix}.{key}" if prefix else key
            if key == "status" and isinstance(val, str) and "interim" in val.lower():
                items.append({
                    "key": dotted,
                    "kind": "status_interim",
                    "value": val,
                    "expanded_keys": [prefix or dotted],
                })
            elif key == "provisional":
                if val is True:
                    items.append({
                        "key": dotted,
                        "kind": "provisional_bool",
                        "value": True,
                        "expanded_keys": [prefix or dotted],
                    })
                elif val is False:
                    pass
                elif isinstance(val, list):
                    if val:
                        bad_el = [x for x in val if isinstance(x, bool) or not isinstance(x, str) or not x.strip()]
                        if bad_el:
                            raise ValueError(f"Invalid entry in provisional list at {dotted}: {bad_el!r}")
                        expanded = [f"{prefix}.{x}" if prefix else x for x in val]
                        items.append({
                            "key": dotted,
                            "kind": "provisional_list",
                            "value": list(val),
                            "expanded_keys": expanded,
                        })
                elif isinstance(val, str):
                    if val.strip():
                        items.append({
                            "key": dotted,
                            "kind": "provisional_note",
                            "value": val,
                            "expanded_keys": [prefix or dotted],
                        })
                else:
                    raise ValueError(f"Unexpected provisional value type at {dotted}: {val!r}")
            _walk(val, dotted, depth + 1)

    _walk(house_data, "", 0)
    items.sort(key=lambda row: row["key"])

    report: dict[str, Any] = {
        "schema": "chaos-cut/provisional-threshold-inventory/v1",
        "read_only": True,
        "promoted_count": 0,
        "promote_after_real_uses": promote_after,
        "house_standards_sha256": house_sha,
        "count": len(items),
        "items": items,
    }
    if out_path is not None:
        _atomic_write_json(out_path, report, forbidden_same_as=(house_path,))
    return report


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut #5 owner-gate config-switch, flash calibration, and provisional inventory harness.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c2pa_p = sub.add_parser("c2pa-check", help="Validate c2pa.signing_mode config switch fail-closed.")
    c2pa_p.add_argument("--house-json", type=Path, default=HOUSE_JSON)
    c2pa_p.add_argument("--signing-mode", default=None, help="Optional override to test local_dev_ca or public_trust_cert")
    c2pa_p.add_argument("--cert-chain", default=None, help=f"External PEM cert/chain path (0o600/0o400, outside repo; or {C2PA_CERT_CHAIN_ENV})")

    fl_p = sub.add_parser("flash-calibrate", help="Run flash-screen calibration on a luminance-delta JSON fixture.")
    fl_p.add_argument("--input", required=True, type=Path, help="Input luminance-delta JSON fixture")
    fl_p.add_argument("--out", required=True, type=Path, help="Output deterministic calibrated threshold proposal JSON")
    fl_p.add_argument("--house-json", type=Path, default=HOUSE_JSON)

    inv_p = sub.add_parser("provisional-inventory", help="List interim/provisional threshold keys read-only without promoting them.")
    inv_p.add_argument("--house-json", type=Path, default=HOUSE_JSON)
    inv_p.add_argument("--out", type=Path, default=None, help="Optional output JSON path (0o600 atomic write)")
    inv_p.add_argument("--strict-zero", action="store_true", help="Exit 1 if any provisional/interim entry remains")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "c2pa-check":
            res = resolve_c2pa_signing_config(
                house_path=args.house_json,
                signing_mode_override=args.signing_mode,
                cert_chain_path=args.cert_chain,
            )
            print(json.dumps(res, indent=2, sort_keys=True))
            return 0 if res["ok"] else 1
        if args.cmd == "flash-calibrate":
            res = calibrate_flash_thresholds(args.input, out_path=args.out, house_path=args.house_json)
            print(json.dumps(res, indent=2, sort_keys=True))
            return 0
        if args.cmd == "provisional-inventory":
            res = collect_provisional_inventory(house_path=args.house_json, out_path=args.out)
            print(json.dumps(res, indent=2, sort_keys=True))
            if args.strict_zero and res["count"] > 0:
                return 1
            return 0
    except (ValueError, OSError, KeyError, RuntimeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2, sort_keys=True), file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
