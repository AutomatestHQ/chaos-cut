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

    def test_path_redaction_and_plugin_root_hardening(self):
        samples = [
            (f'Trim "{HOME_PREFIX}alice/My Cool Videos/raw clip.mp4" with 16/9', "alice", "with 16/9"),
            (f'Trim "{HOME_PREFIX}alice/foo\\"bar/secret.mp4" done', "secret.mp4", "done"),
            (f"Trim {HOME_PREFIX}alice/My Videos/raw clip.mp4 with 16/9", "alice", "with 16/9"),
            (f"Trim {HOME_PREFIX}alice/Videos/my raw clip.mp4 now", "raw clip.mp4", "now"),
            (f"Trim {HOME_PREFIX}alice/Videos/raw clip (1).mp4 now", "clip (1).mp4", "now"),
            (f"Trim {HOME_PREFIX}alice/My Cool Project", "Cool Project", "<REDACTED_PATH>"),
            (f"Use {HOME_PREFIX}alice/a.mp4 and/or b.mp4", "alice", "and/or b.mp4"),
            ("Trim C:/Users/Jane Doe/Videos/clip.mp4 now", "Jane Doe", "now"),
            ("Trim ~/My Videos/take 1.mov please", "My Videos", "please"),
            ("Use ~~/secret.mp4 ok", "secret.mp4", "ok"),
            ("Trim /root/secret dir/key.mp4 ok", "/root/", "ok"),
            ('Trim "/root/my big dir/clip.mp4" ok', "my big dir", "ok"),
        ]
        for prompt, leaked, kept in samples:
            res = mod.sanitize_cross_model_video_prompt("claude", prompt)
            self.assertTrue(res["ok"], prompt)
            self.assertIn("<REDACTED_PATH>", res["sanitized_prompt"], prompt)
            self.assertNotIn(leaked, res["sanitized_prompt"], prompt)
            self.assertIn(kept, res["sanitized_prompt"], prompt)

        res_unbraced = mod.sanitize_cross_model_video_prompt(
            "claude", "Run $CLAUDE_PLUGIN_ROOT/skills/a and ${CLAUDE_PLUGIN_ROOT}/skills/b and $CLAUDE_PLUGIN_ROOT_EXTRA"
        )
        self.assertTrue(res_unbraced["ok"])
        self.assertEqual(res_unbraced["sanitized_prompt"], "Run skills/a and skills/b and $CLAUDE_PLUGIN_ROOT_EXTRA")

    def test_path_redaction_connectors_and_lowercase_dirs(self):
        exact_cases = [
            (f"Trim {HOME_PREFIX}alice/Videos/me and you.mp4 now", "Trim <REDACTED_PATH> now"),
            (f"Trim {HOME_PREFIX}alice/Videos/day in the life.mp4 done", "Trim <REDACTED_PATH> done"),
            (f"Trim {HOME_PREFIX}alice/Videos/my clip and edit/final.mp4 ok", "Trim <REDACTED_PATH> ok"),
            (f"Trim {HOME_PREFIX}alice/Videos/me and you/subdir", "Trim <REDACTED_PATH>"),
            (f"Trim {HOME_PREFIX}alice/Videos/clip and check status", "Trim <REDACTED_PATH> and check status"),
            (f"Trim {HOME_PREFIX}alice/Videos/clip to Output Folder", "Trim <REDACTED_PATH> to Output Folder"),
            (f"Trim {HOME_PREFIX}alice/Videos/me and 16/9", "Trim <REDACTED_PATH> and 16/9"),
            (f"Trim {HOME_PREFIX}alice/Videos/a and b, c/d.mp4", "Trim <REDACTED_PATH> and b, c/d.mp4"),
            (
                f"Trim {HOME_PREFIX}alice/Videos/a and b and c and d.mp4",
                "Trim <REDACTED_PATH> and b and c and d.mp4",
            ),
            (f"Trim {HOME_PREFIX}alice/my dir", "Trim <REDACTED_PATH>"),
            (f"Trim {HOME_PREFIX}alice/my secret dir now", "Trim <REDACTED_PATH> now"),
            (f"Trim {HOME_PREFIX}alice/Videos/my dir", "Trim <REDACTED_PATH>"),
            (f"Trim {HOME_PREFIX}alice/my dir, please", "Trim <REDACTED_PATH>, please"),
            (f"Trim {HOME_PREFIX}alice/my dir.", "Trim <REDACTED_PATH>."),
            ("Trim /root/my dir", "Trim <REDACTED_PATH>"),
            ("Trim ~/my dir", "Trim <REDACTED_PATH>"),
            (f"Check {HOME_PREFIX}user status", "Check <REDACTED_PATH> status"),
            (f"Trim {HOME_PREFIX}alice/Videos fast", "Trim <REDACTED_PATH> fast"),
            (f"Trim {HOME_PREFIX}alice/my dir/sub dir", "Trim <REDACTED_PATH>"),
            (f"Trim {HOME_PREFIX}alice/my dir and check", "Trim <REDACTED_PATH> and check"),
            ("Trim /Users/alice/my dir, done", "Trim <REDACTED_PATH>, done"),
            ("Trim /Users/alice status", "Trim <REDACTED_PATH> status"),
            ("Trim C:/my dir done", "Trim <REDACTED_PATH> done"),
            (f"Trim {HOME_PREFIX}alice/Videos/my dir/Videos fast", "Trim <REDACTED_PATH> fast"),
            ("Trim /Users/Jane Doe/my dir now", "Trim <REDACTED_PATH> now"),
            (f"Trim {HOME_PREFIX}alice/My Project, and foo.mp4", "Trim <REDACTED_PATH>, and foo.mp4"),
            (f"Trim {HOME_PREFIX}alice/Videos/a and b. Trim next.mp4", "Trim <REDACTED_PATH> and b. Trim next.mp4"),
            (f"Trim {HOME_PREFIX}alice/Videos/My, and foo.mp4", "Trim <REDACTED_PATH>, and foo.mp4"),
            (f"Trim {HOME_PREFIX}alice/my dir,foo bar.mp4", "Trim <REDACTED_PATH> dir,foo bar.mp4"),
        ]
        for prompt, expected in exact_cases:
            res = mod.sanitize_cross_model_video_prompt("claude", prompt)
            self.assertTrue(res["ok"], prompt)
            self.assertEqual(res["sanitized_prompt"], expected, prompt)

    def test_blocks_caliber_duo_005596_on_chaos(self):
        for brand in ("chaos-cut", " chaos-cut"):
            for payload in (
                "Use accent #005596",
                "Use accent rgb(0,85,150)",
                "Use accent RGB( 0 , 85 , 150 )",
                "Use accent rgb(+0, 85, 150)",
                "Use accent rgb(-0, 85, 150)",
                "Use accent rgb(0%, 33.33%, 58.82%)",
                "Use accent rgb(0, 8.5e1, 1.5e2)",
                "Use accent rgba(0, 85, 150, 0.5)",
                "Use accent rgb(0 85 150 / 80%)",
                "Use accent hsl(206, 100%, 29.4%)",
            ):
                res = mod.sanitize_cross_model_video_prompt("claude", payload, brand=brand)
                self.assertFalse(res["ok"], (brand, payload))
                self.assertEqual(res["code"], "CALIBER_DUO_HEX_FORBIDDEN_ON_CHAOS")
        ok_near = mod.sanitize_cross_model_video_prompt("claude", "Use accent rgb(0, 85, 151)", brand="chaos-cut")
        self.assertTrue(ok_near["ok"])
        ok_other_brand = mod.sanitize_cross_model_video_prompt("claude", "Use accent rgb(0,85,150)", brand="shaft-engine")
        self.assertTrue(ok_other_brand["ok"])

    def test_nested_color_functions_and_calc_evaluator(self):
        deep_calc = "rgb(calc(" + "(" * 17 + "0" + ")" * 17 + "), 85, 150)"
        long_calc = "rgb(calc(" + "0 + " * 40 + "0), 85, 150)"
        for payload in (
            "rgb(calc(0), 85, 150)",
            "rgb(calc(0 + 0) calc(80 + 5) calc(300 / 2) / 80%)",
            "rgb(calc(calc(0 + 0)), calc(17 * 5), calc((100 + 50) * 1))",
            "rgba(calc(-0), calc(+85), calc(150), 0.5)",
            "hsl(calc(206deg), calc(50% + 50%), calc(29.4%))",
            "hsl(calc(180deg + 26deg), 100%, 29.4%)",
            "rgb(var(--c), 85, 150)",
            "rgb(min(0, 1), 85, 150)",
            "rgb(max(0, 0), 85, 150)",
            "rgb(clamp(0, 0, 1), 85, 150)",
            "rgb(calc(0), 85, 150",
            "rgb(calc(1 / 0), 85, 150)",
            "rgb(calc(1 + 2%), 85, 150)",
            "hsl(calc(0.5turn + 26deg), 100%, 29.4%)",
            "rgb(calc(1e309), 0, 0)",
            deep_calc,
            long_calc,
            "rgba(0, 85, 151, var(--alpha))",
            "rgb(calc(10deg), 85, 151)",
            "hsl(calc(10%), 100%, 50%)",
            "hsl(206, calc(100), 50%)",
        ):
            res = mod.sanitize_cross_model_video_prompt("claude", f"Use {payload}", brand="chaos-cut")
            self.assertFalse(res["ok"], payload)
            self.assertEqual(res["code"], "CALIBER_DUO_HEX_FORBIDDEN_ON_CHAOS", payload)

        for ok_payload in (
            "rgb(calc(0), 85, 151)",
            "rgb(calc(255), 0, 0)",
            "hsl(calc(206), 100%, 50%)",
            "rgb(calc(0), 85, 151 / calc(1 / 2))",
            "rgb(foo, bar, baz)",
            "rgba(x, y, z, 0.5)",
            "rgb(not closed plain prose",
        ):
            res = mod.sanitize_cross_model_video_prompt("claude", f"Use {ok_payload}", brand="chaos-cut")
            self.assertTrue(res["ok"], ok_payload)

        other = mod.sanitize_cross_model_video_prompt("claude", "Use rgb(calc(0), 85, 150)", brand="shaft-engine")
        self.assertTrue(other["ok"])

        for comment_or_rel in (
            "rgb(0/*x*/, 85, 150)",
            "rgb(0, /*x*/ 85, 150)",
            "rgb(0, 85, 150/*x*/)",
            "rgb(0/*)*/, 85, 150)",
            "hsl(206/*x*/, 100%, 29.4%)",
            "rgb(0, /* unclosed 85, 150)",
            "rgb(from white 0 85 150)",
            "hsl(from white 206 100% 29.4%)",
            "rgb(" * 2000,
        ):
            res = mod.sanitize_cross_model_video_prompt("claude", f"Use {comment_or_rel}", brand="chaos-cut")
            self.assertFalse(res["ok"], comment_or_rel[:40])
            self.assertEqual(res["code"], "CALIBER_DUO_HEX_FORBIDDEN_ON_CHAOS", comment_or_rel[:40])

        ok_comment = mod.sanitize_cross_model_video_prompt("claude", "Use rgb(0/*x*/, 85, 151)", brand="chaos-cut")
        self.assertTrue(ok_comment["ok"])

        gen = mod._iter_color_func_calls("rgb(" * 2000)
        first = next(gen)
        self.assertEqual(first[1], "")
        self.assertFalse(first[2])
        self.assertTrue(first[3])

    def test_blocks_hb5_em_dash(self):
        res = mod.sanitize_cross_model_video_prompt("muse", "Cut fast \u2014 keep hook")
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], "HB5_EM_DASH_FORBIDDEN")
        res_brand = mod.sanitize_cross_model_video_prompt("muse", "Cut fast", brand="chaos\u2014cut")
        self.assertFalse(res_brand["ok"])
        self.assertEqual(res_brand["code"], "HB5_EM_DASH_FORBIDDEN")

    def test_watermark_and_static_pan_guard(self):
        res = mod.check_watermark_row_ingest([
            {"clip_id": "c1", "has_third_party_watermark": True},
            {"clip_id": "c2", "is_static_pan_filler": True},
            {"clip_id": "c3", "notes": "real gameplay cut"},
            {"clip_id": "c4", "notes": "has tiktok   \n\t watermark overlay"},
            {"clip_id": "c5", "notes": "GETTY\r\n  IMAGES stock"},
            {"clip_id": "c6", "has_third_party_watermark": False, "is_static_pan_filler": False},
            {"clip_id": "c7", "has_third_party_watermark": None, "is_static_pan_filler": None},
        ])
        self.assertEqual(res["accepted"], ["c3", "c6", "c7"])
        self.assertEqual([r["clip_id"] for r in res["rejected"]], ["c1", "c2", "c4", "c5"])
        self.assertEqual(res["rejected"][2]["reason"], "THIRD_PARTY_WATERMARK_REJECTED")
        self.assertEqual(res["rejected"][3]["reason"], "THIRD_PARTY_WATERMARK_REJECTED")

        for bad_val in ("false", "true", "", 0, 1, []):
            rw = mod.check_watermark_row_ingest([{"clip_id": "w", "has_third_party_watermark": bad_val}])
            self.assertFalse(rw["all_clean"], bad_val)
            self.assertEqual(rw["rejected"], [{"clip_id": "w", "reason": "INVALID_WATERMARK_FLAG"}], bad_val)
            rp = mod.check_watermark_row_ingest([{"clip_id": "p", "is_static_pan_filler": bad_val}])
            self.assertFalse(rp["all_clean"], bad_val)
            self.assertEqual(rp["rejected"], [{"clip_id": "p", "reason": "INVALID_STATIC_PAN_FLAG"}], bad_val)

    def test_honest_delivery_stamp_valid_and_invalid(self):
        self.assertEqual(mod.TARGET_LUFS_TOL, float(mod.house_standards.get("qa_thresholds.loudness_tol_lu")))
        ok = mod.build_honest_delivery_stamp(
            render_backend="CLOUD_VM_CPU_FAILOVER", measured_lufs=-14.2, measured_dbtp=-1.8, dereverb_applied=True
        )
        self.assertTrue(ok["honest_delivery_verified"])
        self.assertIs(ok["dereverb_applied"], True)
        edge_ok = mod.build_honest_delivery_stamp(
            render_backend="WORKSTATION_NATIVE_GPU",
            measured_lufs=mod.TARGET_LUFS - mod.TARGET_LUFS_TOL,
            measured_dbtp=mod.TARGET_DBTP,
            dereverb_applied="false",  # type: ignore[arg-type]
        )
        self.assertTrue(edge_ok["honest_delivery_verified"])
        self.assertIs(edge_ok["dereverb_applied"], False)
        for non_true in (False, 1, "true", None):
            st = mod.build_honest_delivery_stamp(
                render_backend="WORKSTATION_NATIVE_GPU",
                measured_lufs=mod.TARGET_LUFS,
                measured_dbtp=mod.TARGET_DBTP,
                dereverb_applied=non_true,  # type: ignore[arg-type]
            )
            self.assertIs(st["dereverb_applied"], False)
        edge_bad = mod.build_honest_delivery_stamp(
            render_backend="WORKSTATION_NATIVE_GPU",
            measured_lufs=mod.TARGET_LUFS - mod.TARGET_LUFS_TOL - 0.01,
            measured_dbtp=mod.TARGET_DBTP,
            dereverb_applied=True,
        )
        self.assertFalse(edge_bad["honest_delivery_verified"])
        bad = mod.build_honest_delivery_stamp(
            render_backend="WORKSTATION_NATIVE_GPU", measured_lufs=-10.0, measured_dbtp=-0.2, dereverb_applied=False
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
                render_backend="WORKSTATION_NATIVE_GPU", measured_lufs=lufs, measured_dbtp=dbtp, dereverb_applied=True  # type: ignore[arg-type]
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
