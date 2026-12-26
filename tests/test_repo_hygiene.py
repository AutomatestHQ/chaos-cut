#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Repo-wide hygiene gates: compilation, secret/private-path scanning, JSON manifest validity, packaging parity, and .gitignore."""
from __future__ import annotations

import json
import py_compile
import re
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
_PREFIXES = ["gh" + "p_", "github" + "_pat_", "AI" + "za", "x" + "ox"]
SECRET_RE = re.compile("(" + "|".join(re.escape(x) + "[0-9A-Za-z_-]{20,}" for x in _PREFIXES) + "|" + "-----BEGIN " + "[A-Z ]*PRIVATE KEY-----)")
HOME_PREFIX = "/" + "home/"
PRIVATE_MEDIA_RE = re.compile(r"(?<![A-Za-z0-9_.-])" + "/" + r"media/[A-Za-z0-9_.-]+")


def _tracked_paths(*prefixes: str, repo_root: Path | None = None) -> list[Path]:
    """Return tracked files matching prefixes (falls back to rglob outside a git checkout)."""
    root = REPO_ROOT if repo_root is None else repo_root
    try:
        out = subprocess.check_output(["git", "ls-files", *prefixes], cwd=root, text=True)
        files = [root / line for line in out.splitlines() if line.strip() and (root / line).is_file()]
        return [p for p in files if "__pycache__" not in p.parts]
    except (OSError, subprocess.CalledProcessError):
        found: list[Path] = []
        for pref in prefixes or (".",):
            target = root / pref
            if target.is_file():
                found.append(target)
            elif target.is_dir():
                found.extend(p for p in target.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
        return sorted(found)


def _find_orphan_pytest_entries(tree: object) -> list[str]:
    """Return module-level test_* functions and non-TestCase class Test* definitions skipped by unittest."""
    import ast

    assert isinstance(tree, ast.Module)
    tc_names = ("TestCase", "IsolatedAsyncioTestCase")
    testcase_aliases: set[str] = set()
    unittest_aliases: set[str] = set()
    case_aliases: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level == 0 and mod in ("unittest", "unittest.case"):
                for alias in node.names:
                    local = alias.asname or alias.name
                    if alias.name in tc_names:
                        testcase_aliases.add(local)
                    elif mod == "unittest" and alias.name == "case":
                        case_aliases.add(local)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "unittest":
                    unittest_aliases.add(alias.asname or "unittest")
                elif alias.name == "unittest.case":
                    if alias.asname:
                        case_aliases.add(alias.asname)
                    else:
                        unittest_aliases.add("unittest")

    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}

    def _is_unittest_tc_attr(expr: object) -> bool:
        if not isinstance(expr, ast.Attribute) or expr.attr not in tc_names:
            return False
        val = expr.value
        if isinstance(val, ast.Name):
            return val.id in unittest_aliases or val.id in case_aliases
        if isinstance(val, ast.Attribute) and val.attr == "case" and isinstance(val.value, ast.Name):
            return val.value.id in unittest_aliases
        return False

    def _inherits_testcase(name: str, seen: tuple[str, ...] = ()) -> bool:
        if name in seen:
            return False
        cls = classes.get(name)
        if cls is None:
            return False
        for base in cls.bases:
            if isinstance(base, ast.Name):
                if base.id in testcase_aliases or _inherits_testcase(base.id, (*seen, name)):
                    return True
            elif _is_unittest_tc_attr(base):
                return True
        return False

    def _has_test_method(name: str, seen: tuple[str, ...] = ()) -> bool:
        if name in seen:
            return False
        cls = classes.get(name)
        if cls is None:
            return False
        if any(
            isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_")
            for item in cls.body
        ):
            return True
        return any(
            isinstance(base, ast.Name) and _has_test_method(base.id, (*seen, name))
            for base in cls.bases
        )

    found: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            found.append(node.name)
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            if _has_test_method(node.name) and not _inherits_testcase(node.name):
                found.append(f"class {node.name}")
    return found


