# SPDX-License-Identifier: Apache-2.0
"""Unit tests for bilingual EN + Egyptian-AR 3D GLB digital twin rig."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import struct
import sys
import unittest

MOD_PATH = pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts" / "bls_glb_digital_twin_rig.py"
SPEC = importlib.util.spec_from_file_location("bls_glb_digital_twin_rig", MOD_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)


class BlsGlbDigitalTwinRigTests(unittest.TestCase):
    def test_banned_packages_and_occlusion_rejected(self) -> None:
        MOD.assert_clean_twin_dependencies(["mediapipe", "ditto"])
        with self.assertRaises(PermissionError):
            MOD.assert_clean_twin_dependencies(["MuseTalk"])
        with self.assertRaises(PermissionError):
            MOD.assert_clean_twin_dependencies(["buffalo_l"])
        with self.assertRaises(ValueError):
            MOD.assert_clean_twin_dependencies(["ditto"], hand_occludes_mouth=True)

    def test_english_bilabial_coverage_enforced(self) -> None:
        track = MOD.compile_bilabial_dominant_track([MOD.TimedWord("Mohab", 0.0, 0.4), MOD.TimedWord("build", 0.4, 0.8)])
        mm_count = sum(1 for k in track if k.viseme == "Mm")
        self.assertGreaterEqual(mm_count, 3)
        self.assertTrue(all(k.yaw_deg == 0.0 for k in track))

    def test_egyptian_arabic_bilabial_and_labiodental_mapping(self) -> None:
        vis = MOD.word_to_visemes_bilingual("\u0645\u0631\u062d\u0628\u0627")
        self.assertEqual(vis.count("Mm"), 2)
        self.assertIn("Ah", vis)
        vis_fv = MOD.word_to_visemes_bilingual("\u0641\u064a\u062f\u064a\u0648")
        self.assertEqual(vis_fv[0], "Fv")
        self.assertIn("Ooh", vis_fv)

    def test_blinks_never_fire_on_open_vowels(self) -> None:
        words = [MOD.TimedWord("awesome", i * 0.3, (i + 1) * 0.3) for i in range(25)]
        track = MOD.compile_bilabial_dominant_track(words, seed=99)
        for k in track:
            if k.viseme in MOD.OPEN_VOWELS:
                self.assertEqual(k.blink, 0.0)

    def test_deterministic_track_replay(self) -> None:
        w = [MOD.TimedWord("Automatest", 0.0, 0.6)]
        self.assertEqual(MOD.compile_bilabial_dominant_track(w, seed=7), MOD.compile_bilabial_dominant_track(w, seed=7))

    def test_valid_binary_glb_v2_header_and_glasses_ior(self) -> None:
        glb = MOD.build_twin_bust_glb_bytes(glasses_ior=1.52)
        magic, ver, length = struct.unpack_from("<III", glb, 0)
        self.assertEqual(magic, 0x46546C67)
        self.assertEqual(ver, 2)
        self.assertEqual(length, len(glb))
        jlen, jtype = struct.unpack_from("<II", glb, 12)
        self.assertEqual(jtype, 0x4E4F534A)
        doc = json.loads(glb[20 : 20 + jlen].decode("utf-8"))
        self.assertEqual(doc["materials"][0]["extensions"]["KHR_materials_ior"]["ior"], 1.52)
        self.assertEqual(len(doc["meshes"][0]["extras"]["targetNames"]), 15)

    def test_invalid_ior_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MOD.build_twin_bust_glb_bytes(glasses_ior=0.9)
        with self.assertRaises(ValueError):
            MOD.build_twin_bust_glb_bytes(glasses_ior=float("nan"))

    def test_empty_word_defaults_to_rest(self) -> None:
        self.assertEqual(MOD.word_to_visemes_bilingual("   "), ["Rest"])

    def test_reversed_or_non_finite_word_timestamps_rejected(self) -> None:
        for bad_word in (
            MOD.TimedWord("backwards", 1.2, 0.8),
            MOD.TimedWord("nan_start", float("nan"), 1.0),
            MOD.TimedWord("nan_end", 0.0, float("nan")),
            MOD.TimedWord("inf_start", float("inf"), 1.0),
            MOD.TimedWord("inf_end", 0.0, float("inf")),
            MOD.TimedWord("neginf_end", 0.0, float("-inf")),
        ):
            with self.assertRaises(ValueError, msg=str(bad_word)):
                MOD.compile_bilabial_dominant_track([bad_word])
        zero_track = MOD.compile_bilabial_dominant_track([MOD.TimedWord("hi", 0.5, 0.5)])
        self.assertGreaterEqual(len(zero_track), 2)
        self.assertEqual(zero_track[-1].viseme, "Rest")


if __name__ == "__main__":
    unittest.main()
