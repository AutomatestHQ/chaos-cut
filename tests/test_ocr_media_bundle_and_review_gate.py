#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ocr_media_bundle_and_review_gate.py (OCR-CUT-E1)."""
from __future__ import annotations

import os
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

        dup_winner = run_formula_v93_static_and_falsified_review(
            [
                MediaReviewFile("./episodes/ep01/A.py", "rim_yellow_mean = 5.0\n", 1),
                MediaReviewFile("episodes/ep01/A.py", "rim_yellow_mean = 1.0\n", 1),
            ]
        )
        self.assertEqual(dup_winner["deduplicated_collisions"], 1)
        self.assertEqual(dup_winner["verified"], [])

        # NFD vs NFC duplicate paths deduplicate to the latest entry.
        nfc_files = [
            MediaReviewFile("episodes/ep01/cafe\u0301.tsx", "old", 2),
            MediaReviewFile("episodes/ep01/caf\u00e9.tsx", "new", 3),
        ]
        nfc_res = run_formula_v93_static_and_falsified_review(nfc_files)
        self.assertEqual(nfc_res["deduplicated_collisions"], 1)

        with self.assertRaises(ValueError):
            bundle_media_files(files, max_files_per_bundle=0)
        with self.assertRaises(ValueError):
            bundle_media_files([MediaReviewFile("../escape.py", "x", 1)])
        with self.assertRaises(ValueError):
            bundle_media_files([MediaReviewFile("/etc/passwd.py", "x", 1)])
        with self.assertRaises(ValueError):
            bundle_media_files([MediaReviewFile("episodes/ep01/bad\nname.py", "x", 1)])

    def test_formula_v93_static_rules_catch_alimiter_yellow_halo_gan_and_remotion_drift(self) -> None:
        files = [
            MediaReviewFile(
                "shared/scripts/voice_chain.py",
                'import realesrgan\nflt = "highpass=f=80,alimiter=limit=-1.5dB"\nrim_yellow_mean = 3.4\n'
                'cmd = "ffmpeg -i in.mp4 -i clean.wav remux_dereverb -c:v libx264 out.mp4"\n'
                'flt2 = "alimiter=limit=0.84:level=0.5"\n'
                'flt3 = "alimiter=limit=0.84:level=false:level=true"\n'
                'name = "Real-ESRGAN"\n'
                'flt4 = "alimiter=limit=0.84:level=0,alimiter=limit=0.9"\n'
                'x = 1; rim_yellow_mean = 1.0; rim_yellow_mean = 4.5\n'
                'y = {"rim_yellow_mean": 3.4}\n'
                "z = {'rim_yellow_mean': 1e2}\n"
                'w = "RealESRGAN_x4plus.pth GFPGANv1.4.pth realesrgan_ncnn_vulkan codeformer_fp16"\n'
                'cmd2 = "ffmpeg -i in.mp4 -i clean.wav remux_dereverb -c:v copy -c:v libx264 out.mp4"\n'
                'cmd3 = "ffmpeg -c:v copy -i in.mp4 remux_dereverb out.mp4"\n'
                'cmd4 = "ffmpeg -i in.mp4 remux_dereverb out.mp4"  # -c:v copy\n'
                'ok_inline = 1  # rim_yellow_mean = 9.0\n'
                'cmd5 = "ffmpeg -i in.mp4 remux_dereverb -c:v libx264 out.mp4 && echo -c:v copy"\n'
                'cmd6 = "ffmpeg -i a.mp4 remux_dereverb -c:v libx264 b.mp4; ffmpeg -i in.mp4 -c:v copy out.mp4"\n'
                'cmd7 = "ffmpeg -i in.mp4 remux_dereverb -c:v libx264 -c copy out.mp4"\n'
                'cmd8 = "FFMPEG -i in.mp4 remux_dereverb out.mp4"\n'
                'inf_halo = 1; rim_yellow_mean = 1e999\n'
                "escaped_sq = 'it\\'s'  # rim_yellow_mean = 9.0\n",
                22,
            ),
            MediaReviewFile(
                "compositions/HookCard.tsx",
                "// Math.random() inside comment is ignored\n"
                "export const jitter = () => Math.random();\n"
                "export const tpl = () => `${Date.now()}`;\n"
                "export const url = () => <div>https://example.com {Math.random()}</div>;\n"
                "export const apos = () => <p>users' note {Math.random()}</p>;\n"
                "export const kw = () => { return'a/*'; Math.random(); // */\n",
                6,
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
        self.assertEqual(remotion_lines, [2, 3, 4, 5, 6])
        alimiter_lines = [v["line"] for v in res["verified"] if v["rule_id"] == "ALIMITER_MISSING_LEVEL_ZERO"]
        self.assertEqual(alimiter_lines, [2, 5, 6, 8])
        halo_lines = [v["line"] for v in res["verified"] if v["rule_id"] == "PRESENTER_YELLOW_HALO_EXCEEDED"]
        self.assertEqual(halo_lines, [3, 9, 10, 11, 21])
        gan_lines = [v["line"] for v in res["verified"] if v["rule_id"] == "NON_COMMERCIAL_GAN_FORBIDDEN"]
        self.assertEqual(gan_lines, [1, 7, 12])
        remux_lines = [v["line"] for v in res["verified"] if v["rule_id"] == "DEREVERB_REMUX_REENCODE_FORBIDDEN"]
        self.assertEqual(remux_lines, [4, 13, 14, 15, 17, 18, 19, 20])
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
                'cmd_c = "ffmpeg -i in.mp4 -i clean.wav remux_dereverb -c copy -c:a aac out.mp4"\n'
                'argv = ["ffmpeg", "-i", "in.mp4", "remux_dereverb", "-c:v", "copy", "out.mp4"]\n',
                7,
            )
        ]
        res = run_formula_v93_static_and_falsified_review(files)
        self.assertEqual(res["verified"], [])

    def test_cold_start_scan_quarantines_symlinks_secrets_and_binary(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "Comp.tsx").write_text("export const A = 1;\n", encoding="utf-8")
            (root / "tokens.json").write_text('{"color": "#fff"}\n', encoding="utf-8")
            (root / "design-tokens.json").write_text('{"space": 8}\n', encoding="utf-8")
            (root / "style.css").write_text(".x { mask-image-gradient-linear-fade: 1; }\n", encoding="utf-8")
            (root / ".env.local").write_text("FLAG=1\n", encoding="utf-8")
            (root / "prod.env").write_text("FLAG=2\n", encoding="utf-8")
            (root / "client_oauth.json").write_text('{"k": "v"}\n', encoding="utf-8")
            (root / "api_token.json").write_text('{"t": "v"}\n', encoding="utf-8")
            (root / "leaked.py").write_text('PEM = "' + "-----BEGIN " + 'RSA PRIVATE KEY-----"\n', encoding="utf-8")
            (root / "leaked_ghs.py").write_text('T = "' + "gh" + "s_" + "a" * 24 + '"\n', encoding="utf-8")
            (root / "leaked_asia.py").write_text('A = "' + "AS" + "IA" + "0" * 16 + '"\n', encoding="utf-8")
            (root / "bad_utf8.ts").write_bytes(b"\xff\xfe\x00\x01")
            (root / "bad\nname.py").write_text("x = 1\n", encoding="utf-8")
            (root / "credentials.dev.json").write_text('{"k": "v"}\n', encoding="utf-8")
            (root / ".envrc").write_text("export X=1\n", encoding="utf-8")
            if hasattr(os, "mkfifo"):
                os.mkfifo(root / "pipe.py")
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
                self.assertEqual(
                    [f.path for f in scan["files"]],
                    ["Comp.tsx", "design-tokens.json", "style.css", "tokens.json"],
                )
                reasons = {row["path"]: row["reason"] for row in scan["coverage_ledger"]}
                self.assertEqual(reasons[".env.local"], "secret_exclude")
                self.assertEqual(reasons["prod.env"], "secret_exclude")
                self.assertEqual(reasons["client_oauth.json"], "secret_exclude")
                self.assertEqual(reasons["api_token.json"], "secret_exclude")
                self.assertEqual(reasons["credentials.dev.json"], "secret_exclude")
                self.assertEqual(reasons[".envrc"], "secret_exclude")
                self.assertEqual(reasons["bad\nname.py"], "invalid_path")
                self.assertEqual(bundle_media_files(scan["files"])[0]["files"][0], "Comp.tsx")
                self.assertEqual(reasons["leaked.py"], "secret_content_exclude")
                self.assertEqual(reasons["leaked_ghs.py"], "secret_content_exclude")
                self.assertEqual(reasons["leaked_asia.py"], "secret_content_exclude")
                self.assertEqual(reasons["bad_utf8.ts"], "binary_or_non_utf8")
                self.assertEqual(reasons["link.py"], "symlink_or_special_file")
                self.assertEqual(reasons["symdir"], "symlink_or_special_file")
                if hasattr(os, "mkfifo"):
                    self.assertEqual(reasons["pipe.py"], "symlink_or_special_file")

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
            "episodes/ep1/Comp.tsx": {
                0: "const bogus = 0;",
                10: "const holdFrames = Math.round(0.20 * fps);",
                22: "const x = None;",
                50: None,
            },
            "./episodes/ep1/Comp.tsx": {
                18: "const holdFrames = Math.round(0.20 * fps);",
            },
        }
        cands = [
            {"path": "episodes\\ep1\\Comp.tsx", "line": 15, "existing_code": "0.20 * fps", "rule_id": "HOLD-SHORT"},
            {"path": "episodes/ep1/Comp.tsx", "line": 18, "existing_code": "missingSymbol()", "rule_id": "GHOST"},
            {"path": None, "line": 1, "existing_code": "None", "rule_id": "NONE-PATH"},
            {"path": "episodes/ep1/Comp.tsx", "line": 22, "existing_code": None, "rule_id": "NONE-SNIP"},
            {"path": "episodes/ep1/Comp.tsx", "line": 50, "existing_code": "None", "rule_id": "NONE-HUNK"},
            {"path": "episodes/ep1/Comp.tsx", "line": 1, "existing_code": "const bogus = 0;", "rule_id": "LINE-ZERO"},
            {"path": "../escape.tsx", "line": 1, "existing_code": "x", "rule_id": "TRAVERSAL"},
            {"path": "episodes/ep1/Comp.tsx", "line": True, "existing_code": "0.20 * fps", "rule_id": "BOOL-LINE"},
        ]
        out = run_formula_v93_static_and_falsified_review(files, diff_hunks_by_path=hunks, llm_candidates=cands)
        self.assertEqual(len(out["verified"]), 1)
        self.assertEqual(out["verified"][0]["line"], 18)
        self.assertEqual(len(out["falsified"]), 7)

    def test_empty_file_list_returns_no_reviewable_files(self) -> None:
        out = run_formula_v93_static_and_falsified_review([])
        self.assertEqual(out["status"], "NO_REVIEWABLE_FILES")


if __name__ == "__main__":
    unittest.main()
