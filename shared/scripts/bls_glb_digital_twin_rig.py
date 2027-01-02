#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bilingual EN + Egyptian-AR 3D GLB Digital Twin Morph-Target Rig & Bilabial Viseme Solver."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
import math
import struct

GLB_MAGIC = 0x46546C67
GLB_VERSION = 2
JSON_CHUNK_TYPE = 0x4E4F534A
BIN_CHUNK_TYPE = 0x004E4942

VISEMES_15: tuple[str, ...] = (
    "Rest", "Mm", "Fv", "Th", "Dd", "Ch", "Ee", "Eh", "Ah", "Oh", "Ooh", "Aside", "BlinkL", "BlinkR", "BrowUp"
)
OPEN_VOWELS: frozenset[str] = frozenset({"Ee", "Eh", "Ah", "Oh", "Ooh"})
BILABIAL_CHARS: frozenset[str] = frozenset({"m", "b", "p", "\u0645", "\u0628", "\u067e"})

BANNED_AVATAR_PACKAGES: frozenset[str] = frozenset({
    "musetalk", "wav2lip", "sadtalker", "insightface", "buffalo_l", "antelopev2",
    "gfpgan", "codeformer", "latentsync", "syncnet", "ben3", "dinov3", "sculta", "jolteon", "bonedry",
})


@dataclass(frozen=True)
class TimedWord:
    text: str
    start_s: float
    end_s: float


@dataclass(frozen=True)
class VisemeKey:
    time_s: float
    viseme: str
    blink: float
    pitch_nod_deg: float
    yaw_deg: float = 0.0


