#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for reference_reel_style_engine.py (HFW-CUT-E1)."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))

from reference_reel_style_engine import (  # noqa: E402
    ReferenceReelEngineError,
    WordTiming,
    apply_whole_gesture_atomic_edits,
    build_leak_free_caption_groups,
    extract_non_impersonating_style_card,
    merge_parallel_caption_shards,
    normalize_hdr_colorspace,
    plan_driftless_clip_join,
    scale_longform_event_density,
    select_perceptual_quality_knee,
    validate_whisper_model_for_language,
)


class ReferenceReelStyleEngineTests(unittest.TestCase):
    def test_whisper_en_only_model_blocked_for_arabic_and_auto(self) -> None:
        for bad_model, lang in (
            ("ggml-small.en.bin", "ar"),
            ("openai/whisper-medium.en", "auto"),
            ("distil-whisper/distil-large-v3", "ar"),
            ("Systran/faster-distil-whisper-large-v3", "ar"),
            ("distil-whisper/distil-large-v2", "ar"),
            ("ggml-small.en:q5_0", "ar"),
            ("openai/whisper-medium.en@main", "ar"),
            ("faster-whisper-tiny.en-int8", "bilingual"),
        ):
            with self.assertRaises(ReferenceReelEngineError, msg=bad_model) as ctx:
                validate_whisper_model_for_language(model_id=bad_model, language_hint=lang)
            self.assertEqual(ctx.exception.code, "WHISPER_EN_ONLY_TRANSLATION_TRAP")

        ok = validate_whisper_model_for_language(model_id="large-v3-turbo", language_hint="ar")
        self.assertEqual(ok["resample_hz"], 16_000)
        self.assertTrue(ok["vad_filter"])
        ok_en = validate_whisper_model_for_language(model_id="ggml-small.en.bin", language_hint="en")
        self.assertEqual(ok_en["language"], "en")

    def test_caption_groups_emit_visibility_hidden_kill_and_parallel_merge(self) -> None:
        groups = build_leak_free_caption_groups(
            [
                WordTiming("Zero", 0.10, 0.35),
                WordTiming("trust", 0.36, 0.68),
                WordTiming("video", 0.70, 1.05),
            ],
            max_words_per_group=2,
        )
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]["kill_at_end_state"], {"at_sec": 0.68, "opacity": 0, "visibility": "hidden"})
        merged = merge_parallel_caption_shards([[groups[1]], [groups[0]]])
        self.assertEqual([g["text"] for g in merged], ["Zero trust", "video"])

        with self.assertRaises(ReferenceReelEngineError) as ov:
            merge_parallel_caption_shards(
                [[{"group_index": 0, "start_sec": 0.0, "end_sec": 1.0}], [{"group_index": 1, "start_sec": 0.9, "end_sec": 1.5}]]
            )
        self.assertEqual(ov.exception.code, "CAPTION_SHARD_OVERLAP")

        with self.assertRaises(ReferenceReelEngineError) as nm:
            build_leak_free_caption_groups([WordTiming("bad", float("nan"), 0.5)])
        self.assertEqual(nm.exception.code, "WORD_TIMESTAMP_INVALID")

        tight = build_leak_free_caption_groups(
            [WordTiming("a", 0.0, 0.01), WordTiming("b", 0.015, 0.03)],
            max_words_per_group=1,
        )
        self.assertEqual([g["text"] for g in merge_parallel_caption_shards([tight])], ["a", "b"])
        eps = build_leak_free_caption_groups(
            [WordTiming("a", 1.0, 1.005), WordTiming("b", 1.0049995, 1.2)],
            max_words_per_group=1,
        )
        self.assertEqual([g["text"] for g in merge_parallel_caption_shards([eps])], ["a", "b"])
        with self.assertRaises(ReferenceReelEngineError):
            validate_whisper_model_for_language(model_id="distil_large_v3", language_hint="ar")

    def test_hdr_bt2020c_fallback_driftless_30ms_fade_join_and_quality_knee(self) -> None:
        hdr = normalize_hdr_colorspace("bt2020c", "unknown")
        self.assertEqual(hdr["color_space"], "bt2020nc")
        self.assertIn("bt2020c_constant_luminance_mapped_to_bt2020nc", hdr["warnings"])
        self.assertIn("hdr_colour_label_guessed", hdr["warnings"])
        for empty_trc in ("", None):
            hdr_empty = normalize_hdr_colorspace("bt2020c", empty_trc)
            self.assertEqual(hdr_empty["color_transfer"], "smpte2084")
            self.assertIn("hdr_colour_label_guessed", hdr_empty["warnings"])

        same_clip = {"vcodec": "h264", "width": 1080, "height": 1920, "fps": 30, "pix_fmt": "yuv420p"}
        join = plan_driftless_clip_join([same_clip, dict(same_clip)])
        self.assertEqual(join["video_mode"], "stream_copy")
        self.assertEqual(join["boundary_fade_ms"], 30)
        self.assertEqual(join["boundary_fade_samples"], 1440)
        self.assertEqual(join["drift_samples_per_join"], 0)

        diff_join = plan_driftless_clip_join([same_clip, dict(same_clip, fps=60)])
        self.assertEqual(diff_join["video_mode"], "reencode_libx264_crf18")
        with self.assertRaises(ReferenceReelEngineError):
            plan_driftless_clip_join([dict(same_clip, fps=-30)])
        with self.assertRaises(ReferenceReelEngineError):
            plan_driftless_clip_join([dict(same_clip, duration_sec=0.01)])

        knee = select_perceptual_quality_knee(
            [
                {"crf": 18, "ssim": 0.994, "size_mb": 24.0},
                {"crf": 22, "ssim": 0.987, "size_mb": 13.5},
                {"crf": 26, "ssim": 0.979, "size_mb": 8.2},
            ],
            min_ssim=0.985,
        )
        self.assertEqual(knee["crf"], 22)

    def test_30min_density_scaling_style_firewall_and_atomic_rollback(self) -> None:
        scaled = scale_longform_event_density(1800.0)
        self.assertEqual(scaled["max_zooms"], 165)
        self.assertEqual(scaled["max_emphasis_captions"], 330)
        self.assertEqual(scaled["chapter_interval_sec"], 180)

        with self.assertRaises(ReferenceReelEngineError) as imp:
            extract_non_impersonating_style_card(
                [{"median_cut_sec": 1.8, "meta": {"creator_voice_clone": "x"}}, {"median_cut_sec": 2.0}]
            )
        self.assertEqual(imp.exception.code, "IMPERSONATION_KEY_FORBIDDEN")

        card = extract_non_impersonating_style_card(
            [
                {"median_cut_sec": 1.7, "has_burned_in_subtitles": True},
                {"median_cut_sec": 2.1, "has_burned_in_subtitles": False},
            ]
        )
        self.assertTrue(card["exclude_burned_subtitle_crop_band"])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scene.html").write_text("<div>original</div>", encoding="utf-8")
            with self.assertRaises(ReferenceReelEngineError):
                apply_whole_gesture_atomic_edits(root, {"scene.html": "<div>mutated</div>", "../escape.html": "bad"})
            self.assertEqual((root / "scene.html").read_text(encoding="utf-8"), "<div>original</div>")

            outside = root / "outside.txt"
            outside.write_text("keep", encoding="utf-8")
            work = root / "work"
            work.mkdir()
            (work / "link.html").symlink_to(outside)
            with self.assertRaises(ReferenceReelEngineError) as sym:
                apply_whole_gesture_atomic_edits(work, {"link.html": "overwrite"})
            self.assertEqual(sym.exception.code, "EDIT_SYMLINK_FORBIDDEN")
            self.assertEqual(outside.read_text(encoding="utf-8"), "keep")

            bin_file = work / "corrupt.html"
            bin_file.write_bytes(b"\xff\xfe\x00")
            with self.assertRaises(ReferenceReelEngineError) as utf:
                apply_whole_gesture_atomic_edits(work, {"corrupt.html": "ok"})
            self.assertEqual(utf.exception.code, "NON_UTF8_CORRUPT_ON_EDIT_GUARD")

            exec_file = work / "run.sh"
            exec_file.write_text("#!/bin/sh\necho 1\n", encoding="utf-8")
            exec_file.chmod(0o755)
            apply_whole_gesture_atomic_edits(work, {"run.sh": "#!/bin/sh\necho 2\n"})
            self.assertEqual(exec_file.stat().st_mode & 0o777, 0o755)

            with self.assertRaises(ReferenceReelEngineError) as col:
                apply_whole_gesture_atomic_edits(work, {"newdir/a.txt": "ok", "newdir": "collision"})
            self.assertEqual(col.exception.code, "EDIT_PATH_COLLISION")
            self.assertFalse((work / "newdir").exists())

            with self.assertRaises(ReferenceReelEngineError) as surr:
                apply_whole_gesture_atomic_edits(work, {"bad.txt": "\ud800"})
            self.assertEqual(surr.exception.code, "EDIT_CONTENT_INVALID_UTF8")

        cyc: dict[str, object] = {"median_cut_sec": 1.8}
        cyc["self"] = cyc
        self.assertEqual(extract_non_impersonating_style_card([cyc, {"median_cut_sec": 2.0}])["reference_count"], 2)


if __name__ == "__main__":
    unittest.main()
