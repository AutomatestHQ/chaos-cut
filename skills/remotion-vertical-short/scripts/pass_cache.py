#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Per-pass input hashing for Remotion 3-pass renders (Issue #36).

Computes deterministic SHA-256 digests for `clean` (overlay-free) and `alpha` (presenter matte
in final-frame coords) passes so overlay-only tweaks (captions, callouts, pixel character, words.json)
can reuse unchanged `clean` and `alpha` renders instead of re-rendering all 3 passes.

Usage:
  pass_cache.py digest --remotion-dir remotion --comp COMP --pass clean|alpha
  pass_cache.py check  --remotion-dir remotion --comp COMP --pass clean|alpha --cache-file FILE --output-file VID
  pass_cache.py write  --remotion-dir remotion --comp COMP --pass clean|alpha --cache-file FILE
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

SCHEMA_ID = "retro.remotion_pass_cache.v1"

# Source modules whose edits affect overlays (`full` pass) only, never `clean` or `alpha`.
OVERLAY_ONLY_STEMS = {
    "PhraseCaption",
    "CalloutDock",
    "Callout",
    "PixelCharacter",
    "SpriteTrack",
    "spriteMotion",
    "bidiRuns",
    "export_overlays",
}

CLEAN_EXTRA_CODE_DEPS = {"theme", "layout", "PresenterFrame", "ColdOpen", "EndCard", "AnimatedStudioBg", "Short", "Root", "index", "fonts"}
ALPHA_CODE_STEMS = {"PresenterFrame", "layout", "theme", "Root", "index"}


def _fingerprint_file(path: Path) -> dict[str, Any]:
    """Fast deterministic fingerprint (size, mtime_ns, and head+tail SHA-256) for media/code files."""
    if not path.is_file():
        return {"exists": False}
    st = path.stat()
    h = hashlib.sha256()
    chunk = 65536
    with path.open("rb") as fh:
        head = fh.read(chunk)
        h.update(head)
        if st.st_size > chunk:
            fh.seek(max(chunk, st.st_size - chunk))
            h.update(fh.read(chunk))
    return {"exists": True, "size": st.st_size, "mtime_ns": st.st_mtime_ns, "edge_sha256": h.hexdigest()}


