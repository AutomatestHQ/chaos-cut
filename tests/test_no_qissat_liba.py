# SPDX-License-Identifier: Apache-2.0
"""Regression test: forbid the retired Arabic 'Game Story' phrase across skills, brand kits, templates, and episodes."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

REPO_ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_RE = re.compile("\u0642\u0635\u0629[ _]\u0644\u0639\u0628\u0629")


class TestNoRetiredArabicSeriesTagline(unittest.TestCase):
    def test_zero_occurrences_across_tree(self) -> None:
        hits: list[str] = []
        for sub in ("skills", "shared/brand", "templates", "episodes"):
            base = REPO_ROOT / sub
            if not base.exists():
                continue
            for p in base.rglob("*"):
                if not p.is_file():
                    continue
                if p.suffix.lower() not in (".md", ".json", ".yaml", ".yml", ".tsx", ".ts", ".py", ".sh", ".srt", ".txt"):
                    continue
                txt = p.read_text(encoding="utf-8", errors="ignore")
                if FORBIDDEN_RE.search(txt):
                    hits.append(str(p.relative_to(REPO_ROOT)))
        self.assertEqual(hits, [], f"Forbidden Arabic tagline found in: {hits}")

    def test_schema_and_brand_exclude_retired_badge(self) -> None:
        schema_path = overlay_path("skills/omg-shorts/references/episode-config.schema.json")
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        badge_enum = schema["properties"]["seriesBadge"]["enum"]
        self.assertIsInstance(badge_enum, list)
        self.assertEqual(len(badge_enum), 1)
        self.assertIsInstance(badge_enum[0], str)
        self.assertIsNone(FORBIDDEN_RE.search(badge_enum[0]))
        self.assertNotIn("#", badge_enum[0])
        self.assertIn(badge_enum[0], {"RETRO // GAME STORY", "OMG // GAME STORY"})

        brand_path = REPO_ROOT / "shared/brand/brand.json"
        brand = json.loads(brand_path.read_text(encoding="utf-8"))
        self.assertNotIn("seriesBadgeAr", brand)


if __name__ == "__main__":
    unittest.main()
