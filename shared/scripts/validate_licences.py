#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Validate licences, commercial triple-SPDX denylist, Remotion 5.0 hold, and cloud C2PA provenance."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HOLD_REMOTION_5_CODE = "HOLD_REMOTION_5_LICENSE_REVIEW"
STRICT_REMOTION_PIN_RE = re.compile(r"^v?[0-4]\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)$")
NPM_ALIAS_RE = re.compile(r"^npm:((?:@[^/\s]+/)?[^@\s]+)(?:@(.*))?$")

CLOUD_SOURCE_MARKERS = (
    "cloud",
    "lyria-4",
    "nano-banana-3",
    "omni-1.2-flash",
    "gemini",
    "3.8-flash-tts",
)

# Commercial triple-SPDX denylist (code + weights + backbone/transitive deps).
BANNED_COMMERCIAL_SPDX_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("fish-speech", re.compile(r"(?i)(?:^|[^a-z0-9])fish[-_ ]?speech(?:[-_a-z0-9.]*)"), "Fish Speech v1.0 revenue/hosted cap & S2-Pro research weights"),
    ("s2-pro", re.compile(r"(?i)(?:^|[^a-z0-9])s2[-_ ]?pro(?:$|[^a-z0-9])"), "Fish Speech S2-Pro non-commercial research weights"),
    ("audiocraft", re.compile(r"(?i)(?:^|[^a-z0-9])audiocraft(?:[-_a-z0-9.]*)"), "CC-BY-NC-4.0 weights"),
    ("musicgen", re.compile(r"(?i)(?:^|[^a-z0-9])musicgen(?:[-_a-z0-9.]*)"), "CC-BY-NC-4.0 weights"),
    ("@revideo/*", re.compile(r"(?i)@revideo/[a-z0-9._-]+"), "telemetry / GPL binary / unstable rewind traps"),
    ("@ffmpeg-installer/*", re.compile(r"(?i)@ffmpeg-installer/[a-z0-9._-]+"), "bundles GPL-3.0 static binary"),
    ("@ffprobe-installer/*", re.compile(r"(?i)@ffprobe-installer/[a-z0-9._-]+"), "bundles GPL-3.0 static binary"),
    ("@theatre/studio", re.compile(r"(?i)@theatre/studio(?:$|[^a-z0-9._-])"), "AGPL-3.0-only"),
    ("@theatre/browser-bundles", re.compile(r"(?i)@theatre/browser-bundles(?:$|[^a-z0-9._-])"), "mixed/unverified licence bundle"),
    ("theatric", re.compile(r"(?i)(?:^|[^a-z0-9])theatric(?:$|[^a-z0-9])"), "transitive AGPL-3.0 @theatre/studio runtime dep"),
    ("pedalboard", re.compile(r"(?i)(?:^|[^a-z0-9])pedalboard(?:$|[^a-z0-9])"), "GPL-3.0"),
    ("kokoro", re.compile(r"(?i)(?:^|[^a-z0-9])kokoro(?:[-_ ]?82m)?(?:$|[^a-z0-9])"), "transitive GPL-3.0 espeak-ng G2P + no Arabic"),
    ("espeak-ng", re.compile(r"(?i)(?:^|[^a-z0-9])espeak[-_ ]?ng(?:$|[^a-z0-9])"), "GPL-3.0"),
    ("f5-tts", re.compile(r"(?i)(?:^|[^a-z0-9])f5[-_ ]?tts(?:$|[^a-z0-9])"), "CC-BY-NC Emilia weights"),
    ("ben3", re.compile(r"(?i)(?:^|[^a-z0-9])ben[-_ ]?3(?:$|[^a-z0-9])"), "bundles Meta custom DINOv3 License backbone"),
    ("dinov3", re.compile(r"(?i)(?:^|[^a-z0-9])dino[-_ ]?v3(?:$|[^a-z0-9])"), "Meta custom DINO License (non-Apache flow-down)"),
    ("trellis", re.compile(r"(?i)(?:^|[^a-z0-9_])(?:microsoft/)?trellis(?:[-_.]?(?:2|v\d+|3d|large|base))?(?:$|[^a-z0-9_])"), "Inria/NVIDIA NC CUDA deps + >16 GB VRAM"),
    ("instantmesh", re.compile(r"(?i)(?:^|[^a-z0-9])instant[-_ ]?mesh(?:$|[^a-z0-9])"), "NVIDIA FlexiCubes NC + >10 GB VRAM"),
    ("hunyuan3d", re.compile(r"(?i)(?:^|[^a-z0-9])hunyuan[-_ ]?3d(?:[-_a-z0-9.]*)"), "regional licence exclusions + ~16 GB VRAM"),
    ("lygia", re.compile(r"(?i)(?:^|[^a-z0-9])lygia(?:$|[^a-z0-9])"), "Prosperity 3.0.0 non-OSI licence"),
    ("wan2.2", re.compile(r"(?i)(?:^|[^a-z0-9])wan[-_ ]?2[._-]2(?:[-_a-z0-9.]*)"), "24-80 GB datacenter VRAM"),
)

