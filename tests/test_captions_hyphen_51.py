#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Review-fix tests for Issue #51: touch-gated opt-in hyphen merge and ASR/display reconciliation."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/transcription/scripts"))

import house_standards  # noqa: E402
import normalize_words as nw  # noqa: E402


def _temp_dir() -> tempfile.TemporaryDirectory:
    scratch = REPO_ROOT.parent / "scratch-S1c"
    return tempfile.TemporaryDirectory(dir=scratch if scratch.is_dir() else None)


def _write_raw(path: Path, words: list[dict], language: str = "en") -> None:
    payload = {"schemaVersion": "1.1", "timeline": "source", "language": language, "words": words}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


class TestHyphenMergeIssue51(unittest.TestCase):
    def test_house_key_exists_and_merge_hyphens_defaults_false(self) -> None:
        max_gap = house_standards.get("captions.hyphen_merge_max_gap_s")
        self.assertEqual(max_gap, 0.08)
        self.assertTrue(str(house_standards.get("captions.hyphen_merge_max_gap_note")).strip())
        skill_doc = (REPO_ROOT / "skills/word-captions-arabic-english/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("--merge-hyphens", skill_doc)
        self.assertIn("merge_hyphens=False", skill_doc)
        self.assertIn("captions.hyphen_merge_max_gap_s", skill_doc)

        raw = [
            {"word": "one", "start": 0.0, "end": 0.3, "prob": 0.9},
            {"word": "-time", "start": 0.3, "end": 0.6, "prob": 0.8},
        ]
        default_words, _ = nw.normalise(raw)
        self.assertEqual([w["word"] for w in default_words], ["one", "-time"])

        opted_in, _ = nw.normalise(raw, merge_hyphens=True)
        self.assertEqual([w["word"] for w in opted_in], ["one-time"])
        self.assertEqual((opted_in[0]["start"], opted_in[0]["end"]), (0.0, 0.6))

    def test_merge_only_when_gap_within_house_threshold(self) -> None:
        max_gap = float(house_standards.get("captions.hyphen_merge_max_gap_s"))
        at_limit = [
            {"word": "one", "start": 0.0, "end": 0.4, "prob": 0.9},
            {"word": "-time", "start": round(0.4 + max_gap, 4), "end": 0.8, "prob": 0.8},
        ]
        merged = nw.merge_hyphenated_tokens(at_limit)
        self.assertEqual([w["word"] for w in merged], ["one-time"])

        over_limit_left = [
            {"word": "one", "start": 0.0, "end": 0.4, "prob": 0.9},
            {"word": "-time", "start": round(0.4 + max_gap + 0.05, 4), "end": 0.9, "prob": 0.8},
        ]
        self.assertEqual([w["word"] for w in nw.merge_hyphenated_tokens(over_limit_left)], ["one", "-time"])

        over_limit_right = [
            {"word": "zero-", "start": 0.0, "end": 0.4, "prob": 0.9},
            {"word": "flake", "start": round(0.4 + max_gap + 0.05, 4), "end": 0.9, "prob": 0.8},
        ]
        self.assertEqual([w["word"] for w in nw.merge_hyphenated_tokens(over_limit_right)], ["zero-", "flake"])

    def test_dash_asides_and_en_em_dashes_stay_boundaries(self) -> None:
        both_paused = [
            {"word": "so", "start": 0.0, "end": 0.3, "prob": 0.9},
            {"word": "-", "start": 0.45, "end": 0.5, "prob": 0.7},
            {"word": "anyway", "start": 0.65, "end": 1.0, "prob": 0.9},
        ]
        self.assertEqual([w["word"] for w in nw.merge_hyphenated_tokens(both_paused)], ["so", "-", "anyway"])

        left_paused = [
            {"word": "so", "start": 0.0, "end": 0.3, "prob": 0.9},
            {"word": "-", "start": 0.45, "end": 0.5, "prob": 0.7},
            {"word": "anyway", "start": 0.5, "end": 0.9, "prob": 0.9},
        ]
        self.assertEqual([w["word"] for w in nw.merge_hyphenated_tokens(left_paused)], ["so", "-", "anyway"])

        right_paused = [
            {"word": "so", "start": 0.0, "end": 0.3, "prob": 0.9},
            {"word": "-", "start": 0.3, "end": 0.35, "prob": 0.7},
            {"word": "anyway", "start": 0.55, "end": 0.9, "prob": 0.9},
        ]
        self.assertEqual([w["word"] for w in nw.merge_hyphenated_tokens(right_paused)], ["so", "-", "anyway"])

        for dash in ("\u2013", "\u2014"):
            aside_paused = [
                {"word": "so", "start": 0.0, "end": 0.3, "prob": 0.9},
                {"word": dash, "start": 0.45, "end": 0.5, "prob": 0.7},
                {"word": "anyway", "start": 0.65, "end": 1.0, "prob": 0.9},
            ]
            self.assertEqual([w["word"] for w in nw.merge_hyphenated_tokens(aside_paused)], ["so", dash, "anyway"])
            aside_touching = [
                {"word": "so", "start": 0.0, "end": 0.3, "prob": 0.9},
                {"word": dash, "start": 0.3, "end": 0.35, "prob": 0.7},
                {"word": "anyway", "start": 0.35, "end": 0.8, "prob": 0.9},
            ]
            self.assertEqual([w["word"] for w in nw.merge_hyphenated_tokens(aside_touching)], ["so", dash, "anyway"])

    def test_negative_numbers_never_glued_to_previous_word(self) -> None:
        for num in ("-5", "-3.14", "-10%", "-\u0665"):
            raw = [
                {"word": "score", "start": 0.0, "end": 0.3, "prob": 0.9},
                {"word": num, "start": 0.3, "end": 0.6, "prob": 0.9},
            ]
            merged = nw.merge_hyphenated_tokens(raw)
            self.assertEqual([w["word"] for w in merged], ["score", num], num)

    def test_arabic_round_trip_unchanged(self) -> None:
        raw = [
            {"word": "أهلا", "start": 0.0, "end": 0.3, "prob": 0.95},
            {"word": "بيكم", "start": 0.3, "end": 0.6, "prob": 0.92},
            {"word": "-", "start": 0.75, "end": 0.8, "prob": 0.7},
            {"word": "النهارده", "start": 0.95, "end": 1.4, "prob": 0.9},
            {"word": "Playwright", "start": 1.4, "end": 1.9, "prob": 0.91},
        ]
        default_words, devs_default = nw.normalise(raw)
        opt_in_words, devs_opt = nw.normalise(raw, merge_hyphens=True)
        self.assertEqual(devs_default, [])
        self.assertEqual(devs_opt, [])
        self.assertEqual(
            [(w["word"], w["start"], w["end"], w["lang"]) for w in default_words],
            [("أهلا", 0.0, 0.3, "ar"), ("بيكم", 0.3, 0.6, "ar"), ("-", 0.75, 0.8, "num"), ("النهارده", 0.95, 1.4, "ar"), ("Playwright", 1.4, 1.9, "en")],
        )
        self.assertEqual(default_words, opt_in_words)

    def test_cli_merge_hyphens_is_opt_in(self) -> None:
        raw = [
            {"word": "one", "start": 0.0, "end": 0.3, "prob": 0.9},
            {"word": "-time", "start": 0.3, "end": 0.6, "prob": 0.8},
        ]
        with _temp_dir() as td:
            raw_p = Path(td) / "raw.json"
            out_default = Path(td) / "default.json"
            out_merged = Path(td) / "merged.json"
            _write_raw(raw_p, raw)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(nw.main([str(raw_p), str(out_default)]), 0)
                self.assertEqual(nw.main([str(raw_p), str(out_merged), "--merge-hyphens"]), 0)
            self.assertEqual([w["word"] for w in json.loads(out_default.read_text(encoding="utf-8"))["words"]], ["one", "-time"])
            self.assertEqual([w["word"] for w in json.loads(out_merged.read_text(encoding="utf-8"))["words"]], ["one-time"])


class TestReconciliationsValidationAndCliNB24(unittest.TestCase):
    def test_invalid_reconciliations_shape_exits_2_and_writes_nothing(self) -> None:
        raw = [{"word": "hello", "start": 0.0, "end": 0.4, "prob": 0.9}]
        with _temp_dir() as td:
            raw_p = Path(td) / "raw.json"
            _write_raw(raw_p, raw)
            for idx, bad_payload in enumerate(
                [
                    {"spoken": "hello", "display": "hi"},
                    "not-a-list",
                    42,
                    ["not-an-object"],
                ]
            ):
                rec_p = Path(td) / f"rec_{idx}.json"
                out_p = Path(td) / f"out_{idx}.json"
                ov_p = Path(td) / f"ov_{idx}.json"
                rec_p.write_text(json.dumps(bad_payload), encoding="utf-8")
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    rc = nw.main([str(raw_p), str(out_p), "--reconciliations", str(rec_p), "--display-overrides-out", str(ov_p)])
                self.assertEqual(rc, 2, bad_payload)
                self.assertFalse(out_p.exists(), bad_payload)
                self.assertFalse(ov_p.exists(), bad_payload)
                self.assertIn("reconciliations", err.getvalue())

    def test_reconciliation_matches_do_not_overlap(self) -> None:
        raw = [
            {"word": "ha", "start": 0.0, "end": 0.2, "prob": 0.9},
            {"word": "ha", "start": 0.2, "end": 0.4, "prob": 0.9},
            {"word": "ha", "start": 0.4, "end": 0.6, "prob": 0.9},
        ]
        out_words, overrides = nw.reconcile_asr_verbatim_vs_display(raw, [{"spoken": "ha ha", "display": "HAHA", "kind": "fx"}])
        self.assertEqual(len(overrides), 1)
        self.assertEqual(overrides[0]["word_indices"], [0, 1])
        self.assertEqual(out_words[0].get("display_card_text"), "HAHA")
        self.assertEqual(out_words[1].get("display_card_text"), "HAHA")
        self.assertNotIn("display_card_text", out_words[2])

        four = raw + [{"word": "ha", "start": 0.6, "end": 0.8, "prob": 0.9}]
        _, overrides2 = nw.reconcile_asr_verbatim_vs_display(four, [{"spoken": "ha ha", "display": "HAHA"}])
        self.assertEqual([ov["word_indices"] for ov in overrides2], [[0, 1], [2, 3]])

        rm_raw = [
            {"word": "Never", "start": 0.0, "end": 0.3, "prob": 0.9},
            {"word": "run", "start": 0.3, "end": 0.5, "prob": 0.9},
            {"word": "R", "start": 0.5, "end": 0.65, "prob": 0.8},
            {"word": "M", "start": 0.65, "end": 0.8, "prob": 0.8},
            {"word": "R", "start": 0.8, "end": 0.95, "prob": 0.8},
            {"word": "F", "start": 0.95, "end": 1.1, "prob": 0.8},
        ]
        rules = [
            {"spoken": "R M R F", "display": "rm -rf", "kind": "cli"},
            {"spoken": "R F", "display": "-rf", "kind": "flag"},
        ]
        words_out, ovs = nw.reconcile_asr_verbatim_vs_display(rm_raw, rules)
        self.assertEqual(len(ovs), 1)
        self.assertEqual(ovs[0]["display"], "rm -rf")
        self.assertEqual([w.get("display_card_text") for w in words_out[2:]], ["rm -rf"] * 4)

    def test_cli_reconciliations_display_overrides_and_script_keeps_spoken_form(self) -> None:
        raw = [
            {"word": "Never", "start": 0.0, "end": 0.3, "prob": 0.9},
            {"word": "run", "start": 0.3, "end": 0.5, "prob": 0.9},
            {"word": "R", "start": 0.5, "end": 0.65, "prob": 0.8},
            {"word": "M", "start": 0.65, "end": 0.8, "prob": 0.8},
            {"word": "R", "start": 0.8, "end": 0.95, "prob": 0.8},
            {"word": "F", "start": 0.95, "end": 1.1, "prob": 0.8},
        ]
        reconciliations = [{"spoken": "R M R F", "display": "rm -rf", "kind": "cli"}]
        with _temp_dir() as td:
            raw_p = Path(td) / "raw.json"
            script_p = Path(td) / "script.txt"
            rec_p = Path(td) / "reconciliations.json"
            out_p = Path(td) / "words.source.json"
            ov_p = Path(td) / "display_overrides.json"
            dev_p = Path(td) / "deviations.json"
            _write_raw(raw_p, raw)
            script_p.write_text("Never run rm -rf\n", encoding="utf-8")
            rec_p.write_text(json.dumps(reconciliations), encoding="utf-8")

            with contextlib.redirect_stdout(io.StringIO()):
                rc = nw.main(
                    [
                        str(raw_p),
                        str(out_p),
                        "--script",
                        str(script_p),
                        "--reconciliations",
                        str(rec_p),
                        "--display-overrides-out",
                        str(ov_p),
                        "--deviations-out",
                        str(dev_p),
                    ]
                )
            self.assertEqual(rc, 0)
            out_doc = json.loads(out_p.read_text(encoding="utf-8"))
            self.assertEqual([w["word"] for w in out_doc["words"]], ["Never", "run", "R", "M", "R", "F"])
            self.assertEqual([w.get("display_card_text") for w in out_doc["words"][2:]], ["rm -rf"] * 4)

            ov_doc = json.loads(ov_p.read_text(encoding="utf-8"))
            self.assertEqual(len(ov_doc["overrides"]), 1)
            self.assertEqual(ov_doc["overrides"][0]["spoken"], "R M R F")
            self.assertEqual(ov_doc["overrides"][0]["display"], "rm -rf")
            self.assertEqual(ov_doc["overrides"][0]["kind"], "cli")
            self.assertEqual(ov_doc["overrides"][0]["word_indices"], [2, 3, 4, 5])
            self.assertEqual((ov_doc["overrides"][0]["t0"], ov_doc["overrides"][0]["t1"]), (0.5, 1.1))

            dev_doc = json.loads(dev_p.read_text(encoding="utf-8"))
            self.assertEqual(len(dev_doc["deviations"]), 1)
            self.assertEqual(dev_doc["deviations"][0]["script"], "rm -rf")
            self.assertEqual(dev_doc["deviations"][0]["spoken"], "R M R F")
            self.assertEqual(dev_doc["deviations"][0]["decision"], "spoken")

            # Also verify without --reconciliations: --script with literal "rm -rf" still keeps spoken tokens.
            out_no_rec = Path(td) / "words_no_rec.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc2 = nw.main([str(raw_p), str(out_no_rec), "--script", str(script_p)])
            self.assertEqual(rc2, 0)
            self.assertEqual([w["word"] for w in json.loads(out_no_rec.read_text(encoding="utf-8"))["words"]], ["Never", "run", "R", "M", "R", "F"])


if __name__ == "__main__":
    unittest.main()
