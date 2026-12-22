
"""Test helper: resolve paths that moved into private brand overlays.

Old in-repo brand paths (brand skills, brand cards, brand kits and logos,
character packages, episode packs, archived brand templates) resolve from the
repository when present, otherwise from the overlay configured through
AUTOMATEST_BRAIN_DIR / CHAOSCUT_BRAND_OVERLAY_PATH (see shared/scripts/brand_overlay_paths.py).
When neither copy exists the test is skipped, so a checkout without the private
overlays stays green while a checkout with them still runs every check.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = str(REPO_ROOT / "shared" / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import brand_overlay_paths  # noqa: E402


def overlay_path(rel: str) -> Path:
    p = brand_overlay_paths.legacy_path(rel, REPO_ROOT)
    if not p.exists():
        raise unittest.SkipTest(f"private brand overlay content not available: {rel}")
    return p


def overlay_dir_or_repo(rel: str) -> Path:
    """Like overlay_path but never skips (safe to call at import time)."""
    return brand_overlay_paths.legacy_path(rel, REPO_ROOT)
