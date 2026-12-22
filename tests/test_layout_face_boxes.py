#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Layout auto-fit must not reuse the inset matte face boxes."""
from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


preflight_render = _load("preflight_render_layout_boxes", "skills/video-qa-gate/scripts/preflight_render.py")


class TestLayoutFaceBoxes(unittest.TestCase):
    def test_resolver_ignores_inset_matte_boxes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td)
            remotion = pack / "remotion"
            work = pack / "work"
            remotion.mkdir()
            work.mkdir()
            inset = work / "source_face_boxes.json"
            full = work / "source_face_boxes_full.json"
            layout = work / "layout_face_boxes.json"
            inset.write_text("[]\n", encoding="utf-8")
            full.write_text("[]\n", encoding="utf-8")
            layout.write_text("[]\n", encoding="utf-8")
            env = {
                "MATTE_FACE_BOXES": str(inset),
                "LAYOUT_FACE_BOXES": "",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                os.environ.pop("LAYOUT_FACE_BOXES", None)
                picked = preflight_render.resolve_layout_face_boxes(remotion)
            self.assertEqual(picked, full)
            with mock.patch.dict(os.environ, {"MATTE_FACE_BOXES": str(inset), "LAYOUT_FACE_BOXES": str(layout)}, clear=False):
                picked = preflight_render.resolve_layout_face_boxes(remotion)
            self.assertEqual(picked, layout)
            cli = work / "cli_boxes.json"
            cli.write_text("[]\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"MATTE_FACE_BOXES": str(inset), "LAYOUT_FACE_BOXES": str(layout)}, clear=False):
                picked = preflight_render.resolve_layout_face_boxes(remotion, cli)
            self.assertEqual(picked, cli)

    def test_preflight_source_does_not_feed_matte_boxes_to_layout(self) -> None:
        src = (ROOT / "skills/video-qa-gate/scripts/preflight_render.py").read_text(encoding="utf-8")
        self.assertIn("def resolve_layout_face_boxes", src)
        self.assertNotIn('os.environ["MATTE_FACE_BOXES"]', src)
        self.assertNotIn("os.environ.get(\"MATTE_FACE_BOXES\")", src)

    def test_render_short_and_dag_pass_layout_boxes(self) -> None:
        rs = (ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8")
        self.assertIn("LAYOUT_FACE_BOXES", rs)
        self.assertIn('--face-boxes "$LAYOUT_FACE_BOXES"', rs)
        dag = (ROOT / "shared/scripts/episode_dag_runner.py").read_text(encoding="utf-8")
        self.assertIn('env["LAYOUT_FACE_BOXES"] = str(face_boxes_full)', dag)
        self.assertIn("source_face_boxes_full.json", dag)
        card = (ROOT / "cards/aspects/framing-safe-zones.md").read_text(encoding="utf-8")
        self.assertIn("LAYOUT_FACE_BOXES", card)
        self.assertIn("MATTE_FACE_BOXES", card)


if __name__ == "__main__":
    unittest.main()
