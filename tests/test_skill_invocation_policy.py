# SPDX-License-Identifier: Apache-2.0
"""Unit tests for scripts/ci/check_skill_invocation_policy.py."""
from __future__ import annotations

from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

MODULE_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "ci" / "check_skill_invocation_policy.py"
)
SPEC = importlib.util.spec_from_file_location("check_skill_invocation_policy_w3", MODULE_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)


class TestSkillInvocationPolicy(unittest.TestCase):
    def test_repo_report_only_and_json(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = MOD.main(["--report-only", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["skills_dir_count"], 74)
        self.assertEqual(data["skill_count"], 75)
        self.assertEqual(data["router_count"], 5)
        self.assertEqual(data["leaf_count"], 70)
        self.assertGreater(data["projected_l1_savings_bytes"], 0)
        self.assertGreater(data["violation_count"], 0)

    def test_enforce_passes_when_leaf_skills_configured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "SKILL.md").write_text(
                "---\nname: video-producer\ndescription: Primary router.\n---\n",
                encoding="utf-8",
            )
            leaf_dir = root / "skills" / "sample-leaf"
            (leaf_dir / "agents").mkdir(parents=True)
            (leaf_dir / "SKILL.md").write_text(
                "---\n"
                "name: sample-leaf\n"
                "description: Leaf stage skill.\n"
                "disable-model-invocation: true\n"
                "---\n",
                encoding="utf-8",
            )
            (leaf_dir / "agents" / "openai.yaml").write_text(
                "policy:\n  allow_implicit_invocation: false\n", encoding="utf-8"
            )
            rc = MOD.main(["--repo-root", str(root), "--enforce"])
            self.assertEqual(rc, 0)

    def test_enforce_fails_on_quoted_bool_hidden_router_and_missing_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "SKILL.md").write_text(
                "---\nname: video-producer\ndescription: Primary router.\ndisable-model-invocation: true\n---\n",
                encoding="utf-8",
            )
            leaf_dir = root / "skills" / "bad-leaf"
            leaf_dir.mkdir(parents=True)
            (leaf_dir / "SKILL.md").write_text(
                "---\n"
                "name: bad-leaf\n"
                "description: Leaf stage skill.\n"
                'disable-model-invocation: "true"\n'
                "---\n",
                encoding="utf-8",
            )
            report = MOD.audit_skill_invocation_policy(root)
            codes = {v["code"] for v in report["violations"]}
            self.assertIn("PRIMARY_ROUTER_HIDDEN", codes)
            self.assertIn("INVALID_DISABLE_MODEL_INVOCATION_TYPE", codes)
            self.assertIn("LEAF_SKILL_MISSING_CODEX_SIDECAR", codes)
            self.assertEqual(MOD.main(["--repo-root", str(root), "--enforce"]), 1)

    def test_installed_cache_parity_hookify_guard_and_symlink_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / "src"
            inst = base / "cache" / "1.0.0"
            src.mkdir(parents=True)
            inst.mkdir(parents=True)
            (src / "hook.py").write_text("print('v1')\n", encoding="utf-8")
            (inst / "hook.py").write_text("print('v1')\n", encoding="utf-8")

            ok = MOD.check_installed_cache_parity(src, inst)
            self.assertTrue(ok["in_sync"])
            self.assertEqual(ok["reason"], "OK")

            # Content-only edit without version bump causes digest drift.
            (src / "hook.py").write_text("print('v1-hotfix')\n", encoding="utf-8")
            drifted = MOD.check_installed_cache_parity(src, inst)
            self.assertFalse(drifted["in_sync"])
            self.assertEqual(drifted["reason"], "PLUGIN_CACHE_DIGEST_DRIFT")
            self.assertNotEqual(drifted["source_sha256"], drifted["installed_sha256"])

            # Symlink inside cache tree is rejected fail-closed.
            secret = base / "outside.txt"
            secret.write_text("secret\n", encoding="utf-8")
            (inst / "escape.py").symlink_to(secret)
            sym = MOD.check_installed_cache_parity(src, inst)
            self.assertFalse(sym["in_sync"])
            self.assertEqual(sym["reason"], "SYMLINK_FORBIDDEN")


if __name__ == "__main__":
    unittest.main()
