"""Checks for #29: AutomatestTrainingComposition walkthrough enhancements and Playwright/Tier-1 docs."""
from __future__ import annotations

import unittest
from pathlib import Path
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

ROOT = Path(__file__).resolve().parents[1]


class TestTrainingWalkthrough29(unittest.TestCase):
    def test_composition_supports_walkthrough_features(self) -> None:
        src = (ROOT / "shared/remotion/AutomatestTrainingComposition.tsx").read_text(encoding="utf-8")
        for needle in (
            "KeyframedFocusBox",
            "focusBoxes?: KeyframedFocusBox[]",
            "fastForward?: FastForwardSpec | null",
            "screenshotShowcase?: ScreenshotShowcaseSpec | null",
            '"cold_open"',
            '"end_card"',
            "presenterVideoSrc?: string | null",
            "masterAudioSrc?: string | null",
            "<Sequence layout=\"none\" from={seg.startFrame}",
            "stageDriftScale",
            "Math.min(rawFocusBox.height, 880 - rawFocusBox.y)",
        ):
            self.assertIn(needle, src)

    def test_skill_documents_playwright_and_generic_gate(self) -> None:
        doc = (overlay_path("skills/automatest-training/SKILL.md")).read_text(encoding="utf-8")
        for needle in (
            "focusBoxes[]",
            "addInitScript",
            "QA_PROFILE=generic",
            "Tier 1",
            "freezedetect",
        ):
            self.assertIn(needle, doc)


if __name__ == "__main__":
    unittest.main()
