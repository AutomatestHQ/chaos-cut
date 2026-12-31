#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Pure-stdlib supply-chain, SPDX, Cargo.lock, and OSS brand-neutrality gate for cc-vello-pipe."""
from __future__ import annotations

import argparse
import json
import os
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

_HEX_RE = re.compile(r"(?<![0-9A-Za-z])(#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?)(?![0-9A-Fa-f])")
_FORBIDDEN_BRAND_PATTERNS = (
    ("drive_folder_id", re.compile(r"drive_folder_id", re.I)),
    ("mohab", re.compile(r"\bmohab\b", re.I)),
    ("omg-onemoregame", re.compile(r"omg-onemoregame", re.I)),
    ("one more game", re.compile(r"one\s+more\s+game", re.I)),
    ("omg", re.compile(r"\bomg\b", re.I)),
    ("automatest", re.compile(r"\bautomatest\b", re.I)),
)


def _safe_contained_path(root: Path, rel: Path, label: str, findings: list[str]) -> Path | None:
    """Reject symlinks in any path component from root to target and enforce containment."""
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        findings.append(f"{label}: unsafe relative path {rel.as_posix()!r}")
        return None
    try:
        root_resolved = root.resolve()
    except OSError as exc:
        findings.append(f"{label}: failed to resolve root: {exc}")
        return None
    cur = root
    for part in rel.parts:
        if not part or part == ".":
            continue
        cur = cur / part
        if cur.is_symlink():
            findings.append(f"{label}: symlink forbidden at {cur.relative_to(root).as_posix()!r}")
            return None
    try:
        cur.resolve().relative_to(root_resolved)
    except (OSError, ValueError):
        findings.append(f"{label}: path escapes repository root")
        return None
    return cur


def _check_dependency_tables(cargo: dict[str, Any], findings: list[str]) -> None:
    for table_name in ("patch", "replace"):
        if table_name in cargo:
            findings.append(
                f"Cargo.toml [{table_name}] table is disallowed "
                "(cc-vello-pipe must stay pure std / zero overrides)"
            )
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


def _audit_cargo_toml(root: Path, findings: list[str]) -> str | None:
    rel = CRATE_REL / "Cargo.toml"
    label = rel.as_posix()
    toml_path = _safe_contained_path(root, rel, label, findings)
    if toml_path is None:
        return None
    if not toml_path.is_file():
        findings.append(f"{label}: missing")
        return None
    try:
        cargo = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        findings.append(f"{label}: parse error: {exc}")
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
    if "build" in pkg and pkg["build"] is not False:
        findings.append(
            f"Cargo.toml package.build={pkg['build']!r} is disallowed "
            "(build scripts forbidden for pure-std cc-vello-pipe)"
        )
    _check_dependency_tables(cargo, findings)
    return version


def _audit_cargo_lock(root: Path, expected_version: str | None, findings: list[str]) -> None:
    rel = CRATE_REL / "Cargo.lock"
    label = rel.as_posix()
    lock_path = _safe_contained_path(root, rel, label, findings)
    if lock_path is None:
        return
    if not lock_path.is_file():
        findings.append(f"{label}: missing (run cargo generate-lockfile)")
        return
    try:
        lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        findings.append(f"{label}: parse error: {exc}")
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
            if "dependencies" in entry:
                findings.append(
                    f"Cargo.lock: root crate {CRATE_NAME!r} must not declare dependencies field: "
                    f"{entry['dependencies']!r}"
                )
        elif pname not in ALLOWED_EXTERNAL_CRATES:
            findings.append(f"Cargo.lock: unexpected external crate {pname}@{pver}")

    if not matched_root:
        findings.append(f"Cargo.lock: missing root package entry {CRATE_NAME!r}")


def _scan_text_brand_and_hex(txt: str, label: str, findings: list[str]) -> None:
    for token, pat in _FORBIDDEN_BRAND_PATTERNS:
        if pat.search(txt):
            findings.append(f"{label}: contains non-neutral brand token {token!r}")
    for m in _HEX_RE.finditer(txt):
        hx = m.group(1)[:7].upper()
        if hx in BANNED_LEGACY_HEX:
            findings.append(f"{label}: banned legacy hex {hx}")


