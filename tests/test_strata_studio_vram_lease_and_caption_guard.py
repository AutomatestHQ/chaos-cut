# SPDX-License-Identifier: Apache-2.0
"""Unit tests for strata_studio_vram_lease_and_caption_guard (Wave STR #138)."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/scripts"))
import house_standards  # noqa: E402
from strata_studio_vram_lease_and_caption_guard import (  # noqa: E402
    OP13_ENDPOINT,
    ROG_SHARED_VRAM_CAP_MIB,
    ROG_STRATA_ENDPOINT,
    plan_studio_vram_lease,
    validate_bilingual_caption_tokens,
)


class TestStrataStudioGuard(unittest.TestCase):
    def test_vram_cap_sourced_from_house_standards(self) -> None:
        self.assertEqual(ROG_SHARED_VRAM_CAP_MIB, house_standards.vram_limits()["guard_mib"])

    def test_heavy_nvenc_parks_strata_and_offloads_op13(self) -> None:
        d = plan_studio_vram_lease(
            stage="nvenc_export",
            gpu_total_gb=6.0,
            strata_vram_mib=4367,
            stage_gpu_mib=1200,
        )
        self.assertTrue(d.within_cap)
        self.assertEqual(d.active_endpoint, OP13_ENDPOINT)
        self.assertEqual(d.strata_action, "park_warm_start_and_offload_op13")
        self.assertEqual(d.projected_vram_mib, 1200)
        self.assertIn("offloaded_to_op13_18083", d.reasons)

    def test_heavy_stage_exceeding_cap_alone_marks_vram_cap_exceeded(self) -> None:
        d = plan_studio_vram_lease(
            stage="remotion_render",
            gpu_total_gb=6.0,
            strata_vram_mib=4367,
            stage_gpu_mib=ROG_SHARED_VRAM_CAP_MIB + 200,
        )
        self.assertFalse(d.within_cap)
        self.assertIn("offloaded_to_op13_18083", d.reasons)
        self.assertIn("vram_cap_exceeded", d.reasons)

    def test_caption_llm_forces_cpu_vision_under_22gb(self) -> None:
        d = plan_studio_vram_lease(
            stage="caption_llm_pass",
            gpu_total_gb=6.0,
            strata_vram_mib=4367,
            stage_gpu_mib=0,
            requested_vision_mode="gpu",
        )
        self.assertTrue(d.within_cap)
        self.assertEqual(d.active_endpoint, ROG_STRATA_ENDPOINT)
        self.assertEqual(d.vision_mode, "cpu")
        self.assertIn("forced_vision_mode_cpu_under_22gb", d.reasons)

    def test_gpu_vision_allowed_at_or_above_22gb(self) -> None:
        d = plan_studio_vram_lease(
            stage="caption_llm_pass",
            gpu_total_gb=24.0,
            strata_vram_mib=4367,
            stage_gpu_mib=0,
            requested_vision_mode="gpu",
        )
        self.assertTrue(d.within_cap)
        self.assertEqual(d.vision_mode, "gpu")
        self.assertEqual(d.reasons, ())

    def test_invalid_lease_inputs_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            plan_studio_vram_lease(stage="", gpu_total_gb=6.0, strata_vram_mib=100, stage_gpu_mib=0)
        with self.assertRaises(ValueError):
            plan_studio_vram_lease(stage="nvenc_export", gpu_total_gb=float("nan"), strata_vram_mib=100, stage_gpu_mib=0)
        with self.assertRaises(ValueError):
            plan_studio_vram_lease(stage="nvenc_export", gpu_total_gb=6.0, strata_vram_mib=-1, stage_gpu_mib=0)
        with self.assertRaises(ValueError):
            plan_studio_vram_lease(stage="nvenc_export", gpu_total_gb=None, strata_vram_mib=100, stage_gpu_mib=0)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            plan_studio_vram_lease(stage="nvenc_export", gpu_total_gb=6.0, strata_vram_mib=100, stage_gpu_mib=0, requested_vision_mode="tpu")
        with self.assertRaises(ValueError):
            plan_studio_vram_lease(stage="nvenc_export", gpu_total_gb=6.0, strata_vram_mib=100, stage_gpu_mib=0, vram_cap_mib=0)

    def test_caption_validator_blocks_nan_inf_bool_and_cjk_corruption(self) -> None:
        ok, reasons = validate_bilingual_caption_tokens(
            logits=[0.5, float("nan"), 1.2],
            text="Hello \u4e2d\u6587 \ufffd",
            allow_cjk=False,
        )
        self.assertFalse(ok)
        self.assertIn("hazard_12265_non_finite_logits", reasons)
        self.assertIn("replacement_char_corruption", reasons)
        self.assertIn("hazard_5705_unexpected_cjk_token", reasons)

        ok_bool, reasons_bool = validate_bilingual_caption_tokens(
            logits=[True, 0.5],
            text="clean",
            allow_cjk=False,
        )
        self.assertFalse(ok_bool)
        self.assertIn("hazard_12265_non_finite_logits", reasons_bool)

        ok_bytes, reasons_bytes = validate_bilingual_caption_tokens(
            logits=b"ab",  # type: ignore[arg-type]
            text="clean",
            allow_cjk=False,
        )
        self.assertFalse(ok_bytes)
        self.assertIn("hazard_12265_non_finite_logits", reasons_bytes)

        ok_str_bool, reasons_str_bool = validate_bilingual_caption_tokens(
            logits=[0.5, 0.9],
            text="Hello \u4e2d\u6587",
            allow_cjk="false",  # type: ignore[arg-type]
        )
        self.assertFalse(ok_str_bool)
        self.assertIn("invalid_allow_cjk_type", reasons_str_bool)

        ok_inf, reasons_inf = validate_bilingual_caption_tokens(
            logits=[float("inf")],
            text="clean",
            allow_cjk=False,
        )
        self.assertFalse(ok_inf)
        self.assertIn("hazard_12265_non_finite_logits", reasons_inf)

        ok_clean, reasons_clean = validate_bilingual_caption_tokens(
            logits=[0.2, 1.1, 0.9],
            text="\u064a\u0644\u0627 \u0646\u0628\u062f\u0623 testing now",
            allow_cjk=False,
        )
        self.assertTrue(ok_clean)
        self.assertEqual(reasons_clean, ())

    def test_cli_json_roundtrip(self) -> None:
        script = Path(__file__).resolve().parents[1] / "shared/scripts/strata_studio_vram_lease_and_caption_guard.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--lease-json",
                json.dumps({"stage": "nvenc_export", "gpu_total_gb": 6.0, "strata_vram_mib": 4367, "stage_gpu_mib": 1200}),
                "--caption-json",
                json.dumps({"logits": [0.4, 0.8], "text": "hello world", "allow_cjk": False}),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["lease"]["active_endpoint"], OP13_ENDPOINT)


if __name__ == "__main__":
    unittest.main()
