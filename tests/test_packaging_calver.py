#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for Universal CalVer MAJOR=1 packaging, py-modules, RELEASE_META.json, and hint accuracy."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from chaos_cut import version_resolver as vr  # noqa: E402


def _git(repo: Path, *args: str, commit_date: str | None = None) -> str:
    env = dict(os.environ)
    env["GIT_AUTHOR_NAME"] = "Test"
    env["GIT_AUTHOR_EMAIL"] = "test@example.invalid"
    env["GIT_COMMITTER_NAME"] = "Test"
    env["GIT_COMMITTER_EMAIL"] = "test@example.invalid"
    if commit_date:
        env["GIT_AUTHOR_DATE"] = commit_date
        env["GIT_COMMITTER_DATE"] = commit_date
    res = subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, text=True, check=True, timeout=30)
    return res.stdout.strip()


class TestPackagingCalver(unittest.TestCase):
    def test_pyproject_calver_dynamic_package_data_and_modules(self) -> None:
        pyp = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertNotIn("version", pyp["project"])
        self.assertIn("version", pyp["project"]["dynamic"])

        st = pyp["tool"]["setuptools"]
        self.assertEqual(st["dynamic"]["version"]["attr"], "chaos_cut.version_resolver.BUILD_VERSION")
        self.assertIn("RELEASE_META.json", st["package-data"]["chaos_cut"])
        self.assertEqual(st["package-dir"]["chaos_cut"], "src/chaos_cut")
        self.assertIn("chaos_cut", st["packages"])
        for sub in ("audio", "captions", "matting", "timeline", "vector"):
            self.assertIn(f"chaos_cut.{sub}", st["packages"])

        py_mods = set(st["py-modules"])
        expected = {p.stem for p in (REPO_ROOT / "shared" / "scripts").glob("*.py") if p.stem != "__init__"}
        self.assertEqual(expected - py_mods, set())
        self.assertIn("queryable_scene_and_transcript_cut_engine", py_mods)
        self.assertIn("grounded_transcript_span_and_hitl_viz", py_mods)
        for target in pyp["project"]["scripts"].values():
            mod = target.split(":", 1)[0]
            self.assertIn(mod, py_mods, f"script module {mod} missing from py-modules")

    def test_derive_from_git_zero_based_and_guards(self) -> None:
        self.assertEqual(vr.MAJOR, 1)
        self.assertEqual(vr.FALLBACK_VERSION, "1.0.0")
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            _git(repo, "init", "-q")
            (repo / "a.txt").write_text("1\n", encoding="utf-8")
            _git(repo, "add", "a.txt")
            _git(repo, "commit", "-q", "-m", "first", commit_date="2026-12-29T01:00:00+00:00")
            m0 = vr.derive_from_git(repo, now_utc=datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc))
            self.assertEqual(m0["version"], "1.20261229.0")
            self.assertEqual(m0["release_tag"], "v1.20261229.0")

            (repo / "a.txt").write_text("2\n", encoding="utf-8")
            _git(repo, "add", "a.txt")
            _git(repo, "commit", "-q", "-m", "second", commit_date="2026-12-29T02:00:00+00:00")
            m1 = vr.derive_from_git(repo, now_utc=datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc))
            self.assertEqual(m1["version"], "1.20261229.1")

            # Reject future committer timestamp
            with self.assertRaises(RuntimeError):
                vr.derive_from_git(repo, now_utc=datetime(2026, 12, 29, 1, 30, tzinfo=timezone.utc))

            # Reject shallow clone
            shallow = Path(td) / "shallow"
            subprocess.run(
                ["git", "clone", "-q", "--depth", "1", f"file://{repo}", str(shallow)],
                check=True,
                timeout=30,
            )
            with self.assertRaises(RuntimeError):
                vr.derive_from_git(shallow, now_utc=datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc))
            with self.assertRaises(RuntimeError):
                vr.build_release_meta(env={}, repo_root=shallow, fail_on_git_error=True)
            with self.assertRaises(RuntimeError):
                vr.build_release_meta(
                    env={},
                    repo_root=repo,
                    now_utc=datetime(2026, 12, 29, 1, 30, tzinfo=timezone.utc),
                    fail_on_git_error=True,
                )

    def test_tier3_parent_release_meta_precedence_and_nofollow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            site = Path(td) / "site-packages"
            pkg = site / "chaos_cut"
            pkg.mkdir(parents=True)
            mod_file = pkg / "version_resolver.py"
            mod_file.write_text("# stub\n", encoding="utf-8")

            cands = vr.default_release_meta_candidates(mod_file)
            self.assertEqual(cands, [pkg / "RELEASE_META.json", site / "RELEASE_META.json"])

            root_meta = site / "RELEASE_META.json"
            pkg_meta = pkg / "RELEASE_META.json"
            root_meta.write_text(
                json.dumps({"version": "1.20261228.0", "commit_sha": "abcdef1"}),
                encoding="utf-8",
            )
            # Falls back to parents[1]/RELEASE_META.json when parent/RELEASE_META.json absent
            res_root = vr.resolve_package_version(mod_file, env={})
            self.assertEqual(res_root, {"version": "1.20261228.0", "source": "release_meta", "commit_sha": "abcdef1"})

            # parent/RELEASE_META.json wins over parents[1]/RELEASE_META.json within tier 3
            pkg_meta.write_text(
                json.dumps(
                    {
                        "version": "1.20261229.2",
                        "android_version_code": vr.version_to_android_code("1.20261229.2"),
                        "commit_sha": "1234567",
                    }
                ),
                encoding="utf-8",
            )
            res_pkg = vr.resolve_package_version(mod_file, env={})
            self.assertEqual(res_pkg, {"version": "1.20261229.2", "source": "release_meta", "commit_sha": "1234567"})

            # Env override (tier 1) beats RELEASE_META.json
            res_env = vr.resolve_package_version(mod_file, env={vr.ENV_DERIVED_VERSION: "v1.20261230.0"})
            self.assertEqual(res_env, {"version": "1.20261230.0", "source": "env"})

            # Symlinked RELEASE_META.json rejected via O_NOFOLLOW; mismatched android_version_code rejected
            bad_target = Path(td) / "real.json"
            bad_target.write_text(json.dumps({"version": "1.20261231.0"}), encoding="utf-8")
            sym_meta = Path(td) / "sym.json"
            sym_meta.symlink_to(bad_target)
            res_sym = vr.resolve_runtime_version(
                env={vr.ENV_RELEASE_META_PATH: str(sym_meta)},
                pkg_file=Path("/nonexistent/chaos_cut/version_resolver.py"),
            )
            self.assertEqual(res_sym, {"version": "1.0.0", "source": "fallback"})

            pkg_meta.write_text(
                json.dumps({"version": "1.20261229.3", "android_version_code": 999}),
                encoding="utf-8",
            )
            res_mismatch = vr.resolve_package_version(mod_file, env={})
            self.assertEqual(res_mismatch["version"], "1.20261228.0")

            # Tier 4 env RELEASE_META_PATH works when tier 3 absent
            env_meta = Path(td) / "override_meta.json"
            env_meta.write_text(json.dumps({"version": "1.20261227.4", "commit_sha": "deadbeef"}), encoding="utf-8")
            res_t4 = vr.resolve_runtime_version(
                env={vr.ENV_RELEASE_META_PATH: str(env_meta)},
                pkg_file=Path("/nonexistent/chaos_cut/version_resolver.py"),
            )
            self.assertEqual(res_t4, {"version": "1.20261227.4", "source": "release_meta", "commit_sha": "deadbeef"})

            # Shallow anchor path does not raise IndexError
            res_shallow_path = vr.resolve_package_version(Path("/version_resolver.py"), env={})
            self.assertEqual(res_shallow_path, {"version": "1.0.0", "source": "fallback"})

            # Installed wheel under <repo>/vendor/chaos_cut must NOT pick up <repo>/.git
            fake_repo = Path(td) / "host-repo"
            (fake_repo / ".git").mkdir(parents=True)
            vendored_mod = fake_repo / "vendor" / "chaos_cut" / "version_resolver.py"
            vendored_mod.parent.mkdir(parents=True)
            vendored_mod.write_text("# stub\n", encoding="utf-8")
            (vendored_mod.parent / "RELEASE_META.json").write_text(
                json.dumps({"version": "1.20261226.1", "commit_sha": "cafe123"}),
                encoding="utf-8",
            )
            self.assertEqual(
                vr.resolve_package_version(vendored_mod, env={}),
                {"version": "1.20261226.1", "source": "release_meta", "commit_sha": "cafe123"},
            )

    def test_version_bounds_and_release_meta_normalization(self) -> None:
        self.assertFalse(vr.is_valid_version("1.20251231.0"))
        self.assertFalse(vr.is_valid_version("22.20261229.0"))
        self.assertTrue(vr.is_valid_version("v1.20261229.0"))
        with tempfile.TemporaryDirectory() as td:
            meta_file = Path(td) / "meta.json"
            meta_file.write_text(
                json.dumps({"version": "v1.20261229.3", "commit_sha": "ABCDEF1", "unexpected": "drop"}),
                encoding="utf-8",
            )
            norm = vr.build_release_meta(
                env={vr.ENV_RELEASE_META_PATH: str(meta_file)},
                pkg_file=Path("/nonexistent/chaos_cut/version_resolver.py"),
            )
            self.assertEqual(norm["version"], "1.20261229.3")
            self.assertEqual(norm["release_tag"], "v1.20261229.3")
            self.assertEqual(norm["commit_sha"], "abcdef1")
            self.assertNotIn("unexpected", norm)

    def test_publish_gate_and_hidden_markers_hints_accurate(self) -> None:
        pg = (REPO_ROOT / "skills" / "publish-gate" / "scripts" / "publish_gate.py").read_text(encoding="utf-8")
        self.assertNotIn("clear accepted_validation_failure", pg)
        self.assertIn("non-empty non-waiver string", pg)
        hm = (REPO_ROOT / "skills" / "publish-gate" / "scripts" / "hidden_markers.py").read_text(encoding="utf-8")
        self.assertNotIn("always exits 0", hm)
        self.assertIn("--require-trusted-c2pa", hm)


if __name__ == "__main__":
    unittest.main()
