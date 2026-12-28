#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Consolidated fast unit tests for Issues #19, #20, #21, #23, #25, #27, and #28."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[1]
for p in (
    REPO_ROOT / "shared" / "scripts",
    REPO_ROOT / "shared" / "scripts" / "broll_fetch",
    REPO_ROOT / "shared" / "scripts" / "narration_render",
    REPO_ROOT / "scripts" / "setup",
    REPO_ROOT / "skills" / "video-qa-gate" / "scripts",
    REPO_ROOT / "skills" / "brand-kit-manifest" / "scripts",
):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import brand_overlay  # noqa: E402
import brand_typography_check  # noqa: E402
import broll_adapters  # noqa: E402
import doctor  # noqa: E402
import explainer_stage  # noqa: E402
import oss_onboarding  # noqa: E402
import preflight_render  # noqa: E402
import rdw8_color_sfx_yt  # noqa: E402
import rdw8_conform_brand  # noqa: E402
import rdw8_motion  # noqa: E402
import rdw9_motion_qa  # noqa: E402
import readcheck  # noqa: E402
import tts_knob_gate  # noqa: E402
import video_producer_ctl as ctl  # noqa: E402
import voice_studio_runtime as vsr  # noqa: E402
import voice_weights_firewall as vwf  # noqa: E402


