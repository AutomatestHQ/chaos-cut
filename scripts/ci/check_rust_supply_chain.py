#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Pure-stdlib supply-chain, SPDX, Cargo.lock, and OSS brand-neutrality gate for cc-vello-pipe."""
from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
CRATE_REL = Path("rust/cc-vello-pipe")
CRATE_NAME = "cc-vello-pipe"

ALLOWED_SPDX_LICENSES = frozenset(
    {
        "Apache-2.0",
        "MIT",
        "Apache-2.0 OR MIT",
        "MIT OR Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "ISC",
        "Zlib",
    }
)
ALLOWED_EXTERNAL_CRATES: frozenset[str] = frozenset()
ALLOWED_LOCK_VERSIONS = frozenset({3, 4})

BANNED_LEGACY_HEX = frozenset(
    {
        "#06080D",
        "#10141C",
        "#161C28",
        "#F2F7FF",
        "#FF3B4D",
        "#2F7DFF",
        "#61D4FF",
        "#1B5FD6",
        "#0A6FBF",
        "#0060A8",
        "#006EC0",
        "#0162AB",
        "#00E5FF",
        "#474747",
        "#484848",
        "#083344",
        "#06B6D4",
        "#0B1220",
        "#07111F",
        "#102A31",
        "#00263F",
        "#AF0505",
        "#FFB547",
        "#FFC46B",
        "#7FD8C4",
        "#4CC2FF",
        "#8CC8FF",
        "#7CC4FA",
        "#F5FDFF",
        "#DFF5F4",
        "#0EA5E9",
        "#14B8A6",
    }
)

_HEX_RE = re.compile(r"(?<![0-9A-Za-z])#([0-9A-Fa-f]{6})(?![0-9A-Za-z])")
_FORBIDDEN_BRAND_PATTERNS = (
    ("drive_folder_id", re.compile(r"drive_folder_id", re.I)),
    ("mohab", re.compile(r"\bmohab\b", re.I)),
    ("omg-onemoregame", re.compile(r"omg-onemoregame", re.I)),
    ("one more game", re.compile(r"one\s+more\s+game", re.I)),
    ("omg", re.compile(r"\bomg\b", re.I)),
    ("automatest", re.compile(r"\bautomatest\b", re.I)),
)


def _check_dependency_tables(cargo: dict[str, Any], findings: list[str]) -> None:
    sections: list[tuple[str, Any]] = [
        ("dependencies", cargo.get("dependencies")),
        ("dev-dependencies", cargo.get("dev-dependencies")),
        ("build-dependencies", cargo.get("build-dependencies")),
    ]
    ws = cargo.get("workspace")
    if isinstance(ws, dict):
        sections.append(("workspace.dependencies", ws.get("dependencies")))
    targets = cargo.get("target")
    if isinstance(targets, dict):
        for target_cfg, target_tbl in targets.items():
            if not isinstance(target_tbl, dict):
                continue
            for key in ("dependencies", "dev-dependencies", "build-dependencies"):
                sections.append((f"target.{target_cfg}.{key}", target_tbl.get(key)))
    for section_name, tbl in sections:
        if tbl is None:
            continue
        if not isinstance(tbl, dict):
            findings.append(f"Cargo.toml [{section_name}] must be a table")
            continue
        for dep_name in sorted(tbl):
            if dep_name not in ALLOWED_EXTERNAL_CRATES:
                findings.append(
                    f"Cargo.toml [{section_name}] declares disallowed external crate {dep_name!r} "
                    "(cc-vello-pipe must stay pure std / zero third-party deps)"
                )