def _sha256_bytes(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            blk = fh.read(131072)
            if not blk:
                break
            h.update(blk)
    return h.hexdigest()


def _norm_clean_storyboard(sb: dict[str, Any]) -> dict[str, Any]:
    """Strip overlay-only fields (`groups`, `pixel`, `pixelMotion`, `callouts`, `alpha`) for `clean` pass hashing."""
    shots = []
    for s in sb.get("shots") or []:
        if not isinstance(s, dict):
            continue
        shots.append({
            k: s.get(k)
            for k in ("from", "to", "layout", "src", "broll", "trimBefore", "zoom")
            if k in s
        })
    out: dict[str, Any] = {
        k: sb.get(k)
        for k in ("cold_frames", "overlap_frames", "speech_frames", "outro_frames", "title", "badge", "hook_text_frame0", "sfx", "duck")
        if k in sb
    }
    out["shots"] = shots
    return out


def _norm_alpha_storyboard(sb: dict[str, Any]) -> dict[str, Any]:
    """Keep only timing and presenter matte geometry for `alpha` pass hashing."""
    shots = []
    for s in sb.get("shots") or []:
        if not isinstance(s, dict):
            continue
        if s.get("layout") in ("presenter", "split") or s.get("alpha"):
            shots.append({
                k: s.get(k)
                for k in ("from", "to", "layout", "alpha", "trimBefore", "zoom")
                if k in s
            })
        else:
            shots.append({"from": s.get("from"), "to": s.get("to"), "layout": s.get("layout")})
    return {
        "cold_frames": sb.get("cold_frames"),
        "overlap_frames": sb.get("overlap_frames"),
        "speech_frames": sb.get("speech_frames"),
        "outro_frames": sb.get("outro_frames"),
        "shots": shots,
    }


def _norm_alpha_short_tsx(path: Path) -> str:
    """For `alpha`, only structural ShotView/PresenterFrame/Short pass logic matters, not caption/sprite JSX props."""
    return _sha256_bytes(path)


def _src_files_for_pass(src_dir: Path, pass_name: str) -> list[tuple[str, str]]:
    if not src_dir.is_dir():
        return []
    out: list[tuple[str, str]] = []
    for p in sorted(src_dir.rglob("*")):
        if not p.is_file() or p.suffix not in (".ts", ".tsx", ".css", ".json"):
            continue
        stem = p.stem
        if stem in OVERLAY_ONLY_STEMS:
            continue
        if pass_name == "alpha":
            if stem not in ALPHA_CODE_STEMS and p.name != "Short.tsx":
                continue
        rel = str(p.relative_to(src_dir))
        out.append((rel, _sha256_bytes(p)))
    return out


def compute_pass_digest(remotion_dir: Path, comp_id: str, pass_name: str) -> dict[str, Any]:
    if pass_name not in ("clean", "alpha"):
        raise ValueError(f"pass must be 'clean' or 'alpha', got {pass_name!r}")
    rdir = Path(remotion_dir).resolve()
    pub = rdir / "public"
    sb_path = pub / "data" / "storyboard.json"
    if not sb_path.is_file():
        raise FileNotFoundError(f"missing storyboard.json under {rdir}")
    sb = json.loads(sb_path.read_text(encoding="utf-8"))

    payload: dict[str, Any] = {"schema": SCHEMA_ID, "comp_id": comp_id, "pass": pass_name}
    for rel in ("brand/brand-kit.json", "brand/house-standards.json"):
        p = pub / rel
        if p.is_file():
            payload[rel] = _sha256_bytes(p)

    media_refs: list[str] = []
    if pass_name == "clean":
        payload["storyboard"] = _norm_clean_storyboard(sb)
        for s in sb.get("shots") or []:
            for k in ("src", "broll"):
                if isinstance(s.get(k), str) and s[k]:
                    media_refs.append(s[k])
        for static_audio in ("audio/bgm.wav", "audio/voice_edit.wav"):
            if (pub / static_audio).is_file():
                media_refs.append(static_audio)
        for item in sb.get("sfx") or []:
            if isinstance(item, (list, tuple)) and len(item) >= 2 and isinstance(item[1], str):
                media_refs.append(f"audio/sfx/{item[1]}.wav")
    else:
        payload["storyboard"] = _norm_alpha_storyboard(sb)
        for s in sb.get("shots") or []:
            if isinstance(s.get("alpha"), str) and s["alpha"]:
                media_refs.append(s["alpha"])

    payload["media"] = {ref: _fingerprint_file(pub / ref) for ref in sorted(set(media_refs))}
    payload["src"] = _src_files_for_pass(rdir / "src", pass_name)

    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return {"schema": SCHEMA_ID, "comp_id": comp_id, "pass": pass_name, "digest": digest, "media_count": len(payload["media"]), "src_count": len(payload["src"])}


def check_cache(remotion_dir: Path, comp_id: str, pass_name: str, cache_file: Path, output_file: Path) -> tuple[bool, dict[str, Any]]:
    info = compute_pass_digest(remotion_dir, comp_id, pass_name)
    out_ok = output_file.is_file() and output_file.stat().st_size > 0
    if not out_ok or not cache_file.is_file():
        return False, {**info, "hit": False, "reason": "missing output or cache file"}
    try:
        prev = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, {**info, "hit": False, "reason": "unreadable cache file"}
    hit = prev.get("digest") == info["digest"] and prev.get("pass") == pass_name and prev.get("comp_id") == comp_id
    return hit, {**info, "hit": hit, "cached_digest": prev.get("digest")}


def write_cache(remotion_dir: Path, comp_id: str, pass_name: str, cache_file: Path) -> dict[str, Any]:
    info = compute_pass_digest(remotion_dir, comp_id, pass_name)
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    return info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pass-level input digest cache for Remotion clean/alpha passes")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("digest", "check", "write"):
        sp = sub.add_parser(name)
        sp.add_argument("--remotion-dir", type=Path, required=True)
        sp.add_argument("--comp", required=True)
        sp.add_argument("--pass", dest="pass_name", required=True, choices=("clean", "alpha"))
        if name in ("check", "write"):
            sp.add_argument("--cache-file", type=Path, required=True)
        if name == "check":
            sp.add_argument("--output-file", type=Path, required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "digest":
            print(json.dumps(compute_pass_digest(a.remotion_dir, a.comp, a.pass_name), indent=2))
            return 0
        if a.cmd == "write":
            print(json.dumps(write_cache(a.remotion_dir, a.comp, a.pass_name, a.cache_file), indent=2))
            return 0
        if a.cmd == "check":
            hit, res = check_cache(a.remotion_dir, a.comp, a.pass_name, a.cache_file, a.output_file)
            print(json.dumps(res, indent=2))
            return 0 if hit else 1
    except (OSError, ValueError) as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
