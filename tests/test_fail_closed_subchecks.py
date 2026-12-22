# SPDX-License-Identifier: Apache-2.0
"""Tests that gate sub-checks fail closed on missing inputs unless explicitly waived with a reason."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SPRITE_SCRIPT = REPO_ROOT / "skills/video-qa-gate/scripts/sprite_motion_check.py"
PREFLIGHT_SCRIPT = REPO_ROOT / "skills/video-qa-gate/scripts/preflight_render.py"
CHECK_PLAN = REPO_ROOT / "templates/check_plan.py"
RENDER_SHORT = REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestFailClosedSubchecks(unittest.TestCase):
    def test_sprite_asset_check_fails_closed_without_brand_kit_and_honors_explicit_waiver(self) -> None:
        smc = _load("smc_fc", SPRITE_SCRIPT)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            base_plan = {"fps": 30, "sprite": {"required": False}}
            p_plain = d / "plan.json"
            p_plain.write_text(json.dumps(base_plan), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = smc.main([str(p_plain), "--public-dir", str(d)])
            self.assertEqual(rc, 1)
            self.assertIn("FAIL sprite_asset_check", buf.getvalue())

            p_blank = d / "plan_blank_waiver.json"
            p_blank.write_text(json.dumps({**base_plan, "waivers": {"sprite_asset_check": {"reason": "   "}}}), encoding="utf-8")
            buf_b = io.StringIO()
            with contextlib.redirect_stdout(buf_b):
                rc_b = smc.main([str(p_blank), "--public-dir", str(d)])
            self.assertEqual(rc_b, 1)

            p_ok = d / "plan_waived.json"
            p_ok.write_text(json.dumps({**base_plan, "waivers": {"sprite_asset_check": {"reason": "non-sprite fixture"}}}), encoding="utf-8")
            buf_w = io.StringIO()
            with contextlib.redirect_stdout(buf_w):
                rc_w = smc.main([str(p_ok), "--public-dir", str(d)])
            self.assertEqual(rc_w, 0)
            self.assertIn("WAIVED sprite_asset_check: non-sprite fixture", buf_w.getvalue())

    def test_vbv_probe_fails_closed_when_peak_clip_missing_unless_waived(self) -> None:
        pf = _load("pf_fc", PREFLIGHT_SCRIPT)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            missing_clip = d / "peak.mp4"
            plan_path = d / "short.plan.json"
            plan_path.write_text(json.dumps({"fps": 30}), encoding="utf-8")
            res = pf._resolve_vbv_probe(missing_clip, plan_path=plan_path, fps=30.0, allow_cpu_fallback=True)
            self.assertFalse(res["ok"])
            self.assertIn("vbv_probe cannot run", res["error"])

            plan_path.write_text(json.dumps({"fps": 30, "waivers": {"vbv_probe": {"reason": ""}}}), encoding="utf-8")
            res_blank = pf._resolve_vbv_probe(missing_clip, plan_path=plan_path, fps=30.0, allow_cpu_fallback=True)
            self.assertFalse(res_blank["ok"])

            plan_path.write_text(json.dumps({"fps": 30, "waivers": {"vbv_probe": {"reason": "static title card test"}}}), encoding="utf-8")
            res_w = pf._resolve_vbv_probe(missing_clip, plan_path=plan_path, fps=30.0, allow_cpu_fallback=True)
            self.assertTrue(res_w["ok"])
            self.assertTrue(res_w.get("waived"))

    def test_check_plan_logo_authenticity_fails_closed_on_missing_registry(self) -> None:
        cp = _load("cp_fc", CHECK_PLAN)
        missing_reg = Path("/nonexistent-fail-closed-registry/registry.json")
        rep = cp.Report()
        cp.check_logo_authenticity({"beats": []}, rep, registry_path=missing_reg)
        self.assertTrue(any("FAIL check_logo_authenticity" in e for e in rep.errors))

        rep_blank = cp.Report()
        cp.check_logo_authenticity({"beats": [], "waivers": {"brand_logo_authenticity": {"reason": " "}}}, rep_blank, registry_path=missing_reg)
        self.assertTrue(any("FAIL check_logo_authenticity" in e for e in rep_blank.errors))

        rep_w = cp.Report()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cp.check_logo_authenticity({"beats": [], "waivers": {"brand_logo_authenticity": {"reason": "offline unit test"}}}, rep_w, registry_path=missing_reg)
        self.assertEqual(rep_w.errors, [])
        self.assertIn("WAIVED check_logo_authenticity: offline unit test", buf.getvalue())

    def test_render_short_fails_closed_on_missing_logo_check_inputs(self) -> None:
        rsh = RENDER_SHORT.read_text(encoding="utf-8")
        self.assertNotIn("SKIP render_short: official brand logo authenticity check skipped", rsh)
        self.assertIn("FAIL render_short: official brand logo authenticity check cannot run", rsh)
        self.assertIn("WAIVED render_short: brand_logo_authenticity", rsh)
        proc = subprocess.run(["bash", "-n", str(RENDER_SHORT)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