class TestIssue21And23OSSReadiness(unittest.TestCase):
    def test_license_notice_and_oss_health_docs(self) -> None:
        lic = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("Apache License", lic)
        self.assertIn("Version 2.0, January 2004", lic)
        self.assertIn("END OF TERMS AND CONDITIONS", lic)
        self.assertTrue((REPO_ROOT / "NOTICE").is_file())
        self.assertTrue((REPO_ROOT / "SECURITY.md").is_file())
        self.assertTrue((REPO_ROOT / "CONTRIBUTING.md").is_file())
        self.assertTrue((REPO_ROOT / "CODE_OF_CONDUCT.md").is_file())
        self.assertTrue((REPO_ROOT / "skills/remotion-vertical-short/templates/package-lock.json").is_file())
        lock = json.loads((REPO_ROOT / "skills/remotion-vertical-short/templates/package-lock.json").read_text(encoding="utf-8"))
        rem_ver = lock.get("packages", {}).get("node_modules/remotion", {}).get("version", "")
        self.assertTrue(rem_ver.startswith("4."), f"Expected Remotion < 5.0.0, got {rem_ver!r}")

    def test_pyproject_identity_and_neutral_mode_aliases(self) -> None:
        pyp = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyp["project"]["name"], "chaos-cut")
        self.assertEqual(pyp["project"]["urls"]["Repository"], "https://github.com/AutomatestHQ/chaos-cut")
        self.assertEqual(pyp["project"]["urls"]["Issues"], "https://github.com/AutomatestHQ/chaos-cut/issues")

        self.assertEqual(ctl.resolve_mode("tech-shorts"), "automatest-shorts")
        self.assertEqual(ctl.resolve_mode("studio-training"), "automatest-training")
        modes = ctl.list_modes()
        self.assertEqual(modes["modeCount"], 3)
        self.assertEqual(modes["aliases"]["tech-shorts"], "automatest-shorts")
        prompt = ctl.compose_music_prompt("tech-shorts", script_text="CI/CD pipeline")
        self.assertEqual(prompt["archetype"], "crystalline-pipeline")
        code, rep = ctl.plan_beats(
            [
                {"text": "أكبر غلطة!", "durationSec": 3.0},
                {"text": "clean locator architecture in CI/CD pipeline with Selenium", "durationSec": 3.0, "logos": ["Selenium"]},
            ],
            mode="tech-shorts",
        )
        self.assertEqual(code, 0)
        self.assertEqual(rep["beats"][1]["framing"], "half_and_half_50_50")

    def test_init_brand_overlay_and_doctor_status_row(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ov_dir = Path(td) / "acme-brand"
            res = oss_onboarding.init_brand(ov_dir, "acme", "Acme Studio", repo_root=REPO_ROOT)
            self.assertTrue(res["ok"])
            self.assertTrue((ov_dir / "brand-kit.json").is_file())
            self.assertTrue((ov_dir / "logos/registry.json").is_file())

            clean_env = {
                k: v for k, v in os.environ.items()
                if k not in ("CHAOSCUT_BRAND_OVERLAY", "AUTOMATEST_BRAIN_DIR", "CHAOSCUT_BRAND_OVERLAY_PATH")
            }
            with mock.patch.dict(os.environ, clean_env, clear=True):
                doctor.ROWS.clear()
                doctor.check_brand_overlay()
                row = next(r for r in doctor.ROWS if r["check"] == "Brand Overlay")
                self.assertEqual(row["status"], "PASS")
                self.assertIn("neutral-default", row["detail"])

            with mock.patch.dict(os.environ, {**clean_env, "CHAOSCUT_BRAND_OVERLAY_PATH": str(ov_dir)}, clear=True):
                st = brand_overlay.overlay_status()
                self.assertTrue(st["active"])
                self.assertEqual(st["mode"], "private-overlay")
                self.assertEqual(st["brand_name"], "Acme Studio")
                doctor.ROWS.clear()
                doctor.check_brand_overlay()
                row = next(r for r in doctor.ROWS if r["check"] == "Brand Overlay")
                self.assertEqual(row["status"], "PASS")
                self.assertIn("private-overlay", row["detail"])

            with mock.patch.dict(os.environ, {**clean_env, "CHAOSCUT_BRAND_OVERLAY": str(Path(td) / "missing")}, clear=True):
                doctor.ROWS.clear()
                doctor.check_brand_overlay()
                row = next(r for r in doctor.ROWS if r["check"] == "Brand Overlay")
                self.assertEqual(row["status"], "FAIL")

    def test_demo_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rep = oss_onboarding.run_demo(Path(td) / "demo.mp4", duration_sec=5.0, repo_root=REPO_ROOT, dry_run=True)
            self.assertTrue(rep["ok"])
            self.assertEqual((rep["width"], rep["height"], rep["fps"]), (1080, 1920, 30))


class TestIssue27WorkstationFixes(unittest.TestCase):
    def test_detect_chrome_prefers_bundled_headless_shell_on_linux(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td) / "remotion"
            chs = rdir / "node_modules/.remotion/chrome-headless-shell/linux64/chrome-headless-shell"
            chs.parent.mkdir(parents=True)
            chs.write_text("#!/bin/sh\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("REMOTION_BROWSER_EXECUTABLE", None)
                with mock.patch.object(preflight_render.sys, "platform", "linux"):
                    found = preflight_render._detect_chrome(rdir)
                    self.assertEqual(found, str(chs.resolve()))

    def test_remotion_batch_stills_error_prefixes_inner_reason(self) -> None:
        src = (REPO_ROOT / "skills/remotion-vertical-short/scripts/remotion_batch_stills.mjs").read_text(encoding="utf-8")
        self.assertIn("remotion_batch_stills (${err?.message || err}): gl=angle-egl failed", src)

    def test_ceiling_4dp_frame_boundary_quantization(self) -> None:
        t = preflight_render.quantize_frame_boundary_s(1042, 30.0)
        self.assertEqual(t, 34.7334)
        self.assertGreaterEqual(int(t * 30.0), 1042)

    def test_brand_typography_dark_plate_delta_floor(self) -> None:
        bad_kit = {"colors": {"bg": "#0B0E12", "captionPlateRgb": [20, 26, 34]}}
        bad, _ = brand_typography_check.check_caption_plate_delta(bad_kit)
        self.assertTrue(any("caption_plate_delta_too_low" in b for b in bad))
        good_kit = {"colors": {"bg": "#0B0E12", "captionPlateRgb": [30, 48, 70]}}
        good_bad, _ = brand_typography_check.check_caption_plate_delta(good_kit)
        self.assertEqual(good_bad, [])

    def test_handjet_word_baseline_short_arabic_particle(self) -> None:
        try:
            import scipy  # noqa: F401
        except ImportError:
            self.skipTest("scipy not installed in bare test env")
        import text_alignment as ta

        font = ImageFont.truetype(str(REPO_ROOT / "shared/fonts/Handjet-VF.ttf"), 72)
        img = Image.new("L", (900, 180), 0)
        ImageDraw.Draw(img).text((40, 40), "هل لاحظت إن بطل", fill=255, font=font, direction="rtl")
        lines = ta.segment(np.asarray(img) > 80, 0, 0)
        self.assertEqual(len(lines), 1)
        baselines = [w["baseline"] for w in lines[0]["words"]]
        self.assertLessEqual(max(baselines) - min(baselines), 2, f"baselines={baselines}")

    def test_rc10_broll_still_ban_and_ia_moov_parser(self) -> None:
        with self.assertRaises(ValueError):
            broll_adapters.enforce_real_broll_diversity(
                [{"file": "a.mp4", "adapter": "_synthesize_plate_broll", "sha256": "111"}],
                qa_profile="short",
                min_distinct=2,
            )
        rep = broll_adapters.enforce_real_broll_diversity(
            [
                {"file": "a.mp4", "adapter": "internet_archive", "sha256": "aaa", "frame_phash": "p1"},
                {"file": "b.mp4", "adapter": "internet_archive", "sha256": "bbb", "frame_phash": "p2"},
            ],
            qa_profile="short",
            min_distinct=2,
        )
        self.assertTrue(rep["ok"])
        fake_mp4 = b"\x00\x00\x00\x10ftypisom\x00\x00\x02\x00\x00\x00\x00\x08moov"
        boxes = broll_adapters.parse_mp4_top_boxes(fake_mp4)
        self.assertEqual([b["type"] for b in boxes], ["ftyp", "moov"])
        meta = broll_adapters.resolve_internet_archive_mp4(
            "hl-demo",
            metadata_fetcher=lambda _u: {"files": [{"name": "hl.mp4", "size": "12345"}]},
        )
        self.assertTrue(meta["url"].endswith("/hl-demo/hl.mp4"))

    def test_rc11_half_life_registry_pin_and_cold_open_game_logo(self) -> None:
        reg = json.loads((REPO_ROOT / "shared/brand-logos/registry.json").read_text(encoding="utf-8"))
        hl = reg["games"]["half-life"]
        self.assertEqual(hl["sha256"], "ddacd92917012145c58bb8f42504a22965c4d9a093312e6d2c2bb9e302447d0a")
        self.assertTrue(hl["verified"])
        cold = (REPO_ROOT / "skills/short-cold-open/templates/ColdOpen.tsx").read_text(encoding="utf-8")
        self.assertIn("gameLogo?: string", cold)
        self.assertIn("width: 340, height: 266", cold)


class TestIssue19Wave7(unittest.TestCase):
    def test_readcheck_fails_closed_on_edge_clip_overlap_black_and_freeze(self) -> None:
        for w, h in ((1080, 1920), (1920, 1080)):
            clip_rep = readcheck.run_readcheck(
                width=w, height=h, text_boxes=[{"id": "t1", "box": [-5, 100, 300, 180]}]
            )
            self.assertFalse(clip_rep["ok"])
            ov_rep = readcheck.run_readcheck(
                width=w,
                height=h,
                text_boxes=[
                    {"id": "a", "box": [100, 100, 300, 200]},
                    {"id": "b", "box": [200, 150, 400, 250]},
                ],
            )
            self.assertFalse(ov_rep["ok"])
            self.assertGreater(ov_rep["text"]["overlaps"][0]["iou"], 0.01)

        black = [np.zeros((32, 32, 3), dtype=np.uint8) for _ in range(5)]
        self.assertFalse(readcheck.check_frame_luma_and_motion(black, fps=30.0)["ok"])
        frozen = [np.full((32, 32, 3), 120, dtype=np.uint8) for _ in range(35)]
        self.assertFalse(readcheck.check_frame_luma_and_motion(frozen, fps=30.0, max_frozen_s=1.0)["ok"])
        moving = [np.full((32, 32, 3), 80 + (i * 4) % 100, dtype=np.uint8) for i in range(40)]
        self.assertTrue(readcheck.check_frame_luma_and_motion(moving, fps=30.0)["ok"])

    def test_seek_to_bit_identical_and_repo_ingest_payload(self) -> None:
        h1 = explainer_stage.render_seek_frame_hash(45, fps=30.0)
        h2 = explainer_stage.render_seek_frame_hash(45, fps=30.0)
        self.assertEqual(h1, h2)
        ing = explainer_stage.repo_ingest_payload(REPO_ROOT)
        decoded = explainer_stage.decode_payload_b64url(ing["query"])
        self.assertEqual(decoded["name"], "chaos-cut")
        with self.assertRaises(ValueError):
            explainer_stage.assert_brand_clean_stage_config({"template": "vox"})
        with self.assertRaises(ValueError):
            explainer_stage.assert_brand_clean_stage_config({"tts_engine": "edge-tts"})


class TestIssue20Wave8(unittest.TestCase):
    def test_virtual_clock_motion_zoom_and_mit_shader(self) -> None:
        ref = np.full((64, 64, 3), 140, dtype=np.uint8)
        ok_rep = rdw8_motion.compare_virtual_clock_motion(ref, ref, rendered_t_s=1.02, reference_t_s=1.0, round_index=2, particle_mode=True)
        self.assertTrue(ok_rep["ok"])
        bad_round = rdw8_motion.compare_virtual_clock_motion(ref, ref, rendered_t_s=1.0, reference_t_s=1.0, round_index=6)
        self.assertFalse(bad_round["ok"])
        z = rdw8_motion.evaluate_zoom_map(1.5, [{"start_s": 0.0, "end_s": 3.0, "kind": "kenburns", "zoom": 1.8}])
        self.assertLessEqual(z, 1.35)
        sh = rdw8_motion.parse_mit_transition_shader("uniform float strength; // = 0.5\nvec4 transition(vec2 uv) { return vec4(1.0); }", spdx_license="MIT")
        self.assertEqual(sh["uniforms"]["strength"]["default"], 0.5)
        with self.assertRaises(PermissionError):
            rdw8_motion.parse_mit_transition_shader("vec4 transition(vec2 uv) { return vec4(1.0); }", spdx_license="GPL-3.0")

    def test_verify_cut_and_wcag_and_ytdlp_firewall(self) -> None:
        rep = rdw8_conform_brand.verify_cut_second_pass(
            [{"start_s": 0.0, "end_s": 2.0, "text": "hello world", "expected_start_s": 0.1}],
            [
                {"word": "hello", "start_s": 0.1, "end_s": 0.4},
                {"word": "world", "start_s": 1.2, "end_s": 1.5},
                {"word": "ghost", "start_s": 2.8, "end_s": 3.0},
            ],
        )
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["extra_ghost_speech"])
        self.assertTrue(rep["interior_pauses"])
        ok_multi = rdw8_conform_brand.verify_cut_second_pass(
            [{"start_s": 0.0, "end_s": 1.5, "text": "hello clean world", "expected_start_s": 0.1}],
            [
                {"word": "hello", "start_s": 0.12, "end_s": 0.4},
                {"word": "clean", "start_s": 0.45, "end_s": 0.75},
                {"word": "world", "start_s": 0.80, "end_s": 1.10},
            ],
        )
        self.assertTrue(ok_multi["ok"], ok_multi)
        with self.assertRaises(PermissionError):
            rdw8_conform_brand.validate_ytdlp_unauthenticated_args(["yt-dlp", "--cookies-from-browser", "chrome", "https://example.com"])

    def test_log_vs_rec709_sfx_critique_and_arabic_youtube_packaging(self) -> None:
        log_frame = np.full((16, 16, 3), 0.35, dtype=np.float32)
        self.assertEqual(rdw8_color_sfx_yt.classify_transfer_curve(log_frame)["transfer"], "log")
        refused = rdw8_color_sfx_yt.check_clip_transfer_and_consistency([log_frame] * 12, target_transfer="rec709")
        self.assertFalse(refused["ok"])

        sr = 8000
        t = np.arange(sr) / sr
        tone = 0.3 * np.sin(2 * np.pi * 440 * t).astype(np.float32)
        inverted = np.stack([tone, -tone], axis=1)
        normal = np.stack([tone, tone], axis=1)
        with tempfile.TemporaryDirectory() as td:
            cues = [{"sample_id": "inv", "audio": inverted}] + [{"sample_id": "rep", "audio": normal} for _ in range(5)]
            sfx_rep = rdw8_color_sfx_yt.critique_sfx_premaster(cues, sample_rate=sr, ear_check_dir=Path(td))
            self.assertFalse(sfx_rep["ok"])
            self.assertTrue(sfx_rep["phase_failures"])
            self.assertTrue(sfx_rep["repeat_failures"])
            self.assertEqual(len(sfx_rep["ear_check_clips"]), 5)

        ch_rep = rdw8_color_sfx_yt.validate_youtube_chapters(
            [
                {"start_s": 0.0, "title": "المقدمة Intro"},
                {"start_s": 15.0, "title": "إعداد Selenium Grid"},
                {"start_s": 35.0, "title": "الخلاصة Summary"},
            ],
            total_duration_s=55.0,
        )
        self.assertTrue(ch_rep["ok"])
        pair_ok = rdw8_color_sfx_yt.lint_title_and_thumbnail_pair("إزاي تمنع Flaky Tests في CI/CD", "صفر أخطاء!")
        self.assertTrue(pair_ok["ok"])
        pair_dup = rdw8_color_sfx_yt.lint_title_and_thumbnail_pair("إزاي تمنع Flaky Tests", "Flaky Tests")
        self.assertFalse(pair_dup["ok"])


class TestIssue25Wave9(unittest.TestCase):
    def test_lottie_sandbox_still_frame_gate_and_ffmpeg_buildconf(self) -> None:
        self.assertFalse(
            rdw9_motion_qa.validate_sandboxed_lottie_config({"autoplay": False, "rendererSettings": {"runExpressions": True}})["ok"]
        )
        self.assertTrue(
            rdw9_motion_qa.validate_sandboxed_lottie_config({"autoplay": False, "rendererSettings": {"runExpressions": False}})["ok"]
        )
        still_frames = [np.full((16, 16, 3), 100, dtype=np.uint8) for _ in range(18)]
        self.assertFalse(rdw9_motion_qa.check_still_frame_pacing(still_frames)["ok"])

        self.assertTrue(doctor.audit_ffmpeg_buildconf("--enable-libopenh264 --enable-vulkan")["ok"])
        self.assertFalse(doctor.audit_ffmpeg_buildconf("--enable-gpl --enable-nonfree --enable-libfdk-aac")["ok"])


class TestIssue28Wave10VoiceStudio(unittest.TestCase):
    def test_ast_zero_unguarded_torch_load_and_unpinned_remote_code(self) -> None:
        violations = vwf.audit_python_torch_and_remote_code(REPO_ROOT)
        self.assertEqual(violations, [], f"Safe-loader AST violations: {violations}")

    def test_weights_allowlist_blocks_cc_by_nc_before_gpu(self) -> None:
        with self.assertRaises(vwf.WeightsFirewallError):
            vwf.validate_model_weights("k2-fsa/OmniVoice")
        with self.assertRaises(vwf.WeightsFirewallError):
            vwf.validate_model_weights("Qwen/Qwen3-TTS-12Hz-0.6B-Base", pinned_revision="pinned-sha-required")
        ok = vwf.validate_model_weights("ResembleAI/chatterbox-nano")
        self.assertTrue(ok["ok"])
        with self.assertRaises(vwf.WeightsFirewallError):
            tts_knob_gate.switch_engine_with_gate(
                "omni",
                {"temp": 0.5},
                {"omni": {"temp": {"type": "float"}}},
                load=lambda _e, _k: None,
                model_id="k2-fsa/OmniVoice",
            )

    def test_prosody_dsl_linear_fuzz_and_seed_mixer_and_resume_cache(self) -> None:
        fuzz = "[" * 5000 + "hello [pause 250ms] [slow]world[/slow]" + "]" * 5000
        t0 = time.perf_counter()
        ast_out = vsr.parse_prosody_dsl(fuzz)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 50.0, f"DSL took {elapsed_ms:.2f}ms on 10k fuzz")
        self.assertEqual(ast_out["sample_rate_hz"], 48000)

        parsed = vsr.parse_prosody_dsl("# Ch 1\n[voice:mohab][emotion:calm][slow]Test line[/slow][pause 300ms]Next")
        self.assertEqual(parsed["chapters"][0]["title"], "Ch 1")
        self.assertTrue(all(s.get("atempo", 1.0) == 1.0 for s in parsed["segments"] if s["kind"] == "speech"))

        s0 = vsr.derive_chunk_seed(9999, "hello world", 0)
        s1 = vsr.derive_chunk_seed(9999, "hello world", 1)
        self.assertNotEqual(s0, s1)
        self.assertEqual(s0, vsr.derive_chunk_seed(9999, "hello world", 0))

        with tempfile.TemporaryDirectory() as td:
            cache = vsr.SegmentCache(Path(td) / "cache")
            dk = cache.dry_key(engine="nano", weights_sha="abc", ref_clip_sha="def", normalized_text="hi", prosody_ast={}, derived_seed=s0)
            mk1 = cache.mix_key(dk, gain_db=0.0)
            mk2 = cache.mix_key(dk, gain_db=-2.0)
            self.assertNotEqual(mk1, mk2)

            state: dict = {}
            vsr.record_take_history(state, "C01", {"take_id": "t1", "wer": 0.02}, pin=True)
            rpath = vsr.save_resume_atomic(Path(td) / "proj", "ep_demo_01", state)
            self.assertEqual(stat.S_IMODE(rpath.stat().st_mode), 0o600)

        ev = vsr.evict_active_engine({"model": object()}, vram_probe=lambda: 1200)
        self.assertTrue(ev["ok"])
        restored = []
        iso = vsr.run_gpu_worker_isolated([sys.executable, "-c", "print('ok')"], restore_service=lambda: restored.append(True))
        self.assertTrue(iso["ok"])
        self.assertEqual(restored, [True])

        pb_fail = doctor.check_cross_os_audio_env(platform_name="linux", pedalboard_version="0.9.21")
        self.assertEqual(pb_fail[0]["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
