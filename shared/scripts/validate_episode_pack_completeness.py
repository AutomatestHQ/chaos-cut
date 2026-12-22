#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shift-left pre-render completeness validator for episode packs (#48).

Verifies BEFORE Remotion render starts that an episode pack is self-contained:
  - zero ephemeral cloud-blobstore / container path tokens (watermarked_img_, /working_dir/, /mnt/data/, blob:)
  - non-empty BGM assets exist on disk
  - anime character PNG layers match expected supersampled dimensions & RGBA when declared
  - pixel companion sprite strips have >= 4 distinct frames (banning 2-frame A-B loops)
  - declared ambient manifests / B-roll clips exist and are non-empty (plus optional ffprobe bt709 & mute check)
  - avatar prompts avoid trademarked "android" wording (prefer "robotic tech-suit avatar")
  - archive names do not use legacy _all_in_one_ / omg_portable_skill_package* names
  - optional delegation to brand_logo_authenticity_check.py when --registry and --plan are passed
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from gdrive_episode_lifecycle import is_legacy_drive_package_name  # noqa: E402
import house_standards  # noqa: E402


def default_anime_canvas_px() -> tuple[int, int]:
    """Return recommended anime package canvas (width, height) from house standards."""
    w, h = house_standards.get("anime.package.canvas_recommended_px")
    return int(w), int(h)


def supersampled_short_canvas_px(factor: int) -> tuple[int, int]:
    """Return delivery short canvas scaled by supersample factor from house standards."""
    w = int(house_standards.get("delivery.short_width"))
    h = int(house_standards.get("delivery.short_height"))
    return w * factor, h * factor

ORPHAN_TOKENS = ("watermarked_img_", "/working_dir/", "/mnt/data/", "blob:")
TEXT_EXTS = {".json", ".yaml", ".yml", ".md", ".py", ".ts", ".tsx"}
ANDROID_RE = re.compile(r"\bandroid\b", re.I)


