"""Issue #18: omg-shorts is native-only; other stacks fail fast with a clear message."""
from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import produce_unified_episode as pue  # noqa: E402


class TestContentTracks(unittest.TestCase):
    def test_only_the_native_stack_exists(self) -> None:
        for mode in ("retro-shorts", "automatest-shorts"):
            for stack in ("artcraft", "both"):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    rc = pue.main(["doctor", "--mode", mode, "--stack", stack])
                self.assertEqual(rc, 2)
                self.assertIn("only the native stack exists", err.getvalue())
        pue.check_mode_stack("retro-shorts", "native")
        pue.check_mode_stack("automatest-shorts", "native")


class TestBrandIsolation(unittest.TestCase):
    """Issue #18: an unbranded (`other`) video must carry no OMG or Automatest branding."""

    CHECK = REPO_ROOT / "skills/brand-kit-manifest/scripts/brand_isolation_check.py"

    def run_check(self, *args: str) -> tuple[int, str]:
        import subprocess
        r = subprocess.run([sys.executable, str(self.CHECK), *args], capture_output=True, text=True)
        return r.returncode, r.stdout

    def test_neutral_kit_and_shared_templates_pass(self) -> None:
        rc, out = self.run_check(str(REPO_ROOT / "skills/brand-kit-manifest/templates/brand-kit.example.json"),
                                 str(REPO_ROOT / "skills/remotion-vertical-short/templates"),
                                 str(REPO_ROOT / "skills/motion-graphics-beats/templates"))
        self.assertEqual(rc, 0, out)

    def test_omg_or_automatest_leak_fails(self) -> None:
        import json, tempfile
        base = json.loads((REPO_ROOT / "skills/brand-kit-manifest/templates/brand-kit.example.json").read_text(encoding="utf-8"))
        for brand, patch in (("OMG", {"brand": {"name": "Retro Gaming"}}), ("Automatest", {"colors": {"primary": "#0060A8"}}),
                             ("OMG", {"assets": {"character": {"dir": "sprites/pixel_companion"}}})):
            kit = {**base, **patch}
            with tempfile.TemporaryDirectory(dir=REPO_ROOT / "tests") as d:
                f = Path(d) / "kit.json"; f.write_text(json.dumps(kit), encoding="utf-8")
                rc, out = self.run_check(str(f))
            self.assertEqual(rc, 1, f"{brand}: {out}")
            self.assertIn(brand, out)


if __name__ == "__main__":
    unittest.main()
