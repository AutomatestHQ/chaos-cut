"""Unit tests for shared/scripts/codegraph_remotion_impact_gate.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import codegraph_remotion_impact_gate as gate  # noqa: E402


class TestCodeGraphRemotionImpactGate(unittest.TestCase):
    def _make_sample_repo(self, root: Path) -> None:
        (root / "brand").mkdir(parents=True)
        (root / "brand" / "registry.json").write_text('{"brand": "brand/brand.json"}\n', encoding="utf-8")
        (root / "brand" / "brand.json").write_text('{"brandName": "Example Studio"}\n', encoding="utf-8")
        (root / "src" / "compositions").mkdir(parents=True)
        (root / "src" / "OfficialLogoSuite.tsx").write_text(
            "export const OfficialLogoSuite = () => null;\n", encoding="utf-8"
        )
        (root / "src" / "compositions" / "ColdOpen.tsx").write_text(
            "import { OfficialLogoSuite } from '../OfficialLogoSuite';\n"
            "const REG = 'brand/registry.json';\n"
            "export const ColdOpen = () => OfficialLogoSuite();\n",
            encoding="utf-8",
        )
        (root / "src" / "compositions" / "Outro.tsx").write_text(
            "export const Outro = () => null;\n", encoding="utf-8"
        )
        (root / "node_modules" / "pkg").mkdir(parents=True)
        (root / "node_modules" / "pkg" / "index.js").write_text("module.exports = {};\n", encoding="utf-8")

    def test_cross_language_graph_and_skipped_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_sample_repo(root)
            (root / "shared" / "scripts").mkdir(parents=True)
            (root / "shared" / "scripts" / "audio_bus.py").write_text(
                "import helper, os\nfrom . import sub\nSTD = 'house-standards.json'\n",
                encoding="utf-8",
            )
            (root / "shared" / "scripts" / "helper.py").write_text("X = 1\n", encoding="utf-8")
            (root / "shared" / "scripts" / "sub.py").write_text("Y = 2\n", encoding="utf-8")
            (root / "shared" / "house-standards.json").write_text("{}\n", encoding="utf-8")
            graph = gate.build_remotion_dependency_graph(root)
            self.assertEqual(graph["completeness"], "COMPLETE")
            self.assertIn("brand/registry.json", graph["nodes"])
            self.assertIn("brand/brand.json", graph["edges"]["brand/registry.json"])
            self.assertIn("shared/scripts/helper.py", graph["edges"]["shared/scripts/audio_bus.py"])
            self.assertIn("shared/scripts/sub.py", graph["edges"]["shared/scripts/audio_bus.py"])
            self.assertIn("shared/house-standards.json", graph["edges"]["shared/scripts/audio_bus.py"])
            self.assertFalse(any("node_modules" in n for n in graph["nodes"]))
            self.assertIn("src/compositions/ColdOpen.tsx", graph["reverse_edges"]["src/OfficialLogoSuite.tsx"])

    def test_brand_audio_and_unknown_changes_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_sample_repo(root)
            (root / "audio_bus.py").write_text("X = 1\n", encoding="utf-8")
            graph = gate.build_remotion_dependency_graph(root)

            radius = gate.compute_episode_blast_radius(graph, ["./src/OfficialLogoSuite.tsx"])
            self.assertTrue(radius["mandatory_full_gate"])
            self.assertEqual(radius["required_gates"], ["qa_gate.sh", "publish_gate.py"])
            self.assertIn("src/compositions/ColdOpen.tsx", radius["affected_compositions"])
            self.assertEqual(radius["skippable_renders"], [])

            audio_radius = gate.compute_episode_blast_radius(graph, ["audio_bus.py"])
            self.assertTrue(audio_radius["mandatory_full_gate"])

            unk_radius = gate.compute_episode_blast_radius(graph, ["deleted/missing.tsx"])
            self.assertTrue(unk_radius["mandatory_full_gate"])
            self.assertEqual(unk_radius["unknown_changed_files"], ["deleted/missing.tsx"])
            self.assertEqual(unk_radius["skippable_renders"], [])

            abs_radius = gate.compute_episode_blast_radius(graph, ["/abs/outside.tsx"])
            self.assertTrue(abs_radius["mandatory_full_gate"])
            self.assertIn("/abs/outside.tsx", abs_radius["unknown_changed_files"])

    def test_isolated_change_allows_selective_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_sample_repo(root)
            graph = gate.build_remotion_dependency_graph(root)
            radius = gate.compute_episode_blast_radius(graph, ["src/compositions/Outro.tsx"])
            self.assertFalse(radius["mandatory_full_gate"])
            self.assertIn("src/OfficialLogoSuite.tsx", radius["skippable_renders"])

    def test_long_multiline_import_syntax_and_dynamic_completeness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.ts").write_text("export const a = 1;\n", encoding="utf-8")
            (root / "b.ts").write_text("export const b = 2;\n", encoding="utf-8")
            (root / "index.ts").write_text("export * from './a';\n", encoding="utf-8")
            long_names = ", ".join(f"sym_{i}" for i in range(450))
            (root / "c.ts").write_text(
                f"import {{\n  {long_names}\n}} from './a';\n"
                "import{b}from'./b';\n"
                "const r = require('./index');\n"
                "export const x = 1; // forked from './old'\n"
                "const lazy = import ('./a');\n",
                encoding="utf-8",
            )
            graph = gate.build_remotion_dependency_graph(root)
            self.assertEqual(graph["completeness"], "PARTIAL_DYNAMIC_IMPORTS")
            self.assertEqual(graph["edges"]["c.ts"], ["a.ts", "b.ts", "index.ts"])
            self.assertEqual(graph["unresolved_count"], 0)

            sl = gate.compact_studio_slice(graph, ["a.ts"], tier="L0")
            self.assertEqual(sl["completeness"], "partial")

            # Python docstring mentioning import(x) does not mark graph partial or add phantom edge
            (root / "c.ts").write_text("export const c = 3;\n", encoding="utf-8")
            (root / "helper.py").write_text(
                '"""Example import(foo)\nfrom . import missing\n"""\nimport os\n',
                encoding="utf-8",
            )
            graph_py = gate.build_remotion_dependency_graph(root)
            self.assertEqual(graph_py["completeness"], "COMPLETE")
            self.assertEqual(graph_py["unresolved_count"], 0)

    def test_ambiguous_json_and_missing_relative_refs_count_unresolved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "d1").mkdir()
            (root / "d2").mkdir()
            (root / "d1" / "registry.json").write_text("{}\n", encoding="utf-8")
            (root / "d2" / "registry.json").write_text("{}\n", encoding="utf-8")
            (root / "app.ts").write_text(
                "import { x } from './nope';\nconst R = 'missing/registry.json';\n",
                encoding="utf-8",
            )
            graph = gate.build_remotion_dependency_graph(root)
            self.assertEqual(graph["edges"]["app.ts"], [])
            self.assertEqual(graph["unresolved_count"], 2)

    def test_cycle_detection_distinct_rotations_and_deep_chain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.ts").write_text("import './b';\nimport './c';\n", encoding="utf-8")
            (root / "b.ts").write_text("import './c';\n", encoding="utf-8")
            (root / "c.ts").write_text("import './a';\nimport './b';\n", encoding="utf-8")
            graph = gate.build_remotion_dependency_graph(root)
            cycles = gate.detect_import_cycles(graph)
            self.assertGreaterEqual(len(cycles), 2)
            self.assertTrue(any(c[0] == c[-1] for c in cycles))

            # Distinct opposite directed cycles on the same vertex set produce distinct canonical cycles
            cw = gate.detect_import_cycles(
                {"nodes": ["a", "b", "c"], "edges": {"a": ["b"], "b": ["c"], "c": ["a"]}}
            )
            ccw = gate.detect_import_cycles(
                {"nodes": ["a", "b", "c"], "edges": {"a": ["c"], "c": ["b"], "b": ["a"]}}
            )
            self.assertEqual(cw, [["a", "b", "c", "a"]])
            self.assertEqual(ccw, [["a", "c", "b", "a"]])
            self.assertNotEqual(cw, ccw)

            # Same cycle vertices in a different rotation remain a single cycle
            rot = gate.detect_import_cycles(
                {"nodes": ["b", "c", "a"], "edges": {"a": ["b"], "b": ["c"], "c": ["a"]}}
            )
            self.assertEqual(len(rot), 1)

        # Iterative DFS handles chains deeper than default recursion limit (1,000)
        chain_nodes = [f"n{i}.ts" for i in range(1200)]
        chain_edges = {chain_nodes[i]: [chain_nodes[i + 1]] for i in range(1199)}
        chain_edges[chain_nodes[-1]] = [chain_nodes[0]]
        deep_cycles = gate.detect_import_cycles({"nodes": chain_nodes, "edges": chain_edges})
        self.assertEqual(len(deep_cycles), 1)
        self.assertEqual(len(deep_cycles[0]), 1201)

    def test_symlink_fifo_oversize_and_skipped_degrade_completeness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            root.mkdir()
            secret = Path(tmp) / "secret.ts"
            secret.write_text("export const s = 1;\n", encoding="utf-8")
            secret_dir = Path(tmp) / "secret_dir"
            secret_dir.mkdir()
            os.symlink(secret, root / "link.ts")
            os.symlink(secret_dir, root / "link_dir")
            (root / "huge.ts").write_bytes(b"a" * (gate.MAX_FILE_BYTES + 1))
            if hasattr(os, "mkfifo"):
                os.mkfifo(root / "pipe.ts")
            graph = gate.build_remotion_dependency_graph(root)
            self.assertEqual(graph["completeness"], "PARTIAL_SKIPPED_PATHS")
            self.assertIn("symlink:link.ts", graph["skipped_paths"])
            self.assertIn("symlink_dir:link_dir", graph["skipped_paths"])
            self.assertIn("too_large:huge.ts", graph["skipped_paths"])
            if hasattr(os, "mkfifo"):
                self.assertIn("non_regular:pipe.ts", graph["skipped_paths"])
            if os.name == "posix" and os.geteuid() != 0:
                locked = root / "locked_dir"
                locked.mkdir()
                (locked / "secret.ts").write_text("export const x = 1;\n", encoding="utf-8")
                os.chmod(locked, 0o000)
                try:
                    g_locked = gate.build_remotion_dependency_graph(root)
                    self.assertIn("unreadable_dir:locked_dir", g_locked["skipped_paths"])
                    self.assertEqual(g_locked["completeness"], "PARTIAL_SKIPPED_PATHS")
                finally:
                    os.chmod(locked, 0o700)

    def test_token_math_tiers_and_spillage(self) -> None:
        self.assertEqual(gate.estimate_codegraph_tokens(""), 0)
        self.assertEqual(gate.estimate_codegraph_tokens("abc"), 2)  # ceil(3 / 2.25) == 2
        self.assertEqual(gate.TIER_TOKEN_CAPS, {"L0": 600, "L1": 2200, "L2": 5500})
        self.assertEqual(gate.RESIDUAL_RECEIPT_MAX_TOKENS, 40)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_sample_repo(root)
            for i in range(60):
                (root / "src" / f"ExtraLongModuleName_{i:02d}.tsx").write_text(
                    "import { OfficialLogoSuite } from './OfficialLogoSuite';\nexport const M = OfficialLogoSuite;\n",
                    encoding="utf-8",
                )
            graph = gate.build_remotion_dependency_graph(root)
            sl_l0 = gate.compact_studio_slice(graph, ["src/OfficialLogoSuite.tsx"], tier="L0")
            self.assertEqual(sl_l0["token_cap"], 600)
            self.assertLessEqual(sl_l0["estimated_tokens"], gate.L0_MAX_TOKENS)
            self.assertTrue(sl_l0["spilled"])
            self.assertGreater(sl_l0["spilled_count"], 0)
            self.assertEqual(sl_l0["completeness"], "complete")
            self.assertEqual(sl_l0["content"], sl_l0["summary"])

            sl_l1 = gate.compact_studio_slice(graph, ["src/OfficialLogoSuite.tsx"], tier="l1")
            self.assertEqual(sl_l1["token_cap"], 2200)
            self.assertFalse(sl_l1["spilled"])

            sl_l2 = gate.compact_studio_slice(graph, ["src/OfficialLogoSuite.tsx"], tier="L2")
            self.assertEqual(sl_l2["token_cap"], 5500)
            self.assertFalse(sl_l2["spilled"])
            self.assertLessEqual(sl_l2["estimated_tokens"], gate.L2_MAX_TOKENS)

            with self.assertRaises(ValueError):
                gate.compact_studio_slice(graph, ["src/OfficialLogoSuite.tsx"], tier="L9")

    def test_compact_slice_token_budget_and_cli_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_sample_repo(root)
            graph = gate.build_remotion_dependency_graph(root)
            sl = gate.compact_studio_slice(graph, ["brand/registry.json"], tier="L0")
            self.assertLessEqual(sl["estimated_tokens"], gate.L0_MAX_TOKENS)
            self.assertTrue(sl["mandatory_full_gate"])
            for key in (
                "tier",
                "token_cap",
                "estimated_tokens",
                "spilled",
                "spilled_count",
                "dropped_low_relevance",
                "unresolved_count",
                "completeness",
                "content",
            ):
                self.assertIn(key, sl)

            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "codegraph_remotion_impact_gate.py"),
                    "--root",
                    str(root),
                    "--changed",
                    "brand/registry.json",
                    "--tier",
                    "l2",
                    "--json",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["completeness"], "COMPLETE")
            self.assertIn("skipped_paths", payload)
            self.assertIn("unresolved_count", payload)
            self.assertTrue(payload["blast_radius"]["mandatory_full_gate"])
            self.assertEqual(payload["slice"]["tier"], "L2")

            bad = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "codegraph_remotion_impact_gate.py"),
                    "--root",
                    str(root / "nonexistent"),
                    "--json",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad.returncode, 0)

    def test_dot_empty_changed_partial_graph_and_python_fallback_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_sample_repo(root)
            graph = gate.build_remotion_dependency_graph(root)
            for arg in (".", "./", ""):
                rad = gate.compute_episode_blast_radius(graph, [arg])
                self.assertTrue(rad["mandatory_full_gate"])
                self.assertEqual(rad["skippable_renders"], [])
                self.assertTrue(rad["unknown_changed_files"])

            # Partial / unresolved graph must never allow selective skipping
            partial_graph = dict(graph, completeness="PARTIAL_DYNAMIC_IMPORTS")
            rad_p = gate.compute_episode_blast_radius(partial_graph, ["src/compositions/Outro.tsx"])
            self.assertTrue(rad_p["mandatory_full_gate"])
            self.assertEqual(rad_p["skippable_renders"], [])

            unres_graph = dict(graph, unresolved_count=1)
            rad_u = gate.compute_episode_blast_radius(unres_graph, ["src/compositions/Outro.tsx"])
            self.assertTrue(rad_u["mandatory_full_gate"])
            self.assertEqual(rad_u["skippable_renders"], [])

            # Non-dir root reports PARTIAL_SKIPPED_PATHS
            missing_g = gate.build_remotion_dependency_graph(root / "does-not-exist")
            self.assertEqual(missing_g["completeness"], "PARTIAL_SKIPPED_PATHS")

            # NUL byte & malformed dot-heavy `from` fallback must not crash or ReDoS
            (root / "bad_nul.py").write_bytes(b"import os\n\x00def broken(:\n")
            (root / "bad_dots.py").write_text("from " + ("." * 5000) + "\ndef x(:\n", encoding="utf-8")
            g_bad = gate.build_remotion_dependency_graph(root)
            self.assertIn("bad_nul.py", g_bad["nodes"])
            self.assertIn("bad_dots.py", g_bad["nodes"])


if __name__ == "__main__":
    unittest.main()
