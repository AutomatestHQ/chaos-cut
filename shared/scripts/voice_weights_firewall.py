#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Three-axis model-weights commercial-safe firewall & AST safe-loader audit (#28)."""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping

REPO_ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST_PATH = REPO_ROOT / "shared" / "model-weights-allowlist.json"
HEX_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
REFUSED_SPDX_RE = re.compile(r"(nc|nd|agpl|gpl|proprietary|non[- ]?commercial|community)", re.I)
_REMOTE_CODE_KW = "trust_" + "remote_code"
_WEIGHTS_ONLY_KW = "weights_" + "only"


class WeightsFirewallError(PermissionError):
    """Raised before GPU allocation when a model fails three-axis SPDX/commercial validation."""


def load_allowlist(path: Path = ALLOWLIST_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_model_weights(
    model_id: str,
    *,
    code_spdx: str | None = None,
    weights_spdx: str | None = None,
    tokenizer_spdx: str | None = None,
    commercial_outputs_ok: bool | None = None,
    pinned_revision: str | None = None,
    allowlist_path: Path = ALLOWLIST_PATH,
) -> dict[str, Any]:
    """Validate (code_spdx, weights_spdx, tokenizer_spdx, commercial_outputs_ok, pinned_revision) before model load."""
    cfg = load_allowlist(allowlist_path)
    blocked: Mapping[str, str] = cfg.get("blocked") or {}
    allowed: Mapping[str, Mapping[str, Any]] = cfg.get("allowed") or {}
    allowed_spdx = set(cfg.get("allowed_spdx") or ("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC"))

    if model_id in blocked:
        raise WeightsFirewallError(f"Model {model_id!r} is hard-blocked: {blocked[model_id]}")
    for bkey, reason in blocked.items():
        if bkey.lower() == model_id.strip().lower():
            raise WeightsFirewallError(f"Model {model_id!r} is hard-blocked: {reason}")

    entry = dict(allowed.get(model_id) or {})
    c_spdx = code_spdx if code_spdx is not None else entry.get("code_spdx")
    w_spdx = weights_spdx if weights_spdx is not None else entry.get("weights_spdx")
    t_spdx = tokenizer_spdx if tokenizer_spdx is not None else entry.get("tokenizer_spdx")
    comm_ok = commercial_outputs_ok if commercial_outputs_ok is not None else entry.get("commercial_outputs_ok")
    rev = pinned_revision if pinned_revision is not None else entry.get("pinned_revision")

    if not entry and (c_spdx is None or w_spdx is None or t_spdx is None):
        raise WeightsFirewallError(f"Unallowlisted model {model_id!r} missing three-axis SPDX declaration")

    for axis, spdx in (("code_spdx", c_spdx), ("weights_spdx", w_spdx), ("tokenizer_spdx", t_spdx)):
        if not isinstance(spdx, str) or not spdx.strip():
            raise WeightsFirewallError(f"Model {model_id!r} missing {axis}")
        if REFUSED_SPDX_RE.search(spdx) or spdx not in allowed_spdx:
            raise WeightsFirewallError(f"Model {model_id!r} failed {axis}={spdx!r} (allowed: {sorted(allowed_spdx)})")

    if comm_ok is not True:
        raise WeightsFirewallError(f"Model {model_id!r} requires commercial_outputs_ok=True")

    if not isinstance(rev, str) or not rev.strip() or not HEX_SHA_RE.match(rev.strip()):
        raise WeightsFirewallError(f"Model {model_id!r} requires a 40-hex immutable pinned_revision (got {rev!r})")

    return {
        "ok": True,
        "model_id": model_id,
        "code_spdx": c_spdx,
        "weights_spdx": w_spdx,
        "tokenizer_spdx": t_spdx,
        "commercial_outputs_ok": True,
        "pinned_revision": rev,
    }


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
    if args.model:
        try:
            rep = validate_model_weights(args.model, pinned_revision=args.revision)
            print(json.dumps(rep, indent=2))
            return 0
        except WeightsFirewallError as exc:
            print(f"BLOCKED: {exc}", file=sys.stderr)
            return 1
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
