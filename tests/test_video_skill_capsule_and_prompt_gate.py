# SPDX-License-Identifier: Apache-2.0
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import video_skill_capsule_and_prompt_gate as mod


class TestVideoSkillCapsuleAndPromptGate(unittest.TestCase):
    def test_4_model_sanitizer_accepts_valid(self):
        for m in ("claude", "muse", "chatgpt", "gemini"):
            res = mod.sanitize_cross_model_video_prompt(m, "Trim intro from /home/user/raw.mp4")
            self.assertTrue(res["ok"])
            self.assertNotIn("/home/user", res["sanitized_prompt"])

    def test_blocks_caliber_duo_005596_on_chaos(self):
        res = mod.sanitize_cross_model_video_prompt("claude", "Use accent #005596", brand="chaos-cut")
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

    def test_scheduled_publish_hold_requires_owner_approval(self):
        held = mod.hold_scheduled_publish(job_id="j1", scheduled_iso="2026-12-28T18:00:00Z", owner_approved=False)
        self.assertEqual(held["status"], "AWAITING_OWNER_APPROVAL")
        self.assertFalse(held["publish_allowed"])

    def test_scheduled_publish_released_when_approved(self):
        go = mod.hold_scheduled_publish(job_id="j1", scheduled_iso="2026-12-28T18:00:00Z", owner_approved=True)
        self.assertTrue(go["publish_allowed"])


if __name__ == "__main__":
    unittest.main()
