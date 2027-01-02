#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Consolidate and export ChaosCut (by Automatest) skills into portable, MIME-safe multi-file bundles.

Fixes Issue #85 (VP-SKILL-01..VP-SKILL-06):
- Consolidates 80+ modular skills into cohesive multi-file bundles (<= 80 files each)
  so cross-host imports stay well under strict 100-skill host quotas.
- Deduplicates root SKILL.md vs skills/video-producer/SKILL.md and skips the 7-line
  ai-video-restore-relight redirect stub.
- Strips __pycache__ / *.pyc and remaps disallowed portable ZIP extensions
  (.mjs -> .js, .ts -> .ts.txt, .tsx -> .tsx.txt, .patch/.service/.conf/.default/
  .sudoers/.jsonl -> *.txt, extensionless -> .sh/.py/.txt).
- Copies referenced repo assets (cards/, references/, shared/, etc.) into each
  bundle's bundled/ directory and rewrites Markdown links so zero ../ links escape.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import posixpath
import re
import shutil
import stat
import sys
import zipfile
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
MAX_FILES_PER_BUNDLE = 80
ROOT_PORTABLE_MAX_FILES = 90
FIXED_ZIP_DATE_TIME = (2026, 1, 1, 0, 0, 0)
DETERMINISTIC_ZIP_DATE_TIME = FIXED_ZIP_DATE_TIME
FIXED_ZIP_EXTERNAL_ATTR = 0o644 << 16
CANONICAL_HOOK_INTEGRATED_HOSTS = (
    "claude",
    "codex",
    "grok",
    "gemini",
    "copilot",
    "cursor",
    "opencode",
    "antigravity",
)
CANONICAL_BOT_PASTE_HOSTS = ("grok-bot", "openbot")
CANONICAL_CHAOSENGINE_HOSTS = CANONICAL_HOOK_INTEGRATED_HOSTS + CANONICAL_BOT_PASTE_HOSTS
AN_RETRO_RE = re.compile(r"\ban\s+retro\b", re.IGNORECASE)
EXCLUDED_SKILL_DIRS = {"ai-video-restore-relight"}
DISALLOWED_PORTABLE_EXTS = {
    ".mjs", ".ts", ".tsx", ".patch", ".service", ".conf", ".default", ".sudoers", ".jsonl",
}
SKIP_NAMES = {".DS_Store", "Thumbs.db"}
LEGACY_HUB_SUPERSESSION: dict[str, list[str]] = {
    "vp-remotion-captions-and-qa": [
        "vp-remotion-core",
        "vp-captions-and-openers",
        "vp-qa-gates",
    ],
    "vp-workstation-hardware-audio-and-tts": [
        "vp-workstation-hardware",
        "vp-audio-bgm-and-sfx",
        "vp-voice-tts-and-dubbing",
    ],
}

# Deterministic, exhaustive bundle mapping covering every skills/*/SKILL.md (excluding EXCLUDED_SKILL_DIRS).
BUNDLE_SPECS: list[dict[str, object]] = [
    {
        "name": "video-producer",
        "kind": "root",
        "description": (
            "Top-level ChaosCut (by Automatest) v4.0.0 router, media cards, aspect cards, "
            "house standards, and shared architecture references."
        ),
        "skills": [],
    },
    {
        "name": "shorts-producer",
        "kind": "single",
        "skills": ["shorts-producer"],
    },
    {
        "name": "vp-anime-avatar-suite",
        "kind": "group",
        "description": (
            "Use when building, upscaling, layer-splitting, mouth-drawing, timing, "
            "or rendering 60 fps drawn-mouth anime presenter avatars (no neural lip-sync)."
        ),
        "skills": [
            "anime-art-upscale-x4",
            "anime-character-package",
            "anime-drawn-mouth-set",
            "anime-motion-expression-timeline",
            "anime-portrait-layer-split",
            "anime-portrait-talking-rig",
            "anime-viseme-timing",
        ],
    },
    {
        "name": "vp-digital-twin-and-avatars",
        "kind": "group",
        "description": (
            "Use when evaluating, accepting, or building realistic digital twins, "
            "photoreal stills, pixel companions, or rejecting neural mouth-repaint tools."
        ),
        "skills": [
            "avatar-hyperframes-character-eval",
            "avatar-likeness-voice-acceptance",
            "avatar-pixel-companion",
            "avatar-realistic-digital-twin",
            "avatar-realistic-heygen-free-tier",
            "avatar-realistic-musetalk-rejected",
            "avatar-realistic-synthetic-still",
        ],
    },
    {
        "name": "vp-voice-tts-and-dubbing",
        "kind": "group",
        "description": (
            "Use when scripting in the owner's voice, running English Chatterbox Nano cloning, "
            "meaning-first dub localization, LoRA training, or blind A/B voice selection."
        ),
        "skills": [
            "expressive-voice-recording-script",
            "meaning-first-dub-localization",
            "tts-best-of-n-take-selection",
            "tts-blind-ab-test",
            "tts-voice-clone-ab-tuning",
            "voice-clone-lora-training",
        ],
    },
    {
        "name": "vp-audio-bgm-and-sfx",
        "kind": "group",
        "description": (
            "Use when generating retro/Zen BGM or SFX, cleaning voice, trimming speech, "
            "ducking music under vocals, or mastering to house loudness."
        ),
        "skills": [
            "bgm-vocal-pocket-mix",
            "earshot-sfx",
            "loudness-mastering",
            "retro-bgm-sfx",
            "retro-sfx-synth",
            "speech-trim",
            "voice-cleanup-loudness",
        ],
    },
    {
        "name": "vp-presenter-capture-and-grade",
        "kind": "group",
        "description": (
            "Use when planning capture, conforming A-roll edits, denoising, grading, "
            "or restoring presenter plates."
        ),
        "skills": [
            "aroll-edit-conform",
            "capture-brief-presenter",
            "cloud-failover-av-remaster",
            "colour-grade-node-chain",
            "presenter-dereverb-shift-right",
            "presenter-plate-cleanup",
            "selfie-cam-restore",
            "temporal-denoise",
        ],
    },
    {
        "name": "vp-presenter-matting-and-framing",
        "kind": "group",
        "description": (
            "Use when matting presenter backgrounds, temporal-smoothing alpha edges, "
            "or framing vertical presenter shots."
        ),
        "skills": [
            "matte-temporal-smoothing",
            "presenter-framing-vertical",
            "presenter-matting",
            "video-matting-flicker-free",
        ],
    },
    {
        "name": "vp-remotion-core",
        "kind": "group",
        "description": (
            "Use when building Remotion vertical Shorts, animated title openers, "
            "or pixel transformation intros."
        ),
        "skills": [
            "motion-title-openers",
            "pixel-transform-intro",
            "remotion-vertical-short",
        ],
    },
    {
        "name": "vp-motion-and-camera",
        "kind": "group",
        "description": (
            "Use when adding camera moves, motion beats, or SFX transitions "
            "to vertical Shorts and launch videos."
        ),
        "skills": [
            "camera-moves",
            "motion-graphics-beats",
            "motion-sfx-transitions",
        ],
    },
    {
        "name": "vp-captions-and-openers",
        "kind": "group",
        "description": (
            "Use when transcribing Arabic/English speech, syncing RTL word captions, "
            "cutting retention edits, or building cold opens, freeze endings, and end cards."
        ),
        "skills": [
            "end-card-stinger",
            "short-cold-open",
            "short-ending-freeze",
            "shorts-retention-editing",
            "subtitle-asr-draft",
            "transcription",
            "word-captions-arabic-english",
        ],
    },
    {
        "name": "vp-launch-and-rights",
        "kind": "group",
        "description": (
            "Use when preparing a machine, building 16:9 launch videos, ambient backgrounds, "
            "documentary B-roll, brand kits, ingest checks, or provenance logs."
        ),
        "skills": [
            "ai-generated-asset-provenance",
            "ambient-background-package",
            "asset-licences-log",
            "brand-kit-manifest",
            "brand-overlay-loader",
            "brand-video-pipeline",
            "environment-preparation",
            "episode-pack-contract",
            "broll-fair-use-sourcing",
            "no-source-documentary-broll",
            "source-ingest",
        ],
    },
    {
        "name": "vp-workstation-hardware",
        "kind": "group",
        "description": (
            "Use when scheduling GPU or heavy CPU jobs via gpusched, guarding workstation "
            "VRAM/thermals, controlling fans, or managing llama-coder coexistence."
        ),
        "skills": [
            "gpu-job-on-shared-workstation",
            "gpu-watch",
            "workstation-fan-control",
            "workstation-gpu-session",
        ],
    },
    {
        "name": "vp-qa-gates",
        "kind": "group",
        "description": (
            "Use when running video QA gates, iterative production loops, "
            "external review triage, or post-video retrospectives."
        ),
        "skills": [
            "external-review-triage",
            "iterative-production-loop",
            "video-qa-gate",
            "video-retrospective",
        ],
    },
    {
        "name": "vp-publish-and-delivery",
        "kind": "group",
        "description": (
            "Use when running publish-gate, metadata preflight, thumbnail checks, "
            "or private Drive delivery for finished videos."
        ),
        "skills": [
            "publish-gate",
            "publish-metadata-preflight",
            "thumbnails",
            "video-delivery-drive-and-publish",
        ],
    },
]

