#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ChaosCut clean-room CCT studio enhancements."""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "cct_studio_enhancements",
        REPO_ROOT / "shared" / "scripts" / "cct_studio_enhancements.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cct = _load()


class CctStudioEnhancementsTests(unittest.TestCase):
    def test_phrase_boundary_cuts_excise_only_bilaterally_isolated_fillers_and_ban_speedup(self) -> None:
        words = [
            {"word": "Prompts", "start": 0.00, "end": 0.35},
            {"word": "um", "start": 0.36, "end": 0.48},  # co-articulated left_gap=0.01 -> KEEP
            {"word": "vanish", "start": 0.50, "end": 0.90},
            {"word": "uh", "start": 1.05, "end": 1.20},  # bilateral gaps >= 0.08 -> EXCISE
            {"word": "Hooks", "start": 1.95, "end": 2.30},
        ]
        plan = cct.plan_phrase_boundary_cuts(words, fps=30)
        self.assertEqual(plan["excised_fillers"], ["uh"])
        self.assertEqual(len(plan["keep_spans"]), 2)
        self.assertEqual(len(plan["seam_windows_frames"]), 1)

        # P2-1: pad clamps to gap * 0.5 when natural_beat_keep_s > dead_air_threshold_s
        tight = [
            {"word": "A", "start": 0.0, "end": 1.0},
            {"word": "B", "start": 1.5, "end": 2.0},
        ]
        tight_plan = cct.plan_phrase_boundary_cuts(
            tight, dead_air_threshold_s=0.4, natural_beat_keep_s=2.0
        )
        self.assertEqual(tight_plan["keep_spans"], [(0.0, 1.25), (1.25, 2.0)])

        with self.assertRaises(ValueError):
            cct.plan_phrase_boundary_cuts(words, atempo=1.15)
        with self.assertRaises(ValueError):
            cct.plan_phrase_boundary_cuts(words, fps=True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            cct.plan_phrase_boundary_cuts([{"word": "bad", "start": 1.0, "end": 0.5}])

    def test_peak_limited_line_gain_clamps_against_true_peak_ceiling(self) -> None:
        res_default = cct.compute_line_gain_peak_limited(-19.0, -4.0)
        res = cct.compute_line_gain_peak_limited(-19.0, -4.0, target_lufs=-14.0, true_peak_ceiling_dbtp=-1.5)
        self.assertEqual(res_default, res)
        self.assertEqual(res["desired_gain_db"], 5.0)
        self.assertEqual(res["applied_gain_db"], 2.5)
        self.assertTrue(res["peak_limited"])
        # P1-1: bool, NaN, Inf, and huge int OverflowError -> ValueError
        for bad in (True, math.nan, math.inf, -math.inf, 10**400):
            with self.assertRaises(ValueError):
                cct.compute_line_gain_peak_limited(bad, -4.0)  # type: ignore[arg-type]

    def test_rational_fps_and_subframe_seam_flash_detection(self) -> None:
        bad = [
            {"id": "c1", "fps": "30000/1001", "start_s": 0.0, "end_s": 1.0},
            {"id": "c2", "fps": "30/1", "start_s": 1.04, "end_s": 2.0},
        ]
        rep = cct.verify_rational_fps_and_seam_continuity(bad, target_fps="30/1")
        self.assertFalse(rep["ok"])
        self.assertEqual(len(rep["fps_mismatches"]), 1)
        self.assertEqual(rep["seam_black_flash_gaps"][0]["gap_frames"], 1)
        # P1-1: strict bounds, scientific notation, underscore, tiny float rounding to 0, overflow
        for bad_fps in (
            True,
            (True, 1),
            "0/1",
            "1e5",
            "30_000/1001",
            "1000000001/1",
            "1/1000001",
            (10**9 + 1, 1),
            (1, 10**6 + 1),
            1e-9,
            "0.000000001",
            10**400,
        ):
            with self.assertRaises(ValueError, msg=f"expected ValueError for {bad_fps!r}"):
                cct.parse_rational_fps(bad_fps)  # type: ignore[arg-type]
        # P2-2: overflow when scaling clip timestamps by target FPS raises ValueError
        with self.assertRaises(ValueError):
            cct.verify_rational_fps_and_seam_continuity(
                [{"id": "ovf", "fps": "30/1", "start_s": 0.0, "end_s": 1e308}],
                target_fps="30/1",
            )

    def test_srt_sanitizer_strips_ass_override_tags_and_preserves_arabic_bidi(self) -> None:
        dirty = "{\\an8}{\\pos(540,1500)}ليه\u200b \u061cResident Evil غيّرت الرعب؟"
        clean = cct.sanitize_srt_override_tags(dirty)
        self.assertNotIn("an8", clean)
        self.assertNotIn("\u200b", clean)
        self.assertIn("\u061c", clean)

        # P0-2: strip Trojan-Source BiDi overrides/isolates while preserving safe Arabic BiDi marks
        bidi_dirty = "A\u202eB\u2066C\u2069 \u061c\u200e\u200fOK"
        bidi_clean = cct.sanitize_srt_override_tags(bidi_dirty)
        for bad_ch in ("\u202e", "\u2066", "\u2069"):
            self.assertNotIn(bad_ch, bidi_clean)
        for safe_ch in ("\u061c", "\u200e", "\u200f"):
            self.assertIn(safe_ch, bidi_clean)

        # P1-1: libass-faithful O(N) ASS override stripping (no nested {}, closes at first '}')
        self.assertEqual(cct.sanitize_srt_override_tags("{\\an8{x}hello"), "hello")
        self.assertEqual(cct.sanitize_srt_override_tags("{\\pos(0,0){x}hello"), "hello")
        self.assertEqual(cct.sanitize_srt_override_tags("{\\an8{x}{y}hello"), "{y}hello")
        self.assertEqual(cct.sanitize_srt_override_tags("{\\an8{x}{\\y}hello"), "hello")
        self.assertEqual(cct.sanitize_srt_override_tags("{{\\a{b}\\c{d}"), "")
        self.assertEqual(cct.sanitize_srt_override_tags("{{\\a{b}\\c{d}}"), "}")
        self.assertEqual(cct.sanitize_srt_override_tags("{\\an8{\\x}}hello"), "}hello")
        self.assertEqual(cct.sanitize_srt_override_tags("{{\\x}\\an8}hello"), "hello")
        self.assertEqual(cct.sanitize_srt_override_tags("{\\{\\a}{\\b}an8}text"), "an8}text")
        self.assertEqual(cct.sanitize_srt_override_tags("{\u200b\\an8}hello"), "hello")
        self.assertEqual(cct.sanitize_srt_override_tags("{\u202e\\pos(0,0)}hello"), "hello")
        self.assertEqual(cct.sanitize_srt_override_tags("{\\a\\b{x}}"), "}")
        self.assertEqual(cct.sanitize_srt_override_tags("{note}"), "{note}")
        self.assertEqual(cct.sanitize_srt_override_tags("{note{\\x}}"), "{note}")

        multi = "{\\an8\nkeep line 2}"
        self.assertEqual(cct.sanitize_srt_override_tags(multi), "{\\an8\nkeep line 2}")
        t0 = time.perf_counter()
        out_open = cct.sanitize_srt_override_tags("{\\" * 40000 + "hello")
        out_nested = cct.sanitize_srt_override_tags("{\\" * 20000 + "}" * 20000 + "hello")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 500.0)
        self.assertIn("hello", out_open)
        self.assertNotIn("{\\", out_nested)
        self.assertTrue(out_nested.endswith("hello"))
        with self.assertRaises(TypeError):
            cct.sanitize_srt_override_tags(123)  # type: ignore[arg-type]

    def test_speaker_face_occlusion_catches_brief_card_overlap(self) -> None:
        samples = [
            {
                "frame": 42,
                "face_bbox": [400, 300, 680, 650],
                "overlays": [{"id": "lower_card", "bbox": [420, 520, 660, 760]}],
            }
        ]
        res = cct.detect_speaker_face_occlusion(samples, max_face_covered_ratio=0.05)
        self.assertFalse(res["ok"])
        self.assertEqual(res["violations"][0]["frame"], 42)

        # P1-3: degenerate zero-area face bbox is skipped (no max(1.0, ...) distortion)
        zero_face = [
            {
                "frame": 7,
                "face_bbox": [100, 100, 100, 200],
                "overlays": [{"id": "ov", "bbox": [90, 90, 200, 220]}],
            }
        ]
        self.assertTrue(cct.detect_speaker_face_occlusion(zero_face)["ok"])
        # Small valid sub-pixel face box still computes true ratio (not diluted by max(1.0, ...))
        tiny_face = [
            {
                "frame": 8,
                "face_bbox": [0.0, 0.0, 0.5, 0.5],
                "overlays": [{"id": "ov", "bbox": [0.0, 0.0, 0.5, 0.5]}],
            }
        ]
        tiny_res = cct.detect_speaker_face_occlusion(tiny_face, max_face_covered_ratio=0.5)
        self.assertFalse(tiny_res["ok"])
        self.assertEqual(tiny_res["violations"][0]["face_covered_ratio"], 1.0)

        with self.assertRaises(ValueError):
            cct.detect_speaker_face_occlusion(samples, max_face_covered_ratio=1.5)
        with self.assertRaises(ValueError):
            cct.detect_speaker_face_occlusion(
                [{"frame": True, "face_bbox": [0, 0, 10, 10], "overlays": []}]
            )

    def test_5d_rubric_cursor_pan_orthogonal_matrix_and_loopback_preflight(self) -> None:
        rub = cct.score_short_candidate_5d(
            hook_strength=82,
            standalone_coherence=75,
            stakes_intensity=68,
            value_density=80,
            payoff_closure=70,
        )
        self.assertTrue(rub["approved"])
        with self.assertRaises(ValueError):
            cct.score_short_candidate_5d(
                hook_strength=True,  # type: ignore[arg-type]
                standalone_coherence=75,
                stakes_intensity=68,
                value_density=80,
                payoff_closure=70,
            )

        track = cct.solve_cursor_pan_9x16([200, 1700, 1750, 1800], src_w=1920, crop_w=1080, max_step_px=25.0)
        self.assertEqual(len(track), 4)
        self.assertLessEqual(abs(track[1] - track[0]), 25)
        with self.assertRaises(ValueError):
            cct.solve_cursor_pan_9x16([200], src_w=1080, crop_w=1920)
        with self.assertRaises(ValueError):
            cct.solve_cursor_pan_9x16([math.nan])

        spec = cct.resolve_orthogonal_thumbnail_spec(
            video_body_style="B8",
            thumbnail_layout_id="T05",
            thumbnail_render_style="B7",
            approved_video_sha256="a" * 64,
        )
        self.assertFalse(spec["reencode_video_master"])
        with self.assertRaises(ValueError):
            cct.resolve_orthogonal_thumbnail_spec(
                video_body_style="B8\nX",
                thumbnail_layout_id="T05",
                thumbnail_render_style="B7",
                approved_video_sha256="a" * 64,
            )

        pf = cct.preflight_headless_render_and_preview_host(
            cpu_cores=2,
            browser_executable="/opt/chrome-headless-shell",
            host_header="evil.rebind.invalid:4321",
            listen_port=4321,
        )
        self.assertFalse(pf["ok"])
        self.assertEqual(pf["recommended_concurrency"], 1)
        # P1-2: repr-escaped host header error & strict no-strip / ASCII check
        self.assertIn("dns_rebinding_host_rejected:'evil.rebind.invalid:4321'", pf["errors"])
        ws_host = cct.preflight_headless_render_and_preview_host(
            cpu_cores=4,
            browser_executable="/opt/chrome-headless-shell",
            host_header=" 127.0.0.1:4321 ",
            listen_port=4321,
        )
        self.assertFalse(ws_host["ok"])
        self.assertIn("dns_rebinding_host_rejected:' 127.0.0.1:4321 '", ws_host["errors"])

        # P0-1: exact allowlist, reject .., leading -, shell metachars, whitespace, non-ASCII, spoofed names
        for bad_exe in (
            "/tmp/chromium/not_a_browser",
            "/opt/evil-chrome-wrapper",
            "/opt/../bin/chrome",
            "-chrome",
            " /opt/chrome",
            "/opt/chrome;id",
            "/opt/chr\u00f6me",
        ):
            res = cct.preflight_headless_render_and_preview_host(
                cpu_cores=4,
                browser_executable=bad_exe,
                host_header="127.0.0.1:4321",
                listen_port=4321,
            )
            self.assertFalse(res["ok"], f"expected reject for {bad_exe!r}")
            self.assertIn("missing_local_headless_browser_executable", res["errors"])

        ok_pf = cct.preflight_headless_render_and_preview_host(
            cpu_cores=4,
            browser_executable="/opt/chrome-headless-shell",
            host_header="127.0.0.1:4321",
            listen_port=4321,
        )
        self.assertTrue(ok_pf["ok"])
        self.assertEqual(ok_pf["recommended_concurrency"], 2)


if __name__ == "__main__":
    unittest.main()
