#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from chaos_cut import voicestudio_zero_stretch_dub_and_m4b_narration as dub  # noqa: E402


class TestVoiceStudioZeroStretchDubAndNarration(unittest.TestCase):
    def test_preflight_halts_on_missing_or_unconsented_or_crosstalk_voice(self) -> None:
        reg = {
            "host_clean": dub.VoiceRegistryEntry("host_clean", "a" * 64, True, 12.0, False),
            "revoked": dub.VoiceRegistryEntry("revoked", "b" * 64, False, 10.0, False),
            "bleed": dub.VoiceRegistryEntry("bleed", "c" * 64, True, 9.0, True),
            "short_ref": dub.VoiceRegistryEntry("short_ref", "d" * 64, True, 2.2, False),
            "bad_dur": dub.VoiceRegistryEntry("bad_dur", "e" * 64, True, float("nan"), False),
            "zero_dur": dub.VoiceRegistryEntry("zero_dur", "f" * 64, True, 0.0, False),
            "bad_sha": dub.VoiceRegistryEntry("bad_sha", "not-a-sha", True, 10.0, False),
            "wrong_id": dub.VoiceRegistryEntry("other_id", "1" * 64, True, 10.0, False),
            "huge_dur": dub.VoiceRegistryEntry("huge_dur", "2" * 64, True, 10**400, False),
        }
        res = dub.preflight_dub_voice_bindings(
            [
                {"cue_id": "c1", "voice_id": "host_clean"},
                {"cue_id": "c2", "voice_id": "deleted_voice"},
                {"cue_id": "c3", "voice_id": "revoked"},
                {"cue_id": "c4", "voice_id": "bleed"},
                {"cue_id": "c5", "voice_id": "short_ref"},
                {"cue_id": "c6", "voice_id": "bad_dur"},
                {"cue_id": "c7", "voice_id": "zero_dur"},
                {"cue_id": "c8", "voice_id": "bad_sha"},
                {"cue_id": "c9", "voice_id": "wrong_id"},
                {"cue_id": "c10", "voice_id": "huge_dur"},
                {"cue_id": "c11\n", "voice_id": "host_clean"},
            ],
            reg,
        )
        self.assertFalse(res["ok"])
        self.assertEqual([h["cue_id"] for h in res["halted_cues"]], ["c2", "c3", "c4", "c6", "c7", "c8", "c9", "c10", "c11"])
        self.assertEqual([w["cue_id"] for w in res["warnings"]], ["c5"])

    def test_zero_stretch_slot_solver_maintains_atempo_1(self) -> None:
        fit = dub.solve_zero_stretch_slot_fit(
            cue_id="line_01",
            slot_start_s=2.0,
            slot_end_s=5.0,
            prev_end_s=1.2,
            candidates=[
                ("Overlong literal translation that exceeds slot budget", 3.6),
                ("Natural concise dub line", 2.9),
            ],
        )
        self.assertTrue(fit["ok"])
        self.assertEqual(fit["atempo"], 1.0)
        self.assertEqual(fit["selected_index"], 1)
        self.assertLessEqual(fit["placed_end_s"], 4.9)

        unfit = dub.solve_zero_stretch_slot_fit(
            cue_id="line_02",
            slot_start_s=5.0,
            slot_end_s=6.0,
            prev_end_s=4.95,
            candidates=[("Too long for slot", 2.0)],
        )
        self.assertFalse(unfit["ok"])
        self.assertEqual(unfit["atempo"], 1.0)
        self.assertIn("requires_shorter_rephrase", unfit["reason"])

        # Sub-100us boundary must not emit inverted interval or violate earliest_start gap
        tight = dub.solve_zero_stretch_slot_fit(
            cue_id="tight_01",
            slot_start_s=2.0,
            slot_end_s=2.10017,
            prev_end_s=1.88016,
            candidates=[("hi", 0.00001), ("huge", 10**400)],
        )
        self.assertFalse(tight["ok"])
        gap_check = dub.solve_zero_stretch_slot_fit(
            cue_id="gap_01",
            slot_start_s=2.0,
            slot_end_s=3.0,
            prev_end_s=1.88004,
            candidates=[("fits cleanly", 0.5)],
        )
        self.assertTrue(gap_check["ok"])
        self.assertGreaterEqual(gap_check["placed_start_s"], 2.00004)
        self.assertLess(gap_check["placed_start_s"], gap_check["placed_end_s"])

        with self.assertRaises(ValueError):
            dub.solve_zero_stretch_slot_fit(
                cue_id="bad", slot_start_s=5.0, slot_end_s=4.0, prev_end_s=0.0, candidates=[("x", 0.5)]
            )

    def test_dirty_line_cache_skips_tts_on_volume_and_mute_remix(self) -> None:
        cues_v1 = [
            {"cue_id": "c1", "speaker": "S1", "voice_sha256": "11" * 32, "text": "Hello", "volume_pct": 100, "muted": False},
            {"cue_id": "c2", "speaker": "S2", "voice_sha256": "22" * 32, "text": "World", "volume_pct": 100, "muted": False},
        ]
        p1 = dub.plan_incremental_dirty_line_renders(cues_v1, {})
        self.assertEqual(p1["tts_rerender_cue_ids"], ("c1", "c2"))

        cues_v2 = [
            {"cue_id": "c1", "speaker": "S1", "voice_sha256": "11" * 32, "text": "Hello", "volume_pct": 145, "muted": True},
            {"cue_id": "c2", "speaker": "S2", "voice_sha256": "22" * 32, "text": "Updated line", "volume_pct": 80, "muted": False},
        ]
        p2 = dub.plan_incremental_dirty_line_renders(cues_v2, p1["tts_hashes"])
        self.assertEqual(p2["tts_rerender_cue_ids"], ("c2",))
        self.assertEqual(p2["cached_remix_only_cue_ids"], ("c1",))

        with self.assertRaises(ValueError):
            dub.plan_incremental_dirty_line_renders([{"cue_id": "c1", "volume_pct": 250.0}], {})
        with self.assertRaises(ValueError):
            dub.plan_incremental_dirty_line_renders([{"cue_id": "c1", "volume_pct": True}], {})
        with self.assertRaises(ValueError):
            dub.plan_incremental_dirty_line_renders([{"cue_id": "c1"}, {"cue_id": "c1"}], {})

    def test_narration_strips_footnotes_page_numbers_and_clamps_speed_and_255_chapters(self) -> None:
        doc = "\n".join(
            [
                "# Intro Module",
                "Page 12 of 90",
                "[voice:host][speed:1.4] Welcome to SHAFT[1] automation\u00b2.[pause:0.5]",
                "42",
            ]
        )
        out = dub.compile_narration_chapters_and_checkpoints(
            doc,
            default_voice="default_v",
            pronunciation_map={"SHAFT": "shaft"},
            free_disk_bytes=50_000_000,
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out["chapter_count"], 1)
        self.assertEqual(out["speed_directives_clamped_to_1x"], 1)
        seg = out["chapters"][0]["segments"][0]
        self.assertEqual(seg["spoken_text"], "Welcome to shaft automation.")
        self.assertEqual(seg["atempo"], 1.0)

    def test_narration_e2e_255_chapter_cap_disk_preflight_and_non_cascading_lexicon(self) -> None:
        lines = []
        for idx in range(1, 261):
            lines.append(f"# Chapter {idx}")
            lines.append(f"Module {idx} covers API, API_V2, C++ and .NET with backslash token BS[2].")
        doc = "\n".join(lines)
        out = dub.compile_narration_chapters_and_checkpoints(
            doc,
            default_voice="host_clean",
            pronunciation_map={
                "API": "ay pee eye",
                "API_V2": "ay pee eye vee two",
                "C++": "see plus plus",
                ".NET": "dot net",
                "BS": r"b\1s",
            },
            free_disk_bytes=500_000_000,
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out["chapter_count"], 255)
        self.assertIn("(Merged Tail)", out["chapters"][-1]["title"])
        self.assertEqual(len(out["chapters"][-1]["segments"]), 6)
        first_spoken = out["chapters"][0]["segments"][0]["spoken_text"]
        self.assertIn("ay pee eye, ay pee eye vee two, see plus plus and dot net", first_spoken)
        self.assertIn(r"b\1s.", first_spoken)
        self.assertGreater(out["checkpoint_20s_count"], 1)

        # Pipe-delimiter SHA collision guard
        c_a = dub.compile_narration_chapters_and_checkpoints("b|c", default_voice="a", pronunciation_map={}, free_disk_bytes=10_000_000)
        c_b = dub.compile_narration_chapters_and_checkpoints("c", default_voice="a|b", pronunciation_map={}, free_disk_bytes=10_000_000)
        self.assertNotEqual(
            c_a["chapters"][0]["segments"][0]["segment_sha256"],
            c_b["chapters"][0]["segments"][0]["segment_sha256"],
        )

        # Empty voice directive fails closed
        with self.assertRaises(ValueError):
            dub.compile_narration_chapters_and_checkpoints(
                "[voice:] hello", default_voice="host_clean", pronunciation_map={}, free_disk_bytes=10_000_000
            )

        low_disk = dub.compile_narration_chapters_and_checkpoints(
            doc,
            default_voice="host_clean",
            pronunciation_map={},
            free_disk_bytes=1024,
        )
        self.assertFalse(low_disk["ok"])
        self.assertGreater(low_disk["required_disk_bytes"], 1024)

        with self.assertRaises(ValueError):
            dub.compile_narration_chapters_and_checkpoints(
                "[pause:nan] hello", default_voice="v1", pronunciation_map={}, free_disk_bytes=10_000_000
            )
        with self.assertRaises(ValueError):
            dub.compile_narration_chapters_and_checkpoints(
                "[speed:0] hello", default_voice="v1", pronunciation_map={}, free_disk_bytes=10_000_000
            )


if __name__ == "__main__":
    unittest.main()
