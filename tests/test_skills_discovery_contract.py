import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

_MOD_PATH = Path(__file__).resolve().parents[1] / "scripts" / "ci" / "verify_skills_discovery_contract.py"
_SPEC = importlib.util.spec_from_file_location("verify_skills_discovery_contract", _MOD_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_mod = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _mod
_SPEC.loader.exec_module(_mod)

DISCOVERY_SCHEMA_V2 = _mod.DISCOVERY_SCHEMA_V2
compute_router_lock_hash_v2 = _mod.compute_router_lock_hash_v2
validate_discovery_boundary = _mod.validate_discovery_boundary


class ChaosCutSkillsDiscoveryTests(unittest.TestCase):
    def test_root_router_only_discovery_and_v2_hash(self) -> None:
        root = Path(__file__).resolve().parents[1]
        verdict = validate_discovery_boundary(root)
        self.assertTrue(verdict["ok"], msg=verdict["defects"])
        self.assertEqual(len(verdict["router_lock_v2_hash"]), 64)
        self.assertEqual(verdict["wellknown_v2"]["$schema"], DISCOVERY_SCHEMA_V2)
        self.assertEqual(len(verdict["wellknown_v2"]["skills"]), 1)
        self.assertEqual(verdict["wellknown_v2"]["skills"][0]["name"], "video-producer")
        mp = json.loads((root / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(mp["plugins"][0]["license"], "Apache-2.0")

    def test_rejects_bad_source_extra_json_bad_slug_and_malformed_json(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="vsk-disc-test-"))
        try:
            (tmp / "SKILL.md").write_text("---\nname: video-producer\ndescription: Use when testing.\n---\n", encoding="utf-8")
            (tmp / ".claude-plugin").mkdir()
            (tmp / ".claude-plugin/marketplace.json").write_text(
                json.dumps({"plugins": [{"name": "video-producer", "source": "./skills", "skills": ["."]}]}),
                encoding="utf-8",
            )
            (tmp / ".claude-plugin/extra.json").write_text("{}", encoding="utf-8")
            (tmp / "retired_skills.json").write_text(json.dumps({"retired": ["../escape"]}), encoding="utf-8")
            verdict = validate_discovery_boundary(tmp)
            self.assertFalse(verdict["ok"])
            joined = "\n".join(verdict["defects"])
            self.assertIn("source", joined)
            self.assertIn("extra.json", joined)
            self.assertIn("invalid retired skill slug", joined)

            (tmp / ".claude-plugin/marketplace.json").write_text("{bad json", encoding="utf-8")
            verdict2 = validate_discovery_boundary(tmp)
            self.assertFalse(verdict2["ok"])
            self.assertTrue(any("invalid JSON" in d for d in verdict2["defects"]))
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
