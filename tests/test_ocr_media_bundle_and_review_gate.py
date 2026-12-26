#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ocr_media_bundle_and_review_gate.py (OCR-CUT-E1)."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from ocr_media_bundle_and_review_gate import (  # noqa: E402
    MediaReviewFile,
    bundle_media_files,
    run_formula_v93_static_and_falsified_review,
    scan_cold_start_episode_dir,
)


class OcrMediaBundleAndReviewGateTests(unittest.TestCase):
    def test_coupled_episode_files_bundle_composition_schema_captions_and_dsp(self) -> None:
        files = [
            MediaReviewFile("episodes/ep09/ShortComp.tsx", "export const ShortComp = () => null;", 80),
            MediaReviewFile("episodes/ep09/ShortComp.schema.ts", "export const Schema = {};", 60),
            MediaReviewFile("episodes/ep09/captions.ar.json", "[]", 50),
            MediaReviewFile("episodes/ep09/audio_dsp.py", "pass", 70),
        ]
        bundles = bundle_media_files(files)
        self.assertEqual(len(bundles), 1)
        self.assertEqual(len(bundles[0]["files"]), 4)

    def test_bundle_respects_max_files_and_deduplicates_paths(self) -> None:
        files = [
            MediaReviewFile("./episodes\\ep01\\A.tsx", "a", 10),
            MediaReviewFile("episodes/ep01/A.tsx", "a2", 12),
            MediaReviewFile("episodes/ep02/B.tsx", "b", 10),
            MediaReviewFile("episodes/ep03/C.tsx", "c", 10),
        ]
        single = bundle_media_files(files, max_files_per_bundle=1)
        self.assertEqual(len(single), 3)
        self.assertTrue(all(len(b["files"]) == 1 for b in single))

        res = run_formula_v93_static_and_falsified_review(files)
        self.assertEqual(res["deduplicated_collisions"], 1)
        self.assertTrue(res["coverage_complete"])

        with self.assertRaises(ValueError):
            bundle_media_files(files, max_files_per_bundle=0)
        with self.assertRaises(ValueError):
            bundle_media_files([MediaReviewFile("../escape.py", "x", 1)])
        with self.assertRaises(ValueError):
            bundle_media_files([MediaReviewFile("/etc/passwd.py", "x", 1)])

    def test_formula_v93_static_rules_catch_alimiter_yellow_halo_gan_and_remotion_drift(self) -> None:
        files = [
            MediaReviewFile(
                "shared/scripts/voice_chain.py",
                'import realesrgan\nflt = "highpass=f=80,alimiter=limit=-1.5dB"\nrim_yellow_mean = 3.4\n'
                'cmd = "ffmpeg -i in.mp4 -i clean.wav remux_dereverb -c:v libx264 out.mp4"\n'
                'flt2 = "alimiter=limit=0.84:level=0.5"\n'
                'flt3 = "alimiter=limit=0.84:level=false:level=true"\n'
                'name = "Real-ESRGAN"\n',
                12,
            ),
            MediaReviewFile(
                "compositions/HookCard.tsx",
                "// Math.random() inside comment is ignored\nexport const jitter = () => Math.random();",
                4,
            ),
        ]
        res = run_formula_v93_static_and_falsified_review(files)
        rule_ids = {v["rule_id"] for v in res["verified"]}
        self.assertIn("ALIMITER_MISSING_LEVEL_ZERO", rule_ids)
        self.assertIn("PRESENTER_YELLOW_HALO_EXCEEDED", rule_ids)
        self.assertIn("NON_COMMERCIAL_GAN_FORBIDDEN", rule_ids)
        self.assertIn("REMOTION_NONDETERMINISTIC_API", rule_ids)
        self.assertIn("DEREVERB_REMUX_REENCODE_FORBIDDEN", rule_ids)
        remotion_lines = [v["line"] for v in res["verified"] if v["rule_id"] == "REMOTION_NONDETERMINISTIC_API"]
        self.assertEqual(remotion_lines, [2])
        alimiter_lines = [v["line"] for v in res["verified"] if v["rule_id"] == "ALIMITER_MISSING_LEVEL_ZERO"]
        self.assertEqual(alimiter_lines, [2, 5, 6])
        self.assertTrue(res["coverage_complete"])

    def test_clean_formula_v93_chain_passes_with_zero_false_positives(self) -> None:
        files = [
            MediaReviewFile(
                "shared/scripts/clean_chain.py",
                '# alimiter=limit=0.84 in comment\n'
                'flt = "alimiter=limit=0.84:level=0"\n'
                'flt2 = "alimiter=limit=0.84:level=false"\n'
                'rim_yellow_mean = 1.6\n'
                'cmd = "ffmpeg -i in.mp4 -i clean.wav remux_dereverb -c:v copy out.mp4"\n'
                'argv = ["ffmpeg", "-i", "in.mp4", "remux_dereverb", "-c:v", "copy", "out.mp4"]\n',
                6,
            )
        ]
        res = run_formula_v93_static_and_falsified_review(files)
        self.assertEqual(res["verified"], [])

    def test_cold_start_scan_quarantines_symlinks_secrets_and_binary(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "Comp.tsx").write_text("export const A = 1;\n", encoding="utf-8")
            (root / ".env.local").write_text("FLAG=1\n", encoding="utf-8")
            (root / "client_oauth.json").write_text('{"k": "v"}\n', encoding="utf-8")
            (root / "leaked.py").write_text('PEM = "' + "-----BEGIN " + 'RSA PRIVATE KEY-----"\n', encoding="utf-8")
            (root / "bad_utf8.ts").write_bytes(b"\xff\xfe\x00\x01")
            outside = root / "outside.txt"
            outside.write_text("x", encoding="utf-8")
            (root / "link.py").symlink_to(outside)
            outside_dir = root.parent / f"{root.name}_ext_dir"
            outside_dir.mkdir()
            try:
                (outside_dir / "secret.py").write_text("x = 1\n", encoding="utf-8")
                (root / "symdir").symlink_to(outside_dir)

                scan = scan_cold_start_episode_dir(root)
                self.assertEqual(scan["status"], "READY")
                self.assertEqual([f.path for f in scan["files"]], ["Comp.tsx"])
                reasons = {row["path"]: row["reason"] for row in scan["coverage_ledger"]}
                self.assertEqual(reasons[".env.local"], "secret_exclude")
                self.assertEqual(reasons["client_oauth.json"], "secret_exclude")
                self.assertEqual(reasons["leaked.py"], "secret_content_exclude")
                self.assertEqual(reasons["bad_utf8.ts"], "binary_or_non_utf8")
                self.assertEqual(reasons["link.py"], "symlink_or_special_file")
                self.assertEqual(reasons["symdir"], "symlink_or_special_file")

                sym_root = root / "symdir"
                with self.assertRaises(PermissionError):
                    scan_cold_start_episode_dir(sym_root)
            finally:
                for child in outside_dir.iterdir():
                    child.unlink()
                outside_dir.rmdir()

    def test_cold_start_scan_enforces_max_file_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "big.py").write_text("x = 1\n" * 50, encoding="utf-8")
            scan = scan_cold_start_episode_dir(root, max_file_bytes=32)
            self.assertEqual(scan["status"], "NO_REVIEWABLE_FILES")
            self.assertEqual(scan["coverage_ledger"][0]["reason"], "file_too_large")

    def test_diff_only_falsifier_relocates_closest_hunk_and_drops_bad_candidates(self) -> None:
        files = [MediaReviewFile("episodes/ep1/Comp.tsx", "const fps = 30;\n", 5)]
        hunks = {
            "./episodes/ep1/Comp.tsx": {
                10: "const holdFrames = Math.round(0.20 * fps);",
                18: "const holdFrames = Math.round(0.20 * fps);",
            }
        }
        cands = [
            {"path": "episodes\\ep1\\Comp.tsx", "line": 15, "existing_code": "0.20 * fps", "rule_id": "HOLD-SHORT"},
            {"path": "episodes/ep1/Comp.tsx", "line": 18, "existing_code": "missingSymbol()", "rule_id": "GHOST"},
            {"path": "../escape.tsx", "line": 1, "existing_code": "x", "rule_id": "TRAVERSAL"},
            {"path": "episodes/ep1/Comp.tsx", "line": True, "existing_code": "0.20 * fps", "rule_id": "BOOL-LINE"},
        ]
        out = run_formula_v93_static_and_falsified_review(files, diff_hunks_by_path=hunks, llm_candidates=cands)
        self.assertEqual(len(out["verified"]), 1)
        self.assertEqual(out["verified"][0]["line"], 18)
        self.assertEqual(len(out["falsified"]), 3)

    def test_empty_file_list_returns_no_reviewable_files(self) -> None:
        out = run_formula_v93_static_and_falsified_review([])
        self.assertEqual(out["status"], "NO_REVIEWABLE_FILES")


if __name__ == "__main__":
    unittest.main()
