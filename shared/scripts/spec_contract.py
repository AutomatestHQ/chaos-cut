#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""SPEC v2 argparse-derived CLI/JSON contract extractor & structured failure emitter (#FFM-CUT-E1).

Introspects Python CLI entrypoints across shared/scripts/*.py and skills/*/scripts/*.py
via AST analysis without executing ffmpeg or external binaries.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import shlex
import sys
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_VERSION = "2.0"

_ANALYSIS_ONLY_HINTS = (
    "check",
    "verify",
    "audit",
    "probe",
    "lint",
    "qa",
    "preflight",
    "gate",
    "doctor",
    "inspect",
    "list",
    "report",
    "planner",
    "handoff",
)
_MUTATING_SUBCOMMANDS = frozenset({"run", "write", "render", "export", "apply", "masked-still"})

_HOUSE_KEY_RE = re.compile(r"""house_standards\.get\(\s*['"]([A-Za-z0-9_.-]+)['"]\s*\)""")


def _ast_const_str(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _ast_const_val(node: ast.AST | None) -> Any:
    if node is None:
        return None
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.Tuple, ast.List)):
        return [_ast_const_val(e) for e in node.elts]
    if isinstance(node, ast.Name):
        return node.id
    return None


def _infer_type_name(node: ast.AST | None, action: str | None) -> str:
    if action in ("store_true", "store_false", "count"):
        return "boolean" if action != "count" else "integer"
    if isinstance(node, ast.Name):
        mapping = {"int": "integer", "float": "number", "str": "string", "Path": "path"}
        return mapping.get(node.id, node.id)
    return "string"


def _extract_argparse_schema(tree: ast.AST) -> dict[str, Any]:
    """Extract CLI input_schema, subcommands (isolated per-subcommand), and flags via static AST inspection."""
    properties: dict[str, dict[str, Any]] = {}
    required: list[str] = []
    subcommand_schemas: dict[str, dict[str, Any]] = {}
    subparser_vars: dict[str, str] = {}
    has_argparse = False

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if (
                isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Attribute)
                and node.value.func.attr == "add_parser"
                and node.value.args
            ):
                sname = _ast_const_str(node.value.args[0])
                if sname:
                    subparser_vars[node.targets[0].id] = sname
                    subcommand_schemas.setdefault(sname, {"properties": {}, "required": []})

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "ArgumentParser":
                has_argparse = True
            elif node.func.attr == "add_parser" and node.args:
                sname = _ast_const_str(node.args[0])
                if sname:
                    subcommand_schemas.setdefault(sname, {"properties": {}, "required": []})
            elif node.func.attr == "add_argument":
                has_argparse = True
                flags = [s for s in (_ast_const_str(a) for a in node.args) if s]
                if not flags:
                    continue
                kw = {k.arg: k.value for k in node.keywords if k.arg}
                action = _ast_const_str(kw.get("action"))
                dest = _ast_const_str(kw.get("dest"))
                long_flags = [f for f in flags if f.startswith("--")]
                if dest:
                    key = dest
                elif long_flags:
                    key = long_flags[0].lstrip("-").replace("-", "_")
                else:
                    key = flags[0].lstrip("-").replace("-", "_")
                is_positional = not flags[0].startswith("-")
                req_kw = _ast_const_val(kw.get("required"))
                is_req = bool(req_kw) if req_kw is not None else is_positional
                prop: dict[str, Any] = {
                    "type": _infer_type_name(kw.get("type"), action),
                    "flags": flags,
                }
                if action:
                    prop["action"] = action
                help_txt = _ast_const_str(kw.get("help"))
                if help_txt:
                    prop["description"] = help_txt
                choices = _ast_const_val(kw.get("choices"))
                if isinstance(choices, list) and choices:
                    prop["enum"] = choices
                if "default" in kw:
                    prop["default"] = _ast_const_val(kw["default"])

                owner_var = node.func.value.id if isinstance(node.func.value, ast.Name) else None
                if owner_var and owner_var in subparser_vars:
                    sc = subcommand_schemas[subparser_vars[owner_var]]
                    sc["properties"][key] = prop
                    if is_req and key not in sc["required"]:
                        sc["required"].append(key)
                else:
                    properties[key] = prop
                    if is_req and key not in required:
                        required.append(key)

    return {
        "type": "object",
        "has_argparse": has_argparse,
        "subcommands": sorted(subcommand_schemas.keys()),
        "subcommand_schemas": subcommand_schemas,
        "properties": properties,
        "required": required,
    }


def _extract_house_keys(source: str) -> list[str]:
    return sorted(set(_HOUSE_KEY_RE.findall(source)))


def _classify_dry_run(rel_path: str, schema: dict[str, Any]) -> dict[str, Any]:
    """Classify script dry-run semantics: analysis_only for probes/gates, none for writers/mutating CLIs."""
    subcmds = set(schema.get("subcommands") or [])
    if subcmds & _MUTATING_SUBCOMMANDS:
        return {"supported": True, "mode": "none"}
    stem = Path(rel_path).stem.lower()
    props = schema.get("properties") or {}
    if "dry_run" in props or "check" in props:
        return {"supported": True, "mode": "analysis_only"}
    if any(tok in stem for tok in _ANALYSIS_ONLY_HINTS):
        return {"supported": True, "mode": "analysis_only"}
    return {"supported": True, "mode": "none"}


def introspect_script(script_path: Path, repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Build a SPEC v2 contract document for a single Python CLI script via AST."""
    rel = script_path.resolve().relative_to(repo_root.resolve()).as_posix()
    source = script_path.read_text(encoding="utf-8", errors="ignore")
    tree = ast.parse(source, filename=rel)
    doc = (ast.get_docstring(tree) or "").strip().splitlines()
    summary = doc[0].strip() if doc else f"ChaosCut CLI script {rel}"

    schema = _extract_argparse_schema(tree)
    dry_run = _classify_dry_run(rel, schema)
    house_keys = _extract_house_keys(source)

    promises = [
        "no_auto_fetch_under_CHAOSCUT_NO_AUTO_FETCH",
        "deterministic_exit_code_on_error",
    ]
    if dry_run["mode"] == "analysis_only":
        promises.append("analysis_only_no_media_mutation")
    else:
        promises.append("atomic_or_guarded_output_write")

    unverified = [
        "runtime_gpu_thermal_state",
        "external_media_codec_availability",
    ]

    return {
        "contract_version": CONTRACT_VERSION,
        "tool": script_path.stem,
        "path": rel,
        "summary": summary,
        "input_schema": schema,
        "dry_run": dry_run,
        "house_standards_keys_read": house_keys,
        "promises": promises,
        "unverified_properties": unverified,
    }


def discover_cli_scripts(repo_root: Path = REPO_ROOT) -> list[Path]:
    """Discover Python CLI scripts with argparse in shared/scripts and skills/*/scripts."""
    candidates: list[Path] = []
    for base in (repo_root / "shared" / "scripts",):
        if base.is_dir():
            candidates.extend(sorted(base.glob("*.py")))
    skills_dir = repo_root / "skills"
    if skills_dir.is_dir():
        candidates.extend(sorted(skills_dir.glob("*/scripts/*.py")))

    cli_scripts: list[Path] = []
    for p in candidates:
        if p.name.startswith("__"):
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if "ArgumentParser" in txt and "add_argument" in txt:
            cli_scripts.append(p)
    return cli_scripts


def build_failure_doc(
    kind: str,
    reason: str,
    message: str,
    *,
    try_cmd: str | Sequence[str] | None = None,
    parser: argparse.ArgumentParser | None = None,
) -> dict[str, Any]:
    """Construct a structured failure JSON document with parser-validated try: command hint."""
    validated_try: str | None = None
    if try_cmd is not None:
        tokens = shlex.split(try_cmd) if isinstance(try_cmd, str) else [str(t) for t in try_cmd]
        if parser is not None:
            parse_tokens = list(tokens)
            if parse_tokens and Path(parse_tokens[0]).name.startswith("python"):
                parse_tokens = parse_tokens[1:]
            if parse_tokens and parse_tokens[0].endswith(".py"):
                parse_tokens = parse_tokens[1:]
            try:
                parser.parse_args(parse_tokens)
            except SystemExit as exc:
                raise ValueError(f"try_cmd failed parser validation ({exc}): {try_cmd!r}") from exc
        validated_try = " ".join(shlex.quote(t) for t in tokens)

    doc: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "status": "failed",
        "kind": str(kind),
        "reason": str(reason),
        "message": str(message),
    }
    if validated_try is not None:
        doc["try"] = validated_try
    return doc


def emit_failure_doc(
    kind: str,
    reason: str,
    message: str,
    *,
    try_cmd: str | Sequence[str] | None = None,
    parser: argparse.ArgumentParser | None = None,
    exit_code: int = 1,
    stream: Any = None,
) -> int:
    """Print structured failure JSON (validating try_cmd against parser) and exit non-zero."""
    doc = build_failure_doc(kind, reason, message, try_cmd=try_cmd, parser=parser)
    out = stream if stream is not None else sys.stderr
    print(json.dumps(doc, indent=2, ensure_ascii=False), file=out)
    raise SystemExit(exit_code)


def validate_all_contracts(repo_root: Path = REPO_ROOT) -> tuple[dict[str, Any], list[str]]:
    """Introspect and validate SPEC v2 contracts across all discovered CLI scripts."""
    scripts = discover_cli_scripts(repo_root)
    contracts: list[dict[str, Any]] = []
    errors: list[str] = []

    for sp in scripts:
        try:
            c = introspect_script(sp, repo_root=repo_root)
        except Exception as exc:
            errors.append(f"{sp}: failed AST contract extraction: {exc}")
            continue
        if c.get("contract_version") != CONTRACT_VERSION:
            errors.append(f"{c['path']}: invalid contract_version")
        dry_run = c.get("dry_run") or {}
        if dry_run.get("supported") is not True:
            errors.append(f"{c['path']}: dry_run.supported must be True")
        if dry_run.get("mode") not in ("none", "analysis_only"):
            errors.append(f"{c['path']}: invalid dry_run.mode {dry_run.get('mode')!r}")
        contracts.append(c)

    ap = _build_parser()
    try:
        build_failure_doc(
            "validation",
            "self_check",
            "parser try-hint self check",
            try_cmd="python3 shared/scripts/spec_contract.py --json --check",
            parser=ap,
        )
    except Exception as exc:
        errors.append(f"self try_cmd validation failed: {exc}")

    bundle = {
        "contract_version": CONTRACT_VERSION,
        "ok": len(errors) == 0,
        "tool_count": len(contracts),
        "errors": errors,
        "tools": contracts,
    }
    return bundle, errors


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="SPEC v2 argparse-derived CLI/JSON contract extractor.")
    ap.add_argument("--root", type=Path, default=REPO_ROOT, help="Repository root to scan")
    ap.add_argument("--tool", default=None, help="Filter to a single tool stem (e.g. stage_contract)")
    ap.add_argument("--json", action="store_true", help="Emit full SPEC v2 JSON contract")
    ap.add_argument("--json-brief", action="store_true", help="Emit compact JSON summary")
    ap.add_argument("--check", action="store_true", help="Fail non-zero if any contract fails validation")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    ap = _build_parser()
    ns = ap.parse_args(list(argv) if argv is not None else None)
    bundle, errors = validate_all_contracts(ns.root.resolve())

    if ns.tool:
        matches = [t for t in bundle["tools"] if t["tool"] == ns.tool]
        if not matches:
            emit_failure_doc(
                "not_found",
                "unknown_tool",
                f"No CLI contract found for tool {ns.tool!r}",
                try_cmd="python3 shared/scripts/spec_contract.py --json-brief",
                parser=ap,
                exit_code=2,
            )
        payload: Any = matches[0] if len(matches) == 1 else matches
    elif ns.json_brief:
        payload = {
            "contract_version": bundle["contract_version"],
            "ok": bundle["ok"],
            "tool_count": bundle["tool_count"],
            "errors": bundle["errors"],
            "tools": [
                {"tool": t["tool"], "path": t["path"], "dry_run": t["dry_run"]["mode"]}
                for t in bundle["tools"]
            ],
        }
    else:
        payload = bundle

    if ns.json or ns.json_brief or ns.tool:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"SPEC v{CONTRACT_VERSION}: {bundle['tool_count']} tools, {len(errors)} errors")

    if ns.check and errors:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
