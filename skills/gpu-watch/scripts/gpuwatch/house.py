"""House numbers for gpuwatch. Source: the repo's shared/house-standards.json, or the copy the installer puts next to
this package (PREFIX/lib/house-standards.json). GPUWATCH_HOUSE overrides the path. Nothing here stores a threshold."""
from __future__ import annotations

import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
_cache: dict = {}


def house_path() -> Path:
    env = os.environ.get("GPUWATCH_HOUSE")
    if env:
        return Path(env)
    cands = [HERE.parent / "house-standards.json"]
    if len(HERE.parents) > 3:
        cands.append(HERE.parents[3] / "shared" / "house-standards.json")
    for c in cands:
        if c.is_file():
            return c
    raise FileNotFoundError("house-standards.json not found next to the package or in the repo; set GPUWATCH_HOUSE")


def load(path: Path | None = None) -> dict:
    p = Path(path) if path else house_path()
    k = str(p)
    if k not in _cache:
        _cache[k] = json.loads(p.read_text(encoding="utf-8"))
    return _cache[k]


def get(key: str, default=None, data: dict | None = None):
    node = data if data is not None else load()
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            if default is not None:
                return default
            raise KeyError(key)
        node = node[part]
    return node


def vram_limits(data: dict | None = None) -> dict:
    """Same derivation as shared/scripts/house_standards.vram_limits (single key workstation.vram.peak_ceiling_gb)."""
    v = get("workstation.vram", data=data)
    gate = int(round(float(v["peak_ceiling_gb"]) * float(v["gate_mib_per_gb"])))
    return {"gate_mib": gate, "guard_mib": gate - int(v["guard_margin_mib"])}


def watch(key: str, data: dict | None = None):
    return get("workstation.watch." + key, data=data)
