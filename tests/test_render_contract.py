#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for renderer interface, component contract and lints (#64)."""
from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
TMPL = REPO_ROOT / "shared/templates/automatest-launch-video"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lint_mod = _load("lint_render_contract", TMPL / "lint_render_contract.py")
rmg_mod = _load("render_mg", TMPL / "render_mg.py")


class TestRenderContract64(unittest.TestCase):
    def test_real_launch_template_passes_all_contract_lints(self) -> None:
        res = lint_mod.lint_template_dir(TMPL)
        self.assertTrue(res["ok"], res["issues"])

    def test_lint_catches_hex_literal_frame_number_and_minterpolate(self) -> None:
        bad_hex = lint_mod.lint_component_source("const bg = '#00263F';\n", "bad.tsx")
        self.assertEqual(len(bad_hex), 1)
        bad_frame = lint_mod.lint_component_source("if (frame === 120) {}\n<Seq startFrame={60} />\n", "bad.tsx")
        self.assertEqual(len(bad_frame), 2)
        bad_minterp = lint_mod.lint_component_source("const vf = 'minterpolate=fps=60';\n", "bad.tsx")
        self.assertEqual(len(bad_minterp), 1)

    def test_render_mg_interface_qa_mode_and_determinism_check(self) -> None:
        base = REPO_ROOT / ".chaos-engine-state" / "logs"
        base.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix="render-mg-test-", dir=base))
        try:
            sb = {"t0": 0.0, "t1": 2.0, "states": [{"id": "s1", "state": "S1", "start": 0.0, "end": 2.0}]}
            words = {"words": [{"w": "hello", "s": 0.0, "e": 0.5}]}
            brand = {"automatest": {"bgTop": "#000000"}}
            calls = []

            def fake_runner(cmd, cwd, env, out_dir, render_name, qa_mode, pass_name):
                # Verify exact 5-arg CLI contract of mc-launch/render.mjs: <project> <pass> <name> <from> <to>
                self.assertEqual(cmd[0], "node")
                self.assertTrue(cmd[1].endswith("render.mjs"))
                self.assertEqual(cmd[2:], ["reveal", "gfx", render_name, "0.0", "2.0"])
                calls.append((pass_name, qa_mode, env["MC_QA_MODE"]))
                for i in range(4):
                    Image.new("RGB", (64, 36), (10 + i * 5, 20, 30)).save(out_dir / f"{i:06d}.png")

            fa = rmg_mod.render_mg(sb, words, brand, qa_mode=True, out_dir=tmp / "run_a", runner=fake_runner)
            fb = rmg_mod.render_mg(sb, words, brand, qa_mode=True, out_dir=tmp / "run_b", runner=fake_runner)
            self.assertEqual(calls[0], ("gfx", True, "1"))
            det = rmg_mod.verify_frame_determinism(fa, fb)
            self.assertTrue(det["ok"], det)

            # Mutating one frame fails determinism
            Image.new("RGB", (64, 36), (250, 250, 250)).save(fb[2])
            self.assertFalse(rmg_mod.verify_frame_determinism(fa, fb)["ok"])

            with self.assertRaises(ValueError):
                rmg_mod.render_mg(sb, words, brand, out_dir=tmp / "bad", renderer="unknown")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
