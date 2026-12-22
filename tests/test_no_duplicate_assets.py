"""REVAMP drift guard: every script, template and config exists once.

Two tracked files with identical bytes, or two files that share a basename and a
role but drifted apart, are how the repo grew contradictory copies (#10). Keep
one canonical copy and link to it.
"""
from __future__ import annotations

import hashlib
import subprocess
import unittest
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CODE_SUFFIXES = {".py", ".sh", ".tsx", ".ts", ".json", ".js", ".cube"}
# Files that are legitimately identical by design (empty markers and similar).
ALLOW_IDENTICAL = {"__init__.py"}
# Same basename, different role, documented in references/house/canonical-copies.md.
ALLOW_SAME_NAME = {"SKILL.md", "README.md", "__init__.py", "package.json", "tsconfig.json", "index.ts", "Root.tsx",
                   "theme.ts", "remotion.config.ts", "episode_config.json", "fonts.ts"}

# Known forks with different APIs. Empty since REVAMP 2026-12-11: the v3 timed dock was renamed CalloutDockTimed.tsx
# (references/house/canonical-copies.md). Do not add to this set without an owner-visible reason.
KNOWN_FORKS: set[str] = set()


def tracked() -> list[Path]:
    out = subprocess.check_output(["git", "ls-files"], cwd=REPO_ROOT, text=True)
    return [REPO_ROOT / p for p in out.splitlines() if (REPO_ROOT / p).is_file()]


class TestNoDuplicateAssets(unittest.TestCase):
    def test_no_identical_code_copies(self) -> None:
        by_hash: dict[str, list[str]] = defaultdict(list)
        for p in tracked():
            if p.suffix not in CODE_SUFFIXES or p.name in ALLOW_IDENTICAL or "episodes/" in p.as_posix():
                continue
            by_hash[hashlib.sha256(p.read_bytes()).hexdigest()].append(p.relative_to(REPO_ROOT).as_posix())
        dupes = [v for v in by_hash.values() if len(v) > 1]
        self.assertEqual(dupes, [], "identical copies: keep one canonical file and link to it")

    def test_no_drifted_same_name_scripts(self) -> None:
        by_name: dict[str, list[str]] = defaultdict(list)
        for p in tracked():
            rel = p.relative_to(REPO_ROOT).as_posix()
            if p.suffix not in {".py", ".sh", ".tsx"} or p.name in ALLOW_SAME_NAME:
                continue
            if not rel.startswith(("shared/", "skills/")) or rel.startswith("skills/remotion-vertical-short/templates/"):
                continue
            by_name[p.name].append(rel)
        drift = {k: v for k, v in by_name.items() if len(v) > 1 and k not in KNOWN_FORKS}
        self.assertEqual(drift, {}, "same-name scripts in two places drift apart; keep one")


if __name__ == "__main__":
    unittest.main()