BANNED_SPDX_LICENCE_RE = re.compile(
    r"(?i)(?<!without\s)(?<!not\s)(?<!no\s)(?<!zero\s)"
    r"\b(?:agpl[-_ ]?3(?:\.0)?(?:-[a-z]+)?|agplv3|gpl[-_ ]?3(?:\.0)?(?:-[a-z]+)?|gplv3"
    r"|cc[\s_-]*by[\s_-]*nc(?:-[a-z0-9.]+)*|prosperity(?:\s+3\.0\.0)?"
    r"|dinov3\s+license|dino\s+license|non[- ]commercial|research[- ]only|fish[- ]audio[- ]research[- ]cap)\b"
)


def _is_cloud_asset(asset: dict) -> bool:
    blob = " ".join(
        str(asset.get(key, "")).lower()
        for key in ("source", "generator", "kind", "provenance", "model")
    )
    return any(marker in blob for marker in CLOUD_SOURCE_MARKERS) or asset.get("cloud_generated") is True


def _norm_pkg_selector(pkg_name: str) -> str:
    raw = str(pkg_name).strip()
    leaf = raw.split(">")[-1].split("/")[-1] if "/" in raw and not raw.startswith("@") else raw.split(">")[-1]
    if leaf.startswith("@"):
        m = re.match(r"^(@[^/\s]+/[^@\s]+)(?:@.*)?$", leaf)
        return m.group(1) if m else leaf
    return re.split(r"@", leaf, maxsplit=1)[0]


def check_remotion_spec(pkg_name: str, version_spec: str) -> list[str]:
    """Fail closed with HOLD_REMOTION_5_LICENSE_REVIEW for Remotion >=5.0.0, loose ranges, or npm:/git aliases."""
    spec = str(version_spec or "").strip()
    alias = NPM_ALIAS_RE.match(spec)
    target_pkg = alias.group(1).strip() if alias else _norm_pkg_selector(pkg_name)
    target_spec = (alias.group(2) or "").strip() if alias else spec
    sel_pkg = _norm_pkg_selector(pkg_name)
    is_remotion = (
        target_pkg == "remotion"
        or target_pkg.startswith("@remotion/")
        or sel_pkg == "remotion"
        or sel_pkg.startswith("@remotion/")
        or pkg_name == "remotion"
        or pkg_name.startswith("@remotion/")
    )
    if not is_remotion:
        return []
    if not STRICT_REMOTION_PIN_RE.fullmatch(target_spec):
        return [f"{HOLD_REMOTION_5_CODE}: {pkg_name}@{spec!r} must be an exact X.Y.Z pin strictly <5.0.0"]
    return []


def check_banned_token(text: str, label: str = "asset") -> list[str]:
    """Return violations for any commercial triple-SPDX denylisted dependency/model name."""
    problems: list[str] = []
    for name, pat, reason in BANNED_COMMERCIAL_SPDX_PATTERNS:
        if pat.search(text):
            problems.append(f"banned commercial dependency/model {name!r} in {label}: {reason}")
    return problems