def _read_png_ihdr(path: Path) -> tuple[int, int, int] | None:
    """Return (width, height, color_type) from PNG IHDR, or None if unreadable."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) < 26 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    w, h, _depth, color_type = struct.unpack(">IIBB", data[16:26])
    return int(w), int(h), int(color_type)


def _load_structured(path: Path) -> Any:
    txt = path.read_text(encoding="utf-8", errors="ignore")
    if path.suffix.lower() == ".json":
        return json.loads(txt)
    return yaml.safe_load(txt)


def scan_orphan_blobstore_tokens(pack_dir: Path) -> list[str]:
    """Return errors if any text/manifest inside pack_dir references ephemeral cloud-blobstore paths."""
    errs: list[str] = []
    for f in sorted(pack_dir.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in TEXT_EXTS or "__pycache__" in f.parts or "node_modules" in f.parts:
            continue
        if f.name == Path(__file__).name:
            continue
        txt = f.read_text(encoding="utf-8", errors="ignore")
        rel = f.relative_to(pack_dir).as_posix()
        for tok in ORPHAN_TOKENS:
            if tok in txt:
                errs.append(f"orphan_token: {rel} contains ephemeral token {tok!r}")
    return errs


def check_bgm_assets(pack_dir: Path, plan: dict[str, Any] | None = None) -> list[str]:
    """Verify declared BGM or audio/glass_and_gravity.{wav,mp4} exists and is non-empty."""
    errs: list[str] = []
    audio_dir = pack_dir / "audio"
    cands: list[Path] = []
    if isinstance(plan, dict):
        audio_sec = plan.get("audio") if isinstance(plan.get("audio"), dict) else {}
        bgm = plan.get("bgm") or audio_sec.get("bgm") or audio_sec.get("music")
        if isinstance(bgm, str) and bgm.strip():
            cands.append((pack_dir / bgm) if not Path(bgm).is_absolute() else Path(bgm))
        elif isinstance(bgm, dict):
            for k in ("name", "path", "src", "file", "wav", "mp4", "m4a"):
                v = bgm.get(k)
                if isinstance(v, str) and v.strip():
                    cands.append((pack_dir / v) if not Path(v).is_absolute() else Path(v))
    if not cands and audio_dir.is_dir():
        cands = [
            audio_dir / "glass_and_gravity.wav",
            audio_dir / "glass_and_gravity.mp4",
            *sorted(audio_dir.glob("bgm*.wav")),
            *sorted(audio_dir.glob("bgm*.mp4")),
            *sorted(audio_dir.glob("bgm*.m4a")),
            *sorted(audio_dir.rglob("bgm*")),
        ]
    elif not cands:
        errs.append("missing_bgm: audio/ directory missing and no BGM file declared in plan")
        return errs

    existing = [p for p in cands if p.is_file() and p.stat().st_size > 0]
    if not existing:
        errs.append(f"missing_bgm: none of {[p.name for p in cands]} exist as non-empty files")
    return errs


def check_anime_layers(pack_dir: Path) -> list[str]:
    """Verify anime character PNG layers match declared canvas/supersample RGBA specs when present."""
    errs: list[str] = []
    char_root = pack_dir / "characters"
    if not char_root.is_dir():
        return errs
    for d in sorted(char_root.glob("anime-*")):
        if not d.is_dir():
            continue
        expected_size: tuple[int, int] | None = None
        for mf in (d / "manifest.json", d / "character.json", d / "rig.json"):
            if mf.is_file():
                try:
                    data = json.loads(mf.read_text(encoding="utf-8"))
                except ValueError:
                    errs.append(f"anime_rig: invalid JSON in {mf.relative_to(pack_dir)}")
                    continue
                canvas = data.get("canvas")
                if canvas is None:
                    canvas = data.get("canvas_px")
                if isinstance(canvas, list) and len(canvas) == 2:
                    expected_size = (int(canvas[0]), int(canvas[1]))
                elif isinstance(canvas, dict) and "width" in canvas and "height" in canvas:
                    expected_size = (int(canvas["width"]), int(canvas["height"]))
                else:
                    ss = int(data.get("supersample", 0) or 0)
                    if ss > 0:
                        expected_size = supersampled_short_canvas_px(ss)
                break
        if expected_size is None:
            expected_size = default_anime_canvas_px()
        pngs = [p for p in sorted(d.rglob("*.png"))]
        if not pngs:
            errs.append(f"anime_rig: no PNG layers found under {d.relative_to(pack_dir)}")
            continue
        for png in pngs:
            ihdr = _read_png_ihdr(png)
            if ihdr is None:
                errs.append(f"anime_rig: invalid PNG {png.relative_to(pack_dir)}")
                continue
            w, h, color_type = ihdr
            if color_type not in (4, 6):
                errs.append(f"anime_rig: {png.relative_to(pack_dir)} lacks alpha channel (color_type={color_type})")
            if expected_size and png.parent.name == "layers" and (w, h) != expected_size:
                errs.append(f"anime_rig: {png.relative_to(pack_dir)} is {w}x{h}, expected {expected_size[0]}x{expected_size[1]}")
    return errs


def check_pixel_sprites(pack_dir: Path) -> list[str]:
    """Enforce >= 4 frames on pixel sprite strips/cycles (banning 2-frame A-B loops)."""
    errs: list[str] = []
    sprite_dirs: list[Path] = []
    if (pack_dir / "characters").is_dir():
        sprite_dirs.extend(sorted((pack_dir / "characters").glob("pixel-*")))
    sprite_dirs.extend(sorted(pack_dir.glob("pixel_*")))
    min_frames = int(house_standards.get("shorts_formula.sprite_motion.animated.min_unique_frames"))
    for d in sprite_dirs:
        if not d.is_dir():
            continue
        for mf in sorted(d.glob("*.json")):
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
            except ValueError:
                errs.append(f"pixel_sprite: invalid JSON in {mf.relative_to(pack_dir)}")
                continue
            if not isinstance(data, dict):
                continue
            for key in ("strip_frames", "frame_count", "frames"):
                val = data.get(key)
                count = len(val) if isinstance(val, list) else (int(val) if isinstance(val, int) else None)
                if count is not None and 0 < count < min_frames:
                    errs.append(f"pixel_sprite: {mf.relative_to(pack_dir)} {key}={count} violates >= {min_frames}-frame law (2-frame loops banned)")
            cycles = data.get("cycles")
            if isinstance(cycles, dict):
                for cname, frames in cycles.items():
                    if isinstance(frames, list) and len(frames) < min_frames:
                        errs.append(f"pixel_sprite: cycle {cname!r} in {mf.relative_to(pack_dir)} has {len(frames)} frames (< {min_frames})")
    return errs


def check_ambients_and_broll(pack_dir: Path, plan: dict[str, Any] | None = None, *, probe_media: bool = False) -> list[str]:
    """Check declared ambient loops and B-roll clips exist on disk and (optionally) pass ffprobe mute/bt709 checks."""
    errs: list[str] = []
    broll_files: list[Path] = []
    if (pack_dir / "broll").is_dir():
        broll_files.extend(sorted((pack_dir / "broll").glob("*.mp4")))
    if isinstance(plan, dict):
        raw_broll = plan.get("broll")
        if isinstance(raw_broll, dict):
            broll_items = raw_broll.get("clips") if isinstance(raw_broll.get("clips"), list) else []
        elif isinstance(raw_broll, list):
            broll_items = raw_broll
        else:
            broll_items = []
        for item in broll_items:
            src = None
            if isinstance(item, dict):
                for k in ("src", "path", "file"):
                    if isinstance(item.get(k), str) and item[k].strip():
                        src = item[k]
                        break
            elif isinstance(item, str):
                src = item
            if isinstance(src, str) and src.strip():
                p = (pack_dir / src) if not Path(src).is_absolute() else Path(src)
                if not p.is_file() or p.stat().st_size == 0:
                    errs.append(f"broll: missing or empty file {src}")
                elif p not in broll_files and p.suffix.lower() == ".mp4":
                    broll_files.append(p)
        amb = plan.get("ambient")
        if isinstance(amb, str) and amb.strip():
            ap = pack_dir / amb
            if not ap.exists() or (ap.is_file() and ap.stat().st_size == 0):
                errs.append(f"ambient: missing or empty {amb}")
        elif isinstance(amb, dict) and isinstance(amb.get("path"), str):
            ap = pack_dir / amb["path"]
            if not ap.exists() or (ap.is_file() and ap.stat().st_size == 0):
                errs.append(f"ambient: missing or empty {amb['path']}")

    if probe_media and shutil.which("ffprobe"):
        for mp4 in broll_files:
            res = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,color_space", "-of", "json", str(mp4)],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            if res.returncode != 0:
                errs.append(f"broll: ffprobe failed on {mp4.name}")
                continue
            try:
                streams = json.loads(res.stdout).get("streams", [])
            except ValueError:
                errs.append(f"broll: unreadable ffprobe JSON for {mp4.name}")
                continue
            audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
            if audio_streams:
                errs.append(f"broll: {mp4.name} must be muted (found {len(audio_streams)} audio stream)")
            vids = [s for s in streams if s.get("codec_type") == "video"]
            for vs in vids:
                cs = vs.get("color_space", "")
                if cs and cs != "bt709":
                    errs.append(f"broll: {mp4.name} color_space={cs!r}, expected 'bt709'")
    return errs


def lint_avatar_prompts(pack_dir: Path) -> list[str]:
    """Flag trademarked 'android' inside character/prompt files; recommend 'robotic tech-suit avatar'."""
    errs: list[str] = []
    for f in sorted(pack_dir.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in TEXT_EXTS:
            continue
        rel = f.relative_to(pack_dir).as_posix()
        low = rel.lower()
        if not any(tok in low for tok in ("prompt", "character", "avatar", "pixel", "anime", "brand-kit")):
            continue
        txt = f.read_text(encoding="utf-8", errors="ignore")
        if ANDROID_RE.search(txt):
            errs.append(f"prompt_lint: {rel} contains trademarked term 'android'; use 'robotic tech-suit avatar'")
    return errs


def check_archive_names(pack_dir: Path) -> list[str]:
    """Flag banned legacy archive filenames inside pack_dir."""
    errs: list[str] = []
    for f in sorted(pack_dir.rglob("*")):
        if not f.is_file():
            continue
        if is_legacy_drive_package_name(f.name):
            errs.append(f"archive_name: banned legacy archive name {f.name!r}")
    return errs


def validate_pack(
    pack_dir: Path,
    *,
    plan_path: Path | None = None,
    registry_path: Path | None = None,
    probe_media: bool = False,
) -> dict[str, Any]:
    if not pack_dir.is_dir():
        raise FileNotFoundError(f"Pack directory not found: {pack_dir}")
    plan: dict[str, Any] | None = None
    if plan_path is None:
        for cand in (pack_dir / "plan/plan.yaml", pack_dir / "plan.yaml"):
            if cand.is_file():
                plan_path = cand
                break
    if plan_path is not None and plan_path.is_file():
        loaded = _load_structured(plan_path)
        if isinstance(loaded, dict):
            plan = loaded

    errors: list[str] = []
    errors.extend(scan_orphan_blobstore_tokens(pack_dir))
    errors.extend(check_bgm_assets(pack_dir, plan))
    errors.extend(check_anime_layers(pack_dir))
    errors.extend(check_pixel_sprites(pack_dir))
    errors.extend(check_ambients_and_broll(pack_dir, plan, probe_media=probe_media))
    errors.extend(lint_avatar_prompts(pack_dir))
    errors.extend(check_archive_names(pack_dir))

    if registry_path is not None and plan_path is not None:
        checker = REPO_ROOT / "skills/brand-kit-manifest/scripts/brand_logo_authenticity_check.py"
        if checker.is_file():
            cmd = [sys.executable, str(checker), "--registry", str(registry_path), "--pack-dir", str(pack_dir), "--plan", str(plan_path)]
            res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=180)
            if res.returncode != 0:
                detail = (res.stdout + "\n" + res.stderr).strip()
                errors.append(f"brand_logo_authenticity: failed (rc={res.returncode}): {detail}")

    return {"ok": len(errors) == 0, "pack_dir": str(pack_dir), "error_count": len(errors), "errors": errors}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("pack_dir", type=Path)
    ap.add_argument("--plan", type=Path, default=None)
    ap.add_argument("--registry", type=Path, default=None)
    ap.add_argument("--probe-media", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if not args.pack_dir.is_dir():
        print(f"error: pack directory not found: {args.pack_dir}", file=sys.stderr)
        return 2

    try:
        rep = validate_pack(
            args.pack_dir,
            plan_path=args.plan,
            registry_path=args.registry,
            probe_media=args.probe_media,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        for e in rep["errors"]:
            print("FAIL", e)
        print(f"validate_episode_pack_completeness: {'PASS' if rep['ok'] else 'FAIL'} ({rep['error_count']} errors)")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
