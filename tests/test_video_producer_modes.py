#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for v4.0.0 3-mode router, beat/training planners, logo firewall, bidi captions, sprites & LUTs."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import struct
import sys
import tomllib
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import video_producer_ctl as ctl  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback


class TestVideoProducerModes(unittest.TestCase):
    def test_top_level_skill_has_zero_em_dashes_and_three_modes(self) -> None:
        skill_text = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("\u2014", skill_text, "SKILL.md must contain zero em-dashes")
        for mode_id in ("retro-shorts", "automatest-shorts", "automatest-training"):
            self.assertIn(mode_id, skill_text)

    def test_pyproject_version_is_calver_dynamic_major_1(self) -> None:
        pyp = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertNotIn("version", pyp["project"])
        self.assertEqual(pyp["project"]["dynamic"], ["version"])
        self.assertEqual(
            pyp["tool"]["setuptools"]["dynamic"]["version"]["attr"],
            "chaos_cut.version_resolver.BUILD_VERSION",
        )

    def test_list_modes_returns_all_three_modular_modes(self) -> None:
        res = ctl.list_modes()
        self.assertRegex(res["version"], r"^1\.\d{8}\.\d+$|^1\.0\.0$")
        self.assertEqual(res["modeCount"], 3)
        by_id = {m["modeId"]: m for m in res["modes"]}
        self.assertEqual(by_id["retro-shorts"]["width"], 1080)
        self.assertEqual(by_id["automatest-shorts"]["companionSprite"], "pixel-companion")
        self.assertEqual(by_id["automatest-training"]["width"], 1920)
        self.assertIsNone(by_id["automatest-training"]["companionSprite"])

    def test_compose_music_prompt_zen_archetypes_and_omg_and_training(self) -> None:
        p_flake = ctl.compose_music_prompt("automatest-shorts", script_text="ازاي تعالج flaky tests وأكبر غلطة")
        self.assertEqual(p_flake["archetype"], "zero-flake-sanctuary")
        self.assertEqual(p_flake["audioBus"]["vocalPocketNotch"]["freqHz"], 2400)

        p_ai = ctl.compose_music_prompt("automatest-shorts", script_text="بناء autonomous AI agent للتست")
        self.assertEqual(p_ai["archetype"], "neural-breath")

        p_pipe = ctl.compose_music_prompt("automatest-shorts", script_text="تصميم CI/CD pipeline مع docker grid")
        self.assertEqual(p_pipe["archetype"], "crystalline-pipeline")

        p_arch = ctl.compose_music_prompt("automatest-shorts", script_text="رحلة senior SDET mindset")
        self.assertEqual(p_arch["archetype"], "architects-horizon")

        p_omg = ctl.compose_music_prompt("retro-shorts", game_title="Hollow Knight")
        self.assertIn("Hollow Knight", p_omg["prompt"])

        p_trn = ctl.compose_music_prompt("automatest-training")
        self.assertEqual(p_trn["codingFloorDbfs"], -60.0)

    def test_plan_beats_routes_100_stress_vs_50_50_technical_and_dwell_floor(self) -> None:
        beats = [
            {"text": "أكبر غلطة بتدمر الإختبارات!", "durationSec": 3.1},
            {"text": "لازم تبني clean locator architecture جوه CI/CD pipeline مع Selenium", "durationSec": 1.8, "callout": "CLEAN ARCHITECTURE", "logos": ["Selenium"]},
            {"text": "وافتكر دايمًا الجودة مسؤولية مهندس", "durationSec": 3.0},
        ]
        code, plan = ctl.plan_beats(beats, mode="automatest-shorts")
        self.assertEqual(code, 0)
        self.assertEqual(plan["beats"][0]["framing"], "full_speaker_100")
        self.assertEqual(plan["beats"][1]["framing"], "half_and_half_50_50")
        self.assertEqual(plan["beats"][1]["geometry"]["dividerBarY"], [956, 964])
        self.assertGreaterEqual(plan["beats"][1]["durationFrames"], 75)
        self.assertEqual(plan["beats"][1]["approvedLogos"], ["Selenium"])
        self.assertEqual(plan["beats"][2]["framing"], "full_speaker_100")

    def test_audit_logos_blocks_unmentioned_tools_and_episode_numbers(self) -> None:
        code_bad, rep_bad = ctl.audit_logos("النهارده هنشرح test architecture", ["Playwright", "Docker"])
        self.assertEqual(code_bad, 2)
        self.assertEqual(len(rep_bad["blockedLogos"]), 2)

        code_console, rep_console = ctl.audit_logos("حكاية لعبة Bloodborne في عالم مظلم", ["PlayStation", "ESRB"])
        self.assertEqual(code_console, 2)
        self.assertFalse(rep_console["ok"])

        code_num, rep_num = ctl.audit_logos("قصة ماريو", [], title_or_badge="OMG // GAME STORY #04")
        self.assertEqual(code_num, 2)
        self.assertTrue(rep_num["episodeNumberingViolation"])

        code_ok, rep_ok = ctl.audit_logos("تشغيل Selenium مع Docker جوه المشروع", ["Selenium", "Docker"], title_or_badge="OMG // GAME STORY")
        self.assertEqual(code_ok, 0)
        self.assertTrue(rep_ok["ok"])

    def test_validate_bidi_enforces_single_span_bdi_spaces_and_arabic_start(self) -> None:
        formatted = ctl.format_single_span_bdi("أهم خطوة في الـ CI/CD pipeline السليم", mode="automatest-shorts")
        code, rep = ctl.validate_bidi(formatted)
        self.assertEqual(code, 0, rep)
        self.assertEqual(rep["maxBaselineDeltaPx"], 0)

        bad_unisolated = "<span>أهم خطوة في الـ pipeline السليم</span>"
        self.assertEqual(ctl.validate_bidi(bad_unisolated)[0], 2)

        bad_multi = '<div><span>أهم</span><bdi dir="ltr">CI/CD</bdi></div>'
        self.assertEqual(ctl.validate_bidi(bad_multi)[0], 2)

        bad_leading_latin = '<span><bdi dir="ltr">Selenium</bdi> هو أداة ممتازة</span>'
        self.assertEqual(ctl.validate_bidi(bad_leading_latin)[0], 2)

    def test_plan_training_4_states_zero_pip_overlap_and_token_colors(self) -> None:
        segments = [
            {"kind": "intro", "text": "أهلًا بيكم في شرح Parallel Execution في الكورس"},
            {"kind": "architecture", "text": "معمارية الـ Test Isolation السليمة"},
            {"kind": "live_code", "text": "هنشغل mvn test على @Test باستخدام ThreadLocal و WebDriver جوه pom.xml", "bottomRightBusy": False},
            {"kind": "live_run", "text": "مراجعة نتائج التيرمينال تحت على اليمين", "bottomRightBusy": True},
            {"kind": "compare", "text": "مقارنة الـ Explicit Wait ضد الكود الهش"},
        ]
        code, plan = ctl.plan_training(chapter=3, topic="ThreadLocal WebDriver", segments=segments)
        self.assertEqual(code, 0)
        self.assertFalse(plan["pixelSpritesAllowed"])
        self.assertEqual(plan["topLiveScopeHud"]["chapterLabel"], "CHAPTER 03")
        self.assertEqual(len(plan["topLiveScopeHud"]["steps"]), 5)

        states = [s["state"] for s in plan["segments"]]
        self.assertEqual(
            states,
            [
                "studio_keynote",
                "guided_scope_stage",
                "fullscreen_live_code_run",
                "fullscreen_live_code_run",
                "split_compare_clinic",
            ],
        )
        self.assertEqual(plan["segments"][1]["miniPresenterMode"], "standard_396x248")
        self.assertEqual(plan["segments"][1]["subtitlePipOverlapPx"], 0)
        self.assertEqual(plan["segments"][2]["miniPresenterMode"], "compact_320x200")
        self.assertIn("#8CC8FF", plan["segments"][2]["subtitleSingleSpanHtml"])
        self.assertEqual(plan["segments"][3]["miniPresenterMode"], "hidden")
        self.assertIsNone(plan["segments"][3]["miniPresenterBox"])
        self.assertEqual(plan["segments"][4]["compareClinicColors"]["antiPatternBg"], "#F7E6E6")
        self.assertEqual(plan["segments"][4]["compareClinicColors"]["cleanPatternBg"], "#00335C")

    def test_compile_sprite_spec_pixel_companion_pixel_companion_and_training_rejection(self) -> None:
        robo = ctl.compile_sprite_spec("automatest-shorts")
        self.assertEqual(robo["characterId"], "pixel-companion")
        self.assertEqual(robo["visorHex"], "#FFB547")
        self.assertEqual(robo["chassisPrimaryHex"], "#0060A8")
        self.assertEqual(len(robo["states"]), 6)

        presenter = ctl.compile_sprite_spec("retro-shorts")
        self.assertEqual(presenter["characterId"], "pixel_companion")
        self.assertEqual(len(presenter["states"]), 6)

        with self.assertRaises(ValueError):
            ctl.compile_sprite_spec("automatest-training")

    def test_hald_lut_exists_and_crafting_app_templates_are_gone(self) -> None:
        hald = REPO_ROOT / "shared" / "luts" / "identity_hald_8.png"
        data = hald.read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", data[16:24])
        self.assertEqual((w, h), (512, 512))

        # owner decision 2026-12-11: the ArtCraft Crafting Apps are removed, so no .ectemplate files remain
        self.assertEqual(list((REPO_ROOT / "shared").rglob("*.ectemplate")), [])

    def test_pyproject_optional_deps_and_cpu_ci_workflow(self) -> None:
        pyp = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        opt = pyp["project"]["optional-dependencies"]
        for extra in ("test", "media"):
            self.assertIn(extra, opt)
            joined = " ".join(opt[extra])
            for pkg in ("scipy", "opencv-python-headless", "pillow"):
                self.assertIn(pkg, joined, msg=f"{extra} missing {pkg}")

        ci = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("MEDIA_TEST_REGEX", ci)
        self.assertIn("cpu-tests-fast:", ci)
        self.assertIn("python3 -m unittest $mods -v", ci)
        self.assertIn("bash -n shared/scripts/*.sh", ci)

    def test_bidi_boundary_logos_config_validation_and_cli_errors(self) -> None:
        formatted = ctl.format_single_span_bdi("تشغيل driver.get() مع C# داخل IDE", mode="automatest-training")
        code, rep = ctl.validate_bidi(formatted)
        self.assertEqual(code, 0, rep)
        self.assertIn(">driver.get()</bdi>", formatted)
        self.assertIn(">C#</bdi>", formatted)

        for bad_html in (
            "<span>أول</span><span>ثاني</span>",
            '<span>نص <bdi dir="ltr">CI</bdi> زيادة</bdi></span>',
            "<span>   </span>",
        ):
            b_code, _ = ctl.validate_bidi(bad_html)
            self.assertEqual(b_code, 2, msg=bad_html)

        self.assertEqual(ctl.audit_logos("السيستيم شغال تمام", ["Steam"])[0], 2)
        self.assertEqual(ctl.audit_logos("لعبة على بلايستيشن", ["PS5"])[0], 0)

        ep_cfg = json.loads((overlay_path("episodes/control-oldest-house/data/episode_config.json")).read_text(encoding="utf-8"))
        ok_code, ok_rep = ctl.validate_production_config(ep_cfg, repo_root=REPO_ROOT)
        self.assertEqual(ok_code, 0, msg=ok_rep)

        bad_knee = json.loads(json.dumps(ep_cfg))
        bad_knee["relightConfig"]["glassesSpecularKneeLuma"] = 0.85
        self.assertEqual(ctl.validate_production_config(bad_knee, repo_root=REPO_ROOT)[0], 2)

        bad_num = json.loads(json.dumps(ep_cfg))
        bad_num["seriesBadge"] = "OMG // GAME STORY #04"
        self.assertEqual(ctl.validate_production_config(bad_num, repo_root=REPO_ROOT)[0], 2)

        bad_logo = json.loads(json.dumps(ep_cfg))
        bad_logo["logoPolicy"]["allowedLogos"] = ["Steam Logo"]
        self.assertEqual(ctl.validate_production_config(bad_logo, repo_root=REPO_ROOT)[0], 2)

        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            with self.assertRaises(SystemExit) as cm:
                ctl.main(["--version"])
        self.assertEqual(cm.exception.code, 0)

        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            rc = ctl.main(["plan-beats", "--beats-json", "{invalid-json"])
        self.assertEqual(rc, 2)
        self.assertEqual(json.loads(err_buf.getvalue())["errorType"], "JSONDecodeError")


if __name__ == "__main__":
    unittest.main()
