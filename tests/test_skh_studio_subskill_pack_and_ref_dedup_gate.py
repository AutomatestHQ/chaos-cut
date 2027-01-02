#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Unit tests for skh_studio_subskill_pack_and_ref_dedup_gate (SKH-CUT-E1)."""
from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
from skh_studio_subskill_pack_and_ref_dedup_gate import (  # noqa: E402
    STUDIO_PACKS_8,
    audit_cut_corpus_hygiene,
    compute_fourgram_jaccard,
)


class SkhCutCorpusTests(unittest.TestCase):
    def test_studio_packs_reclaim_27_slots_and_enforce_dedup(self) -> None:
        j_dup = compute_fourgram_jaccard("alpha beta gamma delta epsilon", "alpha beta gamma delta epsilon")
        self.assertEqual(j_dup, 1.0)
        j_clean = compute_fourgram_jaccard(
            "See shared/contracts/pixel-companion-sprite-states.md for avatar rules.",
            "Validate brand-kit.json schema hashes and matched AR/EN font pairs.",
        )
        self.assertLess(j_clean, 0.05)

        res = audit_cut_corpus_hygiene(
            has_root_skill_md=False,
            has_video_producer_leaf=True,
            has_cloud_failover_leaf=True,
            has_dereverb_leaf=True,
            oversized_refs_bytes=[18_400, 23_900],
            sprite_jaccard=j_clean,
            brand_sample_text="Caliber v2.1 #0F172A #3C8527 #C4162A #FFFFFF",
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["studio_slots_reclaimed"], 27)
        self.assertEqual(len(STUDIO_PACKS_8), 8)

        legacy_hex = "#" + bytes((0x00, 0x55, 0x96)).hex()
        bad = audit_cut_corpus_hygiene(
            has_root_skill_md=True,
            has_video_producer_leaf=True,
            has_cloud_failover_leaf=False,
            has_dereverb_leaf=True,
            oversized_refs_bytes=[65_000],
            sprite_jaccard=0.19,
            brand_sample_text=f"legacy {legacy_hex} blue",
        )
        self.assertFalse(bad["ok"])
        self.assertEqual(len(bad["failures"]), 5)

    def test_hardening_rejects_raw_str_nan_and_cf_smuggled_legacy_blue(self) -> None:
        with self.assertRaises(ValueError):
            audit_cut_corpus_hygiene(
                has_root_skill_md=False,
                has_video_producer_leaf=True,
                has_cloud_failover_leaf=True,
                has_dereverb_leaf=True,
                oversized_refs_bytes="1234",  # type: ignore[arg-type]
                sprite_jaccard=0.05,
                brand_sample_text="clean",
            )
        with self.assertRaises(ValueError):
            audit_cut_corpus_hygiene(
                has_root_skill_md=False,
                has_video_producer_leaf=True,
                has_cloud_failover_leaf=True,
                has_dereverb_leaf=True,
                oversized_refs_bytes=[1024],
                sprite_jaccard=math.nan,
                brand_sample_text="clean",
            )
        smuggled = "#" + "\u200b" + bytes((0x00, 0x55, 0x96)).hex()
        res = audit_cut_corpus_hygiene(
            has_root_skill_md=False,
            has_video_producer_leaf=True,
            has_cloud_failover_leaf=True,
            has_dereverb_leaf=True,
            oversized_refs_bytes=[1024],
            sprite_jaccard=0.05,
            brand_sample_text=smuggled,
        )
        self.assertFalse(res["ok"])
        self.assertIn("CUT_LEGACY_BLUE_TOKEN", res["failures"])

        spaced = "#" + " ".join(bytes((0x00, 0x55, 0x96)).hex()[i : i + 2] for i in (0, 2, 4))
        res_spaced = audit_cut_corpus_hygiene(
            has_root_skill_md=False,
            has_video_producer_leaf=True,
            has_cloud_failover_leaf=True,
            has_dereverb_leaf=True,
            oversized_refs_bytes=[1024],
            sprite_jaccard=0.05,
            brand_sample_text=spaced,
        )
        self.assertFalse(res_spaced["ok"])
        self.assertIn("CUT_LEGACY_BLUE_TOKEN", res_spaced["failures"])

    def test_upstreams_new_studio_skills_exist(self) -> None:
        for slug in ("cloud-failover-av-remaster", "presenter-dereverb-shift-right"):
            skill_md = REPO_ROOT / "skills" / slug / "SKILL.md"
            self.assertTrue(skill_md.is_file(), f"Missing {skill_md}")
            text = skill_md.read_text(encoding="utf-8")
            self.assertIn(f"name: {slug}", text)
            self.assertNotIn("\u2014", text)


if __name__ == "__main__":
    unittest.main()
