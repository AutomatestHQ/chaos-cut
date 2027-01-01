# SPDX-License-Identifier: Apache-2.0
"""ChaosCut SkillEvaluator gate: nested loads, ZIP cap, bundle partitioning, audio/theme."""
from __future__ import annotations

from html.parser import HTMLParser
import math
from pathlib import Path
import posixpath
import re
import sys
from typing import Any, Sequence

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
_LEGACY_BLUE_HEX = bytes((0x00, 0x55, 0x96)).hex().upper()
LEGACY_BLUE = "#" + _LEGACY_BLUE_HEX

_LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}", re.ASCII)
_HEX_RE = re.compile(r"\A#?([0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})\Z", re.ASCII)


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _normalize_rel_path(raw: str) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"Expected string path, got {type(raw).__name__}")
    if "\x00" in raw:
        raise ValueError("Path contains NUL byte")
    stripped = raw.replace("\\", "/").strip()
    norm = posixpath.normpath(stripped)
    norm = norm.lstrip("/")
    while norm.startswith("./"):
        norm = norm[2:]
    if norm == ".." or norm.startswith("../"):
        raise ValueError(f"Archive path escapes root: {raw!r}")
    return "" if norm == "." else norm


def _is_skill_md(path: str) -> bool:
    return path == "SKILL.md" or path.endswith("/SKILL.md")


def _is_legacy_blue_color(raw: object) -> bool:
    if not isinstance(raw, str):
        return False
    m = _HEX_RE.fullmatch(raw.strip())
    if not m:
        return False
    digits = m.group(1).upper()
    if len(digits) == 8 and digits[6:8] == "00":
        return False
    return digits[:6] == _LEGACY_BLUE_HEX


class _UnwrappedLatinParser(HTMLParser):
    """Enforce balanced `<bdi dir="ltr">` with innermost effective `dir == "ltr"` for Latin text."""

    _VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        # Stack of (tag_name, explicit_dir_or_none)
        self._stack: list[tuple[str, str | None]] = []
        self.unwrapped_chunks: list[str] = []
        self.malformed_bdi: bool = False

    def _effective_in_ltr_bdi(self) -> bool:
        bdi_idx = -1
        for idx, (tag, _d) in enumerate(self._stack):
            if tag == "bdi":
                bdi_idx = idx
        if bdi_idx == -1:
            return False
        effective_dir: str | None = None
        for tag, d in self._stack[bdi_idx:]:
            if d is not None:
                effective_dir = d
            elif tag == "bdi":
                effective_dir = "auto"
        return effective_dir == "ltr"

    @staticmethod
    def _first_dir_attr(attrs: list[tuple[str, str | None]]) -> str | None:
        for k, v in attrs:
            if k.lower() == "dir":
                return (v or "").strip().lower()
        return None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._VOID_TAGS:
            return
        first_dir = self._first_dir_attr(attrs)
        if t == "bdi" or first_dir is not None:
            self._stack.append((t, first_dir))

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "bdi":
            for idx in range(len(self._stack) - 1, -1, -1):
                if self._stack[idx][0] == "bdi":
                    del self._stack[idx:]
                    return
            self.malformed_bdi = True
            return
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx][0] == t:
                if any(el[0] == "bdi" for el in self._stack[idx + 1 :]):
                    self.malformed_bdi = True
                del self._stack[idx:]
                return

    def handle_data(self, data: str) -> None:
        if not self._effective_in_ltr_bdi():
            self.unwrapped_chunks.append(data)


def _has_unwrapped_latin(caption_text: str) -> bool:
    if not isinstance(caption_text, str):
        raise ValueError("caption_text must be a string")
    parser = _UnwrappedLatinParser()
    parser.feed(caption_text)
    parser.close()
    if parser.malformed_bdi or any(tag == "bdi" for tag, _ in parser._stack):
        return True
    return any(_LATIN_WORD_RE.search(chunk) for chunk in parser.unwrapped_chunks)


def detect_nested_and_zip_overflow(paths: Sequence[str], *, max_zip: int = GEMINI_MAX_ZIP_ENTRIES) -> dict[str, Any]:
    """Flag root or directory SKILL.md nested double-loads and >88 ZIP entry overflow."""
    if isinstance(paths, (str, bytes)):
        raise ValueError("paths must be a sequence of path strings, not a bare string")
    if isinstance(max_zip, bool) or not isinstance(max_zip, int) or max_zip <= 0:
        raise ValueError("max_zip must be a positive integer")
    path_list = list(paths)
    normalized = [_normalize_rel_path(p) for p in path_list]
    skill_mds = sorted({p for p in normalized if _is_skill_md(p)})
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
        "zip_entries": len(path_list),
        "zip_overflow": len(path_list) > max_zip,
    }


def partition_copilot_bundles(skills: Sequence[str], max_per_bundle: int = COPILOT_MAX_SKILLS) -> list[list[str]]:
    """Partition >32-skill flat directories into <=32-skill domain bundles."""
    if isinstance(skills, (str, bytes)):
        raise ValueError("skills must be a sequence of skill names, not a bare string")
    if isinstance(max_per_bundle, bool) or not isinstance(max_per_bundle, int) or max_per_bundle <= 0:
        raise ValueError("max_per_bundle must be positive")
    ordered = sorted(skills)
    return [ordered[i : i + max_per_bundle] for i in range(0, len(ordered), max_per_bundle)]


def check_ref_size_limits(name: str, content: str) -> list[str]:
    """Flag >51.2 KB / 2,000-line OpenCode and >64 KB OpenClaw overflows."""
    size = len(content.encode("utf-8"))
    lines = len(content.splitlines())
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
    palette_hex: Sequence[str],
    lang: str = "arz",
) -> list[str]:
    """Validate arz/en <bdi dir=ltr>, house loudness LUFS/dBTP targets, and Caliber v2.1 palette."""
    if isinstance(palette_hex, (str, bytes)):
        raise ValueError("palette_hex must be a sequence of hex color strings, not a bare string")
    if not isinstance(caption_text, str):
        raise ValueError("caption_text must be a string")
    issues: list[str] = []
    primary_lang = re.split(r"[-_]", lang.strip().lower(), maxsplit=1)[0] if isinstance(lang, str) else ""
    if primary_lang == "arz" and _has_unwrapped_latin(caption_text):
        issues.append("MISSING_BDI_LTR_ISOLATION")
    if not _is_finite_number(lufs) or abs(float(lufs) - LUFS_TARGET) > LUFS_TOLERANCE:
        issues.append(f"LUFS_OUT_OF_RANGE:{lufs}")
    if not _is_finite_number(dbtp) or float(dbtp) > TP_MAX:
        issues.append(f"DBTP_TOO_HOT:{dbtp}")
    if any(_is_legacy_blue_color(c) for c in palette_hex):
        issues.append("LEGACY_BLUE_FORBIDDEN")
    return issues


# Canonical SKE-CUT-E1 contract aliases
audit_studio_skill_layout = detect_nested_and_zip_overflow
partition_copilot_domain_packs = partition_copilot_bundles
detect_ref_budget_truncation = check_ref_size_limits
audit_bilingual_and_loudness_contract = validate_studio_rules
