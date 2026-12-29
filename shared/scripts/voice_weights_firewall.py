#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Three-axis model-weights commercial-safe firewall & AST safe-loader audit (#28)."""
from __future__ import annotations

import argparse
import ast
import hmac
import json
import re
import stat
import sys
from pathlib import Path
from typing import Any, Mapping

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)
import verify_models  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST_PATH = REPO_ROOT / "shared" / "model-weights-allowlist.json"
HEX_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
HARD_ALLOWED_SPDX = verify_models.DEFAULT_ALLOWED_SPDX | frozenset({"CC0-1.0", "OFL-1.1", "UFL-1.0"})
_HARD_ALLOWED_SPDX_LC = frozenset(x.lower() for x in HARD_ALLOWED_SPDX)
_PICKLE_EXTS = verify_models.PICKLE_EXTENSIONS
_REMOTE_CODE_KW = "trust_" + "remote_code"
_WEIGHTS_ONLY_KW = "weights_" + "only"


class WeightsFirewallError(PermissionError):
    """Raised before GPU allocation when a model fails three-axis SPDX/commercial validation."""


def _bounded_allowed_spdx(cfg: Mapping[str, Any]) -> set[str]:
    raw = cfg.get("allowed_spdx")
    if raw is None:
        return set(verify_models.DEFAULT_ALLOWED_SPDX)
    if not isinstance(raw, list) or not raw:
        raise WeightsFirewallError("allowlist allowed_spdx must be a non-empty list")
    out: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or not verify_models.normalize_spdx(item):
            raise WeightsFirewallError(f"allowlist allowed_spdx contains invalid entry {item!r}")
        norm = verify_models.normalize_spdx(item)
        if norm.lower() not in _HARD_ALLOWED_SPDX_LC:
            raise WeightsFirewallError(
                f"allowlist allowed_spdx entry {norm!r} exceeds hard commercial-safe ceiling {sorted(HARD_ALLOWED_SPDX)}"
            )
        out.add(norm)
    return out


