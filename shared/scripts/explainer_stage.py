#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Wave-7 deterministic `seekTo(t)` dual-aspect stage contract & zero-config `repo-ingest` payload (#19).

Strictly Brand v1.1 / neutral tokens only; firewalls cloned third-party YouTube channel templates and cloud edge-tts.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import tomllib
from pathlib import Path
from typing import Any

BRAND_V11_TOKENS: dict[str, str] = {
    "bg": "#00263F",
    "surface": "#053352",
    "primary": "#0060A8",
    "accent": "#0094E0",
    "signal": "#FFB547",
    "ink": "#F8FAFC",
}

BLOCKED_CHANNEL_TEMPLATES = frozenset({
    "vox", "kurzgesagt", "fern", "3blue1brown", "veritasium", "lemmino", "johnny-harris",
})
BLOCKED_TTS_PROVIDERS = frozenset({"edge-tts", "edge_tts", "elevenlabs"})


def assert_brand_clean_stage_config(cfg: dict[str, Any]) -> None:
    """Firewall cloned third-party channel templates and cloud edge-tts voices (#19)."""
    tmpl = str(cfg.get("template") or cfg.get("style_template") or "").strip().lower()
    if tmpl in BLOCKED_CHANNEL_TEMPLATES:
        raise ValueError(f"Third-party YouTube channel template firewalled: {tmpl!r}")
    tts = str(cfg.get("tts_engine") or cfg.get("tts") or "").strip().lower()
    if tts in BLOCKED_TTS_PROVIDERS:
        raise ValueError(f"Cloud TTS provider firewalled for owner voice: {tts!r}")


def seek_to_state(frame_index: int, fps: float = 30.0, *, duration_s: float = 10.0) -> dict[str, Any]:
    """Deterministic `window.seekTo(i / fps)` stage state producing bit-identical frame hashes across runs."""
    if fps <= 0 or duration_s <= 0:
        raise ValueError("fps and duration_s must be positive")
    if frame_index < 0:
        raise ValueError("frame_index must be non-negative")
    t = frame_index / float(fps)
    progress = min(1.0, max(0.0, t / float(duration_s)))
    # Purely deterministic closed-form transforms (zero wall-clock / Math.random)
    camera_z = round(5.0 - 0.8 * math.sin(progress * math.pi), 6)
    orbit_rad = round(progress * 2.0 * math.pi, 6)
    accent_pulse = round(0.5 + 0.5 * math.cos(progress * 4.0 * math.pi), 6)
    return {
        "frame": frame_index,
        "fps": float(fps),
        "t": round(t, 6),
        "progress": round(progress, 6),
        "camera_z": camera_z,
        "orbit_rad": orbit_rad,
        "accent_pulse": accent_pulse,
        "palette": dict(BRAND_V11_TOKENS),
    }


def render_seek_frame_hash(
    frame_index: int,
    fps: float = 30.0,
    *,
    width: int = 1920,
    height: int = 1080,
    payload: dict[str, Any] | None = None,
) -> str:
    """Compute a deterministic SHA-256 frame hash for `seekTo(i / fps)` verification across repeated runs."""
    state = seek_to_state(frame_index, fps=fps)
    canonical = json.dumps(
        {"viewport": [width, height], "state": state, "payload": payload or {}},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def encode_payload_b64url(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_payload_b64url(token: str) -> dict[str, Any]:
    s = token.strip()
    if s.startswith("?payload="):
        s = s[len("?payload=") :]
    pad = "=" * ((4 - len(s) % 4) % 4)
    return json.loads(base64.urlsafe_b64decode((s + pad).encode("ascii")).decode("utf-8"))


def repo_ingest_payload(repo_dir: str | Path) -> dict[str, Any]:
    """Zero-config repository metadata extractor producing a deterministic `?payload=` launch-video query (#19)."""
    root = Path(repo_dir).resolve()
    name = root.name
    version = "0.0.0"
    description = ""
    license_id = "UNKNOWN"
    entrypoints: list[str] = []

    pyp = root / "pyproject.toml"
    pkg = root / "package.json"
    if pyp.is_file():
        data = tomllib.loads(pyp.read_text(encoding="utf-8"))
        proj = data.get("project") or {}
        name = str(proj.get("name") or name)
        version = str(proj.get("version") or version)
        description = str(proj.get("description") or "")
        lic = proj.get("license")
        license_id = str(lic.get("text") if isinstance(lic, dict) else (lic or license_id))
        entrypoints = sorted((proj.get("scripts") or {}).keys())
    elif pkg.is_file():
        data = json.loads(pkg.read_text(encoding="utf-8"))
        name = str(data.get("name") or name)
        version = str(data.get("version") or version)
        description = str(data.get("description") or "")
        license_id = str(data.get("license") or license_id)
        entrypoints = sorted((data.get("scripts") or {}).keys())

    payload = {
        "schema": "chaoscut.repo_ingest_payload.v1",
        "name": name,
        "version": version,
        "description": description[:240],
        "license": license_id,
        "entrypoints": entrypoints[:12],
        "palette": dict(BRAND_V11_TOKENS),
    }
    encoded = encode_payload_b64url(payload)
    return {"payload": payload, "query": f"?payload={encoded}", "base64url": encoded}
