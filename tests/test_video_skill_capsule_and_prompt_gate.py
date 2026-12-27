# SPDX-License-Identifier: Apache-2.0
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import video_skill_capsule_and_prompt_gate as mod


HOME_PREFIX = "/" + "home/"


class TestVideoSkillCapsuleAndPromptGate(unittest.TestCase):
    def test_4_model_sanitizer_accepts_valid(self):
        sample_path = f"{HOME_PREFIX}user/raw.mp4"
        for m in ("claude", "muse", "chatgpt", "gemini"):
            res = mod.sanitize_cross_model_video_prompt(m, f"Trim intro from {sample_path}")
            self.assertTrue(res["ok"])
            self.assertNotIn(f"{HOME_PREFIX}user", res["sanitized_prompt"])

    def test_blocks_caliber_duo_005596_on_chaos(self):
        for brand in ("chaos-cut", " chaos-cut"):
            res = mod.sanitize_cross_model_video_prompt("claude", "Use accent #005596", brand=brand)
            self.assertFalse(res["ok"])
            self.assertEqual(res["code"], "CALIBER_DUO_HEX_FORBIDDEN_ON_CHAOS")

    def test_blocks_hb5_em_dash(self):
        res = mod.sanitize_cross_model_video_prompt("muse", "Cut fast \u2014 keep hook")
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], "HB5_EM_DASH_FORBIDDEN")

    def test_watermark_and_static_pan_guard(self):
        res = mod.check_watermark_row_ingest([
            {"clip_id": "c1", "has_third_party_watermark": True},
            {"clip_id": "c2", "is_static_pan_filler": True},
            {"clip_id": "c3", "notes": "real gameplay cut"},
        ])
        self.assertEqual(res["accepted"], ["c3"])
        self.assertEqual(len(res["rejected"]), 2)

    def test_honest_delivery_stamp_valid_and_invalid(self):
        ok = mod.build_honest_delivery_stamp(
            render_backend="CLOUD_VM_CPU_FAILOVER", measured_lufs=-14.2, measured_dbtp=-1.8, dereverb_applied=True
        )
        self.assertTrue(ok["honest_delivery_verified"])
        bad = mod.build_honest_delivery_stamp(
            render_backend="ROG_NATIVE_GPU", measured_lufs=-10.0, measured_dbtp=-0.2, dereverb_applied=False
        )
        self.assertFalse(bad["honest_delivery_verified"])
        for lufs, dbtp in (
            (float("nan"), -1.8),
            (float("-inf"), -1.8),
            (-14.0, float("-inf")),
            (-14.0, float("inf")),
            (10**400, -1.8),
            (-14.0, 10**400),
            (True, -1.8),
            (-14.0, False),
        ):
            inv = mod.build_honest_delivery_stamp(
                render_backend="ROG_NATIVE_GPU", measured_lufs=lufs, measured_dbtp=dbtp, dereverb_applied=True  # type: ignore[arg-type]
            )
            self.assertFalse(inv["ok"])
            self.assertFalse(inv["honest_delivery_verified"])
            self.assertEqual(inv["code"], "INVALID_LOUDNESS_METRICS")

    def test_scheduled_publish_hold_requires_owner_approval(self):
        for val in (False, "false", 1, None):
            held = mod.hold_scheduled_publish(job_id="j1", scheduled_iso="2026-12-28T18:00:00Z", owner_approved=val)  # type: ignore[arg-type]
            self.assertEqual(held["status"], "AWAITING_OWNER_APPROVAL")
            self.assertFalse(held["publish_allowed"])

    def test_scheduled_publish_released_when_approved(self):
        go = mod.hold_scheduled_publish(job_id="j1", scheduled_iso="2026-12-28T18:00:00Z", owner_approved=True)
        self.assertTrue(go["publish_allowed"])


if __name__ == "__main__":
    unittest.main()
