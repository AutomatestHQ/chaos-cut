import unittest
from pathlib import Path

from scripts.ci.verify_skills_discovery_contract import (
    DISCOVERY_SCHEMA_V2,
    compute_router_lock_hash_v2,
    validate_discovery_boundary,
)


class ChaosCutSkillsDiscoveryTests(unittest.TestCase):
    def test_root_router_only_discovery_and_v2_hash(self) -> None:
        root = Path(__file__).resolve().parents[1]
        verdict = validate_discovery_boundary(root)
        self.assertTrue(verdict["ok"], msg=verdict["defects"])
        self.assertEqual(len(verdict["router_lock_v2_hash"]), 64)
        self.assertEqual(verdict["wellknown_v2"]["$schema"], DISCOVERY_SCHEMA_V2)
        self.assertEqual(len(verdict["wellknown_v2"]["skills"]), 1)
        self.assertEqual(verdict["wellknown_v2"]["skills"][0]["name"], "video-producer")


if __name__ == "__main__":
    unittest.main()
