# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ChaosCut SkillEvaluator gate (SKE-CUT-E1)."""
from __future__ import annotations

import math
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import skill_evaluator_cut_gate as gate  # noqa: E402


class SkillEvaluatorCutGateTest(unittest.TestCase):
    def test_nested_and_zip_overflow(self) -> None:
        paths = ["skills/SKILL.md", "skills/sub/SKILL.md"] + [f"f/{i}.py" for i in range(90)]
        res = gate.detect_nested_and_zip_overflow(paths)
        self.assertEqual(res["nested_collisions"], ["skills/SKILL.md"])
        self.assertTrue(res["zip_overflow"])

    def test_root_skill_md_nested_collision_detected(self) -> None:
        paths = ["SKILL.md", "skills/video-qa-gate/SKILL.md", "docs/MY_SKILL.md"]
        res = gate.audit_studio_skill_layout(paths)
        self.assertEqual(res["skill_md_count"], 2)
        self.assertEqual(res["nested_collisions"], ["SKILL.md"])
        self.assertFalse(res["zip_overflow"])
        for tricky in (
            ["skills//SKILL.md", "skills/sub/SKILL.md"],
            ["skills/./SKILL.md", "skills/sub/SKILL.md"],
            ["skills/foo/../SKILL.md", "skills/sub/SKILL.md"],
        ):
            r = gate.detect_nested_and_zip_overflow(tricky)
            self.assertEqual(r["nested_collisions"], ["skills/SKILL.md"], tricky)
        with self.assertRaises(ValueError):
            gate.detect_nested_and_zip_overflow("SKILL.md")  # type: ignore[arg-type]
        for zip_slip in (
            ["../SKILL.md", "skills/a/SKILL.md"],
            ["skills/../../SKILL.md", "skills/a/SKILL.md"],
            ["skills/a\x00/SKILL.md"],
        ):
            with self.assertRaises(ValueError):
                gate.detect_nested_and_zip_overflow(zip_slip)

    def test_partition_74_skills_into_copilot_bundles(self) -> None:
        skills = [f"skill-{i:02d}" for i in range(74)]
        bundles = gate.partition_copilot_bundles(skills)
        self.assertEqual([len(b) for b in bundles], [32, 32, 10])
        self.assertEqual(gate.partition_copilot_domain_packs(skills), bundles)
        with self.assertRaises(ValueError):
            gate.partition_copilot_bundles(skills, max_per_bundle=0)
        with self.assertRaises(ValueError):
            gate.partition_copilot_bundles("skill-01")  # type: ignore[arg-type]

    def test_ref_size_limits(self) -> None:
        self.assertEqual(gate.check_ref_size_limits("ok-2000", "x\n" * 2000), [])
        big = ("line\n" * 2005) + ("x" * 66000)
        issues = gate.check_ref_size_limits("huge-ref", big)
        self.assertEqual(len(issues), 3)
        self.assertEqual(gate.detect_ref_budget_truncation("huge-ref", big), issues)

    def test_shared_fourgram_duplication(self) -> None:
        a = "pixel sprite pack manifest header footer lock"
        b = "pixel sprite pack manifest header footer variant"
        self.assertGreaterEqual(gate.shared_fourgram_count(a, b), 3)

    def test_studio_bdi_and_audio_rules(self) -> None:
        bad = gate.validate_studio_rules(
            caption_text="شوف Selenium هنا",
            lufs=gate.LUFS_TARGET - 2.5,
            dbtp=gate.TP_MAX + 1.0,
            palette_hex=["#" + bytes((0x00, 0x55, 0x96)).hex().upper()],
            lang="arz",
        )
        self.assertEqual(len(bad), 4)
        partial_bdi = gate.audit_bilingual_and_loudness_contract(
            caption_text='شوف <bdi dir="ltr">Selenium</bdi> مع Docker',
            lufs=gate.LUFS_TARGET,
            dbtp=gate.TP_MAX,
            palette_hex=["#0F172A"],
            lang="arz",
        )
        self.assertEqual(partial_bdi, ["MISSING_BDI_LTR_ISOLATION"])
        nan_audio = gate.validate_studio_rules(
            caption_text='شوف <bdi dir="ltr">Selenium</bdi>',
            lufs=math.nan,
            dbtp=math.inf,
            palette_hex=["#0F172A"],
            lang="arz",
        )
        self.assertEqual(len(nan_audio), 2)
        huge_audio = gate.validate_studio_rules(
            caption_text='شوف <bdi dir="ltr">Selenium</bdi>',
            lufs=10**400,
            dbtp=gate.TP_MAX,
            palette_hex=["#0F172A"],
            lang="arz",
        )
        self.assertEqual(len(huge_audio), 1)
        for bad_blue in (
            ["#" + bytes((0x00, 0x55, 0x96)).hex().upper() + "FF"],
            [bytes((0x00, 0x55, 0x96)).hex()],
        ):
            errs = gate.validate_studio_rules(
                caption_text='شوف <bdi dir="ltr">Selenium</bdi>',
                lufs=gate.LUFS_TARGET,
                dbtp=gate.TP_MAX,
                palette_hex=bad_blue,
                lang="arz-EG",
            )
            self.assertEqual(errs, ["LEGACY_BLUE_FORBIDDEN"], bad_blue)
        for bad_bdi_cap, lang_tag in (
            ('شوف <bdi dir="ltr">Selenium و Docker', "arz"),
            ('شوف <bdi dir="ltr"><bdi dir="rtl">Selenium</bdi></bdi>', "arz"),
            ('شوف <bdi dir="ltr"><bdi>Selenium</bdi></bdi>', "arz"),
            ('شوف <bdi dir="ltr"><span dir="rtl">Selenium</span></bdi>', "arz"),
            ('شوف <bdi dir="rtl" dir="ltr">Selenium</bdi>', "arz"),
            ('شوف Selenium هنا', "arz_EG"),
            ('شوف Selenium هنا', "arz-EG"),
            ('شوف </bdi><bdi dir="ltr">Selenium</bdi>', "arz"),
        ):
            self.assertEqual(
                gate.validate_studio_rules(
                    caption_text=bad_bdi_cap,
                    lufs=gate.LUFS_TARGET,
                    dbtp=gate.TP_MAX,
                    palette_hex=["#0F172A"],
                    lang=lang_tag,
                ),
                ["MISSING_BDI_LTR_ISOLATION"],
                (bad_bdi_cap, lang_tag),
            )
        with self.assertRaises(ValueError):
            gate.validate_studio_rules(
                caption_text=None,  # type: ignore[arg-type]
                lufs=gate.LUFS_TARGET,
                dbtp=gate.TP_MAX,
                palette_hex=["#0F172A"],
                lang="arz",
            )
        with self.assertRaises(ValueError):
            gate.validate_studio_rules(
                caption_text="شوف",
                lufs=gate.LUFS_TARGET,
                dbtp=gate.TP_MAX,
                palette_hex="#0F172A",  # type: ignore[arg-type]
                lang="arz",
            )

    def test_studio_rules_pass(self) -> None:
        for ok_cap in (
            'شوف <bdi dir="ltr">Selenium</bdi> هنا',
            '<span class="hl">شوف <bdi class="t" dir=\'ltr\'>Selenium</bdi></span>',
        ):
            ok = gate.validate_studio_rules(
                caption_text=ok_cap,
                lufs=gate.LUFS_TARGET,
                dbtp=gate.TP_MAX,
                palette_hex=["#0F172A", "#3C8527", "#4ADE32"],
                lang="ARZ",
            )
            self.assertEqual(ok, [], ok_cap)


if __name__ == "__main__":
    unittest.main()