MD_LINK_RE = re.compile(r"(!?\[[^\]]*\])\(([^)#\n]+?)(#[^)\n]*)?\)")


def compute_file_sha256(path: Path) -> str:
    """Return lowercase SHA-256 hex digest for a single file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_symlink_in_path(raw_path: Path) -> Path | None:
    """Return the first symlink component in raw_path or any ancestor (without resolving symlinks)."""
    darwin_sys_links = {"/tmp", "/var", "/etc"} if sys.platform == "darwin" else set()
    abs_candidate = raw_path if raw_path.is_absolute() else (Path.cwd() / raw_path)
    cur = Path(abs_candidate.anchor)
    for part in abs_candidate.parts[1:]:
        cur = cur / part
        if str(cur) in darwin_sys_links:
            continue
        if os.path.islink(cur):
            return cur
    return None


def _is_pos_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def _iter_bundle_files_no_symlinks(bundle_dir: Path) -> list[Path]:
    """Return sorted regular files under bundle_dir, rejecting any symlink file or directory."""
    if bundle_dir.is_symlink():
        raise ValueError(f"{bundle_dir.name}: symlink bundle directory rejected")
    if not bundle_dir.is_dir():
        raise ValueError(f"{bundle_dir.name}: bundle path is not a directory")
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(bundle_dir, topdown=True, followlinks=False):
        dirnames.sort()
        filenames.sort()
        dp = Path(dirpath)
        for d in dirnames:
            cand = dp / d
            st = os.lstat(cand)
            if stat.S_ISLNK(st.st_mode):
                raise ValueError(
                    f"{bundle_dir.name}: symlink directory rejected: {cand.relative_to(bundle_dir).as_posix()}"
                )
        for fn in filenames:
            cand = dp / fn
            st = os.lstat(cand)
            if stat.S_ISLNK(st.st_mode):
                raise ValueError(
                    f"{bundle_dir.name}: symlink file rejected: {cand.relative_to(bundle_dir).as_posix()}"
                )
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(
                    f"{bundle_dir.name}: non-regular file rejected: {cand.relative_to(bundle_dir).as_posix()}"
                )
            files.append(cand)
    return sorted(files, key=lambda p: p.relative_to(bundle_dir).as_posix())


def _load_portable_export_limits(repo_root: Path = REPO_ROOT) -> tuple[str, int, int]:
    """Load (root_bundle, root_max_files, per_bundle_max_files) from shared/portable-export.json."""
    root_bundle = "video-producer"
    root_max = ROOT_PORTABLE_MAX_FILES
    per_max = MAX_FILES_PER_BUNDLE
    config_path = repo_root / "shared" / "portable-export.json"
    if config_path.is_file() and not config_path.is_symlink():
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            loaded = None
        if isinstance(loaded, dict):
            if loaded.get("root_bundle"):
                root_bundle = str(loaded["root_bundle"])
            if isinstance(loaded.get("max_files"), int) and not isinstance(loaded.get("max_files"), bool) and loaded["max_files"] > 0:
                root_max = int(loaded["max_files"])
            if (
                isinstance(loaded.get("per_bundle_max_files"), int)
                and not isinstance(loaded.get("per_bundle_max_files"), bool)
                and loaded["per_bundle_max_files"] > 0
            ):
                per_max = int(loaded["per_bundle_max_files"])
    return root_bundle, root_max, per_max


def _is_unsafe_zip_member(name: str) -> str | None:
    """Return reason string if a ZIP member name is unsafe (Zip-Slip / non-normalized), else None."""
    if not name:
        return "empty member name"
    if "\x00" in name:
        return "contains NUL byte"
    if "\\" in name:
        return "contains backslash"
    if name.startswith("/"):
        return "absolute path"
    if re.match(r"^[A-Za-z]:", name):
        return "drive-prefixed path"
    if ".." in name.split("/"):
        return "parent traversal segment '..'"
    if posixpath.normpath(name) != name:
        return "non-normalized path"
    return None


def _verify_zip_against_bundle(
    bdir: Path,
    zip_path: Path,
    disk_files: list[Path],
) -> tuple[str | None, list[str]]:
    """Verify ZIP archive integrity, Zip-Slip/symlink safety, deterministic metadata, and byte/SHA-256 parity."""
    errs: list[str] = []
    if zip_path.is_symlink():
        return None, [f"{bdir.name}.zip: symlink archive rejected"]
    try:
        z_sha = compute_file_sha256(zip_path)
    except Exception as exc:
        return None, [f"{bdir.name}.zip: unreadable archive: {exc}"]

    disk_map = {f.relative_to(bdir).as_posix(): f for f in disk_files}
    zip_members: set[str] = set()
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            bad_member = zf.testzip()
            if bad_member is not None:
                errs.append(f"{bdir.name}.zip: corrupt member {bad_member}")
            for info in zf.infolist():
                mname = info.filename
                unsafe_reason = _is_unsafe_zip_member(mname)
                if unsafe_reason is not None:
                    errs.append(f"{bdir.name}.zip: unsafe member {mname!r} ({unsafe_reason})")
                    continue
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    errs.append(f"{bdir.name}.zip: symlink member rejected: {mname}")
                    continue
                if info.is_dir():
                    errs.append(f"{bdir.name}.zip: unexpected directory entry: {mname}")
                    continue
                if mname in zip_members:
                    errs.append(f"{bdir.name}.zip: duplicate member: {mname}")
                    continue
                zip_members.add(mname)
                if info.date_time != DETERMINISTIC_ZIP_DATE_TIME:
                    errs.append(
                        f"{bdir.name}.zip: non-deterministic timestamp for {mname}: "
                        f"{info.date_time} != {DETERMINISTIC_ZIP_DATE_TIME}"
                    )
                if (mode & 0o777) != 0o644:
                    errs.append(
                        f"{bdir.name}.zip: non-deterministic permissions for {mname}: "
                        f"{oct(mode & 0o777)} != 0o644"
                    )
                disk_file = disk_map.get(mname)
                if disk_file is not None:
                    disk_size = disk_file.stat().st_size
                    if info.file_size != disk_size:
                        errs.append(
                            f"{bdir.name}.zip: size mismatch for {mname}: zip={info.file_size} != disk={disk_size}"
                        )
                        continue
                    zip_h = hashlib.sha256()
                    total_read = 0
                    exceeded = False
                    with zf.open(info, "r") as zfh:
                        while True:
                            chunk = zfh.read(65536)
                            if not chunk:
                                break
                            total_read += len(chunk)
                            if total_read > disk_size:
                                exceeded = True
                                break
                            zip_h.update(chunk)
                    if exceeded or total_read != disk_size:
                        errs.append(
                            f"{bdir.name}.zip: content length mismatch for {mname} "
                            f"(stream aborted at {total_read} bytes, expected {disk_size})"
                        )
                        continue
                    disk_m_sha = compute_file_sha256(disk_file)
                    if zip_h.hexdigest() != disk_m_sha:
                        errs.append(
                            f"{bdir.name}.zip: content/SHA-256 mismatch for {mname}"
                        )
    except Exception as exc:
        errs.append(f"{bdir.name}.zip: invalid archive: {exc}")
        return z_sha, errs

    missing_in_zip = sorted(set(disk_map.keys()) - zip_members)
    extra_in_zip = sorted(zip_members - set(disk_map.keys()))
    if missing_in_zip:
        errs.append(f"{bdir.name}.zip: missing member(s) vs bundle dir: {missing_in_zip}")
    if extra_in_zip:
        errs.append(f"{bdir.name}.zip: extra member(s) not in bundle dir: {extra_in_zip}")
    return z_sha, errs


def compute_bundle_sha256(bundle_dir: Path) -> str:
    """Compute deterministic tree SHA-256 across sorted bundle files."""
    h = hashlib.sha256()
    files = _iter_bundle_files_no_symlinks(bundle_dir)
    for f in files:
        rel_posix = f.relative_to(bundle_dir).as_posix()
        data = f.read_bytes()
        h.update(rel_posix.encode("utf-8"))
        h.update(b"\0")
        h.update(str(len(data)).encode("ascii"))
        h.update(b"\0")
        h.update(data)
    return h.hexdigest()


def compute_export_sha256(bundle_reports: list[dict[str, object]]) -> str:
    """Compute aggregate deterministic SHA-256 across all exported bundles."""
    h = hashlib.sha256()
    for b in sorted(bundle_reports, key=lambda item: str(item["name"])):
        line = f"{b['name']}\0{b.get('sha256') or ''}\0{b.get('zip_sha256') or ''}\n"
        h.update(line.encode("utf-8"))
    return h.hexdigest()


def _load_l1_budget_module(repo_root: Path):
    mod_path = repo_root / "scripts" / "ci" / "check_l1_skill_budget.py"
    if not mod_path.is_file():
        raise FileNotFoundError(f"Missing L1 budget checker: {mod_path}")
    spec = importlib.util.spec_from_file_location("check_l1_skill_budget", mod_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load module spec: {mod_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _parse_frontmatter(md_text: str) -> tuple[dict, str]:
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", md_text, re.S)
    if not m:
        raise ValueError("Missing YAML frontmatter")
    data = yaml.safe_load(m.group(1))
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("name"), str)
        or not data["name"].strip()
        or not isinstance(data.get("description"), str)
        or not data["description"].strip()
    ):
        raise ValueError("Frontmatter must define non-empty 'name' and 'description'")
    return data, m.group(2)


def _remap_filename(src: Path, target: str) -> str:
    """Return exported relative filename (same relative parent, MIME-safe portable name)."""
    if target != "portable":
        return src.name
    suf = src.suffix
    if suf == ".mjs":
        return f"{src.stem}.js"
    if suf in {".ts", ".tsx", ".patch", ".service", ".conf", ".default", ".sudoers", ".jsonl"}:
        return f"{src.name}.txt"
    if suf == "" and src.name not in {"LICENSE", "README"}:
        first_line = src.read_text(encoding="utf-8", errors="ignore").splitlines()[:1]
        shebang = first_line[0] if first_line else ""
        if shebang.startswith("#!") and ("sh" in shebang):
            return f"{src.name}.sh"
        if shebang.startswith("#!") and ("python" in shebang):
            return f"{src.name}.py"
        return f"{src.name}.txt"
    return src.name


def _copy_filtered_tree(
    src_root: Path,
    dst_root: Path,
    bundle_dir: Path,
    repo_root: Path,
    target: str,
    copied_map: dict[Path, Path],
    renames: list[tuple[str, str]],
) -> None:
    """Copy a skill or asset tree skipping __pycache__/.pyc and applying MIME-safe renames."""
    for src in sorted(src_root.rglob("*")):
        if not src.is_file():
            continue
        if "__pycache__" in src.parts or src.suffix == ".pyc" or src.name in SKIP_NAMES:
            continue
        rel = src.relative_to(src_root)
        new_name = _remap_filename(src, target)
        dst = dst_root / rel.parent / new_name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied_map[src.resolve()] = dst
        if new_name != src.name:
            renames.append((src.relative_to(repo_root).as_posix(), dst.relative_to(bundle_dir).as_posix()))


def _resolve_repo_target(src_repo_file: Path, href: str, repo_root: Path) -> Path | None:
    if href.startswith(("http://", "https://", "mailto:", "#", "chaos://")) or "<" in href or "*" in href:
        return None
    cand = (src_repo_file.parent / href).resolve()
    if cand.exists():
        return cand
    cand2 = (repo_root / href).resolve()
    if cand2.exists():
        return cand2
    return None


def _bundle_external_target(
    resolved: Path,
    bundle_dir: Path,
    repo_root: Path,
    target: str,
    copied_map: dict[Path, Path],
    renames: list[tuple[str, str]],
    pending_md: list[tuple[Path, Path]],
) -> Path | None:
    """Ensure a repo file (or directory index) referenced from inside the bundle is copied under bundled/."""
    try:
        rel = resolved.relative_to(repo_root)
    except ValueError:
        return None

    if resolved.is_dir():
        for idx in ("SKILL.md", "README.md"):
            if (resolved / idx).is_file():
                resolved = (resolved / idx).resolve()
                rel = resolved.relative_to(repo_root)
                break
        else:
            return None

    if resolved in copied_map:
        return copied_map[resolved]

    new_name = _remap_filename(resolved, target)
    dst = bundle_dir / "bundled" / rel.parent / new_name
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(resolved, dst)
    copied_map[resolved] = dst
    if new_name != resolved.name:
        renames.append((rel.as_posix(), dst.relative_to(bundle_dir).as_posix()))
    if dst.suffix.lower() == ".md":
        pending_md.append((resolved, dst))
    return dst


def _rewrite_markdown_links(
    repo_src: Path,
    exported_dst: Path,
    bundle_dir: Path,
    repo_root: Path,
    target: str,
    copied_map: dict[Path, Path],
    renames: list[tuple[str, str]],
    pending_md: list[tuple[Path, Path]],
    skill_to_bundle: dict[str, str],
    bundle_kind: str,
) -> None:
    text = exported_dst.read_text(encoding="utf-8")

    def repl(match: re.Match[str]) -> str:
        prefix, href, frag = match.group(1), match.group(2).strip(), match.group(3) or ""
        resolved = _resolve_repo_target(repo_src, href, repo_root)
        if resolved is None:
            return match.group(0)
        dst_target = copied_map.get(resolved)
        if dst_target is None and resolved.is_dir():
            for idx in ("SKILL.md", "README.md"):
                cand = (resolved / idx).resolve()
                if cand in copied_map:
                    dst_target = copied_map[cand]
                    break
        if dst_target is None and bundle_kind == "root":
            try:
                rel_repo = resolved.relative_to(repo_root).as_posix()
            except ValueError:
                rel_repo = ""
            if rel_repo.startswith("skills/"):
                sk_name = rel_repo.split("/", 2)[1]
                owner_bundle = skill_to_bundle.get(sk_name)
                if owner_bundle:
                    label = prefix[2:-1] if prefix.startswith("![") else prefix[1:-1]
                    return f"{label} (`{rel_repo}{frag}`, bundle `{owner_bundle}`)"
        if dst_target is None:
            dst_target = _bundle_external_target(
                resolved, bundle_dir, repo_root, target, copied_map, renames, pending_md,
            )
        if dst_target is None:
            return match.group(0)
        rel_href = os.path.relpath(dst_target, start=exported_dst.parent).replace(os.sep, "/")
        return f"{prefix}({rel_href}{frag})"

    updated = MD_LINK_RE.sub(repl, text)
    if updated != text:
        exported_dst.write_text(updated, encoding="utf-8")


def _build_group_entrypoint(bundle_dir: Path, spec: dict[str, object], copied_skills: list[tuple[str, str]]) -> None:
    name = str(spec["name"])
    desc = str(spec["description"])
    fm = yaml.safe_dump({"name": name, "description": desc}, sort_keys=False, allow_unicode=True, width=10000).strip()
    rows = "\n".join(f"| `{sk}` | [SKILL.md](skills/{sk}/SKILL.md) | {sdesc} |" for sk, sdesc in copied_skills)
    body = (
        f"---\n{fm}\n---\n\n"
        f"# {name}\n\n"
        "Consolidated multi-skill bundle exported from `the upstream repository`.\n\n"
        "## Included skills\n\n"
        "| Skill | Entry | Summary |\n"
        "| :--- | :--- | :--- |\n"
        f"{rows}\n"
    )
    (bundle_dir / "SKILL.md").write_text(body, encoding="utf-8")


def export_bundles(
    repo_root: Path,
    out_dir: Path,
    target: str = "portable",
    make_zip: bool = False,
) -> dict[str, object]:
    """Export all consolidated skill bundles to out_dir and return a summary manifest."""
    sym = _find_symlink_in_path(out_dir)
    if sym is not None:
        raise ValueError(f"Symlink export output path or ancestor rejected: {sym}")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    discovered = {
        p.parent.name
        for p in (repo_root / "skills").glob("*/SKILL.md")
        if p.parent.name not in EXCLUDED_SKILL_DIRS
    }
    mapped: list[str] = []
    skill_to_bundle: dict[str, str] = {}
    for spec in BUNDLE_SPECS:
        bname = str(spec["name"])
        for sk in spec["skills"]:  # type: ignore[attr-defined]
            mapped.append(sk)
            skill_to_bundle[sk] = bname

    unmapped = sorted(discovered - set(mapped))
    missing_from_repo = sorted(set(mapped) - discovered)
    if unmapped or missing_from_repo or len(mapped) != len(set(mapped)):
        raise ValueError(
            f"Bundle mapping mismatch: unmapped={unmapped}, missing={missing_from_repo}, "
            f"dups={len(mapped) - len(set(mapped))}"
        )

    bundle_reports: list[dict[str, object]] = []
    for spec in BUNDLE_SPECS:
        name = str(spec["name"])
        kind = str(spec["kind"])
        skills_list: list[str] = list(spec["skills"])  # type: ignore[arg-type]
        bundle_dir = out_dir / name
        bundle_dir.mkdir(parents=True, exist_ok=True)

        copied_map: dict[Path, Path] = {}
        renames: list[tuple[str, str]] = []
        pending_md: list[tuple[Path, Path]] = []

        if kind == "root":
            root_skill = (repo_root / "SKILL.md").resolve()
            shutil.copy2(root_skill, bundle_dir / "SKILL.md")
            copied_map[root_skill] = bundle_dir / "SKILL.md"
            pending_md.append((root_skill, bundle_dir / "SKILL.md"))

            for sub_rel in ("cards", "references/house", "references/engine"):
                src_sub = repo_root / sub_rel
                if src_sub.is_dir():
                    _copy_filtered_tree(src_sub, bundle_dir / sub_rel, bundle_dir, repo_root, target, copied_map, renames)
            hs = (repo_root / "shared/house-standards.json").resolve()
            (bundle_dir / "shared").mkdir(parents=True, exist_ok=True)
            shutil.copy2(hs, bundle_dir / "shared/house-standards.json")
            copied_map[hs] = bundle_dir / "shared/house-standards.json"
            for src_p, dst_p in list(copied_map.items()):
                if dst_p.suffix.lower() == ".md" and (src_p, dst_p) not in pending_md:
                    pending_md.append((src_p, dst_p))

        elif kind == "single":
            sk = skills_list[0]
            src_sk = repo_root / "skills" / sk
            _copy_filtered_tree(src_sk, bundle_dir, bundle_dir, repo_root, target, copied_map, renames)
            for src_p, dst_p in list(copied_map.items()):
                if dst_p.suffix.lower() == ".md":
                    pending_md.append((src_p, dst_p))

        elif kind == "group":
            copied_skills: list[tuple[str, str]] = []
            for sk in skills_list:
                src_sk = repo_root / "skills" / sk
                dst_sk = bundle_dir / "skills" / sk
                _copy_filtered_tree(src_sk, dst_sk, bundle_dir, repo_root, target, copied_map, renames)
                fm, _ = _parse_frontmatter((src_sk / "SKILL.md").read_text(encoding="utf-8"))
                copied_skills.append((sk, str(fm["description"])))
            for src_p, dst_p in list(copied_map.items()):
                if dst_p.suffix.lower() == ".md":
                    pending_md.append((src_p, dst_p))
            _build_group_entrypoint(bundle_dir, spec, copied_skills)

        # Iteratively rewrite Markdown links (including newly bundled .md files)
        seen_md: set[Path] = set()
        while pending_md:
            src_p, dst_p = pending_md.pop(0)
            if dst_p in seen_md:
                continue
            seen_md.add(dst_p)
            _rewrite_markdown_links(
                src_p, dst_p, bundle_dir, repo_root, target, copied_map, renames, pending_md,
                skill_to_bundle, kind,
            )

        if renames:
            manifest_lines = [
                "# Bundled File Remappings",
                "",
                "Files renamed for cross-host MIME compatibility (`--target portable`):",
                "",
                "| Original repo path | Bundle path |",
                "| :--- | :--- |",
            ]
            for orig, new_p in sorted(set(renames)):
                manifest_lines.append(f"| `{orig}` | `{new_p}` |")
            (bundle_dir / "BUNDLED-MANIFEST.md").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")

        all_files = _iter_bundle_files_no_symlinks(bundle_dir)
        bundle_sha256 = compute_bundle_sha256(bundle_dir)
        zip_path: Path | None = None
        zip_sha256: str | None = None
        if make_zip:
            zip_path = out_dir / f"{name}.zip"
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for f in all_files:
                    arcname = f.relative_to(bundle_dir).as_posix()
                    zi = zipfile.ZipInfo(arcname, date_time=DETERMINISTIC_ZIP_DATE_TIME)
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    zi.external_attr = FIXED_ZIP_EXTERNAL_ATTR
                    zf.writestr(zi, f.read_bytes())
            zip_sha256 = compute_file_sha256(zip_path)

        bundle_reports.append(
            {
                "name": name,
                "kind": kind,
                "skills": skills_list,
                "file_count": len(all_files),
                "renamed_count": len(set(renames)),
                "sha256": bundle_sha256,
                "zip": zip_path.name if zip_path else None,
                "zip_sha256": zip_sha256,
            }
        )

    export_sha256 = compute_export_sha256(bundle_reports)
    return {
        "target": target,
        "bundle_count": len(bundle_reports),
        "skills_covered": len(mapped),
        "excluded_stubs": sorted(EXCLUDED_SKILL_DIRS),
        "export_sha256": export_sha256,
        "bundles": bundle_reports,
    }


def verify_10_host_export(
    out_dir: Path,
    repo_root: Path = REPO_ROOT,
    target: str = "portable",
) -> dict[str, object]:
    """Verify exported bundles against all 10 ChaosEngine hosts and L1 description budget."""
    errors: list[str] = []
    config_path = repo_root / "shared" / "portable-export.json"
    budget_path = repo_root / "shared" / "l1-description-budget.json"

    if config_path.is_symlink():
        errors.append(f"symlink portable export config rejected: {config_path}")
        cfg: dict[str, object] = {}
    elif not config_path.is_file():
        errors.append(f"missing portable export config: {config_path}")
        cfg = {}
    else:
        try:
            loaded_cfg = json.loads(config_path.read_text(encoding="utf-8"))
            cfg = loaded_cfg if isinstance(loaded_cfg, dict) else {}
            if not isinstance(loaded_cfg, dict):
                errors.append("shared/portable-export.json must be a JSON object")
        except (OSError, ValueError) as exc:
            errors.append(f"shared/portable-export.json unreadable: {exc}")
            cfg = {}

    root_bundle = str(cfg.get("root_bundle") or "video-producer")
    if "max_files" in cfg:
        if _is_pos_int(cfg["max_files"]):
            cfg_root_max_files = int(cfg["max_files"])
        else:
            errors.append(
                f"shared/portable-export.json: 'max_files' must be a positive integer, got {cfg['max_files']!r}"
            )
            cfg_root_max_files = ROOT_PORTABLE_MAX_FILES
    else:
        cfg_root_max_files = ROOT_PORTABLE_MAX_FILES
    if "per_bundle_max_files" in cfg:
        if _is_pos_int(cfg["per_bundle_max_files"]):
            cfg_per_bundle_max = int(cfg["per_bundle_max_files"])
        else:
            errors.append(
                f"shared/portable-export.json: 'per_bundle_max_files' must be a positive integer, "
                f"got {cfg['per_bundle_max_files']!r}"
            )
            cfg_per_bundle_max = MAX_FILES_PER_BUNDLE
    else:
        cfg_per_bundle_max = MAX_FILES_PER_BUNDLE
    raw_hosts = cfg.get("chaosengine_hosts")
    hosts: list[dict[str, object]] = []
    if not isinstance(raw_hosts, list) or not raw_hosts:
        errors.append("shared/portable-export.json missing non-empty chaosengine_hosts list")
    else:
        seen_ids: set[str] = set()
        hook_ids: list[str] = []
        bot_ids: list[str] = []
        for entry in raw_hosts:
            if not isinstance(entry, dict):
                errors.append(f"chaosengine_hosts entry is not an object: {entry!r}")
                continue
            hid = str(entry.get("id") or "").strip()
            hname = str(entry.get("name") or "").strip()
            hmode = str(entry.get("mode") or "").strip()
            if not hid or not hname or hmode not in ("hook-integrated", "bot-paste"):
                errors.append(f"invalid chaosengine_hosts entry: {entry!r}")
                continue
            if hid in seen_ids:
                errors.append(f"duplicate host id in chaosengine_hosts: {hid}")
                continue
            seen_ids.add(hid)
            entry_errs: list[str] = []
            for fld in ("max_bundles", "max_files_per_bundle", "root_max_files"):
                if fld not in entry:
                    entry_errs.append(f"chaosengine_hosts[{hid}]: missing required positive integer '{fld}'")
                elif not _is_pos_int(entry[fld]):
                    entry_errs.append(
                        f"chaosengine_hosts[{hid}]: '{fld}' must be a positive integer, got {entry[fld]!r}"
                    )
            for fld in ("portable_mime_required", "l1_budget_enforced"):
                if fld not in entry:
                    entry_errs.append(f"chaosengine_hosts[{hid}]: missing required boolean '{fld}'")
                elif not isinstance(entry[fld], bool):
                    entry_errs.append(
                        f"chaosengine_hosts[{hid}]: '{fld}' must be a boolean, got {entry[fld]!r}"
                    )
            if entry_errs:
                errors.extend(entry_errs)
                continue
            if hmode == "hook-integrated":
                hook_ids.append(hid)
            else:
                bot_ids.append(hid)
            hosts.append(entry)

        if len(hosts) != len(CANONICAL_CHAOSENGINE_HOSTS):
            errors.append(
                f"expected exactly {len(CANONICAL_CHAOSENGINE_HOSTS)} chaosengine_hosts, got {len(hosts)}"
            )
        missing_hook = sorted(set(CANONICAL_HOOK_INTEGRATED_HOSTS) - set(hook_ids))
        extra_hook = sorted(set(hook_ids) - set(CANONICAL_HOOK_INTEGRATED_HOSTS))
        if missing_hook or extra_hook:
            errors.append(
                f"hook-integrated hosts mismatch: missing={missing_hook}, extra={extra_hook}"
            )
        missing_bot = sorted(set(CANONICAL_BOT_PASTE_HOSTS) - set(bot_ids))
        extra_bot = sorted(set(bot_ids) - set(CANONICAL_BOT_PASTE_HOSTS))
        if missing_bot or extra_bot:
            errors.append(
                f"bot-paste hosts mismatch: missing={missing_bot}, extra={extra_bot}"
            )

    # Repo-wide L1 description budget via scripts/ci/check_l1_skill_budget.py (single import, fail closed)
    l1_report: dict[str, object] = {}
    repo_l1_errors: list[str] = []
    max_total_bytes = 0
    max_per_skill_bytes = 0
    l1_extract_fn = None
    try:
        l1_mod = _load_l1_budget_module(repo_root)
        l1_extract_fn = l1_mod.extract_description
        if budget_path.is_symlink():
            repo_l1_errors.append(f"symlink L1 description budget config rejected: {budget_path}")
        elif not budget_path.is_file():
            repo_l1_errors.append(f"missing L1 description budget config: {budget_path}")
        else:
            l1_report, l1_errs = l1_mod.check_budget(repo_root=repo_root, budget_path=budget_path)
            repo_l1_errors.extend(l1_errs)
            max_total_bytes = int(l1_report.get("max_description_bytes", 0))
            max_per_skill_bytes = int(l1_report.get("max_per_skill_bytes", 0))
    except Exception as exc:
        repo_l1_errors.append(f"L1 budget check failed: {exc}")

    # Inspect exported bundles (rejecting symlinks everywhere)
    bundle_dirs: list[Path] = []
    bundle_stats: list[dict[str, object]] = []
    bundle_l1_errors: list[str] = []
    bundle_mime_errors: list[str] = []
    bundle_link_errors: list[str] = []
    bundle_hash_errors: list[str] = []
    exported_desc_bytes = 0

    if out_dir.is_symlink():
        errors.append(f"symlink export output directory rejected: {out_dir}")
    elif out_dir.is_dir():
        for entry in sorted(out_dir.iterdir()):
            if entry.is_symlink():
                bundle_hash_errors.append(f"{entry.name}: symlink rejected in export output directory")
                continue
            if entry.is_dir():
                bundle_dirs.append(entry)

    if not bundle_dirs:
        errors.append("No exported bundles found")
    else:
        expected_bundles = {str(s["name"]) for s in BUNDLE_SPECS}
        actual_bundles = {d.name for d in bundle_dirs}
        missing_bundles = sorted(expected_bundles - actual_bundles)
        unexpected_bundles = sorted(actual_bundles - expected_bundles)
        if missing_bundles:
            errors.append(f"Missing expected exported bundle(s): {missing_bundles}")
        if unexpected_bundles:
            errors.append(f"Unexpected exported bundle(s): {unexpected_bundles}")

    for bdir in bundle_dirs:
        try:
            files = _iter_bundle_files_no_symlinks(bdir)
        except ValueError as exc:
            bundle_hash_errors.append(str(exc))
            continue

        skill_md = bdir / "SKILL.md"
        if skill_md.is_symlink():
            bundle_hash_errors.append(f"{bdir.name}: symlink SKILL.md rejected")
            continue
        if not skill_md.is_file():
            bundle_l1_errors.append(f"{bdir.name}: missing SKILL.md")
            continue
        desc = ""
        try:
            fm, _ = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
            if fm.get("name") != bdir.name:
                bundle_l1_errors.append(
                    f"{bdir.name}: frontmatter name {fm.get('name')!r} != folder {bdir.name!r}"
                )
            if l1_extract_fn is None:
                bundle_l1_errors.append(
                    f"{bdir.name}: cannot validate exported SKILL.md description (check_l1_skill_budget unavailable)"
                )
            else:
                desc = l1_extract_fn(skill_md)
                if not isinstance(desc, str) or not desc.strip():
                    bundle_l1_errors.append(f"{bdir.name}: exported SKILL.md description is empty")
                    desc = ""
        except Exception as exc:
            bundle_l1_errors.append(f"{bdir.name}: invalid YAML description: {exc}")
        if desc:
            db = len(desc.encode("utf-8"))
            exported_desc_bytes += db
            if max_per_skill_bytes and db > max_per_skill_bytes:
                bundle_l1_errors.append(
                    f"{bdir.name}: exported SKILL.md description is {db} B > {max_per_skill_bytes} B"
                )
            if AN_RETRO_RE.search(desc):
                bundle_l1_errors.append(f"{bdir.name}: exported SKILL.md description contains 'an retro' typo")

        try:
            b_sha = compute_bundle_sha256(bdir)
        except Exception as exc:
            b_sha = ""
            bundle_hash_errors.append(f"{bdir.name}: failed to compute bundle SHA-256: {exc}")
        if not re.fullmatch(r"[0-9a-f]{64}", b_sha):
            bundle_hash_errors.append(f"{bdir.name}: invalid bundle SHA-256 {b_sha!r}")

        zip_path = out_dir / f"{bdir.name}.zip"
        z_sha: str | None = None
        if zip_path.is_symlink() or zip_path.is_file():
            z_sha, z_errs = _verify_zip_against_bundle(bdir, zip_path, files)
            bundle_hash_errors.extend(z_errs)

        for f in files:
            if "__pycache__" in f.parts or f.suffix == ".pyc":
                bundle_mime_errors.append(f"{bdir.name}: bytecode leak {f.relative_to(bdir)}")
            if target == "portable":
                if f.suffix in DISALLOWED_PORTABLE_EXTS:
                    bundle_mime_errors.append(f"{bdir.name}: disallowed extension {f.relative_to(bdir)}")
                if f.suffix == "" and f.name not in {"LICENSE", "README"}:
                    bundle_mime_errors.append(f"{bdir.name}: extensionless file {f.relative_to(bdir)}")
            if f.suffix.lower() == ".md":
                try:
                    md_text = f.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    bundle_link_errors.append(f"{bdir.name}: unreadable markdown {f.relative_to(bdir)}: {exc}")
                    continue
                for match in MD_LINK_RE.finditer(md_text):
                    href = match.group(2).strip()
                    if href.startswith(("http://", "https://", "mailto:", "#", "chaos://")) or "<" in href or "*" in href:
                        continue
                    resolved = (f.parent / href).resolve()
                    try:
                        resolved.relative_to(bdir.resolve())
                    except ValueError:
                        bundle_link_errors.append(
                            f"{bdir.name}: link escapes bundle in {f.relative_to(bdir)}: {href}"
                        )
                    if not resolved.exists():
                        bundle_link_errors.append(
                            f"{bdir.name}: broken link in {f.relative_to(bdir)}: {href}"
                        )

        bundle_stats.append(
            {
                "name": bdir.name,
                "file_count": len(files),
                "sha256": b_sha,
                "zip_sha256": z_sha,
            }
        )

    if max_total_bytes and exported_desc_bytes > max_total_bytes:
        bundle_l1_errors.append(
            f"exported bundle L1 description bytes {exported_desc_bytes} > {max_total_bytes}"
        )

    errors.extend(repo_l1_errors)
    errors.extend(bundle_l1_errors)
    errors.extend(bundle_mime_errors)
    errors.extend(bundle_link_errors)
    errors.extend(bundle_hash_errors)

    host_results: list[dict[str, object]] = []
    for host in hosts:
        hid = str(host["id"])
        hname = str(host["name"])
        hmode = str(host["mode"])
        max_bundles = int(host["max_bundles"])
        max_files_per_bundle = int(host["max_files_per_bundle"])
        root_max_files = int(host["root_max_files"])
        mime_req = bool(host["portable_mime_required"])
        l1_req = bool(host["l1_budget_enforced"])

        h_errors: list[str] = []
        if len(bundle_dirs) > max_bundles:
            h_errors.append(f"{hid}: bundle_count {len(bundle_dirs)} > max_bundles {max_bundles}")
        for bs in bundle_stats:
            bname = str(bs["name"])
            fc = int(bs["file_count"])
            limit = root_max_files if bname == root_bundle else max_files_per_bundle
            if fc > limit:
                h_errors.append(f"{hid}: {bname} file_count {fc} > limit {limit}")
        if mime_req and target == "portable":
            h_errors.extend(f"{hid}: {e}" for e in bundle_mime_errors)
        if l1_req:
            h_errors.extend(f"{hid}: {e}" for e in repo_l1_errors + bundle_l1_errors)
        h_errors.extend(f"{hid}: {e}" for e in bundle_link_errors)
        h_errors.extend(f"{hid}: {e}" for e in bundle_hash_errors)

        if h_errors:
            for he in h_errors:
                if he not in errors:
                    errors.append(he)
        host_results.append(
            {
                "id": hid,
                "name": hname,
                "mode": hmode,
                "ok": len(h_errors) == 0,
                "errors": h_errors,
            }
        )

    hook_count = sum(1 for h in host_results if h["mode"] == "hook-integrated")
    bot_count = sum(1 for h in host_results if h["mode"] == "bot-paste")
    return {
        "ok": len(errors) == 0,
        "target": target,
        "host_count": len(host_results),
        "hook_integrated_count": hook_count,
        "bot_paste_count": bot_count,
        "bundle_count": len(bundle_dirs),
        "root_max_files": cfg_root_max_files,
        "max_files_per_bundle": cfg_per_bundle_max,
        "exported_description_bytes": exported_desc_bytes,
        "max_description_bytes": max_total_bytes,
        "max_per_skill_bytes": max_per_skill_bytes,
        "repo_l1_budget": l1_report,
        "hosts": host_results,
        "errors": errors,
    }


def verify_export(
    out_dir: Path,
    target: str = "portable",
    repo_root: Path | None = None,
    check_hosts_and_budget: bool = False,
) -> list[str]:
    """Validate exported bundles for YAML validity, file count, MIME policy, and self-containment."""
    errors: list[str] = []
    if out_dir.is_symlink():
        return [f"symlink export output directory rejected: {out_dir}"]
    if not out_dir.is_dir():
        return ["No exported bundles found"]

    bundle_dirs: list[Path] = []
    for p in sorted(out_dir.iterdir()):
        if p.is_symlink():
            errors.append(f"{p.name}: symlink rejected in export output directory")
            continue
        if p.is_dir():
            bundle_dirs.append(p)
    if not bundle_dirs:
        return errors or ["No exported bundles found"]

    root_bundle, root_max_files, per_bundle_max = _load_portable_export_limits(repo_root or REPO_ROOT)

    for bdir in bundle_dirs:
        try:
            files = _iter_bundle_files_no_symlinks(bdir)
        except ValueError as exc:
            errors.append(str(exc))
            continue

        skill_md = bdir / "SKILL.md"
        if skill_md.is_symlink():
            errors.append(f"{bdir.name}: symlink SKILL.md rejected")
            continue
        if not skill_md.is_file():
            errors.append(f"{bdir.name}: missing SKILL.md")
            continue
        try:
            fm, _ = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
            if fm.get("name") != bdir.name:
                errors.append(f"{bdir.name}: frontmatter name {fm.get('name')!r} != folder {bdir.name!r}")
        except Exception as exc:
            errors.append(f"{bdir.name}: invalid YAML frontmatter: {exc}")

        budget = root_max_files if bdir.name == root_bundle else per_bundle_max
        if len(files) > budget:
            errors.append(f"{bdir.name}: {len(files)} files exceeds limit {budget}")

        for f in files:
            if "__pycache__" in f.parts or f.suffix == ".pyc":
                errors.append(f"{bdir.name}: bytecode leak {f.relative_to(bdir)}")
            if target == "portable":
                if f.suffix in DISALLOWED_PORTABLE_EXTS:
                    errors.append(f"{bdir.name}: disallowed extension {f.relative_to(bdir)}")
                if f.suffix == "" and f.name not in {"LICENSE", "README"}:
                    errors.append(f"{bdir.name}: extensionless file {f.relative_to(bdir)}")
            if f.suffix.lower() == ".md":
                try:
                    md_text = f.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    errors.append(f"{bdir.name}: unreadable markdown {f.relative_to(bdir)}: {exc}")
                    continue
                for match in MD_LINK_RE.finditer(md_text):
                    href = match.group(2).strip()
                    if href.startswith(("http://", "https://", "mailto:", "#", "chaos://")) or "<" in href or "*" in href:
                        continue
                    resolved = (f.parent / href).resolve()
                    try:
                        resolved.relative_to(bdir.resolve())
                    except ValueError:
                        errors.append(f"{bdir.name}: link escapes bundle in {f.relative_to(bdir)}: {href}")
                    if not resolved.exists():
                        errors.append(f"{bdir.name}: broken link in {f.relative_to(bdir)}: {href}")

    if check_hosts_and_budget:
        hv = verify_10_host_export(out_dir, repo_root=repo_root or REPO_ROOT, target=target)
        for err in hv["errors"]:  # type: ignore[union-attr]
            if err not in errors:
                errors.append(str(err))

    return errors


def build_migration_manifest(
    report: dict[str, object],
    host_verification: dict[str, object] | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, object]:
    """Build deterministic 15-bundle portable migration manifest from an export report."""
    root_bundle, root_max_files, per_bundle_max = _load_portable_export_limits(repo_root)
    bundles_out: list[dict[str, object]] = []
    for b in report["bundles"]:  # type: ignore[index]
        limit = root_max_files if b["name"] == root_bundle else per_bundle_max
        bundles_out.append(
            {
                "bundle": b["name"],
                "kind": b["kind"],
                "packed_granular_skills": list(b["skills"]),
                "file_count": b["file_count"],
                "within_file_budget": int(b["file_count"]) <= limit,
                "sha256": b.get("sha256"),
                "zip_sha256": b.get("zip_sha256"),
            }
        )
    manifest: dict[str, object] = {
        "schema": "chaoscut.portable_migration_manifest.v1",
        "target": report["target"],
        "bundle_count": report["bundle_count"],
        "skills_covered": report["skills_covered"],
        "root_bundle": root_bundle,
        "root_max_files": root_max_files,
        "max_files_per_bundle": per_bundle_max,
        "export_sha256": report.get("export_sha256"),
        "excluded_stubs": list(report["excluded_stubs"]),  # type: ignore[arg-type]
        "legacy_hub_supersession": LEGACY_HUB_SUPERSESSION,
        "bundles": bundles_out,
    }
    if host_verification is not None:
        manifest["host_verification"] = host_verification
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", help="Output directory for consolidated bundles (default: dist/portable-skills with --emit-migration-manifest)")
    ap.add_argument("--target", choices=("portable", "generic"), default="portable")
    ap.add_argument("--zip", action="store_true", help="Also emit <bundle>.zip archives")
    ap.add_argument("--verify", action="store_true", help="Verify exported bundles and exit non-zero on defects")
    ap.add_argument(
        "--verify-10-hosts",
        action="store_true",
        help="Validate exported bundles against all 10 ChaosEngine hosts and L1 description budget",
    )
    ap.add_argument("--manifest", help="Optional JSON path to write export summary")
    ap.add_argument(
        "--emit-migration-manifest",
        action="store_true",
        help="Emit migration-manifest.json mapping bundles, granular skills, file budgets, and legacy hubs",
    )
    args = ap.parse_args()

    if not args.out:
        if args.emit_migration_manifest:
            raw_out = REPO_ROOT / "dist" / "portable-skills"
        else:
            ap.error("the following arguments are required: --out")
    else:
        raw_out = Path(args.out)

    sym = _find_symlink_in_path(raw_out)
    if sym is not None:
        print(f"ERROR: symlink --out path or ancestor rejected: {sym}", file=sys.stderr)
        return 1
    out_dir = raw_out.resolve()

    report = export_bundles(REPO_ROOT, out_dir, target=args.target, make_zip=args.zip)
    run_full_verify = args.verify or args.emit_migration_manifest or args.verify_10_hosts
    host_verification: dict[str, object] | None = None
    if run_full_verify:
        host_verification = verify_10_host_export(out_dir, repo_root=REPO_ROOT, target=args.target)
        report["host_verification"] = host_verification

    if args.manifest:
        Path(args.manifest).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.emit_migration_manifest:
        mig = build_migration_manifest(report, host_verification=host_verification)
        (out_dir / "migration-manifest.json").write_text(json.dumps(mig, indent=2) + "\n", encoding="utf-8")

    if run_full_verify:
        errs = verify_export(out_dir, target=args.target, repo_root=REPO_ROOT, check_hosts_and_budget=False)
        if host_verification is not None:
            for err in host_verification["errors"]:  # type: ignore[union-attr]
                if err not in errs:
                    errs.append(str(err))
        if errs:
            for err in errs:
                print(f"ERROR: {err}", file=sys.stderr)
            return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
