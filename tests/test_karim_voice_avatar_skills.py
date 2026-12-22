#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Checks for Karim's granular voice, subtitle-ASR and avatar-experiment skills (router coverage is tests/test_skill_router.py)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = [
    "tts-tontaube-english-recipe", "subtitle-asr-draft", "avatar-realistic-heygen-free-tier",
    "avatar-realistic-synthetic-still", "avatar-realistic-musetalk-rejected", "avatar-hyperframes-character-eval",
]


class KarimSkillsTest(unittest.TestCase):
    def test_frontmatter(self):
        for s in SKILLS:
            text = (ROOT / "skills" / s / "SKILL.md").read_text(encoding="utf-8")
            m = re.match(r"---\n(.*?)\n---\n", text, re.S)
            self.assertTrue(m, s)
            self.assertRegex(m.group(1), rf"(?m)^name: {re.escape(s)}$", s)
            self.assertRegex(m.group(1), r"(?m)^description: Use when ", s)

    def test_use_and_dont_use_sections(self):
        for s in SKILLS:
            if s == "subtitle-asr-draft":
                continue
            text = (ROOT / "skills" / s / "SKILL.md").read_text(encoding="utf-8")
            self.assertRegex(text, r"(?mi)^#+ Use when", s)
            self.assertRegex(text, r"(?mi)^#+ Don't use when", s)

    def test_hard_rule_present(self):
        text = (ROOT / "skills" / "avatar-realistic-musetalk-rejected" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("do not use local mouth-repaint lip-sync", text)


if __name__ == "__main__":
    unittest.main()
