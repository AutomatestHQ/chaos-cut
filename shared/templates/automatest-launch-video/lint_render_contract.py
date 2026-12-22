#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Contract lints for 16:9 launch-video renderer components and scripts (#64):
  1. No hex colour literals (#RGB / #RRGGBB / #RRGGBBAA) in TSX/TS components.
  2. No literal frame-number timing constants in component cues/props (use seconds / useCue).
  3. No `minterpolate` filter anywhere in components or pipeline scripts.
  4. Required renderer-neutral contract symbols exported by contract.tsx.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REQUIRED_EXPORTS = (
    "DirectorLayout",
    "useCue",
    "ThemeProvider",
    "WorldSwitch",
    "Hit",
    "BrollClip",
    "NamePlate",
    "LowerThird",
    "EndCard16x9",
    "SafeZoneOverlay",
)

HEX_COLOR_RE = re.compile(r"['\"`]#[0-9a-fA-F]{3,8}['\"`]")
LITERAL_FRAME_RE = re.compile(
    r"\b(?:fromFrame|toFrame|startFrame|endFrame|durationInFrames)\s*[:=]\s*\{?\s*\d+\s*\}?"
    r"|\bframe\s*===\s*\d+"
)
MINTERPOLATE_RE = re.compile(r"\bminterpolate\b", re.I)


def lint_component_source(text: str, filename: str) -> list[str]:
    issues: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("*"):
            continue
        if HEX_COLOR_RE.search(line):
            issues.append(f"{filename}:{lineno}: hex colour literal forbidden (read THEME from brand-kit.json)")
        if LITERAL_FRAME_RE.search(line):
            issues.append(f"{filename}:{lineno}: literal frame number forbidden (derive times from useCue / words.json)")
        if MINTERPOLATE_RE.search(line):
            issues.append(f"{filename}:{lineno}: minterpolate is forbidden (use CFR frame duplication)")
    return issues


def lint_template_dir(template_dir: str | Path) -> dict[str, object]:
    root = Path(template_dir)
    issues: list[str] = []
    scenes_dir = root / "mc-launch" / "src" / "scenes"
    for tsx in sorted(scenes_dir.glob("*.tsx")) if scenes_dir.is_dir() else []:
        issues.extend(lint_component_source(tsx.read_text(encoding="utf-8"), tsx.name))

    for script in sorted(list(root.glob("*.py")) + list(root.glob("*.sh"))):
        if script.name == Path(__file__).name:
            continue
        txt = script.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(txt.splitlines(), 1):
            if MINTERPOLATE_RE.search(line):
                issues.append(f"{script.name}:{lineno}: minterpolate is forbidden")

    contract_tsx = scenes_dir / "contract.tsx"
    if not contract_tsx.is_file():
        issues.append("mc-launch/src/scenes/contract.tsx missing")
    else:
        ct = contract_tsx.read_text(encoding="utf-8")
        for sym in REQUIRED_EXPORTS:
            if not re.search(rf"\bexport\s+(?:function\*?|const|type|interface)\s+{re.escape(sym)}\b", ct):
                issues.append(f"contract.tsx missing required export '{sym}'")

    return {"ok": not issues, "issues": issues}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("template_dir", nargs="?", default=str(Path(__file__).resolve().parent))
    a = ap.parse_args(argv)
    res = lint_template_dir(a.template_dir)
    print(json.dumps(res, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
