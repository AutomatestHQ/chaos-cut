# SPDX-License-Identifier: MIT
"""Unit tests for fgs_triangle_3dgs_and_capture_rig (FGS-CUT-E1)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
from fgs_triangle_3dgs_and_capture_rig import check_rig, oral_op, xform  # noqa: E402


def _valid_rig() -> dict[str, object]:
    return {
        "dur": 45,
        "h": 2160,
        "goff": True,
        "gon": True,
        "ior": 1.52,
        "recess": 26,
        "v1": 1080,
        "fh": 1080,
    }


class TestFgsTriangle3dgsAndCaptureRig(unittest.TestCase):
    def test_xform_exact(self) -> None:
        self.assertEqual(xform((1, 2, 3), 0.5, 2, (1, 1, 1), (0, 0, 0)), ((2.0, 4.0, 6.0), 1.0))
        self.assertEqual(xform((1, -2, 0.5), 0.25, 4, (2, 0.5, -1), (1, 2, 3)), ((9.0, -2.0, 1.0), 1.0))

    def test_xform_rejects_bad_inputs(self) -> None:
        for bad_vec in ("123", b"123", (1, 2), (1, 2, 3, 4), (1, float("nan"), 3), (True, 2, 3), 123):
            with self.assertRaises(ValueError):
                xform(bad_vec, 1.0, 1.0, (1, 1, 1), (0, 0, 0))  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                xform((1, 2, 3), 1.0, 1.0, bad_vec, (0, 0, 0))  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                xform((1, 2, 3), 1.0, 1.0, (1, 1, 1), bad_vec)  # type: ignore[arg-type]
        for bad_num in (True, False, float("nan"), float("inf"), float("-inf"), "1.0"):
            with self.assertRaises(ValueError):
                xform((1, 2, 3), bad_num, 1.0, (1, 1, 1), (0, 0, 0))  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                xform((1, 2, 3), 1.0, bad_num, (1, 1, 1), (0, 0, 0))  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            xform((1e308, 0, 0), 1.0, 10.0, (1, 1, 1), (0, 0, 0))

    def test_oral_op_deadzone_and_clamp(self) -> None:
        self.assertEqual(oral_op(0.0), 0.0)
        self.assertEqual(oral_op(0.08), 0.0)
        self.assertEqual(oral_op(0.10), 0.0)
        self.assertAlmostEqual(oral_op(0.225), 0.5)
        self.assertAlmostEqual(oral_op(0.35), 1.0)
        self.assertEqual(oral_op(1.5), 1.0)

    def test_oral_op_rejects_bad_inputs(self) -> None:
        for bad in (True, False, float("nan"), float("inf"), "0.2"):
            with self.assertRaises(ValueError):
                oral_op(bad)  # type: ignore[arg-type]

    def test_check_rig_valid_and_each_issue(self) -> None:
        self.assertEqual(check_rig(_valid_rig()), {"ok": True, "issues": []})
        self.assertEqual(
            check_rig({}),
            {"ok": False, "issues": ["DUR", "4K", "GLASSES", "IOR", "ORAL"]},
        )

        cases = [
            ({"dur": 44.9}, "DUR"),
            ({"h": 1080}, "4K"),
            ({"goff": False}, "GLASSES"),
            ({"gon": False}, "GLASSES"),
            ({"ior": 1.50}, "IOR"),
            ({"recess": 23.9}, "ORAL"),
            ({"recess": 28.1}, "ORAL"),
            ({"v1": 1079, "fh": 1080}, "V1"),
        ]
        for patch, code in cases:
            cfg = _valid_rig()
            cfg.update(patch)
            res = check_rig(cfg)
            self.assertFalse(res["ok"])
            self.assertEqual(res["issues"], [code])

    def test_check_rig_boundary_recess_and_missing_v1_fh(self) -> None:
        cfg_low = _valid_rig()
        cfg_low["recess"] = 24
        self.assertTrue(check_rig(cfg_low)["ok"])

        cfg_high = _valid_rig()
        cfg_high["recess"] = 28
        self.assertTrue(check_rig(cfg_high)["ok"])

        cfg_no_v1 = _valid_rig()
        del cfg_no_v1["v1"]
        del cfg_no_v1["fh"]
        self.assertTrue(check_rig(cfg_no_v1)["ok"])

    def test_check_rig_rejects_bad_types(self) -> None:
        for bad_map in (None, [], "rig", 42):
            with self.assertRaises(ValueError):
                check_rig(bad_map)  # type: ignore[arg-type]

        bad_patches = [
            {"dur": True},
            {"dur": float("nan")},
            {"h": True},
            {"h": 2160.0},
            {"goff": 1},
            {"gon": "true"},
            {"ior": False},
            {"ior": float("inf")},
            {"recess": "26"},
            {"v1": True},
            {"fh": 1080.5},
            {"v1": None},
            {"extra\x00key": 1},
        ]
        for patch in bad_patches:
            cfg = _valid_rig()
            cfg.update(patch)
            with self.assertRaises(ValueError):
                check_rig(cfg)


if __name__ == "__main__":
    unittest.main()