def _audit_rust_sources(root: Path, findings: list[str]) -> None:
    build_rs_rel = CRATE_REL / "build.rs"
    build_rs_label = build_rs_rel.as_posix()
    build_rs_path = _safe_contained_path(root, build_rs_rel, build_rs_label, findings)
    if build_rs_path is not None and build_rs_path.exists():
        findings.append(f"{build_rs_label}: build scripts are disallowed for pure-std cc-vello-pipe")

    src_rel = CRATE_REL / "src"
    src_label = src_rel.as_posix()
    src_dir = _safe_contained_path(root, src_rel, src_label, findings)
    if src_dir is None:
        return
    if not src_dir.is_dir():
        findings.append(f"{src_label}: missing directory")
        return

    found_rs = 0
    for dirpath, dirnames, filenames in os.walk(src_dir, followlinks=False):
        dir_p = Path(dirpath)
        dirnames.sort()
        filenames.sort()
        safe_dirs: list[str] = []
        for dname in dirnames:
            sub_rel = (dir_p / dname).relative_to(root)
            if _safe_contained_path(root, sub_rel, sub_rel.as_posix(), findings) is not None:
                safe_dirs.append(dname)
        dirnames[:] = safe_dirs

        for fname in filenames:
            if not fname.endswith(".rs"):
                continue
            rs_rel = (dir_p / fname).relative_to(root)
            rs_label = rs_rel.as_posix()
            rs_path = _safe_contained_path(root, rs_rel, rs_label, findings)
            if rs_path is None:
                continue
            found_rs += 1
            try:
                txt = rs_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                findings.append(f"{rs_label}: failed to read UTF-8 source: {exc}")
                continue
            _scan_text_brand_and_hex(txt, rs_label, findings)

    if found_rs == 0:
        findings.append(f"{src_label}: no Rust source files found")


def _audit_brand_neutrality(root: Path, findings: list[str]) -> None:
    brand_rel = Path("shared/brand/brand.json")
    label = brand_rel.as_posix()
    brand_path = _safe_contained_path(root, brand_rel, label, findings)
    if brand_path is None:
        return
    if not brand_path.is_file():
        findings.append(f"{label}: missing")
        return
    try:
        data = json.loads(brand_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        findings.append(f"{label}: invalid JSON: {exc}")
        return
    if not isinstance(data, dict):
        findings.append(f"{label}: root must be an object")
        return
    if data.get("brandName") != "Example Studio":
        findings.append(f"{label}: brandName={data.get('brandName')!r}, expected 'Example Studio'")
    if data.get("shortName") != "DEMO":
        findings.append(f"{label}: shortName={data.get('shortName')!r}, expected 'DEMO'")
    if data.get("handle") != "@example-studio":
        findings.append(f"{label}: handle={data.get('handle')!r}, expected '@example-studio'")

    # Mask only the documented env var literal AUTOMATEST_BRAIN_DIR inside _overlay_note.
    sanitized = dict(data)
    if isinstance(sanitized.get("_overlay_note"), str):
        sanitized["_overlay_note"] = sanitized["_overlay_note"].replace("AUTOMATEST_BRAIN_DIR", "")
    serialized = json.dumps(sanitized, ensure_ascii=False)
    _scan_text_brand_and_hex(serialized, label, findings)


def audit_rust_supply_chain(root: Path = REPO_ROOT) -> list[str]:
    findings: list[str] = []
    crate_dir = _safe_contained_path(root, CRATE_REL, CRATE_REL.as_posix(), findings)
    if crate_dir is None:
        return findings
    if not crate_dir.is_dir():
        return [f"{CRATE_REL.as_posix()}: missing directory"]
    expected_version = _audit_cargo_toml(root, findings)
    _audit_cargo_lock(root, expected_version, findings)
    _audit_rust_sources(root, findings)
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