def _scan_dep_map(deps: object, label: str) -> list[str]:
    if not isinstance(deps, dict):
        return []
    problems: list[str] = []
    for pkg, ver in deps.items():
        if isinstance(ver, dict):
            problems.extend(_scan_dep_map(ver, f"{label}.{pkg}"))
            continue
        pkg_s = str(pkg)
        ver_s = str(ver)
        problems.extend(check_remotion_spec(pkg_s, ver_s))
        problems.extend(check_banned_token(f"{pkg_s} {ver_s}", label=label))
    return problems


def check_package_json_licences(package_json: Path) -> list[str]:
    """Validate Remotion pins and denylisted npm dependencies in a package.json (incl. overrides/resolutions)."""
    if not package_json.is_file():
        return []
    try:
        doc = json.loads(package_json.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"unreadable package.json {package_json}: {exc}"]
    if not isinstance(doc, dict):
        return [f"invalid package.json object: {package_json}"]
    problems: list[str] = []
    for section in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies", "overrides", "resolutions"):
        problems.extend(_scan_dep_map(doc.get(section), f"{package_json.name}:{section}"))
    return problems


def check_asset(root: Path, asset: dict) -> list[str]:
    problems: list[str] = []
    ident_blob = " ".join(
        str(asset.get(k, ""))
        for k in ("id", "file", "source", "generator", "model", "package", "name", "backbone", "url", "repo", "provenance", "notes")
    )
    problems.extend(check_banned_token(ident_blob, label=str(asset.get("id") or asset.get("file") or "asset")))
    lic_blob = " ".join(
        str(asset.get(k, ""))
        for k in ("licence", "license", "code_licence", "weights_licence", "backbone_licence", "dataset_provenance")
    )
    m = BANNED_SPDX_LICENCE_RE.search(lic_blob)
    if m:
        problems.append(f"banned SPDX token {m.group(0)!r} in asset {asset.get('file') or asset.get('id')}")
    if not _is_cloud_asset(asset):
        return problems
    provenance = root / str(asset.get("provenance_md") or "PROVENANCE.md")
    original = asset.get("original_file") or asset.get("c2pa_original")
    if not provenance.is_file():
        problems.append(f"missing {provenance.name} for cloud asset {asset.get('file') or asset.get('id')}")
    if not original:
        problems.append("cloud asset must keep the untouched original C2PA ingredient path")
        return problems
    original_path = root / str(original)
    if not original_path.is_file():
        problems.append(f"missing original C2PA ingredient {original}")
        return problems
    blob = original_path.read_bytes()
    if b"c2pa" not in blob and b"jumb" not in blob:
        problems.append(f"original ingredient {original} has no C2PA/JUMBF manifest")
    return problems


def validate_pack(root: Path, assets: list[dict] | None = None) -> list[str]:
    root = Path(root)
    if assets is None:
        manifest = root / "licences.json"
        if manifest.is_file():
            data = json.loads(manifest.read_text(encoding="utf-8"))
            assets = data.get("assets") if isinstance(data, dict) else data
        else:
            assets = []
    problems: list[str] = []
    for asset in assets or []:
        if isinstance(asset, dict):
            problems.extend(check_asset(root, asset))
    for pkg_rel in (
        "package.json",
        "remotion/package.json",
        "web/studio-muxer/package.json",
        "skills/remotion-vertical-short/templates/package.json",
    ):
        problems.extend(check_package_json_licences(root / pkg_rel))
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root")
    ap.add_argument("--assets-json")
    args = ap.parse_args(argv)
    assets = None
    if args.assets_json:
        assets = json.loads(Path(args.assets_json).read_text(encoding="utf-8"))
        if isinstance(assets, dict):
            assets = assets.get("assets") or []
    problems = validate_pack(Path(args.root), assets)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    print("licence provenance PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
