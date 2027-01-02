# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.blood_cpu_shader_lut_and_lufs_verifier import (
    ALIMITER_LIMIT,
    BANNED_SUBTITLE,
    CpuLookDevShader,
    CubeLut3D,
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
        # Blue channel must clamp to 255.0 so high gain cannot mask yellow rim
        clamped = CpuLookDevShader(wb_gain_b=2.0, vignette_strength=0.0, rim_despill=0.0).eval_pixel(200.0, 200.0, 200.0, 0.5, 0.5)
        self.assertEqual(clamped, (200.0, 200.0, 255.0))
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
        with self.assertRaises(ValueError):
            parse_and_eval_cube_lut("TITLE_EVIL foo\n" + _lut2())
        with self.assertRaises(ValueError):
            parse_and_eval_cube_lut(_lut2() + "\n0.0 0.0 0.0\n")
        with self.assertRaises(ValueError):
            CubeLut3D(2, (1.0, 0.0, 0.0), (1.0, 1.0, 1.0), ())

    def test_cube_lut_bad_domain(self) -> None:
        with self.assertRaises(ValueError):
            parse_and_eval_cube_lut(_lut2().replace("DOMAIN_MAX 1 1 1", "DOMAIN_MAX 0 1 1"))
        with self.assertRaises(ValueError):
            parse_and_eval_cube_lut(_lut2().replace("DOMAIN_MAX 1 1 1", "DOMAIN_MAX inf 1 1"))
        with self.assertRaises(ValueError):
            CubeLut3D(2, (-1e308, 0.0, 0.0), (1e308, 1.0, 1.0), tuple((0.0, 0.0, 0.0) for _ in range(8)))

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
        # Strict 0.15 LUFS tolerance rejects -14.25 LUFS and Arabic tashkeel/tatweel/Cc/Mn/escape smuggling
        for bad_sub in (
            "\u0642\u0650\u0635\u0651\u064e\u0629 \u0644\u064f\u0639\u0652\u0628\u064e\u0629",
            "\u0642\u0635\u0640\u0629  \u0644\u0639\u0628\u0629",
            "\u0642\x00\u0635\u0629 \u0644\u0639\u0628\u0629",
            "\u0642\u034f\u0635\u0629 \u0644\u0639\u0628\u0629",
            "\u0642\u0618\u0635\u0629 \u0644\u0639\u0628\u0629",
            "&#x0642;\u0635\u0629 \u0644\u0639\u0628\u0629",
            "%D9%82%D8%B5%D8%A9%20%D9%84%D8%B9%D8%A8%D8%A9",
        ):
            errs = verify_formula_v93_master_envelope(
                {
                    "bgm_bed_lufs": -25.0,
                    "master_lufs": -14.25,
                    "true_peak_dbtp": -1.6,
                    "alimiter_limit": ALIMITER_LIMIT,
                    "alimiter_auto_level": False,
                    "end_card": {"show_series_subtitle": False, "subtitle_text": bad_sub},
                }
            )
            self.assertEqual(set(errs), {"master_lufs", "banned_subtitle"}, bad_sub)
        # Huge ints fail closed without OverflowError
        huge_errs = verify_formula_v93_master_envelope(
            {
                "bgm_bed_lufs": 10**400,
                "master_lufs": -14.0,
                "true_peak_dbtp": -1.6,
                "alimiter_limit": ALIMITER_LIMIT,
                "alimiter_auto_level": False,
                "end_card": {"show_series_subtitle": False, "subtitle_text": ""},
            }
        )
        self.assertEqual(huge_errs, ["bgm_bed_lufs"])


if __name__ == "__main__":
    unittest.main()
