#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The environment preparation skill names the locked setup commands."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/environment-preparation/SKILL.md"


class TestEnvironmentPreparation(unittest.TestCase):
    def test_skill_names_bootstrap_fetch_doctor_and_fastdvdnet(self) -> None:
        text = SKILL.read_text(encoding="utf-8")
        for needle in (
            "scripts/setup/bootstrap.sh --profile gpu --dry-run",
            "scripts/setup/bootstrap.sh --profile gpu",
            "scripts/setup/fetch_models.py --profile gpu",
            "scripts/setup/fetch_models.py --only fastdvdnet",
            "scripts/setup/doctor.py --profile gpu",
            "docs/setup/models.lock.json",
        ):
            self.assertIn(needle, text)
        self.assertIn("skills/environment-preparation", (ROOT / "references/house/router.md").read_text(encoding="utf-8"))
        self.assertLessEqual(len((ROOT / "SKILL.md").read_text(encoding="utf-8").splitlines()), 60)
