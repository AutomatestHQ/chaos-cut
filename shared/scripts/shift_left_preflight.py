#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fast shift-left consistency, conflict, and hygiene preflight (<2s, zero heavy deps).

Catches conflicts, banned/removed tool regressions, global tempfile.tempdir leaks,
host-specific lookup_skills syntax, stale CRF 19 / FilmCraft / Real-ESRGAN-on-face
recommendations, and house-standards / PREREQUISITES drift before long CI jobs run.
"""
from __future__ import annotations

import argparse
import ast
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tokenize

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import ffmpeg_safe  # noqa: E402

CRAFTING_APPS_RE = re.compile(r"\b(FilmCraft|LightCraft|EffectCraft|PhotoCraft)\b", re.I)
CRAFTING_DOC_ALLOW = {
    "references/house/revamp-quality-findings.md",
    "CHANGELOG.md",
    "cards/aspects/broll-licensing.md",
    "cards/aspects/colour-grading.md",
    "cards/aspects/lighting-capture.md",
    "cards/aspects/matting-cutout.md",
    "cards/aspects/post-light.md",
    "skills/video-retrospective/log/LESSONS_LOG.md",
    "references/house/engine-overview.md",
    "skills/brand-overlay-loader/SKILL.md",
}

REALESRGAN_FACE_RE = re.compile(
    r"(?:realesr-general-x4v3.{0,80}(?:38%|lower-face|pore)"
    r"|(?:38%|lower-face|pore).{0,80}realesr-general-x4v3"
    r"|38%.{0,60}Real-ESRGAN|Real-ESRGAN.{0,60}38%)",
    re.I,
)
CRF19_RE = re.compile(r"(?:--?crf[=\s]+19|\bCRF\s+19\b)", re.I)
CRF19_DOC_ALLOW = {
    "references/house/revamp-quality-findings.md",
    "references/house/agy-anime-lessons.md",
    "cards/aspects/encoding-delivery.md",
    "CHANGELOG.md",
    "skills/remotion-vertical-short/references/box-and-ffmpeg-facts.md",
    "skills/brand-overlay-loader/SKILL.md",
    "skills/video-retrospective/log/LESSONS_LOG.md",
    "skills/video-retrospective/log/METRICS_TREND.md",
}


def _git_ls_files(*patterns: str) -> list[Path]:
    out = subprocess.check_output(["git", "ls-files", *patterns], cwd=REPO_ROOT, text=True, timeout=30)
    return [REPO_ROOT / p for p in out.splitlines() if p.strip() and (REPO_ROOT / p).is_file()]


def audit_subprocess_timeouts_in_text(text: str, rel_path: str) -> list[str]:
    """Flag subprocess.run/check_output/check_call calls lacking non-None timeout= (unless real '# timeout-exempt: <reason>' comment)."""
    try:
        tree = ast.parse(text, filename=rel_path)
    except SyntaxError as exc:
        return [f"{rel_path}: SyntaxError during subprocess timeout audit: {exc}"]
    mod_aliases: set[str] = set()
    fn_aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "subprocess":
                    mod_aliases.add(alias.asname or "subprocess")
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess" and node.level == 0:
            for alias in node.names:
                if alias.name in ("run", "check_output", "check_call"):
                    fn_aliases.add(alias.asname or alias.name)
    exempt_lines: set[int] = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                m = re.search(r"#\s*timeout-exempt:\s*(\S+)", tok.string)
                if m:
                    exempt_lines.add(tok.start[0])
    except tokenize.TokenError:
        pass
    errs: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        call_name: str | None = None
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in mod_aliases
            and node.func.attr in ("run", "check_output", "check_call")
        ):
            call_name = f"subprocess.{node.func.attr}"
        elif isinstance(node.func, ast.Name) and node.func.id in fn_aliases:
            call_name = f"subprocess.{node.func.id}"
        if call_name is None:
            continue
        has_valid_timeout = any(
            kw.arg == "timeout" and not (isinstance(kw.value, ast.Constant) and kw.value.value is None)
            for kw in node.keywords
        )
        if has_valid_timeout:
            continue
        end_ln = node.end_lineno or node.lineno
        if any(ln in exempt_lines for ln in range(node.lineno, end_ln + 1)):
            continue
        errs.append(f"{rel_path}:{node.lineno}: {call_name}() missing non-None timeout=")
    return sorted(errs)


def run_preflight() -> list[str]:
    """Return list of human-readable shift-left error strings (empty = pass)."""
    errors: list[str] = []

    hs_path = REPO_ROOT / "shared/house-standards.json"
    try:
        hs = json.loads(hs_path.read_text(encoding="utf-8"))
        if int(hs["encode"]["final"]["crf"]) != 18:
            errors.append(f"house-standards encode.final.crf expected 18, got {hs['encode']['final']['crf']}")
    except Exception as exc:
        errors.append(f"house-standards.json invalid: {exc}")

    # 1. No global tempfile.tempdir mutations in tests/
    for p in _git_ls_files("tests/*.py"):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"^\s*tempfile\.tempdir\s*=", txt, re.M):
            errors.append(f"{p.relative_to(REPO_ROOT)}: mutates global tempfile.tempdir")

    # 2. No host-specific lookup_skills(...) syntax or duplicate Pixel sprite block in 16:9 training skill
    vp_name_matches: list[str] = []
    for p in _git_ls_files("SKILL.md", "skills/*/SKILL.md"):
        rel = p.relative_to(REPO_ROOT).as_posix()
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"^name:\s*video-producer\s*$", txt, re.M):
            vp_name_matches.append(rel)
        if "lookup_skills(" in txt:
            errors.append(f"{rel}: uses non-portable host-specific lookup_skills() syntax")
        if rel == "skills/brand-overlay-loader/SKILL.md" and "## Pixel presenter sprite" in txt:
            errors.append(f"{rel}: contains contradictory vertical Pixel presenter sprite block")
    if vp_name_matches != ["SKILL.md"]:
        errors.append(f"name: video-producer must resolve uniquely to SKILL.md, got {vp_name_matches}")

    # 2b. Portable root bundle stays lean (<= 90 files; pr20-* historical snapshots live under docs/archive/pr20/)
    pr20_house = list((REPO_ROOT / "references/house").glob("pr20-*"))
    if pr20_house:
        errors.append(f"references/house contains historical pr20-* snapshots: {[p.name for p in pr20_house]}")
    pe_path = REPO_ROOT / "shared/portable-export.json"
    if pe_path.is_file():
        pe = json.loads(pe_path.read_text(encoding="utf-8"))
        max_f = int(pe.get("max_files", 90))
        root_files: set[Path] = set()
        for inc in pe.get("root_includes", []):
            ip = REPO_ROOT / inc
            if ip.is_file():
                root_files.add(ip)
            elif ip.is_dir():
                root_files.update(f for f in ip.rglob("*") if f.is_file() and "__pycache__" not in f.parts)
        if len(root_files) > max_f:
            errors.append(f"portable root export exceeds {max_f} files ({len(root_files)})")

    # 3. No stale Crafting-App mentions, Real-ESRGAN on real faces, or CRF 19 recommendations in active docs/scripts
    for p in _git_ls_files(
        "AGENTS.md",
        "SKILL.md",
        "cards/*.md",
        "cards/**/*.md",
        "skills/*.md",
        "skills/**/*.md",
        "references/*.md",
        "references/**/*.md",
        "shared/scripts/*.py",
        "shared/scripts/*.sh",
    ):
        rel = p.relative_to(REPO_ROOT).as_posix()
        if rel.startswith("episodes/") or rel == "shared/scripts/shift_left_preflight.py":
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if rel not in CRAFTING_DOC_ALLOW and CRAFTING_APPS_RE.search(txt):
            errors.append(f"{rel}: references removed ArtCraft/Crafting Apps")
        if p.suffix == ".md" and rel not in CRF19_DOC_ALLOW and CRF19_RE.search(txt):
            errors.append(f"{rel}: stale CRF 19 literal (house encode.final.crf is 18)")
        if rel not in {"references/house/revamp-quality-findings.md", "CHANGELOG.md", "skills/video-retrospective/log/LESSONS_LOG.md"}:
            if REALESRGAN_FACE_RE.search(txt):
                errors.append(f"{rel}: recommends Real-ESRGAN 38% lower-face/pore blend on real faces")

    # 4. FFmpeg -loop 1 / -stream_loop -1 + multi-input filter safety lint
    for p in _git_ls_files(
        "skills/*.py", "skills/**/*.py", "skills/*.sh", "skills/**/*.sh",
        "shared/*.py", "shared/**/*.py", "shared/*.sh", "shared/**/*.sh",
        "scripts/*.py", "scripts/**/*.py", "scripts/*.sh", "scripts/**/*.sh",
    ):
        rel = p.relative_to(REPO_ROOT).as_posix()
        if rel in {"shared/scripts/shift_left_preflight.py", "shared/scripts/ffmpeg_safe.py"}:
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        kind = "py" if p.suffix == ".py" else "sh"
        errors.extend(ffmpeg_safe.audit_ffmpeg_loop_safety_in_text(txt, kind=kind, rel_path=rel))

    # 5. PREREQUISITES.md & AB policy check
    for cmd in (
        [sys.executable, str(REPO_ROOT / "scripts/setup/render_prereqs.py"), "--check"],
        [sys.executable, str(REPO_ROOT / "scripts/setup/check_ab_policy.py")],
    ):
        proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False, timeout=60)
        if proc.returncode != 0:
            errors.append(f"{Path(cmd[1]).name} failed: {(proc.stdout + proc.stderr).strip()}")

    # 6. docs/ARCHITECTURE.md Repository Layout lists cards/ and every tests/test_*.py file (mirrors test_round9)
    arch_path = REPO_ROOT / "docs/ARCHITECTURE.md"
    if not arch_path.is_file():
        errors.append("docs/ARCHITECTURE.md is missing")
    else:
        arch_txt = arch_path.read_text(encoding="utf-8")
        if "## Repository Layout" not in arch_txt:
            errors.append("docs/ARCHITECTURE.md missing '## Repository Layout' section")
        else:
            layout_parts = arch_txt.split("## Repository Layout", 1)[1].split("```", 2)
            if len(layout_parts) < 2:
                errors.append("docs/ARCHITECTURE.md '## Repository Layout' missing fenced code block")
            else:
                layout = layout_parts[1]
                for token in ("cards/", "aspects/", "media-types/"):
                    if token not in layout:
                        errors.append(f"docs/ARCHITECTURE.md Repository Layout missing {token!r}")
                listed = set(re.findall(r"(test_[A-Za-z0-9_]+\.py)", layout))
                actual = {p.name for p in (REPO_ROOT / "tests").glob("test_*.py")}
                missing_in_arch = sorted(actual - listed)
                extra_in_arch = sorted(listed - actual)
                if missing_in_arch:
                    errors.append(f"docs/ARCHITECTURE.md Repository Layout missing test files: {missing_in_arch}")
                if extra_in_arch:
                    errors.append(f"docs/ARCHITECTURE.md Repository Layout lists nonexistent test files: {extra_in_arch}")

    # 7. Every subprocess.run/check_output/check_call in scripts must pass timeout= (or '# timeout-exempt:')
    for p in _git_ls_files(
        "shared/scripts/*.py",
        "shared/scripts/**/*.py",
        "skills/*/scripts/*.py",
        "skills/*/scripts/**/*.py",
        "scripts/*.py",
        "scripts/**/*.py",
    ):
        rel = p.relative_to(REPO_ROOT).as_posix()
        txt = p.read_text(encoding="utf-8", errors="ignore")
        errors.extend(audit_subprocess_timeouts_in_text(txt, rel))

    # 8. Active docs ban U+2014 em-dashes and HTML mdash entities
    for p in _git_ls_files(
        "AGENTS.md",
        "README.md",
        "SKILL.md",
        "cards/*.md",
        "cards/**/*.md",
        "skills/*/SKILL.md",
    ):
        rel = p.relative_to(REPO_ROOT).as_posix()
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for idx, line in enumerate(txt.splitlines(), 1):
            if "\u2014" in line or "&mdash;" in line or "&#8212;" in line or "&#x2014;" in line:
                errors.append(f"{rel}:{idx}: contains banned U+2014 / HTML em-dash")

    # 9. Ban GPL eq= filter defaults in shared/scripts/ffmpeg_safe.py (use LGPL-2.1+ lutyuv)
    fs_path = REPO_ROOT / "shared/scripts/ffmpeg_safe.py"
    if fs_path.is_file():
        for idx, line in enumerate(fs_path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if "eq=" in line and not line.lstrip().startswith("#"):
                errors.append(f"shared/scripts/ffmpeg_safe.py:{idx}: contains banned GPL eq= filter")

    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut fast shift-left conflict & hygiene preflight.")
    ap.parse_args(argv)
    errs = run_preflight()
    if errs:
        for e in errs:
            print(f"FAIL: {e}", file=sys.stderr)
        return 1
    print("shift-left preflight: PASS (0 errors)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