def _audit_cargo_toml(crate_dir: Path, findings: list[str]) -> str | None:
    toml_path = crate_dir / "Cargo.toml"
    if toml_path.is_symlink():
        findings.append("rust/cc-vello-pipe/Cargo.toml: symlink forbidden")
        return None
    if not toml_path.is_file():
        findings.append("rust/cc-vello-pipe/Cargo.toml: missing")
        return None
    try:
        cargo = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        findings.append(f"rust/cc-vello-pipe/Cargo.toml: parse error: {exc}")
        return None

    pkg = cargo.get("package")
    if not isinstance(pkg, dict):
        findings.append("Cargo.toml: missing [package] table")
        return None
    name = pkg.get("name")
    if name != CRATE_NAME:
        findings.append(f"Cargo.toml package.name={name!r}, expected {CRATE_NAME!r}")
    version = pkg.get("version")
    if not isinstance(version, str) or not version.strip():
        findings.append("Cargo.toml: missing or empty package.version")
        version = None
    spdx = pkg.get("license")
    if not isinstance(spdx, str) or spdx.strip() not in ALLOWED_SPDX_LICENSES:
        findings.append(
            f"Cargo.toml package.license={spdx!r} is not on commercial-safe SPDX allowlist "
            f"{sorted(ALLOWED_SPDX_LICENSES)}"
        )
    if pkg.get("license-file"):
        findings.append("Cargo.toml: use explicit SPDX package.license instead of license-file")
    _check_dependency_tables(cargo, findings)
    return version


def _audit_cargo_lock(crate_dir: Path, expected_version: str | None, findings: list[str]) -> None:
    lock_path = crate_dir / "Cargo.lock"
    if lock_path.is_symlink():
        findings.append("rust/cc-vello-pipe/Cargo.lock: symlink forbidden")
        return
    if not lock_path.is_file():
        findings.append("rust/cc-vello-pipe/Cargo.lock: missing (run cargo generate-lockfile)")
        return
    try:
        lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        findings.append(f"rust/cc-vello-pipe/Cargo.lock: parse error: {exc}")
        return

    lock_ver = lock.get("version")
    if not isinstance(lock_ver, int) or isinstance(lock_ver, bool) or lock_ver not in ALLOWED_LOCK_VERSIONS:
        findings.append(
            f"Cargo.lock: unsupported lockfile version {lock_ver!r} "
            f"(expected one of {sorted(ALLOWED_LOCK_VERSIONS)})"
        )

    packages = lock.get("package")
    if not isinstance(packages, list) or not packages:
        findings.append("Cargo.lock: missing or empty [[package]] list")
        return

    seen: set[tuple[str, str]] = set()
    matched_root = False
    for entry in packages:
        if not isinstance(entry, dict):
            findings.append("Cargo.lock: [[package]] entry must be a table")
            continue
        pname = entry.get("name")
        pver = entry.get("version")
        if not isinstance(pname, str) or not isinstance(pver, str):
            findings.append(f"Cargo.lock: package entry missing string name/version: {entry!r}")
            continue
        key = (pname, pver)
        if key in seen:
            findings.append(f"Cargo.lock: duplicate package entry {pname}@{pver}")
            continue
        seen.add(key)

        if pname == CRATE_NAME:
            if matched_root:
                findings.append(f"Cargo.lock: multiple entries for root crate {CRATE_NAME!r}")
            matched_root = True
            if expected_version is not None and pver != expected_version:
                findings.append(
                    f"Cargo.lock: {CRATE_NAME} version {pver!r} != Cargo.toml version {expected_version!r}"
                )
            if "source" in entry:
                findings.append(f"Cargo.lock: root crate {CRATE_NAME!r} must not declare remote source")
            if "checksum" in entry:
                findings.append(f"Cargo.lock: root crate {CRATE_NAME!r} must not declare checksum")
            deps = entry.get("dependencies")
            if deps:
                findings.append(f"Cargo.lock: root crate {CRATE_NAME!r} has unexpected dependencies: {deps!r}")
        elif pname not in ALLOWED_EXTERNAL_CRATES:
            findings.append(f"Cargo.lock: unexpected external crate {pname}@{pver}")

    if not matched_root:
        findings.append(f"Cargo.lock: missing root package entry {CRATE_NAME!r}")


