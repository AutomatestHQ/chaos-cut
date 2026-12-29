# SPDX-License-Identifier: Apache-2.0
"""Packaging hooks emitting RELEASE_META.json into sdist and wheel without dirtying git."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile

from setuptools import setup
from setuptools.command.build_py import build_py as _build_py
from setuptools.command.sdist import sdist as _sdist

ROOT = Path(__file__).resolve().parent
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from chaos_cut.version_resolver import build_release_meta  # noqa: E402


def _write_meta(base: Path, pkg_rel: str) -> None:
    payload = json.dumps(
        build_release_meta(repo_root=ROOT, fail_on_git_error=True),
        indent=2,
        sort_keys=True,
    ) + "\n"
    for rel in ("RELEASE_META.json", pkg_rel):
        dest = base / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".RELEASE_META.", dir=dest.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.chmod(tmp_name, 0o644)
            os.replace(tmp_name, dest)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


class _BuildPy(_build_py):
    def run(self) -> None:
        super().run()
        if not getattr(self, "editable_mode", False):
            _write_meta(Path(self.build_lib), "chaos_cut/RELEASE_META.json")


class _Sdist(_sdist):
    def make_release_tree(self, base_dir: str, files: list[str]) -> None:
        super().make_release_tree(base_dir, files)
        _write_meta(Path(base_dir), "src/chaos_cut/RELEASE_META.json")


setup(cmdclass={"build_py": _BuildPy, "sdist": _Sdist})
