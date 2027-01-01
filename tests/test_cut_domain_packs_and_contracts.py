# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ChaosCut <=32-skill domain packs & deduplicated sprite contract."""
from __future__ import annotations

import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class CutDomainPacksAndContractsTest(unittest.TestCase):
    def test_domain_packs_partition_74_skills_under_32_cap(self) -> None:
        manifest = json.loads((ROOT / "packs/domain_packs.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], "chaoscut-copilot-domain-packs/v1")
        self.assertEqual(manifest["copilot_cli_max_skills_per_pack"], 32)
        packs = manifest["packs"]
        counts = [len(v) for v in packs.values()]
        self.assertEqual(counts, [23, 24, 27])
        self.assertTrue(all(c <= 32 for c in counts))
        all_skills = [s for v in packs.values() for s in v]
        self.assertEqual(len(all_skills), 74)
        self.assertEqual(len(set(all_skills)), 74)

    def test_sprite_contract_fits_sub_24kb_slice_budget(self) -> None:
        contract = (ROOT / "shared/contracts/pixel-companion-sprite-states.md").read_text(encoding="utf-8")
        self.assertLess(len(contract.encode("utf-8")), 24576)
        self.assertIn("640x640", contract)
        self.assertIn("verify_pixel_character_package.py", contract)
        self.assertNotIn("\u2014", contract)


if __name__ == "__main__":
    unittest.main()