def _audit_rust_sources(crate_dir: Path, findings: list[str]) -> None:
    src_dir = crate_dir / "src"
    if src_dir.is_symlink() or not src_dir.is_dir():
        findings.append("rust/cc-vello-pipe/src: missing directory")
        return
    rs_files = sorted(src_dir.glob("*.rs"))
    if not rs_files:
        findings.append("rust/cc-vello-pipe/src: no Rust source files found")
        return
    for rs_path in rs_files:
        if rs_path.is_symlink():
            findings.append(f"{rs_path.name}: symlink forbidden")
            continue
        txt = rs_path.read_text(encoding="utf-8")
        for label, pat in _FORBIDDEN_BRAND_PATTERNS:
            if pat.search(txt):
                findings.append(f"rust/cc-vello-pipe/src/{rs_path.name}: contains non-neutral brand token {label!r}")
        for m in _HEX_RE.finditer(txt):
            hx = f"#{m.group(1).upper()}"
            if hx in BANNED_LEGACY_HEX:
                findings.append(f"rust/cc-vello-pipe/src/{rs_path.name}: banned legacy hex {hx}")


def _audit_brand_neutrality(root: Path, findings: list[str]) -> None:
    brand_path = root / "shared" / "brand" / "brand.json"
    if brand_path.is_symlink():
        findings.append("shared/brand/brand.json: symlink forbidden")
        return
    if not brand_path.is_file():
        findings.append("shared/brand/brand.json: missing")
        return
    try:
        data = json.loads(brand_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        findings.append(f"shared/brand/brand.json: invalid JSON: {exc}")
        return
    if not isinstance(data, dict):
        findings.append("shared/brand/brand.json: root must be an object")
        return
    if data.get("brandName") != "Example Studio":
        findings.append(f"shared/brand/brand.json: brandName={data.get('brandName')!r}, expected 'Example Studio'")
    if data.get("shortName") != "DEMO":
        findings.append(f"shared/brand/brand.json: shortName={data.get('shortName')!r}, expected 'DEMO'")
    if data.get("handle") != "@example-studio":
        findings.append(f"shared/brand/brand.json: handle={data.get('handle')!r}, expected '@example-studio'")

    # Mask only the documented env var literal AUTOMATEST_BRAIN_DIR inside _overlay_note.
    sanitized = dict(data)
    if isinstance(sanitized.get("_overlay_note"), str):
        sanitized["_overlay_note"] = sanitized["_overlay_note"].replace("AUTOMATEST_BRAIN_DIR", "")
    serialized = json.dumps(sanitized, ensure_ascii=False)
    for label, pat in _FORBIDDEN_BRAND_PATTERNS:
        if pat.search(serialized):
            findings.append(f"shared/brand/brand.json: contains non-neutral brand token {label!r}")
    for m in _HEX_RE.finditer(serialized):
        hx = f"#{m.group(1).upper()}"
        if hx in BANNED_LEGACY_HEX:
            findings.append(f"shared/brand/brand.json: banned legacy hex {hx}")


def audit_rust_supply_chain(root: Path = REPO_ROOT) -> list[str]:
    findings: list[str] = []
    crate_dir = root / CRATE_REL
    if crate_dir.is_symlink() or not crate_dir.is_dir():
        return [f"{CRATE_REL.as_posix()}: missing directory"]
    expected_version = _audit_cargo_toml(crate_dir, findings)
    _audit_cargo_lock(crate_dir, expected_version, findings)
    _audit_rust_sources(crate_dir, findings)
    _audit_brand_neutrality(root, findings)
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit cc-vello-pipe Cargo.toml/Cargo.lock SPDX and brand neutrality."
    )
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="Repository root to audit")
    parser.add_argument("--json", action="store_true", help="Emit JSON report to stdout")
    args = parser.parse_args(argv)
    findings = audit_rust_supply_chain(args.root.resolve())
    if args.json:
        print(json.dumps({"ok": not findings, "findings": findings}, indent=2))
    elif findings:
        for item in findings:
            print(f"FAIL: {item}", file=sys.stderr)
    else:
        print("OK: rust/cc-vello-pipe SPDX, Cargo.lock, and Example Studio neutrality verified")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
