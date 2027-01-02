# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import unittest

from scripts.blood_cpu_shader_lut_and_lufs_verifier import (
    ALIMITER_LIMIT,
    BANNED_SUBTITLE,
    CpuLookDevShader,
    parse_and_eval_cube_lut,
    verify_formula_v93_master_envelope,
)


def _lut2() -> str:
    return "\n".join(
        ["TITLE id", "LUT_3D_SIZE 2", "DOMAIN_MIN 0 0 0", "DOMAIN_MAX 1 1 1"]
        + [f"{r}.0 {g}.0 {b}.0" for b in (0, 1) for g in (0, 1) for r in (0, 1)]
    )


class BloodCpuShaderLutTests(unittest.TestCase):
    def test_shader_golden_and_wgsl(self) -> None:
        sh = CpuLookDevShader(rim_despill=1.0, vignette_strength=0.1)
        self.assertEqual(sh.check_golden_pixels([(100.0, 100.0, 99.0)], 86.0), [])
        self.assertIn("@fragment fn fs_main", sh.to_wgsl())

    def test_shader_rim_and_wb_fail(self) -> None:
        sh = CpuLookDevShader(rim_despill=0.0, vignette_strength=0.0)
        self.assertEqual(len(sh.check_golden_pixels([(200.0, 200.0, 100.0)], 72.0)), 2)
        with self.assertRaises(ValueError):
            CpuLookDevShader(wb_gain_r=float("nan"))

    def test_cube_lut_identity(self) -> None:
        lut, rgb = parse_and_eval_cube_lut(_lut2(), (0.25, 0.5, 0.75))
        self.assertEqual(lut.size, 2)
        for a, b in zip(rgb, (0.25, 0.5, 0.75)):
            self.assertAlmostEqual(a, b, places=6)

    def test_cube_lut_nan_count_oversized_and_malformed(self) -> None:
        with self.assertRaises(ValueError):
            parse_and_eval_cube_lut(_lut2().replace("0.0 0.0 0.0", "nan 0.0 0.0", 1))
        with self.assertRaises(ValueError):
            parse_and_eval_cube_lut("LUT_3D_SIZE 2\n0 0 0\n")
        with self.assertRaises(ValueError):
            parse_and_eval_cube_lut("LUT_3D_SIZE 66\n0 0 0\n")
        with self.assertRaises(ValueError):
            parse_and_eval_cube_lut("LUT_1D_SIZE 2\n0 0 0\n1 1 1\n")

    def test_cube_lut_bad_domain(self) -> None:
        with self.assertRaises(ValueError):
            parse_and_eval_cube_lut(_lut2().replace("DOMAIN_MAX 1 1 1", "DOMAIN_MAX 0 1 1"))
        with self.assertRaises(ValueError):
            parse_and_eval_cube_lut(_lut2().replace("DOMAIN_MAX 1 1 1", "DOMAIN_MAX inf 1 1"))

    def test_v93_envelope_valid(self) -> None:
        self.assertEqual(
            verify_formula_v93_master_envelope(
                {
                    "bgm_bed_lufs": -25.0,
                    "master_lufs": -14.1,
                    "true_peak_dbtp": -1.6,
                    "alimiter_limit": ALIMITER_LIMIT,
                    "alimiter_auto_level": False,
                    "end_card": {"show_series_subtitle": False, "subtitle_text": ""},
                }
            ),
            [],
        )

    def test_v93_envelope_violations_including_nan_and_cf_smuggling(self) -> None:
        self.assertEqual(
            len(
                verify_formula_v93_master_envelope(
                    {
                        "bgm_bed_lufs": -18.0,
                        "master_lufs": -12.0,
                        "true_peak_dbtp": -0.5,
                        "alimiter_limit": 0.9,
                        "alimiter_auto_level": True,
                        "end_card": {"show_series_subtitle": True, "subtitle_text": BANNED_SUBTITLE},
                    }
                )
            ),
            7,
        )
        # NaN values must fail closed instead of slipping past numeric comparisons
        nan_errs = verify_formula_v93_master_envelope(
            {
                "bgm_bed_lufs": float("nan"),
                "master_lufs": float("nan"),
                "true_peak_dbtp": float("nan"),
                "alimiter_limit": float("nan"),
                "alimiter_auto_level": "false",
                "end_card": {"show_series_subtitle": False, "subtitle_text": f"\u200b{BANNED_SUBTITLE}"},
            }
        )
        self.assertEqual(
            set(nan_errs),
            {"bgm_bed_lufs", "master_lufs", "true_peak_dbtp", "alimiter_limit", "alimiter_auto_level", "banned_subtitle"},
        )


if __name__ == "__main__":
    unittest.main()
