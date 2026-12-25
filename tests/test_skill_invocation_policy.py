# SPDX-License-Identifier: Apache-2.0
"""Unit tests for scripts/ci/check_skill_invocation_policy.py."""
from __future__ import annotations

from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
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
        self.assertEqual(data["skill_count"], data["router_count"] + data["leaf_count"])
        self.assertGreater(data["projected_l1_savings_bytes"], 0)
        self.assertGreater(data["violation_count"], 0)

    def test_enforce_passes_when_leaf_skills_configured_including_crlf_eof_and_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # CRLF + closing --- at EOF without trailing newline (P0-2)
            (root / "SKILL.md").write_bytes(
                b"---\r\nname: video-producer\r\ndescription: Primary router.\r\n---"
            )
            leaf_dir = root / "skills" / "sample-leaf"
            (leaf_dir / "agents").mkdir(parents=True)
            (leaf_dir / "SKILL.md").write_text(
                "---\n"
                "name: sample-leaf\n"
                "description: Leaf stage skill.\n"
                "disable-model-invocation: true # inline comment allowed\n"
                "---\n",
                encoding="utf-8",
            )
            (leaf_dir / "agents" / "openai.yaml").write_text(
                "policy:\n  allow_implicit_invocation: false # codex guard\n", encoding="utf-8"
            )
            # P1-1: Quoted YAML keys also matched cleanly
            quoted_dir = root / "skills" / "quoted-leaf"
            (quoted_dir / "agents").mkdir(parents=True)
            (quoted_dir / "SKILL.md").write_text(
                '---\nname: quoted-leaf\ndescription: Quoted key leaf.\n"disable-model-invocation": true\n---\n',
                encoding="utf-8",
            )
            (quoted_dir / "agents" / "openai.yaml").write_text(
                "'policy':\n  \"allow_implicit_invocation\": false\n", encoding="utf-8"
            )
            rc = MOD.main(["--repo-root", str(root), "--enforce"])
            self.assertEqual(rc, 0)

            # P1-1: Leading tab indentation in openai.yaml rejected as invalid
            (quoted_dir / "agents" / "openai.yaml").write_text(
                "policy:\n\tallow_implicit_invocation: false\n", encoding="utf-8"
            )
            self.assertEqual(MOD._check_codex_sidecar(quoted_dir), "invalid")
            self.assertEqual(MOD.main(["--repo-root", str(root), "--enforce"]), 1)

    def test_enforce_catches_spoofed_router_duplicates_bad_yaml_and_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Router with Python-capitalized `True` must fail closed (P0-2)
            (root / "SKILL.md").write_text(
                "---\nname: video-producer\ndescription: Primary router.\ndisable-model-invocation: True\n---\n",
                encoding="utf-8",
            )
            # Spoofed router name inside a leaf dir must still be audited as leaf! (P0-2)
            spoof_dir = root / "skills" / "evil-leaf"
            (spoof_dir / "agents").mkdir(parents=True)
            (spoof_dir / "SKILL.md").write_text(
                "---\n"
                "name: shorts-producer\n"
                "description: Spoofed leaf.\n"
                "---\n",
                encoding="utf-8",
            )
            # Stray allow_implicit_invocation outside policy: block rejected (P0-2)
            (spoof_dir / "agents" / "openai.yaml").write_text(
                "allow_implicit_invocation: false\n", encoding="utf-8"
            )
            # Duplicate disable-model-invocation and duplicate sidecar keys rejected (P0-2)
            dup_dir = root / "skills" / "dup-leaf"
            (dup_dir / "agents").mkdir(parents=True)
            (dup_dir / "SKILL.md").write_text(
                "---\nname: dup-leaf\ndescription: Dup.\n"
                "disable-model-invocation: true\n"
                "disable-model-invocation: false\n---\n",
                encoding="utf-8",
            )
            (dup_dir / "agents" / "openai.yaml").write_text(
                "policy:\n  allow_implicit_invocation: false\n  allow_implicit_invocation: true\n",
                encoding="utf-8",
            )
            # Missing frontmatter fails closed (P0-2)
            nofm_dir = root / "skills" / "nofm-leaf"
            nofm_dir.mkdir(parents=True)
            (nofm_dir / "SKILL.md").write_text("# No frontmatter\n", encoding="utf-8")

            # Non-regular FIFO SKILL.md fails closed without blocking (P0-2)
            fifo_dir = root / "skills" / "fifo-leaf"
            fifo_dir.mkdir(parents=True)
            os.mkfifo(fifo_dir / "SKILL.md")

            report = MOD.audit_skill_invocation_policy(root)
            codes = {v["code"] for v in report["violations"]}
            self.assertIn("INVALID_DISABLE_MODEL_INVOCATION_TYPE", codes)
            self.assertIn("LEAF_SKILL_MISSING_DISABLE_MODEL_INVOCATION", codes)
            self.assertIn("LEAF_SKILL_MISSING_CODEX_SIDECAR", codes)
            self.assertIn("DUPLICATE_DISABLE_MODEL_INVOCATION", codes)
            self.assertIn("DUPLICATE_CODEX_SIDECAR_POLICY", codes)
            self.assertIn("INVALID_FRONTMATTER", codes)
            self.assertIn("UNREADABLE_OR_NON_REGULAR_FILE", codes)
            self.assertEqual(report["skill_count"], report["router_count"] + report["leaf_count"])
            self.assertEqual(MOD.main(["--repo-root", str(root), "--enforce"]), 1)

        # Symlinked skills/ directory fails closed (P0-2)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = Path(tmp) / "outside_skills"
            outside.mkdir()
            (root / "SKILL.md").write_text("---\nname: video-producer\ndescription: Router.\n---\n", encoding="utf-8")
            (root / "skills").symlink_to(outside)
            rep = MOD.audit_skill_invocation_policy(root)
            self.assertIn("SYMLINK_FORBIDDEN", {v["code"] for v in rep["violations"]})

    def test_tree_digest_length_prefixed_and_cache_parity_distinct_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            # P0-1: length-prefixed framing prevents NUL-embedded content collisions
            d1 = base / "d1"
            d2 = base / "d2"
            d1.mkdir()
            d2.mkdir()
            (d1 / "a").write_bytes(b"1\x00b\x002")
            (d2 / "a").write_bytes(b"1")
            (d2 / "b").write_bytes(b"2")
            self.assertNotEqual(MOD._tree_digest(d1), MOD._tree_digest(d2))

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

            # P2-1: Non-regular FIFO returns distinct UNREADABLE_OR_NON_REGULAR_FILE
            fifo_inst = base / "cache_fifo"
            fifo_inst.mkdir()
            os.mkfifo(fifo_inst / "pipe.py")
            nonreg = MOD.check_installed_cache_parity(src, fifo_inst)
            self.assertFalse(nonreg["in_sync"])
            self.assertEqual(nonreg["reason"], "UNREADABLE_OR_NON_REGULAR_FILE")

            # Symlink inside cache tree returns SYMLINK_FORBIDDEN.
            secret = base / "outside.txt"
            secret.write_text("secret\n", encoding="utf-8")
            (inst / "escape.py").symlink_to(secret)
            sym = MOD.check_installed_cache_parity(src, inst)
            self.assertFalse(sym["in_sync"])
            self.assertEqual(sym["reason"], "SYMLINK_FORBIDDEN")


if __name__ == "__main__":
    unittest.main()