class TestRepoHygiene(unittest.TestCase):
    def test_all_python_files_compile(self) -> None:
        compiled = 0
        with tempfile.TemporaryDirectory() as td:
            for py in _tracked_paths("*.py"):
                if py.suffix != ".py":
                    continue
                out = py_compile.compile(str(py), cfile=str(Path(td) / f"{compiled}_{py.stem}.pyc"), doraise=True)
                self.assertTrue(Path(out).is_file(), msg=str(py))
                compiled += 1
        self.assertGreater(compiled, 10)

    def test_no_secrets_or_private_paths_repo_wide(self) -> None:
        # assert-justified: Issue #53 replaces raw '/media/' substring scan with PRIVATE_MEDIA_RE matching OS mounts so OOXML 'ppt/media/' does not false-positive
        targets = _tracked_paths("SKILL.md", "README.md", "AGENTS.md", "shared", "episodes", "tests", "references")
        for p in targets:
            if p.suffix.lower() in {".png", ".jpg", ".webp", ".ttf", ".wav", ".mp4"}:
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            self.assertIsNone(SECRET_RE.search(txt), msg=f"Secret pattern in {p}")
            if p.name != "test_omg_field_skills.py":
                self.assertNotIn(HOME_PREFIX, txt, msg=f"Private {HOME_PREFIX} path in {p}")
                self.assertIsNone(PRIVATE_MEDIA_RE.search(txt), msg=f"Private /media/<user> mount path in {p}")

    def test_all_shared_and_episode_json_files_parse(self) -> None:
        parsed_count = 0
        for p in _tracked_paths("shared/templates", "episodes"):
            if p.suffix == ".json":
                parsed = json.loads(p.read_text(encoding="utf-8"))
                self.assertIsInstance(parsed, dict, msg=str(p))
                parsed_count += 1
        self.assertGreater(parsed_count, 3)

    def test_gitignore_protects_secrets_and_pyproject_exports_all_shared_modules(self) -> None:
        gi = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        for pat in ("*secret*.json", "*oauth*.json", "*token*.json", ".env.*"):
            self.assertIn(pat, gi)

        pyp = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        mods = set(pyp["tool"]["setuptools"]["py-modules"])
        expected = {p.stem for p in (REPO_ROOT / "shared/scripts").glob("*.py") if p.stem != "__init__"}
        self.assertTrue(expected.issubset(mods), msg=f"Missing py-modules: {sorted(expected - mods)}")
        scripts = pyp["project"]["scripts"]
        for cli_name in ("chaos-cut", "chaos-cut-ctl", "video-producer-ctl", "produce-unified-episode", "gdrive-episode-lifecycle"):
            self.assertIn(cli_name, scripts)

    def test_untracked_episode_file_is_not_scanned_when_git_ls_files_works(self) -> None:
        scratch = REPO_ROOT.parent / "scratch-S1c"
        with tempfile.TemporaryDirectory(dir=scratch if scratch.is_dir() else None) as td:
            root = Path(td)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            tracked = root / "episodes/ep_tracked/notes.txt"
            tracked.parent.mkdir(parents=True, exist_ok=True)
            tracked.write_text("clean tracked episode note\n", encoding="utf-8")
            subprocess.run(["git", "add", "episodes/ep_tracked/notes.txt"], cwd=root, check=True)

            untracked = root / "episodes/ep_scratch/local_draft.txt"
            untracked.parent.mkdir(parents=True, exist_ok=True)
            untracked.write_text(
                f"local draft path {HOME_PREFIX}alice/clip.mp4 and {'/' + 'media/alice/clip.mp4'}\n",
                encoding="utf-8",
            )

            scanned = _tracked_paths("episodes", repo_root=root)
            self.assertIn(tracked, scanned)
            self.assertNotIn(untracked, scanned)
            for p in scanned:
                txt = p.read_text(encoding="utf-8")
                self.assertNotIn(HOME_PREFIX, txt)
                self.assertIsNone(PRIVATE_MEDIA_RE.search(txt))

    def test_all_skill_frontmatter_valid_yaml(self) -> None:
        skill_mds = sorted(
            p for p in _tracked_paths("SKILL.md", "skills")
            if p.name == "SKILL.md"
        )
        self.assertGreater(len(skill_mds), 70)
        for p in skill_mds:
            text = p.read_text(encoding="utf-8")
            m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
            self.assertIsNotNone(m, msg=f"Missing YAML frontmatter in {p}")
            fm = yaml.safe_load(m.group(1))
            self.assertIsInstance(fm, dict, msg=f"Non-mapping frontmatter in {p}")
            self.assertTrue(isinstance(fm.get("name"), str) and fm["name"].strip(), msg=f"Missing name in {p}")
            self.assertTrue(isinstance(fm.get("description"), str) and fm["description"].strip(), msg=f"Missing description in {p}")

    def test_no_pycache_or_pyc_in_skills_docs(self) -> None:
        for p in _tracked_paths("skills"):
            if p.suffix.lower() != ".md":
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            self.assertNotIn("__pycache__", txt, msg=f"__pycache__ prose leak in {p}")
            self.assertNotIn(".pyc", txt, msg=f".pyc prose leak in {p}")

    def test_ci_workflows_valid_yaml_and_runner_fallback(self) -> None:
        workflows = sorted((REPO_ROOT / ".github/workflows").glob("*.y*ml"))
        self.assertTrue(workflows, "Expected at least one GitHub workflow under .github/workflows/")
        for wf in workflows:
            raw = wf.read_text(encoding="utf-8")
            doc = yaml.safe_load(raw)
            self.assertIsInstance(doc, dict, msg=str(wf))
            jobs = doc.get("jobs") or {}
            self.assertTrue(jobs, msg=f"No jobs defined in {wf}")
            for jname, job in jobs.items():
                runs_on = str((job or {}).get("runs-on") or "")
                self.assertIn("vars.CHAOSCUT_RUNNER", runs_on, msg=f"{wf.name}:{jname} hardcoded runs-on={runs_on!r}")
                self.assertNotRegex(runs_on, r"^\s*ubuntu-latest\s*$", msg=f"{wf.name}:{jname} hardcoded ubuntu-latest")
                on_block = doc.get("on") if "on" in doc else doc.get(True)
                has_pr_trigger = (
                    on_block == "pull_request"
                    or (isinstance(on_block, list) and "pull_request" in on_block)
                    or (isinstance(on_block, dict) and "pull_request" in on_block)
                )
                if has_pr_trigger and ("self-hosted" in runs_on or "CHAOSCUT_RUNNER" in runs_on):
                    self.assertIn(
                        "head.repo.full_name == github.repository",
                        runs_on,
                        msg=f"{wf.name}:{jname} lacks fork-PR isolation guard on runs-on={runs_on!r}",
                    )
                for step in (job or {}).get("steps") or []:
                    cond = str((step or {}).get("if") or "")
                    if has_pr_trigger and ("self-hosted" in cond or "CHAOSCUT_RUNNER" in cond):
                        self.assertIn(
                            "head.repo.full_name == github.repository",
                            cond,
                            msg=f"{wf.name}:{jname} step lacks fork-PR isolation guard: if={cond!r}",
                        )
        self.assertTrue((REPO_ROOT / ".github/workflows/release.yml").is_file(), "release.yml must exist")
        ci_raw = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        ci_doc = yaml.safe_load(ci_raw)
        self.assertEqual(ci_doc.get("permissions"), {"contents": "read"}, "ci.yml must declare workflow-level permissions: contents: read")
        self.assertNotIn("vars.CHAOSCUT_RUNNER == 'self-hosted'", ci_raw, "ci.yml must use runner.environment == 'self-hosted' for custom runner labels")
        self.assertNotRegex(ci_raw, r"vars\.CHAOSCUT_RUNNER\s*[!=]=\s*['\"]self-hosted['\"]", "ci.yml must not compare vars.CHAOSCUT_RUNNER literally to self-hosted")
        for doc_name in ("LICENSE", "NOTICE", "SECURITY.md", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md"):
            self.assertTrue((REPO_ROOT / doc_name).is_file(), f"Missing OSS health file: {doc_name}")
        self.assertGreaterEqual((REPO_ROOT / "LICENSE").stat().st_size, 11000, "LICENSE must be full canonical Apache-2.0 text")

    def test_no_orphan_module_level_pytest_functions(self) -> None:
        """Forbid module-level def test_* functions and non-TestCase class Test* definitions skipped by unittest."""
        import ast

        orphans: dict[str, list[str]] = {}
        for p in _tracked_paths("tests", "shared/templates/automatest-launch-video/tests"):
            if p.suffix != ".py" or not p.name.startswith("test"):
                continue
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            found = _find_orphan_pytest_entries(tree)
            if found:
                orphans[p.relative_to(REPO_ROOT).as_posix()] = found
        self.assertEqual(orphans, {}, msg=f"Orphan pytest functions/classes skipped by unittest: {orphans}")

    def test_orphan_pytest_guard_catches_non_testcase_class(self) -> None:
        import ast

        src = (
            "import unittest\n"
            "import unittest as u\n"
            "import unittest.case as c\n"
            "from unittest import case as uc\n"
            "from unittest import TestCase as TC\n"
            "import other\n"
            "class Base(unittest.TestCase): pass\n"
            "class Mixin:\n"
            "    def test_inherited(self): pass\n"
            "class TestGoodDirect(TC):\n"
            "    def test_ok(self): pass\n"
            "class TestGoodAliasMod(u.TestCase):\n"
            "    def test_ok(self): pass\n"
            "class TestGoodCaseAlias(uc.TestCase):\n"
            "    def test_ok(self): pass\n"
            "class TestGoodCaseModAlias(c.TestCase):\n"
            "    def test_ok(self): pass\n"
            "class TestGoodSub(Base):\n"
            "    def test_ok(self): pass\n"
            "class TestGoodDotted(u.case.TestCase):\n"
            "    def test_ok(self): pass\n"
            "class TestOrphanClass:\n"
            "    def test_skipped(self): pass\n"
            "class TestAsyncOrphanClass:\n"
            "    async def test_skipped(self): pass\n"
            "class TestFakeAttr(other.case.TestCase):\n"
            "    def test_skipped(self): pass\n"
            "class TestInheritedOnly(Mixin): pass\n"
            "class TestHelperOnly:\n"
            "    def helper(self): pass\n"
            "def test_top_level(): pass\n"
        )
        found = _find_orphan_pytest_entries(ast.parse(src))
        self.assertEqual(
            found,
            ["class TestOrphanClass", "class TestAsyncOrphanClass", "class TestFakeAttr", "class TestInheritedOnly", "test_top_level"],
        )
        shadowed = "class TestCase: pass\nclass TestShadowed(TestCase):\n    def test_bad(self): pass\n"
        self.assertEqual(_find_orphan_pytest_entries(ast.parse(shadowed)), ["class TestShadowed"])
        cycle = "class TestA(TestB):\n    def test_x(self): pass\nclass TestB(TestA): pass\n"
        self.assertEqual(_find_orphan_pytest_entries(ast.parse(cycle)), ["class TestA", "class TestB"])

    def test_no_em_dashes_in_skill_docs(self) -> None:
        """Shift-left #148: zero U+2014 em-dashes (or HTML entities) in SKILL.md and avatar/voice/dub/gpu skill docs."""
        ent_re = re.compile(r"(?:&mdash;|&#8212;|&#x2014;)", re.IGNORECASE)
        for p in _tracked_paths("SKILL.md", "skills"):
            if p.suffix.lower() != ".md":
                continue
            rel = p.relative_to(REPO_ROOT).as_posix()
            if p.name == "SKILL.md" or any(k in rel for k in ("avatar", "voice", "dub", "gpu")):
                txt = p.read_text(encoding="utf-8")
                self.assertNotIn("\u2014", txt, msg=f"Forbidden U+2014 em-dash in {rel}")
                self.assertIsNone(ent_re.search(txt), msg=f"Forbidden HTML em-dash entity in {rel}")

    def test_broll_lgpl_filter_firewall(self) -> None:
        """Shift-left #148/#175: zero GPL-only FFmpeg filters or frame interpolators in B-roll scripts."""
        import ast

        banned_re = re.compile(
            r"(?:\b(?:pp|pp7|spp|fspp|uspp|mcdeint|mpdecimate|smartblur|delogo|owdenoise|hqdn3d|cropdetect|minterpolate|"
            r"geq|boxblur|sab|histeq|vaguedenoiser|nnedi|colormatrix|perspective|cover_rect|find_rect|"
            r"pullup|phase|kerndeint|tinterlace|stereo3d|super2xsai)\b|\beq\s*=)"
        )
        targets = [
            *_tracked_paths("shared/scripts/broll_fetch"),
            REPO_ROOT / "shared/scripts/trim_clean_broll_no_logos.py",
            *_tracked_paths("skills/broll-fair-use-sourcing/scripts"),
        ]

        def _docstring_ids(tree: ast.AST) -> set[int]:
            ids: set[int] = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
                        if isinstance(node.body[0].value.value, str):
                            ids.add(id(node.body[0].value))
            return ids

        def _fold_str(node: ast.AST) -> str | None:
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return node.value
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                lv, rv = _fold_str(node.left), _fold_str(node.right)
                if lv is not None and rv is not None:
                    return lv + rv
            if isinstance(node, ast.JoinedStr):
                parts = [v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)]
                return "".join(parts) if parts else None
            return None

        def _strip_sh_comment(line: str) -> str:
            in_sq = in_dq = esc = False
            for i, ch in enumerate(line):
                if esc:
                    esc = False
                    continue
                if ch == "\\" and not in_sq:
                    esc = True
                    continue
                if ch == "'" and not in_dq:
                    in_sq = not in_sq
                elif ch == '"' and not in_sq:
                    in_dq = not in_dq
                elif ch == "#" and not in_sq and not in_dq:
                    return line[:i]
            return line

        for p in targets:
            if p.suffix not in (".py", ".sh") or not p.is_file():
                continue
            src = p.read_text(encoding="utf-8")
            if p.suffix == ".py":
                tree = ast.parse(src, filename=str(p))
                docs = _docstring_ids(tree)
                for node in ast.walk(tree):
                    if id(node) in docs:
                        continue
                    folded = _fold_str(node)
                    if folded is not None:
                        self.assertIsNone(
                            banned_re.search(folded),
                            msg=f"Banned GPL/interpolator filter token in {p}:{getattr(node, 'lineno', 0)}: {folded!r}",
                        )
            else:
                for idx, line in enumerate(src.splitlines(), 1):
                    code = _strip_sh_comment(line)
                    if not code.strip():
                        continue
                    self.assertIsNone(
                        banned_re.search(code),
                        msg=f"Banned GPL/interpolator filter token in {p}:{idx}: {code}",
                    )


if __name__ == "__main__":
    unittest.main()
