#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""ADR-SKH-004/005 Shift-right post-mux echo/reverb-tail gate and .grok/.githooks verifier."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import stat
import sys
import tomllib
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from _cut3_hardening import (  # noqa: E402
    load_house_loudness_defaults,
    require_bool,
    require_str,
    strip_cf_format_chars,
)

MAX_PAUSE_TAIL_DBFS = -44.0
MIN_DECAY_DROP_DB = 18.0
MAX_READ_BYTES = 262_144
_COMPAT_KEYS = ("skills", "rules", "agents", "mcps", "hooks", "sessions")


def _read_regular_nofollow_text(path: Path, *, max_bytes: int = MAX_READ_BYTES) -> str:
    """Safely read a regular non-symlink UTF-8 file with O_NOFOLLOW|O_NONBLOCK and byte cap."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"not a regular file: {path}")
        if st.st_size > max_bytes:
            raise ValueError(f"file exceeds {max_bytes} B cap: {path}")
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                raise ValueError(f"file exceeds {max_bytes} B cap: {path}")
            chunks.append(buf)
        return b"".join(chunks).decode("utf-8")
    finally:
        os.close(fd)


def _is_regular_executable_nofollow(path: Path) -> bool:
    """Verify path is a non-symlink regular file with at least one execute bit set."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        return stat.S_ISREG(st.st_mode) and bool(st.st_mode & 0o111)
    finally:
        os.close(fd)


def _extract_finite_metric(telemetry: dict[str, Any], key: str) -> float | None:
    if key not in telemetry:
        return None
    raw = telemetry[key]
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    val = float(raw)
    return val if math.isfinite(val) else None


def evaluate_postmux_echo_telemetry(
    telemetry: dict[str, Any] | None,
    *,
    allow_no_wpe_flag: bool = False,
    explicit_non_echo_reason: str = "",
) -> dict[str, Any]:
    """Evaluate post-mux echo decay, pause-tail RMS, and house true-peak ceiling fail-closed."""
    allow_no_wpe = require_bool(allow_no_wpe_flag, "allow_no_wpe_flag")
    raw_reason = require_str(explicit_non_echo_reason, "explicit_non_echo_reason", max_len=2048)
    clean_reason = strip_cf_format_chars(raw_reason).strip()

    errors: list[str] = []
    if allow_no_wpe and not clean_reason:
        errors.append("UNCONDITIONAL_ALLOW_NO_WPE_FORBIDDEN")
    if not isinstance(telemetry, dict) or not telemetry:
        errors.append("MISSING_VOICE_TELEMETRY")
        return {"ok": False, "errors": errors}

    pause_tail_db = _extract_finite_metric(telemetry, "pause_tail_rms_dbfs")
    decay_drop_db = _extract_finite_metric(telemetry, "early_to_late_drop_db")
    tp_db = _extract_finite_metric(telemetry, "true_peak_dbtp")
    if pause_tail_db is None or decay_drop_db is None or tp_db is None:
        errors.append("INVALID_VOICE_TELEMETRY")
        return {"ok": False, "errors": errors}

    house_tp_max = load_house_loudness_defaults()["true_peak_max_dbtp"]
    if pause_tail_db > MAX_PAUSE_TAIL_DBFS:
        errors.append("EXCESS_PAUSE_REVERB_TAIL")
    if decay_drop_db < MIN_DECAY_DROP_DB:
        errors.append("INSUFFICIENT_REVERB_DECAY")
    if tp_db > house_tp_max:
        errors.append("TRUE_PEAK_CEILING_EXCEEDED")

    return {
        "ok": not errors,
        "errors": errors,
        "pause_tail_rms_dbfs": pause_tail_db,
        "early_to_late_drop_db": decay_drop_db,
        "true_peak_dbtp": tp_db,
        "true_peak_max_dbtp": house_tp_max,
    }


def verify_grok_and_precommit_posture(grok_toml_text: str, has_precommit_hook: bool) -> dict[str, Any]:
    """Parse .grok/config.toml strictly and verify isolation directives + .githooks/pre-commit presence."""
    toml_text = require_str(grok_toml_text, "grok_toml_text", max_len=262_144)
    hook_present = require_bool(has_precommit_hook, "has_precommit_hook")

    missing: list[str] = []
    try:
        parsed = tomllib.loads(toml_text)
    except tomllib.TOMLDecodeError:
        missing.append("INVALID_GROK_TOML")
        if not hook_present:
            missing.append(".githooks/pre-commit")
        return {"ok": False, "missing": missing}

    tools_cfg = parsed.get("tools")
    if not isinstance(tools_cfg, dict) or tools_cfg.get("respect_gitignore") is not True:
        missing.append("respect_gitignore = true")

    features_cfg = parsed.get("features")
    if not isinstance(features_cfg, dict) or features_cfg.get("worktree_inherits_main_approvals") is not False:
        missing.append("worktree_inherits_main_approvals = false")

    compat_cfg = parsed.get("compat")
    for host in ("claude", "cursor"):
        host_cfg = compat_cfg.get(host) if isinstance(compat_cfg, dict) else None
        if not isinstance(host_cfg, dict):
            missing.append(f"[compat.{host}]")
            continue
        for key in _COMPAT_KEYS:
            if host_cfg.get(key) is not False:
                missing.append(f"compat.{host}.{key} = false")

    if not hook_present:
        missing.append(".githooks/pre-commit")
    return {"ok": not missing, "missing": missing}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--telemetry", type=Path, help="Path to JSON voice/post-mux echo telemetry")
    ap.add_argument(
        "--allow-no-wpe",
        "--no-wpe-requested",
        dest="allow_no_wpe",
        action="store_true",
        help="Caller requested WPE bypass",
    )
    ap.add_argument("--explicit-echo-exempt", default="", help="Recorded non-echo exemption justification")
    ap.add_argument("--check-posture", type=Path, help="Repo root to verify .grok/config.toml and .githooks/pre-commit")
    ap.add_argument("--json", action="store_true", help="Emit JSON result")
    args = ap.parse_args(argv)

    if args.check_posture is not None:
        root = args.check_posture.resolve()
        toml_path = root / ".grok" / "config.toml"
        hook_path = root / ".githooks" / "pre-commit"
        try:
            toml_txt = _read_regular_nofollow_text(toml_path)
        except (OSError, UnicodeDecodeError, ValueError):
            toml_txt = ""
        verdict = verify_grok_and_precommit_posture(
            toml_txt,
            has_precommit_hook=_is_regular_executable_nofollow(hook_path),
        )
    else:
        telem: dict[str, Any] | None = None
        if args.telemetry is not None:
            try:
                loaded = json.loads(_read_regular_nofollow_text(args.telemetry))
                telem = loaded if isinstance(loaded, dict) else None
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                print(f"ERROR: cannot read telemetry JSON: {exc}", file=sys.stderr)
                return 2
        verdict = evaluate_postmux_echo_telemetry(
            telem,
            allow_no_wpe_flag=bool(args.allow_no_wpe),
            explicit_non_echo_reason=str(args.explicit_echo_exempt or ""),
        )

    if args.json:
        print(json.dumps(verdict, indent=2))
    else:
        status = "PASS" if verdict["ok"] else "FAIL"
        detail = verdict.get("errors") or verdict.get("missing") or []
        print(f"postmux_echo_gate: {status}" + (f" ({', '.join(detail)})" if detail else ""))
    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