def load_allowlist(path: Path = ALLOWLIST_PATH) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WeightsFirewallError(f"Allowlist unreadable ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise WeightsFirewallError(f"Allowlist malformed ({path}): root must be an object")
    _bounded_allowed_spdx(data)
    return data


def _lookup_ci(mapping: Mapping[str, Any], key: str) -> tuple[str | None, Any]:
    if key in mapping:
        return key, mapping[key]
    want = key.strip().lower()
    for mk, mv in mapping.items():
        if str(mk).strip().lower() == want:
            return str(mk), mv
    return None, None


def validate_model_weights(
    model_id: str,
    *,
    code_spdx: str | None = None,
    weights_spdx: str | None = None,
    tokenizer_spdx: str | None = None,
    commercial_outputs_ok: bool | None = None,
    pinned_revision: str | None = None,
    file_path: Path | str | None = None,
    expected_sha256: str | None = None,
    allow_legacy_pickle: bool = False,
    require_pinned: bool = True,
    allowlist_path: Path = ALLOWLIST_PATH,
) -> dict[str, Any]:
    """Validate (code_spdx, weights_spdx, tokenizer_spdx, commercial_outputs_ok, pinned_revision, optional file/sha256) before model load."""
    if not isinstance(model_id, str) or not model_id.strip():
        raise WeightsFirewallError("Model id must be a non-empty string")
    mid = model_id.strip()

    cfg = load_allowlist(allowlist_path)
    blocked: Mapping[str, str] = cfg.get("blocked") or {}
    allowed: Mapping[str, Mapping[str, Any]] = cfg.get("allowed") or {}
    allowed_spdx = _bounded_allowed_spdx(cfg)

    bkey, reason = _lookup_ci(blocked, mid)
    if bkey is not None:
        raise WeightsFirewallError(f"Model {mid!r} is hard-blocked: {reason}")

    akey, raw_entry = _lookup_ci(allowed, mid)
    entry: dict[str, Any] = dict(raw_entry) if isinstance(raw_entry, Mapping) else {}

    if not entry and (code_spdx is None or weights_spdx is None or tokenizer_spdx is None):
        raise WeightsFirewallError(f"Unallowlisted model {mid!r} missing three-axis SPDX declaration")

    # Prevent caller kwargs from weakening stricter allowlist constraints
    axis_pairs = (
        ("code_spdx", code_spdx, entry.get("code_spdx")),
        ("weights_spdx", weights_spdx, entry.get("weights_spdx")),
        ("tokenizer_spdx", tokenizer_spdx, entry.get("tokenizer_spdx")),
    )
    resolved_axes: dict[str, str] = {}
    for axis, caller_val, entry_val in axis_pairs:
        if entry and entry_val is not None:
            if not verify_models.is_commercial_safe_spdx(entry_val, allowed_spdx=allowed_spdx):
                raise WeightsFirewallError(
                    f"Model {mid!r} allowlist entry failed {axis}={entry_val!r} (allowed: {sorted(allowed_spdx)})"
                )
        spdx = caller_val if caller_val is not None else entry_val
        if not isinstance(spdx, str) or not verify_models.normalize_spdx(spdx):
            raise WeightsFirewallError(f"Model {mid!r} missing {axis}")
        norm_spdx = verify_models.normalize_spdx(spdx)
        if not verify_models.is_commercial_safe_spdx(norm_spdx, allowed_spdx=allowed_spdx):
            raise WeightsFirewallError(
                f"Model {mid!r} failed {axis}={norm_spdx!r} (allowed: {sorted(allowed_spdx)})"
            )
        resolved_axes[axis] = norm_spdx

    if entry and entry.get("commercial_outputs_ok") is False:
        raise WeightsFirewallError(f"Model {mid!r} allowlist entry forbids commercial_outputs_ok")
    comm_ok = commercial_outputs_ok if commercial_outputs_ok is not None else entry.get("commercial_outputs_ok")
    if comm_ok is not True:
        raise WeightsFirewallError(f"Model {mid!r} requires commercial_outputs_ok=True")

    entry_rev = entry.get("pinned_revision")
    entry_rev_str = entry_rev.strip().lower() if isinstance(entry_rev, str) else ""
    caller_rev_str = pinned_revision.strip().lower() if isinstance(pinned_revision, str) else ""
    if entry_rev_str and HEX_SHA_RE.match(entry_rev_str) and pinned_revision is not None:
        if caller_rev_str != entry_rev_str:
            raise WeightsFirewallError(
                f"Model {mid!r} pinned_revision override rejected: allowlist pins {entry_rev_str!r}, got {pinned_revision!r}"
            )
    rev = pinned_revision if pinned_revision is not None else entry_rev
    rev_str = rev.strip() if isinstance(rev, str) else ""
    if require_pinned:
        if not rev_str or rev_str.lower() == "pinned-sha-required" or not HEX_SHA_RE.match(rev_str):
            raise WeightsFirewallError(f"Model {mid!r} requires a 40-hex immutable pinned_revision (got {rev!r})")
    elif rev_str and rev_str.lower() != "pinned-sha-required" and not HEX_SHA_RE.match(rev_str):
        raise WeightsFirewallError(f"Model {mid!r} invalid pinned_revision (got {rev!r})")

    entry_sha = entry.get("sha256")
    if entry_sha is not None and verify_models.is_valid_sha256(entry_sha) and expected_sha256 is not None:
        if not hmac.compare_digest(str(expected_sha256).strip().lower(), str(entry_sha).strip().lower()):
            raise WeightsFirewallError(
                f"Model {mid!r} sha256 override rejected: allowlist pins {entry_sha!r}, got {expected_sha256!r}"
            )
    want_sha = expected_sha256 if expected_sha256 is not None else entry_sha
    if want_sha is not None and not verify_models.is_valid_sha256(want_sha):
        raise WeightsFirewallError(f"Model {mid!r} has invalid expected_sha256 ({want_sha!r})")

    verified_sha: str | None = None
    if file_path is not None:
        fp = Path(file_path)
        if any(fp.name.lower().endswith(ext) for ext in _PICKLE_EXTS) and not allow_legacy_pickle:
            raise WeightsFirewallError(f"Model {mid!r} refuses pickle weight extension: {fp.name}")
        try:
            got_sha, _st = verify_models.sha256_regular_nofollow(fp)
        except OSError as exc:
            if fp.is_symlink():
                raise WeightsFirewallError(f"Model {mid!r} refusing symlink weight file: {fp}") from exc
            raise WeightsFirewallError(f"Model {mid!r} weight file unavailable ({fp}): {exc}") from exc
        if want_sha is not None:
            if not hmac.compare_digest(got_sha.lower(), str(want_sha).strip().lower()):
                raise WeightsFirewallError(f"Model {mid!r} sha256 mismatch: got {got_sha}, expected {want_sha}")
        verified_sha = got_sha

    out: dict[str, Any] = {
        "ok": True,
        "model_id": akey or mid,
        "code_spdx": resolved_axes["code_spdx"],
        "weights_spdx": resolved_axes["weights_spdx"],
        "tokenizer_spdx": resolved_axes["tokenizer_spdx"],
        "commercial_outputs_ok": True,
        "pinned_revision": rev_str or None,
    }
    if verified_sha is not None:
        out["sha256"] = verified_sha
    return out


def audit_allowlist(allowlist_path: Path = ALLOWLIST_PATH, *, strict_pins: bool = False) -> list[str]:
    """Audit all entries in model-weights-allowlist.json fail-closed."""
    try:
        cfg = load_allowlist(allowlist_path)
    except WeightsFirewallError as exc:
        return [str(exc)]
    blocked = cfg.get("blocked") or {}
    allowed = cfg.get("allowed") or {}
    if not isinstance(blocked, Mapping) or not isinstance(allowed, Mapping):
        return ["allowlist 'allowed' and 'blocked' must be objects"]
    try:
        allowed_spdx = _bounded_allowed_spdx(cfg)
    except WeightsFirewallError as exc:
        return [str(exc)]
    blocked_lc = {str(k).strip().lower() for k in blocked}
    errors: list[str] = []
    for mid, entry in allowed.items():
        if str(mid).strip().lower() in blocked_lc:
            errors.append(f"{mid}: present in both allowed and blocked lists")
        if not isinstance(entry, Mapping):
            errors.append(f"{mid}: allowed entry must be an object")
            continue
        for axis in ("code_spdx", "weights_spdx", "tokenizer_spdx"):
            val = entry.get(axis)
            if not verify_models.is_commercial_safe_spdx(val, allowed_spdx=allowed_spdx):
                errors.append(f"{mid}: invalid or disallowed {axis}={val!r}")
        if entry.get("commercial_outputs_ok") is not True:
            errors.append(f"{mid}: commercial_outputs_ok must be true")
        rev = entry.get("pinned_revision")
        if strict_pins and not verify_models.is_valid_commit_sha(rev):
            errors.append(f"{mid}: strict pin requires 40-hex pinned_revision (got {rev!r})")
        elif rev is not None and str(rev).strip().lower() != "pinned-sha-required" and not verify_models.is_valid_commit_sha(rev):
            errors.append(f"{mid}: invalid pinned_revision {rev!r}")
    return errors


def audit_python_torch_and_remote_code(repo_root: Path = REPO_ROOT) -> list[str]:
    """AST audit asserting 0 unguarded torch deserialization calls and 0 unpinned remote-code loads (#28)."""
    violations: list[str] = []
    for base in ("shared/scripts", "skills", "scripts"):
        bdir = repo_root / base
        if not bdir.is_dir():
            continue
        for py in sorted(bdir.rglob("*.py")):
            if "__pycache__" in py.parts:
                continue
            try:
                tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            except SyntaxError:
                continue
            rel = py.relative_to(repo_root).as_posix()
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                kw = {k.arg: k.value for k in node.keywords if k.arg is not None}
                if isinstance(func, ast.Attribute) and func.attr == "load":
                    if isinstance(func.value, ast.Name) and func.value.id == "torch":
                        wo = kw.get(_WEIGHTS_ONLY_KW)
                        if not (isinstance(wo, ast.Constant) and wo.value is True):
                            violations.append(f"{rel}:{node.lineno}: torch loader call missing {_WEIGHTS_ONLY_KW}=True")
                trc = kw.get(_REMOTE_CODE_KW)
                if isinstance(trc, ast.Constant) and trc.value is True:
                    rev = kw.get("revision")
                    if rev is None:
                        violations.append(f"{rel}:{node.lineno}: {_REMOTE_CODE_KW}=True without pinned revision=")
                    elif isinstance(rev, ast.Constant) and str(rev.value).lower() in ("main", "master", "latest", ""):
                        violations.append(f"{rel}:{node.lineno}: {_REMOTE_CODE_KW}=True uses floating revision={rev.value!r}")
    return violations


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", help="Validate a single model id against the three-axis allowlist")
    ap.add_argument("--revision", default=None, help="40-hex commit revision")
    ap.add_argument("--file", dest="file_path", type=Path, default=None, help="Optional local weight file to verify")
    ap.add_argument("--sha256", dest="expected_sha256", default=None, help="Optional expected 64-hex SHA-256")
    ap.add_argument("--allowlist", type=Path, default=ALLOWLIST_PATH, help="Allowlist JSON path")
    ap.add_argument("--strict-pins", action="store_true", help="Fail allowlist audit on unpinned revisions")
    ap.add_argument("--audit-allowlist", action="store_true", help="Audit all allowlist entries fail-closed")
    ap.add_argument("--audit-ast", action="store_true", help="Run AST audit on torch loaders & remote-code pins")
    args = ap.parse_args(argv)

    if args.audit_ast:
        errs = audit_python_torch_and_remote_code()
        if errs:
            for e in errs:
                print(f"ERROR: {e}", file=sys.stderr)
            return 1
        print("AST safe-loader audit: PASS (0 violations)")
        return 0
    if args.audit_allowlist:
        errs = audit_allowlist(args.allowlist, strict_pins=args.strict_pins)
        if errs:
            for e in errs:
                print(f"BLOCKED: {e}", file=sys.stderr)
            return 1
        print(f"Allowlist audit: PASS ({args.allowlist})")
        return 0
    if args.model:
        try:
            rep = validate_model_weights(
                args.model,
                pinned_revision=args.revision,
                file_path=args.file_path,
                expected_sha256=args.expected_sha256,
                allowlist_path=args.allowlist,
            )
            print(json.dumps(rep, indent=2))
            return 0
        except WeightsFirewallError as exc:
            print(f"BLOCKED: {exc}", file=sys.stderr)
            return 1
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
