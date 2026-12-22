#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fail when a pipeline script accumulates every decoded frame in a list."""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path


class _Finder(ast.NodeVisitor):
    def __init__(self) -> None:
        self.hits: list[int] = []
        self._in_loop = 0

    def visit_While(self, node: ast.While) -> None:
        self._in_loop += 1
        self.generic_visit(node)
        self._in_loop -= 1

    def visit_For(self, node: ast.For) -> None:
        self._in_loop += 1
        self.generic_visit(node)
        self._in_loop -= 1

    def visit_Call(self, node: ast.Call) -> None:
        if self._in_loop and isinstance(node.func, ast.Attribute) and node.func.attr == "append":
            self.hits.append(node.lineno)
        self.generic_visit(node)


def scan_source(text: str) -> list[int]:
    if "VideoCapture" not in text and "rawvideo" not in text:
        return []
    tree = ast.parse(text)
    finder = _Finder()
    finder.visit(tree)
    return finder.hits


def scan_path(path: Path) -> list[str]:
    hits = scan_source(path.read_text(encoding="utf-8"))
    return [f"{path}:{line}: accumulates decoded frames" for line in hits]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+", type=Path)
    args = ap.parse_args(argv)
    bad = []
    for path in args.paths:
        bad.extend(scan_path(path))
    for line in bad:
        print(line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
