# SPDX-License-Identifier: Apache-2.0
"""ChaosCut SkillEvaluator gate: nested loads, ZIP cap, bundle partitioning, audio/theme."""
from __future__ import annotations

import math
from pathlib import Path
import re
import sys
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import house_standards  # noqa: E402

COPILOT_MAX_SKILLS = 32
GEMINI_MAX_ZIP_ENTRIES = 88
OPENCODE_MAX_BYTES = 51200
OPENCODE_MAX_LINES = 2000
OPENCLAW_MAX_BYTES = 65536
LUFS_TARGET = float(house_standards.get("loudness.integrated_lufs"))
TP_MAX = float(house_standards.get("loudness.true_peak_max_dbtp"))
TARGET_LUFS = LUFS_TARGET
TARGET_DBTP = TP_MAX
LUFS_TOLERANCE = 0.5
LEGACY_BLUE = "#" + bytes((0x00, 0x55, 0x96)).hex().upper()

_BDI_LTR_SPAN_RE = re.compile(r'<bdi\s+dir="ltr"[^>]*>.*?</bdi>', re.IGNORECASE | re.DOTALL)
_LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")


def _normalize_rel_path(raw: str) -> str:
    norm = raw.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def _is_skill_md(path: str) -> bool:
    return path == "SKILL.md" or path.endswith("/SKILL.md")


def detect_nested_and_zip_overflow(paths: list[str], *, max_zip: int = GEMINI_MAX_ZIP_ENTRIES) -> dict[str, Any]:
    """Flag root or directory SKILL.md nested double-loads and >88 ZIP entry overflow."""
    if isinstance(max_zip, bool) or not isinstance(max_zip, int) or max_zip <= 0:
        raise ValueError("max_zip must be a positive integer")
    normalized = [_normalize_rel_path(p) for p in paths]
    skill_mds = sorted(p for p in normalized if _is_skill_md(p))
    nested: list[str] = []
    for p in skill_mds:
        parent = p.rsplit("/", 1)[0] + "/" if "/" in p else ""
        if parent:
            has_child = any(other != p and other.startswith(parent) for other in skill_mds)
        else:
            has_child = any(other != p for other in skill_mds)
        if has_child:
            nested.append(p)
    return {
        "skill_md_count": len(skill_mds),
        "nested_collisions": nested,
        "zip_entries": len(paths),
        "zip_overflow": len(paths) > max_zip,
    }


def partition_copilot_bundles(skills: list[str], max_per_bundle: int = COPILOT_MAX_SKILLS) -> list[list[str]]:
    """Partition >32-skill flat directories into <=32-skill domain bundles."""
    if isinstance(max_per_bundle, bool) or not isinstance(max_per_bundle, int) or max_per_bundle <= 0:
        raise ValueError("max_per_bundle must be positive")
    ordered = sorted(skills)
    return [ordered[i : i + max_per_bundle] for i in range(0, len(ordered), max_per_bundle)]


def check_ref_size_limits(name: str, content: str) -> list[str]:
    """Flag >51.2 KB / 2,000-line OpenCode and >64 KB OpenClaw overflows."""
    size = len(content.encode("utf-8"))
    lines = content.count("\n") + 1
    issues: list[str] = []
    if size > OPENCODE_MAX_BYTES:
        issues.append(f"OPENCODE_BYTES_OVER:{name}:{size}")
    if lines > OPENCODE_MAX_LINES:
        issues.append(f"OPENCODE_LINES_OVER:{name}:{lines}")
    if size > OPENCLAW_MAX_BYTES:
        issues.append(f"OPENCLAW_BYTES_OVER:{name}:{size}")
    return issues


def shared_fourgram_count(a: str, b: str) -> int:
    """Count shared unique 4-grams to catch skill duplication."""
    ta = re.findall(r"[a-z0-9_]+", a.lower())
    tb = re.findall(r"[a-z0-9_]+", b.lower())
    sa = {tuple(ta[i : i + 4]) for i in range(max(0, len(ta) - 3))}
    sb = {tuple(tb[i : i + 4]) for i in range(max(0, len(tb) - 3))}
    return len(sa & sb)


def validate_studio_rules(
    *,
    caption_text: str,
    lufs: float,
    dbtp: float,
    palette_hex: list[str],
    lang: str = "arz",
) -> list[str]:
    """Validate arz/en <bdi dir=ltr>, house loudness LUFS/dBTP targets, and Caliber v2.1 palette."""
    issues: list[str] = []
    if lang == "arz":
        unwrapped = _BDI_LTR_SPAN_RE.sub(" ", caption_text)
        if _LATIN_WORD_RE.search(unwrapped):
            issues.append("MISSING_BDI_LTR_ISOLATION")
    if isinstance(lufs, bool) or not isinstance(lufs, (int, float)) or not math.isfinite(float(lufs)):
        issues.append(f"LUFS_OUT_OF_RANGE:{lufs}")
    elif abs(float(lufs) - LUFS_TARGET) > LUFS_TOLERANCE:
        issues.append(f"LUFS_OUT_OF_RANGE:{lufs}")
    if isinstance(dbtp, bool) or not isinstance(dbtp, (int, float)) or not math.isfinite(float(dbtp)):
        issues.append(f"DBTP_TOO_HOT:{dbtp}")
    elif float(dbtp) > TP_MAX:
        issues.append(f"DBTP_TOO_HOT:{dbtp}")
    if any(isinstance(c, str) and c.strip().upper() == LEGACY_BLUE for c in palette_hex):
        issues.append("LEGACY_BLUE_FORBIDDEN")
    return issues


# Canonical SKE-CUT-E1 contract aliases
audit_studio_skill_layout = detect_nested_and_zip_overflow
partition_copilot_domain_packs = partition_copilot_bundles
detect_ref_budget_truncation = check_ref_size_limits
audit_bilingual_and_loudness_contract = validate_studio_rules
