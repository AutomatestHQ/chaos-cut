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
import json
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
MAX_FILES_PER_BUNDLE = 80
ROOT_PORTABLE_MAX_FILES = 90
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
            "colour-grade-node-chain",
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


def _parse_frontmatter(md_text: str) -> tuple[dict, str]:
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", md_text, re.S)
    if not m:
        raise ValueError("Missing YAML frontmatter")
    data = yaml.safe_load(m.group(1))
    if not isinstance(data, dict) or not data.get("name") or not data.get("description"):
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

        all_files = [f for f in bundle_dir.rglob("*") if f.is_file()]
        zip_path: Path | None = None
        if make_zip:
            zip_path = out_dir / f"{name}.zip"
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for f in sorted(all_files):
                    zf.write(f, f.relative_to(bundle_dir).as_posix())

        bundle_reports.append(
            {
                "name": name,
                "kind": kind,
                "skills": skills_list,
                "file_count": len(all_files),
                "renamed_count": len(set(renames)),
                "zip": zip_path.name if zip_path else None,
            }
        )

    return {
        "target": target,
        "bundle_count": len(bundle_reports),
        "skills_covered": len(mapped),
        "excluded_stubs": sorted(EXCLUDED_SKILL_DIRS),
        "bundles": bundle_reports,
    }


def verify_export(out_dir: Path, target: str = "portable") -> list[str]:
    """Validate exported bundles for YAML validity, file count, MIME policy, and self-containment."""
    errors: list[str] = []
    bundle_dirs = sorted(p for p in out_dir.iterdir() if p.is_dir())
    if not bundle_dirs:
        return ["No exported bundles found"]

    for bdir in bundle_dirs:
        skill_md = bdir / "SKILL.md"
        if not skill_md.is_file():
            errors.append(f"{bdir.name}: missing SKILL.md")
            continue
        try:
            fm, _ = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
            if fm.get("name") != bdir.name:
                errors.append(f"{bdir.name}: frontmatter name {fm.get('name')!r} != folder {bdir.name!r}")
        except Exception as exc:
            errors.append(f"{bdir.name}: invalid YAML frontmatter: {exc}")

        files = [f for f in bdir.rglob("*") if f.is_file()]
        budget = MAX_FILES_PER_BUNDLE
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
                for match in MD_LINK_RE.finditer(f.read_text(encoding="utf-8")):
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
    return errors


def build_migration_manifest(report: dict[str, object]) -> dict[str, object]:
    """Build deterministic 15-bundle portable migration manifest from an export report."""
    bundles_out: list[dict[str, object]] = []
    for b in report["bundles"]:  # type: ignore[index]
        bundles_out.append(
            {
                "bundle": b["name"],
                "kind": b["kind"],
                "packed_granular_skills": list(b["skills"]),
                "file_count": b["file_count"],
                "within_file_budget": int(b["file_count"]) <= MAX_FILES_PER_BUNDLE,
            }
        )
    return {
        "schema": "chaoscut.portable_migration_manifest.v1",
        "target": report["target"],
        "bundle_count": report["bundle_count"],
        "skills_covered": report["skills_covered"],
        "max_files_per_bundle": MAX_FILES_PER_BUNDLE,
        "excluded_stubs": list(report["excluded_stubs"]),  # type: ignore[arg-type]
        "legacy_hub_supersession": LEGACY_HUB_SUPERSESSION,
        "bundles": bundles_out,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", help="Output directory for consolidated bundles (default: dist/portable-skills with --emit-migration-manifest)")
    ap.add_argument("--target", choices=("portable", "generic"), default="portable")
    ap.add_argument("--zip", action="store_true", help="Also emit <bundle>.zip archives")
    ap.add_argument("--verify", action="store_true", help="Verify exported bundles and exit non-zero on defects")
    ap.add_argument("--manifest", help="Optional JSON path to write export summary")
    ap.add_argument(
        "--emit-migration-manifest",
        action="store_true",
        help="Emit migration-manifest.json mapping bundles, granular skills, file budgets, and legacy hubs",
    )
    args = ap.parse_args()

    if not args.out:
        if args.emit_migration_manifest:
            out_dir = (REPO_ROOT / "dist" / "portable-skills").resolve()
        else:
            ap.error("the following arguments are required: --out")
    else:
        out_dir = Path(args.out).resolve()

    report = export_bundles(REPO_ROOT, out_dir, target=args.target, make_zip=args.zip)
    if args.manifest:
        Path(args.manifest).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.emit_migration_manifest:
        mig = build_migration_manifest(report)
        (out_dir / "migration-manifest.json").write_text(json.dumps(mig, indent=2) + "\n", encoding="utf-8")

    if args.verify or args.emit_migration_manifest:
        errs = verify_export(out_dir, target=args.target)
        if errs:
            for err in errs:
                print(f"ERROR: {err}", file=sys.stderr)
            return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