def _splitmix64(x: int) -> int:
    z = (x + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    return (z ^ (z >> 31)) & 0xFFFFFFFFFFFFFFFF


def assert_clean_twin_dependencies(packages: Sequence[str], *, hand_occludes_mouth: bool = False) -> None:
    if hand_occludes_mouth:
        raise ValueError("OCCLUSION_DISQUALIFIED_MOUTH_ANIMATION")
    tainted = sorted(p for p in packages if p.lower() in BANNED_AVATAR_PACKAGES)
    if tainted:
        raise PermissionError(f"BANNED_AVATAR_PACKAGE:{','.join(tainted)}")


def word_to_visemes_bilingual(word: str) -> list[str]:
    clean = word.strip().lower()
    if not clean:
        return ["Rest"]
    out: list[str] = []
    i = 0
    while i < len(clean):
        pair = clean[i : i + 2]
        ch = clean[i]
        if pair in ("th",):
            out.append("Th")
            i += 2
            continue
        if pair in ("sh", "ch"):
            out.append("Ch")
            i += 2
            continue
        if pair in ("oo",):
            out.append("Ooh")
            i += 2
            continue
        if pair in ("ee", "ea"):
            out.append("Ee")
            i += 2
            continue
        if ch in BILABIAL_CHARS:
            out.append("Mm")
        elif ch in ("f", "v", "\u0641"):
            out.append("Fv")
        elif ch in ("\u062b", "\u0630", "\u0638"):
            out.append("Th")
        elif ch in ("s", "z", "j", "\u0634", "\u062c", "\u0633", "\u0632", "\u0635"):
            out.append("Ch")
        elif ch in ("t", "d", "n", "l", "r", "\u062a", "\u062f", "\u0637", "\u0636", "\u0646", "\u0644", "\u0631"):
            out.append("Dd")
        elif ch in ("i", "y", "\u064a", "\u0650"):
            out.append("Ee")
        elif ch in ("e", "\u0649"):
            out.append("Eh")
        elif ch in ("a", "\u0627", "\u0623", "\u0625", "\u0639", "\u062d", "\u064e"):
            out.append("Ah")
        elif ch in ("o",):
            out.append("Oh")
        elif ch in ("u", "w", "\u0648", "\u064f"):
            out.append("Ooh")
        i += 1
    return out or ["Rest"]


def compile_bilabial_dominant_track(words: Sequence[TimedWord], *, seed: int = 20270101) -> list[VisemeKey]:
    keys: list[VisemeKey] = []
    rng = seed
    for w_idx, tw in enumerate(words):
        if isinstance(tw.start_s, bool) or isinstance(tw.end_s, bool):
            raise ValueError("word timestamps must be finite real numbers")
        if not (math.isfinite(tw.start_s) and math.isfinite(tw.end_s)):
            raise ValueError(f"word timestamps must be finite: start_s={tw.start_s!r}, end_s={tw.end_s!r}")
        if tw.end_s < tw.start_s:
            raise ValueError(f"word end_s ({tw.end_s}) must be >= start_s ({tw.start_s})")
        raw_vis = word_to_visemes_bilingual(tw.text)
        has_bilabial_char = any(c in BILABIAL_CHARS for c in tw.text.lower())
        if has_bilabial_char and "Mm" not in raw_vis:
            raw_vis.insert(0, "Mm")
        weights = [2.0 if v in OPEN_VOWELS else 1.2 if v == "Mm" else 1.0 for v in raw_vis]
        total_w = sum(weights)
        dur = max(0.04, tw.end_s - tw.start_s)
        cursor = tw.start_s
        for idx, (vis, wt) in enumerate(zip(raw_vis, weights)):
            rng = _splitmix64(rng + w_idx * 31 + idx)
            blink_cost = 8 if vis in OPEN_VOWELS else 1
            blink = 1.0 if (blink_cost <= 1 and (rng % 11 == 0)) else 0.0
            nod = 2.5 if vis in OPEN_VOWELS else 0.0
            keys.append(VisemeKey(time_s=round(cursor, 4), viseme=vis, blink=blink, pitch_nod_deg=nod, yaw_deg=0.0))
            cursor += dur * (wt / total_w)
    keys.append(
        VisemeKey(
            time_s=round((words[-1].end_s + 0.05) if words else 0.0, 4),
            viseme="Rest",
            blink=0.0,
            pitch_nod_deg=0.0,
            yaw_deg=0.0,
        )
    )
    return keys


def build_twin_bust_glb_bytes(*, glasses_ior: float = 1.52) -> bytes:
    if not (1.30 <= glasses_ior <= 1.90):
        raise ValueError("glasses_ior must be in [1.30, 1.90]")
    positions = struct.pack("<9f", 0.0, 0.25, 0.0, -0.18, -0.15, 0.08, 0.18, -0.15, 0.08)
    while len(positions) % 4 != 0:
        positions += b"\x00"
    gltf = {
        "asset": {"version": "2.0", "generator": "ChaosCut-BLS-TwinRig-CleanRoom"},
        "extensionsUsed": ["KHR_materials_ior", "KHR_materials_specular"],
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "MohabTwinBust", "mesh": 0}],
        "materials": [
            {
                "name": "EyeglassesDielectric",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [0.94, 0.97, 1.0, 0.22],
                    "metallicFactor": 0.0,
                    "roughnessFactor": 0.04,
                },
                "extensions": {
                    "KHR_materials_ior": {"ior": round(glasses_ior, 3)},
                    "KHR_materials_specular": {"specularFactor": 1.0},
                },
            }
        ],
        "meshes": [
            {
                "name": "BustHeadMesh",
                "primitives": [{"attributes": {"POSITION": 0}, "material": 0}],
                "extras": {"targetNames": list(VISEMES_15)},
            }
        ],
        "buffers": [{"byteLength": len(positions)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(positions)}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [-0.18, -0.15, 0.0],
                "max": [0.18, 0.25, 0.08],
            }
        ],
    }
    jb = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(jb) % 4 != 0:
        jb += b" "
    total_len = 12 + 8 + len(jb) + 8 + len(positions)
    header = struct.pack("<III", GLB_MAGIC, GLB_VERSION, total_len)
    jchunk = struct.pack("<II", len(jb), JSON_CHUNK_TYPE) + jb
    bchunk = struct.pack("<II", len(positions), BIN_CHUNK_TYPE) + positions
    return header + jchunk + bchunk
