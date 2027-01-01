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


def _iter_target_names(target: object) -> list[str]:
    import ast

    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        names: list[str] = []
        for elt in target.elts:
            names.extend(_iter_target_names(elt))
        return names
    if isinstance(target, ast.Starred):
        return _iter_target_names(target.value)
    return []


def _find_orphan_pytest_entries(tree: object) -> list[str]:
    """Return module-level test_* functions and non-TestCase class Test* definitions skipped by unittest."""
    import ast

    assert isinstance(tree, ast.Module)
    env: dict[str, str] = {}
    class_info: dict[str, tuple[bool, bool]] = {}
    tc_by_mod = {
        "unittest": ("TestCase", "IsolatedAsyncioTestCase"),
        "unittest.case": ("TestCase",),
        "unittest.async_case": ("IsolatedAsyncioTestCase",),
    }

    def _clear(name: str) -> None:
        env.pop(name, None)
        class_info.pop(name, None)

    def _is_unittest_tc_attr(expr: object) -> bool:
        if not isinstance(expr, ast.Attribute):
            return False
        val = expr.value
        if isinstance(val, ast.Name):
            kind = env.get(val.id)
            return (
                (kind == "unittest" and expr.attr in tc_by_mod["unittest"])
                or (kind == "case" and expr.attr in tc_by_mod["unittest.case"])
                or (kind == "async_case" and expr.attr in tc_by_mod["unittest.async_case"])
            )
        if isinstance(val, ast.Attribute) and isinstance(val.value, ast.Name) and env.get(val.value.id) == "unittest":
            return (
                (val.attr == "case" and expr.attr in tc_by_mod["unittest.case"])
                or (val.attr == "async_case" and expr.attr in tc_by_mod["unittest.async_case"])
            )
        return False

    found: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level == 0 and mod in tc_by_mod:
                allowed = tc_by_mod[mod]
                for alias in node.names:
                    if alias.name == "*":
                        for exported in allowed:
                            _clear(exported)
                            env[exported] = "tc"
                        continue
                    local = alias.asname or alias.name
                    _clear(local)
                    if alias.name in allowed:
                        env[local] = "tc"
                    elif mod == "unittest" and alias.name in ("case", "async_case"):
                        env[local] = alias.name
            else:
                for alias in node.names:
                    if alias.name != "*":
                        _clear(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "unittest":
                    local = alias.asname or "unittest"
                    _clear(local)
                    env[local] = "unittest"
                elif alias.name in ("unittest.case", "unittest.async_case"):
                    if alias.asname:
                        _clear(alias.asname)
                        env[alias.asname] = alias.name.split(".", 1)[1]
                    else:
                        _clear("unittest")
                        env["unittest"] = "unittest"
                else:
                    _clear(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _clear(node.name)
            if node.name.startswith("test_"):
                found.append(node.name)
        elif isinstance(node, ast.ClassDef):
            is_tc = False
            has_test = any(
                isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_")
                for item in node.body
            )
            for base in node.bases:
                if isinstance(base, ast.Name):
                    if env.get(base.id) == "tc":
                        is_tc = True
                    elif base.id in class_info:
                        b_tc, b_test = class_info[base.id]
                        is_tc = is_tc or b_tc
                        has_test = has_test or b_test
                elif _is_unittest_tc_attr(base):
                    is_tc = True
            _clear(node.name)
            class_info[node.name] = (is_tc, has_test)
            if node.name.startswith("Test") and has_test and not is_tc:
                found.append(f"class {node.name}")
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                for name in _iter_target_names(tgt):
                    _clear(name)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            for name in _iter_target_names(node.target):
                _clear(name)
        elif isinstance(node, ast.Delete):
            for tgt in node.targets:
                for name in _iter_target_names(tgt):
                    _clear(name)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            for name in _iter_target_names(node.target):
                _clear(name)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    for name in _iter_target_names(item.optional_vars):
                        _clear(name)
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
        sec_doc = yaml.safe_load((REPO_ROOT / ".github/workflows/security.yml").read_text(encoding="utf-8"))
        codeql_steps = ((sec_doc.get("jobs") or {}).get("codeql") or {}).get("steps") or []
        cargo_clean_re = re.compile(r'^\s*rm\s+-rf\s+"\$RUNNER_TEMP/cargo-target"\s*$')
        cargo_cond_re = re.compile(
            r"^(?:\$\{\{\s*always\(\)\s*&&\s*matrix\.language\s*==\s*'rust'\s*\}\}|always\(\)\s*&&\s*matrix\.language\s*==\s*'rust')$"
        )
        self.assertIsNone(cargo_cond_re.fullmatch("${{ always() && matrix.language == 'rust'"))
        self.assertIsNone(cargo_cond_re.fullmatch("always() && matrix.language == 'rust' }}"))
        cargo_clean_steps = [
            st for st in codeql_steps
            if any(
                not ln.lstrip().startswith("#") and cargo_clean_re.match(ln)
                for ln in str((st or {}).get("run") or "").splitlines()
            )
        ]
        self.assertTrue(
            cargo_clean_steps,
            'security.yml codeql job must contain an active non-comment rm -rf "$RUNNER_TEMP/cargo-target" command',
        )
        self.assertTrue(
            any(cargo_cond_re.fullmatch(str((st or {}).get("if") or "").strip()) for st in cargo_clean_steps),
            "security.yml cargo-target cleanup must run with exact non-negated always() && matrix.language == 'rust'",
        )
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
        shadowed_cases = [
            "class TestCase: pass\nclass TestBad(TestCase):\n    def test_x(self): pass\n",
            "from unittest import TestCase\nclass TestCase: pass\nclass TestBad(TestCase):\n    def test_x(self): pass\n",
            "from unittest import TestCase\nfrom fake import TestCase\nclass TestBad(TestCase):\n    def test_x(self): pass\n",
            "from unittest import TestCase\ndef TestCase(): pass\nclass TestBad(TestCase):\n    def test_x(self): pass\n",
            "import unittest\nunittest = object()\nclass TestBad(unittest.TestCase):\n    def test_x(self): pass\n",
            "import unittest\nimport fake as unittest\nclass TestBad(unittest.TestCase):\n    def test_x(self): pass\n",
            "from unittest import case as uc\nuc = object()\nclass TestBad(uc.TestCase):\n    def test_x(self): pass\n",
            "from unittest import case as uc\nclass TestBad(uc.IsolatedAsyncioTestCase):\n    async def test_x(self): pass\n",
            "class Base:\n    def test_bad(self): pass\nclass TestBad(Base): pass\nclass Base(unittest.TestCase): pass\n",
        ]
        for snippet in shadowed_cases:
            self.assertEqual(_find_orphan_pytest_entries(ast.parse(snippet)), ["class TestBad"], msg=snippet)

        valid_cases = [
            "from unittest.async_case import IsolatedAsyncioTestCase\nclass TestOk(IsolatedAsyncioTestCase):\n    async def test_x(self): pass\n",
            "import unittest.async_case as ac\nclass TestOk(ac.IsolatedAsyncioTestCase):\n    async def test_x(self): pass\n",
            "import unittest.async_case\nclass TestOk(unittest.async_case.IsolatedAsyncioTestCase):\n    async def test_x(self): pass\n",
            "from unittest import *\nclass TestOk(TestCase):\n    def test_x(self): pass\n",
            "import unittest\nclass Base(unittest.TestCase): pass\nclass TestOk(Base):\n    def test_ok(self): pass\nclass Base: pass\n",
        ]
        for snippet in valid_cases:
            self.assertEqual(_find_orphan_pytest_entries(ast.parse(snippet)), [], msg=snippet)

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
