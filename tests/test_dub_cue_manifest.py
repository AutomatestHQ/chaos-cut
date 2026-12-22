"""CPU-only unit tests for shared/scripts/english_dub_chain/cue_manifest.py."""
from __future__ import annotations

import copy
import importlib.util
import math
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "shared/scripts/english_dub_chain/cue_manifest.py"
SPEC = importlib.util.spec_from_file_location("cue_manifest_under_test", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
cm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cm)


class CueManifestValidationTest(unittest.TestCase):
    def _sample_manifest(self) -> dict:
        return cm.build_manifest(
            [
                {
                    "cue_id": "c01",
                    "start_s": 0.0,
                    "end_s": 2.4,
                    "source_text": "Hello world",
                    "translation": "Ahlan ya shabab",
                    "speaker": "spk_a",
                    "gain_db": -1.5,
                    "speed": 1.0,
                    "direction": "warm opener",
                    "instruct": "steady pace",
                    "effect_preset": "studio_clean",
                    "voice_override": "mohab_en_v1",
                },
                {
                    "cue_id": "c02",
                    "start_s": 2.6,
                    "end_s": 5.0,
                    "source_text": "Second line",
                    "translation": "Tani gomla",
                    "speaker": "spk_b",
                },
            ],
            metadata={"episode": "ep01"},
        )

    def test_build_and_validate_defaults(self) -> None:
        manifest = self._sample_manifest()
        self.assertEqual(manifest["schema_version"], cm.SCHEMA_VERSION)
        self.assertEqual(manifest["metadata"], {"episode": "ep01"})
        c2 = manifest["cues"][1]
        self.assertEqual(set(c2.keys()), set(cm.CUE_FIELDS))
        self.assertEqual(c2["gain_db"], 0.0)
        self.assertEqual(c2["speed"], 1.0)
        self.assertEqual(c2["direction"], "")
        self.assertEqual(c2["instruct"], "")
        self.assertIsNone(c2["effect_preset"])
        self.assertIsNone(c2["voice_override"])
        self.assertEqual(cm.validate_manifest(manifest), manifest)

    def test_rejects_duplicate_cue_ids(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate cue_id"):
            cm.build_manifest(
                [
                    {"cue_id": "dup", "start_s": 0.0, "end_s": 1.0},
                    {"cue_id": "dup", "start_s": 1.5, "end_s": 2.5},
                ]
            )

    def test_rejects_blank_cue_id(self) -> None:
        for bad_id in ("", "   "):
            with self.subTest(cue_id=bad_id):
                with self.assertRaises(ValueError):
                    cm.build_cue(bad_id, 0.0, 1.0)

    def test_rejects_negative_duration_and_negative_start(self) -> None:
        with self.assertRaisesRegex(ValueError, "negative duration"):
            cm.build_cue("c_neg", 3.0, 1.0)
        with self.assertRaisesRegex(ValueError, "start_s"):
            cm.build_cue("c_neg_start", -0.1, 1.0)

    def test_rejects_bad_speed_and_non_finite_gain(self) -> None:
        for bad_speed in (0.0, -1.0, math.nan, math.inf, -math.inf, True, "1.0"):
            with self.subTest(speed=bad_speed):
                with self.assertRaises(ValueError):
                    cm.build_cue("c_spd", 0.0, 1.0, speed=bad_speed)  # type: ignore[arg-type]
        for bad_gain in (math.nan, math.inf, -math.inf, False, "0"):
            with self.subTest(gain_db=bad_gain):
                with self.assertRaises(ValueError):
                    cm.build_cue("c_gain", 0.0, 1.0, gain_db=bad_gain)  # type: ignore[arg-type]

    def test_rejects_missing_or_unknown_fields_and_bad_version(self) -> None:
        bad_cue = cm.build_cue("c1", 0.0, 1.0)
        del bad_cue["voice_override"]
        with self.assertRaisesRegex(ValueError, "missing required fields"):
            cm.validate_cue(bad_cue)

        extra_cue = cm.build_cue("c1", 0.0, 1.0)
        extra_cue["voice_overide"] = "typo"
        with self.assertRaisesRegex(ValueError, "unknown fields"):
            cm.validate_cue(extra_cue)

        with self.assertRaisesRegex(ValueError, "schema_version"):
            cm.validate_manifest({"schema_version": True, "cues": []})


class ReanalyzeSpeakersTest(unittest.TestCase):
    def test_updates_speakers_by_max_overlap_and_preserves_all_other_fields(self) -> None:
        manifest = cm.build_manifest(
            [
                {
                    "cue_id": "c01",
                    "start_s": 0.0,
                    "end_s": 4.0,
                    "source_text": "Line one",
                    "translation": "El gomla el oula",
                    "speaker": "old_1",
                    "gain_db": 2.5,
                    "speed": 0.95,
                    "direction": "energetic",
                    "instruct": "smile lightly",
                    "effect_preset": "broadcast_tight",
                    "voice_override": "mohab_override_ref",
                },
                {
                    "cue_id": "c02",
                    "start_s": 4.0,
                    "end_s": 8.0,
                    "source_text": "Line two",
                    "translation": "El gomla el tanya",
                    "speaker": "old_2",
                    "gain_db": -0.5,
                    "speed": 1.05,
                    "direction": "calm",
                    "instruct": "pause before term",
                    "effect_preset": "room_soft",
                    "voice_override": None,
                },
                {
                    "cue_id": "c03",
                    "start_s": 10.0,
                    "end_s": 12.0,
                    "source_text": "Line three",
                    "translation": "El gomla el talta",
                    "speaker": "keep_me",
                    "gain_db": 0.0,
                    "speed": 1.0,
                    "direction": "dry",
                    "instruct": "",
                    "effect_preset": None,
                    "voice_override": "custom_guest",
                },
            ],
            metadata={"lang": "ar-EG"},
        )
        snapshot = copy.deepcopy(manifest)

        # c01 overlaps spk_b for 1.0s [0,1] and spk_a for 3.0s [1,4] -> spk_a
        # c02 overlaps spk_b for 1.5s + 1.5s = 3.0s [4,5.5]+[6.5,8] vs spk_c 1.0s [5.5,6.5] -> spk_b
        # c03 has zero overlap -> keeps keep_me
        spans = [
            {"start_s": 0.0, "end_s": 1.0, "speaker": "spk_b"},
            {"start_s": 1.0, "end_s": 4.0, "speaker": "spk_a"},
            {"start_s": 4.0, "end_s": 5.5, "speaker": "spk_b"},
            {"start_s": 5.5, "end_s": 6.5, "speaker": "spk_c"},
            {"start_s": 6.5, "end_s": 8.0, "speaker": "spk_b"},
        ]

        updated = cm.reanalyze_speakers(manifest, spans)

        # Input manifest must remain untouched (non-destructive).
        self.assertEqual(manifest, snapshot)
        self.assertEqual(updated["metadata"], {"lang": "ar-EG"})
        self.assertEqual([c["speaker"] for c in updated["cues"]], ["spk_a", "spk_b", "keep_me"])

        # Every field other than speaker is preserved 100% verbatim, including voice_override.
        for before, after in zip(snapshot["cues"], updated["cues"]):
            for key in cm.CUE_FIELDS:
                if key == "speaker":
                    continue
                self.assertEqual(after[key], before[key], f"{before['cue_id']}.{key} changed")

    def test_tie_prefers_current_speaker(self) -> None:
        manifest = cm.build_manifest(
            [{"cue_id": "t1", "start_s": 0.0, "end_s": 2.0, "speaker": "spk_keep", "voice_override": "v1"}]
        )
        spans = [
            {"start_s": 0.0, "end_s": 1.0, "speaker": "spk_other"},
            {"start_s": 1.0, "end_s": 2.0, "speaker": "spk_keep"},
        ]
        updated = cm.reanalyze_speakers(manifest, spans)
        self.assertEqual(updated["cues"][0]["speaker"], "spk_keep")
        self.assertEqual(updated["cues"][0]["voice_override"], "v1")

    def test_rejects_invalid_diarization_span(self) -> None:
        manifest = cm.build_manifest([{"cue_id": "c1", "start_s": 0.0, "end_s": 1.0}])
        with self.assertRaisesRegex(ValueError, "negative duration"):
            cm.reanalyze_speakers(manifest, [{"start_s": 2.0, "end_s": 1.0, "speaker": "spk_a"}])
        with self.assertRaises(ValueError):
            cm.reanalyze_speakers(manifest, [{"start_s": 0.0, "end_s": 1.0, "speaker": "   "}])


if __name__ == "__main__":
    unittest.main()
